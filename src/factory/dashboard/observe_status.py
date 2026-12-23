"""Bounded, credential-free reads of local OpenTelemetry stores."""

import base64
import json
import math
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection, HTTPException
from io import BufferedReader, RawIOBase
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import (
    HTTPHandler,
    HTTPRedirectHandler,
    ProxyHandler,
    Request,
    build_opener,
)

WINDOWS = {"5m": 300, "15m": 900, "1h": 3600}
LIMIT = 50
MAX_BYTES = 1024 * 1024
SOURCE_TIMEOUT = 2
READ_BUDGET = 6
TRACE_ID = re.compile(r"[0-9a-f]{32}")
SELECTOR = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")


@dataclass(frozen=True)
class ObserveConfig:
    jaeger_port: int | None = None
    prometheus_port: int | None = None
    loki_port: int | None = None
    service: str = "enterprise-api"
    environment: str = "development"

    def __post_init__(self):
        for port in (self.jaeger_port, self.prometheus_port, self.loki_port):
            if port is not None and (type(port) is not int or not 1 <= port <= 65535):
                raise ValueError("Observe ports must be between 1 and 65535.")
        if (not isinstance(self.service, str) or not isinstance(self.environment, str)
                or not SELECTOR.fullmatch(self.service)
                or not SELECTOR.fullmatch(self.environment)):
            raise ValueError("Invalid Observe service or environment.")

    @property
    def enabled(self):
        return any(port is not None for port in (
            self.jaeger_port, self.prometheus_port, self.loki_port
        ))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Observe read budget exhausted.")
    return remaining


class DeadlineReader(RawIOBase):
    def __init__(self, stream, sock, deadline):
        self.stream = stream
        self.sock = sock
        self.deadline = deadline

    def readable(self):
        return True

    def readinto(self, buffer):
        self.sock.settimeout(_remaining(self.deadline))
        return self.stream.readinto(buffer)

    def close(self):
        try:
            self.stream.close()
        finally:
            super().close()


class DeadlineSocket:
    def __init__(self, sock, deadline):
        self.sock = sock
        self.deadline = deadline

    def __getattr__(self, name):
        return getattr(self.sock, name)

    def sendall(self, data, flags=0):
        self.sock.settimeout(_remaining(self.deadline))
        return self.sock.sendall(data, flags)

    def makefile(self, mode):
        # Wrap raw reads so headers and chunk framing also obey the deadline.
        stream = self.sock.makefile(mode, buffering=0)
        return BufferedReader(DeadlineReader(stream, self.sock, self.deadline))


class DeadlineHTTPConnection(HTTPConnection):
    def __init__(self, host, *, deadline, **kwargs):
        super().__init__(host, **kwargs)
        self.deadline = deadline

    def connect(self):
        super().connect()
        self.sock = DeadlineSocket(self.sock, self.deadline)


class DeadlineHTTPHandler(HTTPHandler):
    def __init__(self, deadline):
        super().__init__()
        self.deadline = deadline

    def http_open(self, request):
        return self.do_open(
            lambda host, **kwargs: DeadlineHTTPConnection(
                host, deadline=self.deadline, **kwargs
            ),
            request,
        )


def _read_body(response, deadline):
    content = bytearray()
    while True:
        _remaining(deadline)
        chunk = response.read1(min(65536, MAX_BYTES + 1 - len(content)))
        if not chunk:
            break
        content.extend(chunk)
        if len(content) > MAX_BYTES:
            raise ValueError("Observe response exceeds read budget.")
    _remaining(deadline)
    return content.decode("utf-8")


def _read(port, path, params, deadline):
    deadline = min(deadline, time.monotonic() + SOURCE_TIMEOUT)
    remaining = _remaining(deadline)
    request = Request(
        f"http://127.0.0.1:{port}{path}?{urlencode(params)}",
        headers={"Accept": "application/json"},
        method="GET",
    )
    try:
        with build_opener(
            ProxyHandler({}), NoRedirect(), DeadlineHTTPHandler(deadline)
        ).open(
            request, timeout=min(SOURCE_TIMEOUT, remaining)
        ) as response:
            return _read_body(response, deadline)
    except HTTPError as error:
        try:
            if error.code == 404 and path.startswith("/api/v3/traces"):
                payload = _object(json.loads(_read_body(error, deadline)))
                missing = payload.get("error", {})
                if payload.get("code") == 5 or (
                    isinstance(missing, dict)
                    and missing.get("httpCode") == 404
                    and missing.get("message") == "No traces found"
                ):
                    return ""
        finally:
            error.close()
        raise


def _object(value):
    if not isinstance(value, dict):
        raise ValueError("Expected an object.")
    return value


def _array(value, maximum=10000):
    if not isinstance(value, list) or len(value) > maximum:
        raise ValueError("Expected a bounded array.")
    return value


def _text(value, maximum=512):
    if not isinstance(value, str):
        raise ValueError("Expected text.")
    return "".join(char for char in value[:maximum] if char >= " " or char in "\n\t")


def _attributes(value):
    result = {}
    for item in _array(value):
        item = _object(item)
        name = _text(item.get("key"), 200)
        wrapped = _object(item.get("value"))
        for kind in ("stringValue", "intValue", "doubleValue", "boolValue"):
            if kind in wrapped:
                result[name] = wrapped[kind]
                break
    return result


def _trace_id(value):
    if not isinstance(value, str):
        raise ValueError("Invalid trace ID.")
    if TRACE_ID.fullmatch(value.lower()):
        if value == "0" * 32:
            raise ValueError("Invalid trace ID.")
        return value.lower()
    decoded = base64.b64decode(value, validate=True)
    if len(decoded) != 16 or decoded == bytes(16):
        raise ValueError("Invalid trace ID.")
    return decoded.hex()


def _traces(content, config, start, end):
    traces = {}
    candidates = set()
    chunks = [json.loads(line) for line in content.splitlines() if line.strip()]
    for chunk in chunks:
        chunk = _object(chunk)
        if "error" in chunk:
            raise ValueError("Trace query failed.")
        result = _object(chunk.get("result"))
        for resource in _array(result.get("resourceSpans", [])):
            resource = _object(resource)
            for scope in _array(resource.get("scopeSpans", [])):
                for span in _array(_object(scope).get("spans", [])):
                    candidates.add(_trace_id(_object(span)["traceId"]))
            attrs = _attributes(_object(resource.get("resource", {})).get("attributes", []))
            if (attrs.get("service.name") != config.service
                    or attrs.get("deployment.environment.name") != config.environment):
                continue
            for scope in _array(resource.get("scopeSpans", [])):
                for span in _array(_object(scope).get("spans", [])):
                    span = _object(span)
                    if span.get("kind") not in (2, "SPAN_KIND_SERVER"):
                        continue
                    span_attrs = _attributes(span.get("attributes", []))
                    start_ns = int(span["startTimeUnixNano"])
                    end_ns = int(span["endTimeUnixNano"])
                    if end_ns < start_ns:
                        raise ValueError("Invalid span duration.")
                    timestamp = datetime.fromtimestamp(start_ns / 1e9, timezone.utc)
                    if not start <= timestamp <= end:
                        continue
                    trace_id = _trace_id(span["traceId"])
                    status = _object(span.get("status", {})).get("code")
                    http_status = span_attrs.get(
                        "http.response.status_code", span_attrs.get("http.status_code")
                    )
                    traces[trace_id] = {
                        "trace_id": trace_id,
                        "operation": _text(span.get("name"), 160),
                        "started_at": timestamp.isoformat(),
                        "duration_ms": (end_ns - start_ns) / 1e6,
                        "status": "error" if status in (2, "STATUS_CODE_ERROR") else "ok",
                        "http_status": int(http_status) if http_status is not None else None,
                    }
    items = sorted(traces.values(), key=lambda item: item["started_at"], reverse=True)
    return items[:LIMIT], len(candidates) > LIMIT


def _metric_query(config, window):
    labels = (
        f'service_name="{config.service}",'
        f'deployment_environment_name="{config.environment}"'
    )
    count = "http_server_request_duration_seconds_count"
    total = f"sum(rate({count}{{{labels}}}[{window}]))"
    errors = f'(sum(rate({count}{{{labels},http_response_status_code=~"5.."}}[{window}])) or vector(0))'
    buckets = f"sum by (le) (rate(http_server_request_duration_seconds_bucket{{{labels}}}[{window}]))"
    expressions = {
        "request_rate": total,
        "error_rate": f"({errors}) / ({total})",
        "p50_ms": f"histogram_quantile(0.5, {buckets}) * 1000",
        "p95_ms": f"histogram_quantile(0.95, {buckets}) * 1000",
    }
    return " or ".join(
        f'label_replace(({expression}), "observe_stat", "{name}", "", "")'
        for name, expression in expressions.items()
    )


def _metrics(content):
    payload = _object(json.loads(content))
    data = _object(payload.get("data"))
    if payload.get("status") != "success" or data.get("resultType") != "vector":
        raise ValueError("Invalid metrics query result.")
    result = dict.fromkeys(("request_rate", "error_rate", "p50_ms", "p95_ms"))
    seen = set()
    for series in _array(data.get("result"), 4):
        series = _object(series)
        name = _object(series.get("metric")).get("observe_stat")
        if name not in result or name in seen:
            raise ValueError("Unexpected metrics series.")
        seen.add(name)
        sample = _array(series.get("value"), 2)
        if len(sample) != 2:
            raise ValueError("Invalid metric sample.")
        value = float(sample[1])
        if math.isfinite(value) and value >= 0:
            if name == "error_rate" and value > 1:
                raise ValueError("Invalid error fraction.")
            result[name] = value
    return result


def _logs(content, trace_id):
    payload = _object(json.loads(content))
    data = _object(payload.get("data"))
    if payload.get("status") != "success" or data.get("resultType") != "streams":
        raise ValueError("Invalid logs query result.")
    items = []
    for stream in _array(data.get("result"), LIMIT + 1):
        stream = _object(stream)
        labels = _object(stream.get("stream"))
        for row in _array(stream.get("values"), LIMIT + 1):
            row = _array(row, 3)
            if len(row) not in (2, 3):
                raise ValueError("Invalid log entry.")
            meta = {**labels, **(_object(row[2]) if len(row) == 3 else {})}
            log_trace_id = meta.get("trace_id")
            log_trace_id = _trace_id(log_trace_id) if log_trace_id else None
            if trace_id and log_trace_id != trace_id:
                continue
            severity = str(meta.get("severity_text", "")).upper()
            method = _text(meta.get("http_request_method", ""), 16)
            route = _text(meta.get("http_route", ""), 160)
            status = meta.get("http_response_status_code")
            status = int(status) if status is not None else None
            if status is not None and not 100 <= status <= 599:
                raise ValueError("Invalid log HTTP status.")
            items.append({
                "timestamp": datetime.fromtimestamp(int(row[0]) / 1e9, timezone.utc).isoformat(),
                "severity": severity if severity in (
                    "DEBUG", "INFO", "WARN", "WARNING", "ERROR", "CRITICAL", "FATAL"
                ) else "UNSPECIFIED",
                "message": _text(row[1]),
                "trace_id": log_trace_id,
                "operation": f"{method} {route}".strip(),
                "http_status": status,
            })
    items.sort(key=lambda item: item["timestamp"], reverse=True)
    return items[:LIMIT], len(items) > LIMIT


def read_observe(config=None, window="15m", trace_id=None):
    config = config or ObserveConfig()
    if window not in WINDOWS or (trace_id is not None and (
        not isinstance(trace_id, str) or not TRACE_ID.fullmatch(trace_id)
        or trace_id == "0" * 32
    )):
        raise ValueError("Invalid Observe window or trace ID.")
    end = datetime.now(timezone.utc)
    start = end - timedelta(seconds=WINDOWS[window])
    result = {
        "enabled": config.enabled,
        "service": config.service,
        "environment": config.environment,
        "window": window,
        "trace_id": trace_id,
        "checked_at": end.isoformat(),
        "sources": {},
    }
    if not config.enabled:
        return result
    deadline = time.monotonic() + READ_BUDGET
    labels = (
        f'service_name="{config.service}",'
        f'deployment_environment_name="{config.environment}"'
    )
    log_query = "{" + labels + "}"
    if trace_id:
        log_query += f' | trace_id="{trace_id}"'
    reads = {
        "traces": (
            config.jaeger_port, f"/api/v3/traces/{trace_id}" if trace_id else "/api/v3/traces",
            {"startTime": start.isoformat(), "endTime": end.isoformat()} if trace_id else
            {"query.serviceName": config.service, "query.startTimeMin": start.isoformat(),
             "query.startTimeMax": end.isoformat(), "query.searchDepth": LIMIT + 1,
             "query.attributes": json.dumps({"deployment.environment.name": config.environment})},
        ),
        "metrics": (
            config.prometheus_port, "/api/v1/query",
            {"query": _metric_query(config, window), "time": end.timestamp()},
        ),
        "logs": (
            config.loki_port, "/loki/api/v1/query_range",
            {"query": log_query, "start": int(start.timestamp() * 1e9),
             "end": int(end.timestamp() * 1e9), "limit": LIMIT + 1, "direction": "backward"},
        ),
    }
    for name, (port, path, params) in reads.items():
        source = {"checked_at": datetime.now(timezone.utc).isoformat(), "available": False}
        result["sources"][name] = source
        if port is None:
            source["error"] = "not_configured"
            continue
        try:
            content = _read(port, path, params, deadline)
            if name == "traces":
                items, truncated = _traces(content, config, start, end)
                if trace_id:
                    items = [item for item in items if item["trace_id"] == trace_id]
                source.update(data=items, truncated=truncated)
            elif name == "logs":
                items, truncated = _logs(content, trace_id)
                source.update(data=items, truncated=truncated)
            else:
                source.update(data=_metrics(content), truncated=False)
            source["available"] = True
        except (HTTPException, OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
            source["error"] = "unavailable_or_invalid"
    return result
