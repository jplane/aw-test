"""Bounded native Azure OTLP queries with a presentation-only response contract."""

import copy
import json
import math
import os
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http.client import HTTPException
from urllib.parse import urlencode, urlsplit
from uuid import UUID

from azure.core.exceptions import AzureError
from azure.identity import ManagedIdentityCredential
from http_reads import DeadlineHTTPSConnection, read_body, remaining

WINDOWS = {"5m": 300, "15m": 900, "1h": 3600}
SELECTOR = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
TRACE_ID = re.compile(r"[0-9a-f]{32}\Z")
LIMIT = 50
READ_BUDGET = 12
SOURCE_TIMEOUT = 4
METRICS = ("request_rate", "error_rate", "p50_ms", "p95_ms")


@dataclass(frozen=True)
class ObserveConfig:
    workspace_id: str | None = None
    metrics_endpoint: str | None = None
    service: str = "enterprise-api"
    environment: str = "development"

    def __post_init__(self):
        if self.workspace_id and str(UUID(self.workspace_id)) != self.workspace_id:
            raise ValueError("Invalid Azure workspace ID")
        if self.metrics_endpoint and not re.fullmatch(
            r"https://[a-z0-9-]+\.[a-z0-9-]+\.prometheus\.monitor\.azure\.com/?",
            self.metrics_endpoint,
        ):
            raise ValueError("Configure a fixed Azure Monitor metric endpoint")
        if not SELECTOR.fullmatch(self.service) or not SELECTOR.fullmatch(
            self.environment
        ):
            raise ValueError("Invalid Observe service or environment")

    @property
    def enabled(self):
        return bool(self.workspace_id or self.metrics_endpoint)


def metric_query(config, window):
    selector = (
        '{__name__="http.server.request.duration",'
        f'"service.name"="{config.service}",'
        f'"deployment.environment.name"="{config.environment}"'
    )
    histogram = f"sum_over_time({selector}}}[{window}])"
    failures = (
        f'sum_over_time({selector},"http.response.status_code"=~"5.."}}[{window}])'
    )
    count = f"sum(histogram_count({histogram}))"
    expressions = (
        f"{count} / {WINDOWS[window]}",
        f"(sum(histogram_count({failures})) or vector(0)) / {count}",
        f"histogram_quantile(0.5, sum({histogram})) * 1000",
        f"histogram_quantile(0.95, sum({histogram})) * 1000",
    )
    return " or ".join(
        f'label_replace(({expression}), "observe_stat", "{name}", "", "")'
        for name, expression in zip(METRICS, expressions, strict=True)
    )


def factory_metric_query(service, environment, window):
    if service not in ("aw-test-factory-dashboard", "aw-test-factory-relay"):
        raise ValueError("Invalid factory service")
    selector = (
        '{__name__="factory.operation.duration",'
        f'"service.name"="{service}",'
        f'"deployment.environment.name"="{environment}"'
    )
    histogram = f"sum_over_time({selector}}}[{window}])"
    failures = f'sum_over_time({selector},"factory.outcome"="failure"}}[{window}])'
    count = f"sum(histogram_count({histogram}))"
    expressions = (
        f"{count} / {WINDOWS[window]}",
        f"(sum(histogram_count({failures})) or vector(0)) / {count}",
        f"histogram_quantile(0.95, sum({histogram})) * 1000",
    )
    return " or ".join(
        f'label_replace(({expression}), "observe_stat", "{name}", "", "")'
        for name, expression in zip(
            ("request_rate", "error_rate", "p95_ms"), expressions, strict=True
        )
    )


def log_query(config, source, start, end, trace_id):
    table = "OTelSpans" if source == "traces" else "OTelLogs"
    query = (
        f"{table} | where TimeGenerated between (datetime({start.isoformat()})"
        f" .. datetime({end.isoformat()}))"
        f" | where ServiceName == '{config.service}'"
        f" | where tostring(ResourceAttributes['deployment.environment.name']) == '{config.environment}'"
    )
    if source == "traces":
        query += " | where Kind =~ 'Server'"
    if trace_id:
        query += f" | where TraceId == '{trace_id}'"
    projection = (
        "TimeGenerated, TraceId, DurationMs, StatusCode, Attributes"
        if source == "traces"
        else "TimeGenerated, TraceId, SeverityText, Body, Attributes"
    )
    return (
        query
        + f" | order by TimeGenerated desc | take {LIMIT + 1} | project {projection}"
    )


def _text(value, maximum=160):
    if not isinstance(value, str):
        raise ValueError("Expected text in Azure projection")
    return "".join(char for char in value[:maximum] if char >= " ")


def _trace(value, optional=False):
    if optional and not value:
        return None
    if not isinstance(value, str) or not TRACE_ID.fullmatch(value) or value == "0" * 32:
        raise ValueError("Invalid Azure trace ID")
    return value


def _timestamp(value):
    result = datetime.fromisoformat(_text(value, 40).replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("Azure timestamps must include an offset")
    return result.isoformat()


def _rows(payload):
    if not isinstance(payload, dict) or "error" in payload:
        raise ValueError("Azure query failed or returned partial results")
    tables = payload.get("tables")
    if not isinstance(tables, list) or len(tables) != 1:
        raise ValueError("Expected one Azure result table")
    columns = tables[0]["columns"]
    rows = tables[0]["rows"]
    if (
        not isinstance(columns, list)
        or not isinstance(rows, list)
        or len(rows) > LIMIT + 1
    ):
        raise ValueError("Invalid or unbounded Azure result table")
    names = [column["name"] for column in columns]
    if len(set(names)) != len(names):
        raise ValueError("Duplicate Azure result columns")
    return [dict(zip(names, row, strict=True)) for row in rows]


def _operation(attributes):
    if isinstance(attributes, str):
        attributes = json.loads(attributes)
    if not isinstance(attributes, dict):
        raise ValueError("Invalid Azure span/log attributes")
    method = _text(attributes.get("http.request.method", ""), 16)
    route = _text(attributes.get("http.route", ""), 160)
    status = attributes.get("http.response.status_code")
    if status is not None:
        if isinstance(status, bool):
            raise ValueError("Invalid HTTP status")
        status = int(status)
        if not 100 <= status <= 599:
            raise ValueError("Invalid HTTP status")
    return f"{method} {route}".strip(), status


def project_records(payload, source, trace_id):
    rows = _rows(payload)
    items = []
    for row in rows[:LIMIT]:
        operation, status = _operation(row["Attributes"])
        identifier = _trace(row["TraceId"], optional=source == "logs")
        if trace_id and trace_id != identifier:
            raise ValueError("Azure returned a different trace")
        if source == "traces":
            duration = float(row["DurationMs"])
            if not math.isfinite(duration) or duration < 0:
                raise ValueError("Invalid span duration")
            items.append(
                {
                    "trace_id": identifier,
                    "operation": operation,
                    "started_at": _timestamp(row["TimeGenerated"]),
                    "duration_ms": duration,
                    "http_status": status,
                    "status": "error"
                    if row["StatusCode"].lower() == "error"
                    or (status is not None and status >= 500)
                    else "ok",
                }
            )
        else:
            message = row["Body"]
            if message not in (
                "HTTP request completed",
                "Database readiness probe failed",
            ):
                message = "Application event"
            severity = _text(row["SeverityText"], 16).upper()
            items.append(
                {
                    "trace_id": identifier,
                    "operation": operation,
                    "timestamp": _timestamp(row["TimeGenerated"]),
                    "http_status": status,
                    "message": message,
                    "severity": severity
                    if severity
                    in (
                        "DEBUG",
                        "INFO",
                        "WARN",
                        "WARNING",
                        "ERROR",
                        "CRITICAL",
                        "FATAL",
                    )
                    else "UNSPECIFIED",
                }
            )
    return items, len(rows) > LIMIT


def project_metrics(payload):
    if (
        not isinstance(payload, dict)
        or payload.get("status") != "success"
        or payload.get("warnings")
        or payload.get("data", {}).get("resultType") != "vector"
    ):
        raise ValueError("Invalid or partial Azure metrics")
    series = payload["data"]["result"]
    if not isinstance(series, list) or len(series) > len(METRICS):
        raise ValueError("Invalid Azure metric series")
    result = dict.fromkeys(METRICS)
    seen = set()
    for item in series:
        name = item["metric"]["observe_stat"]
        if name not in result or name in seen:
            raise ValueError("Unexpected or duplicate Azure metric")
        seen.add(name)
        sample = item["value"]
        if not isinstance(sample, list) or len(sample) != 2:
            raise ValueError("Invalid Azure metric sample")
        number = float(sample[1])
        if not math.isfinite(number):
            continue
        if number < 0 or (name == "error_rate" and number > 1):
            raise ValueError("Invalid Azure metric value")
        result[name] = number
    return result


class AzureObserve:
    def __init__(self, config=None, credential=None):
        self.config = config or ObserveConfig()
        self.credential = credential or (
            ManagedIdentityCredential(
                client_id=os.getenv("AZURE_CLIENT_ID"),
                retry_total=0,
                connection_timeout=2,
                read_timeout=2,
            )
            if self.config.enabled
            else None
        )
        self.lock = threading.Lock()
        self.cache = OrderedDict()
        self.tokens = {}

    @classmethod
    def from_environment(cls):
        return cls(
            ObserveConfig(
                workspace_id=os.getenv("AZURE_WORKSPACE_ID") or None,
                metrics_endpoint=os.getenv("AZURE_METRICS_ENDPOINT") or None,
                service=os.getenv("OBSERVE_SERVICE", "enterprise-api"),
                environment=os.getenv("OBSERVE_ENVIRONMENT", "development"),
            )
        )

    def close(self):
        if self.credential:
            self.credential.close()
        self.tokens.clear()

    def _query(self, source, query, deadline, timestamp):
        remaining(deadline)
        metrics = source == "metrics"
        scope = (
            "https://prometheus.monitor.azure.com/.default"
            if metrics
            else "https://api.loganalytics.io/.default"
        )
        token = self.tokens.get(scope)
        if token is None or token.expires_on <= time.time() + 300:
            token = self.credential.get_token(scope)
            self.tokens[scope] = token
        deadline = min(deadline, time.monotonic() + SOURCE_TIMEOUT)
        if metrics:
            host = urlsplit(self.config.metrics_endpoint).hostname
            path = "/api/v1/query?" + urlencode({"query": query, "time": timestamp})
            body = None
        else:
            host = "api.loganalytics.azure.com"
            path = f"/v1/workspaces/{self.config.workspace_id}/query"
            body = json.dumps({"query": query}).encode()
        connection = DeadlineHTTPSConnection(
            host,
            timeout=remaining(deadline),
            deadline=deadline,
        )
        try:
            connection.request(
                "GET" if metrics else "POST",
                path,
                body=body,
                headers={
                    "Authorization": "Bearer " + token.token,
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                },
            )
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError("Azure query was unavailable")
            return json.loads(read_body(response, deadline))
        finally:
            connection.close()

    def read_factory(self):
        with self.lock:
            key = ("factory", "15m")
            cached = self.cache.get(key)
            if cached and time.monotonic() < cached[0]:
                return copy.deepcopy(cached[1])
            end = datetime.now(UTC)
            result = {"checked_at": end.isoformat(), "window": "15m", "services": {}}
            deadline = time.monotonic() + READ_BUDGET
            for name in ("dashboard", "relay"):
                source = {"available": False}
                result["services"][name] = source
                if not self.config.metrics_endpoint:
                    source["error"] = "Metrics endpoint is not configured."
                    continue
                try:
                    query = factory_metric_query(
                        f"aw-test-factory-{name}", self.config.environment, "15m"
                    )
                    payload = self._query("metrics", query, deadline, end.timestamp())
                    source.update(available=True, data=project_metrics(payload))
                except (
                    AzureError,
                    HTTPException,
                    OSError,
                    ValueError,
                    TypeError,
                    KeyError,
                    AttributeError,
                    OverflowError,
                    RecursionError,
                ):
                    source["error"] = "Factory metrics could not be read."
            expiry = (
                30 if all(s["available"] for s in result["services"].values()) else 5
            )
            self.cache[key] = (time.monotonic() + expiry, copy.deepcopy(result))
            if len(self.cache) > 16:
                self.cache.popitem(last=False)
            return result

    def read(self, window="15m", trace_id=None, *, metrics_only=False):
        if window not in WINDOWS:
            raise ValueError("Invalid Observe window")
        if trace_id is not None:
            _trace(trace_id)
        with self.lock:
            key = (window, trace_id, metrics_only)
            cached = self.cache.get(key)
            if cached and time.monotonic() < cached[0]:
                self.cache.move_to_end(key)
                return copy.deepcopy(cached[1])
            end = datetime.now(UTC)
            result = {
                "enabled": self.config.enabled,
                "service": self.config.service,
                "environment": self.config.environment,
                "window": window,
                "trace_id": trace_id,
                "checked_at": end.isoformat(),
                "sources": {},
            }
            if not self.config.enabled:
                return result
            deadline = time.monotonic() + READ_BUDGET
            start = end - timedelta(seconds=WINDOWS[window])
            for name in ("metrics",) if metrics_only else ("traces", "metrics", "logs"):
                source = {"checked_at": end.isoformat(), "available": False}
                result["sources"][name] = source
                if not (
                    self.config.metrics_endpoint
                    if name == "metrics"
                    else self.config.workspace_id
                ):
                    source["error"] = "not_configured"
                    continue
                try:
                    query = (
                        metric_query(self.config, window)
                        if name == "metrics"
                        else log_query(self.config, name, start, end, trace_id)
                    )
                    payload = self._query(name, query, deadline, end.timestamp())
                    data, truncated = (
                        (project_metrics(payload), False)
                        if name == "metrics"
                        else project_records(payload, name, trace_id)
                    )
                    source.update(available=True, data=data, truncated=truncated)
                except (
                    AzureError,
                    HTTPException,
                    OSError,
                    ValueError,
                    TypeError,
                    KeyError,
                    AttributeError,
                    OverflowError,
                    RecursionError,
                ):
                    source["error"] = "unavailable_or_invalid"
            expiry = (
                30 if all(s["available"] for s in result["sources"].values()) else 5
            )
            self.cache[key] = (time.monotonic() + expiry, copy.deepcopy(result))
            if len(self.cache) > 16:
                self.cache.popitem(last=False)
            return result
