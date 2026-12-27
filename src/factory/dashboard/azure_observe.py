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
from datetime import UTC, datetime
from http.client import HTTPException
from urllib.parse import urlencode, urlsplit

from azure.core.exceptions import AzureError
from azure.identity import ManagedIdentityCredential
from http_reads import DeadlineHTTPSConnection, read_body, remaining

WINDOWS = {"15m": 900, "1h": 3600, "24h": 86400}
SELECTOR = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
READ_BUDGET = 12
SOURCE_TIMEOUT = 4
METRICS = ("request_rate", "error_rate", "p50_ms", "p95_ms")


@dataclass(frozen=True)
class ObserveConfig:
    metrics_endpoint: str | None = None
    service: str = "enterprise-api"
    environment: str = "development"

    def __post_init__(self):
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
        return bool(self.metrics_endpoint)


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
        scope = "https://prometheus.monitor.azure.com/.default"
        host = urlsplit(self.config.metrics_endpoint).hostname
        path = "/api/v1/query?" + urlencode({"query": query, "time": timestamp})
        token = self.tokens.get(scope)
        if token is None or token.expires_on <= time.time() + 300:
            token = self.credential.get_token(scope)
            self.tokens[scope] = token
        deadline = min(deadline, time.monotonic() + SOURCE_TIMEOUT)
        connection = DeadlineHTTPSConnection(
            host,
            timeout=remaining(deadline),
            deadline=deadline,
        )
        try:
            connection.request(
                "GET",
                path,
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

    def read_factory(self, window="15m"):
        return self._read(window, True)

    def read(self, window="15m"):
        return self._read(window, False)

    def _read(self, window, factory):
        if window not in WINDOWS:
            raise ValueError("Invalid health window")
        with self.lock:
            key = (window, factory)
            cached = self.cache.get(key)
            if cached and time.monotonic() < cached[0]:
                return copy.deepcopy(cached[1])
            end = datetime.now(UTC)
            sources = {}
            result = {
                "enabled": self.config.enabled,
                "checked_at": end.isoformat(),
                "window": window,
                "services" if factory else "sources": sources,
            }
            if not self.config.enabled:
                return result
            deadline = time.monotonic() + READ_BUDGET
            for name in ("dashboard", "relay") if factory else ("metrics",):
                query = (
                    factory_metric_query(
                        "aw-test-factory-" + name, self.config.environment, window
                    )
                    if factory
                    else metric_query(self.config, window)
                )
                try:
                    payload = self._query("metrics", query, deadline, end.timestamp())
                    sources[name] = {
                        "available": True,
                        "data": project_metrics(payload),
                    }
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
                    sources[name] = {
                        "available": False,
                        "error": "unavailable_or_invalid",
                    }
            expiry = 30 if all(s["available"] for s in sources.values()) else 5
            self.cache[key] = (time.monotonic() + expiry, copy.deepcopy(result))
            return result
