import logging
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from opentelemetry import metrics, trace
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
)
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import (
    ExportMetricsServiceRequest,
)
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import Settings
from app.main import create_app


@contextmanager
def make_receiver():
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = self.rfile.read(int(self.headers["Content-Length"]))
            received.append((self.path, payload))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", received
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.fixture
def receiver():
    with make_receiver() as instance:
        yield instance


def configured(settings, **updates):
    return Settings(**(settings.model_dump() | updates))


def decode(received, path, cls):
    return [
        cls.FromString(payload)
        for request_path, payload in received
        if request_path == path
    ]


def test_disabled_and_settings_validation(settings):
    app = create_app(
        configured(settings, otel_enabled=False, otel_exporter_otlp_protocol="bad")
    )
    assert app.state.telemetry is None
    with TestClient(app) as client:
        assert client.get("/health/live").status_code == 200
    for update in (
        {"otel_exporter_otlp_protocol": "grpc"},
        {"otel_exporter_otlp_endpoint": "http://secret@localhost:4318"},
        {"otel_exporter_otlp_endpoint": "http://localhost:4318/?token=secret"},
        {"otel_traces_sampler": "always_on"},
        {"otel_traces_sampler_arg": 1.1},
        {"otel_exporter_otlp_timeout": 0},
        {"otel_service_name": "secret service"},
    ):
        with pytest.raises(ValidationError):
            configured(settings, otel_enabled=True, **update)


def test_wire_export_privacy_correlation_and_lifecycle(
    settings, receiver, caplog, monkeypatch
):
    monkeypatch.setenv("OTEL_INSTRUMENTATION_HTTP_CAPTURE_HEADERS_SERVER_REQUEST", ".*")
    monkeypatch.setenv(
        "OTEL_INSTRUMENTATION_HTTP_CAPTURE_HEADERS_SERVER_RESPONSE", ".*"
    )
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "secret=SENTINEL")

    def fail_readiness(*args, **kwargs):
        raise SQLAlchemyError("sql-SENTINEL")

    monkeypatch.setattr(Session, "execute", fail_readiness)
    endpoint, received = receiver
    tracer = trace.get_tracer_provider()
    meter = metrics.get_meter_provider()
    root_handlers = list(logging.getLogger().handlers)
    app = create_app(
        configured(settings, otel_enabled=True, otel_exporter_otlp_endpoint=endpoint)
    )

    @app.get("/things/{thing_id}")
    def thing(thing_id: str):
        return {"ok": True}

    @app.post("/things/{thing_id}")
    def post_thing(thing_id: str, data: dict):
        return {"ok": True}

    @app.get("/fail/{thing_id}")
    def fail(thing_id: str):
        raise RuntimeError("exception-SENTINEL")

    with (
        caplog.at_level(logging.INFO),
        TestClient(app, raise_server_exceptions=False) as client,
    ):
        assert client.get("/health/live").status_code == 200
        assert client.get("/health/ready").status_code == 503
        logging.getLogger("thirdparty").error("thirdparty-SENTINEL")
        assert (
            client.get(
                "/api/v1/me", headers={"Authorization": "Bearer token-SENTINEL"}
            ).status_code
            == 401
        )
        assert (
            client.get(
                "/things/id-SENTINEL?query=secret-SENTINEL",
                headers={"Cookie": "cookie-SENTINEL", "User-Agent": "agent-SENTINEL"},
            ).status_code
            == 200
        )
        assert client.get("/fail/id-SENTINEL").status_code == 500
        assert client.get("/missing/id-SENTINEL").status_code == 404
        assert (
            client.post(
                "/things/id-SENTINEL", json={"body": "body-SENTINEL"}
            ).status_code
            == 200
        )

    assert trace.get_tracer_provider() is tracer
    assert metrics.get_meter_provider() is meter
    assert logging.getLogger().handlers == root_handlers
    assert (
        sum(record.message == "HTTP request completed" for record in caplog.records)
        == 5
    )
    completion = next(
        record
        for record in caplog.records
        if record.message == "HTTP request completed"
    )
    assert len(completion.telemetry["trace_id"]) == 32
    assert any(
        record.message == "Database readiness probe failed" and record.exc_info
        for record in caplog.records
    )
    payloads = b"".join(payload for _, payload in received)
    for sentinel in (b"SENTINEL", b"/health/live", b"/missing/"):
        assert sentinel not in payloads

    traces = decode(received, "/v1/traces", ExportTraceServiceRequest)
    resource_attrs = {
        a.key: a.value.string_value
        for batch in traces
        for resource in batch.resource_spans
        for a in resource.resource.attributes
    }
    assert UUID(resource_attrs.pop("service.instance.id")).version == 4
    assert resource_attrs == {
        "service.name": "enterprise-api",
        "service.version": "0.1.0",
        "deployment.environment.name": "development",
    }
    spans = [
        span
        for batch in traces
        for resource in batch.resource_spans
        for scope in resource.scope_spans
        for span in scope.spans
    ]
    assert {span.name for span in spans} == {
        "GET /api/v1/me",
        "GET /things/{thing_id}",
        "GET /fail/{thing_id}",
        "GET",
        "POST /things/{thing_id}",
    }
    assert all(not span.events and not span.status.message for span in spans)
    logs = decode(received, "/v1/logs", ExportLogsServiceRequest)
    records = [
        record
        for batch in logs
        for resource in batch.resource_logs
        for scope in resource.scope_logs
        for record in scope.log_records
    ]
    completion_logs = [
        record
        for record in records
        if record.body.string_value == "HTTP request completed"
    ]
    warning_logs = [
        record
        for record in records
        if record.body.string_value == "Database readiness probe failed"
    ]
    assert len(records) == 6 and len(completion_logs) == 5 and len(warning_logs) == 1
    warning = warning_logs[0]
    assert warning.severity_text == "WARN"
    assert warning.event_name == "database.readiness.failed"
    assert {a.key: a.value.string_value for a in warning.attributes} == {
        "error.type": "database_unavailable"
    }
    assert not warning.trace_id and not warning.span_id
    assert {record.trace_id for record in completion_logs} == {
        span.trace_id for span in spans
    }
    assert {record.span_id for record in completion_logs} == {
        span.span_id for span in spans
    }
    metrics_data = decode(received, "/v1/metrics", ExportMetricsServiceRequest)
    exported = [
        metric
        for batch in metrics_data
        for resource in batch.resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
    ]
    assert {metric.name for metric in exported} == {"http.server.request.duration"}
    assert all(metric.unit == "s" for metric in exported)
    assert all(
        metric.exponential_histogram.aggregation_temporality == 1 for metric in exported
    )
    points = [
        point
        for metric in exported
        for point in metric.exponential_histogram.data_points
    ]
    assert sum(point.count for point in points) == 5
    assert {
        a.value.string_value
        for point in points
        for a in point.attributes
        if a.key == "http.route"
    } == {"/api/v1/me", "/things/{thing_id}", "/fail/{thing_id}", "unmatched"}


@pytest.mark.parametrize(
    ("probe", "base_url"),
    [("live", "http://testserver"), ("ready", "https://testserver:8443")],
)
def test_only_exact_probe_paths_are_excluded(
    settings, receiver, monkeypatch, probe, base_url
):
    monkeypatch.setattr(Session, "execute", lambda *args, **kwargs: None)
    endpoint, received = receiver
    app = create_app(
        configured(settings, otel_enabled=True, otel_exporter_otlp_endpoint=endpoint)
    )

    @app.get("/nested/health/{probe}")
    def nested_probe(probe: str):
        return {"status": "ok"}

    with TestClient(app, base_url=base_url) as client:
        assert client.get(f"/health/{probe}").status_code == 200
        assert client.get(f"/health/{probe}?check=1").status_code == 200
        assert client.get(f"/nested/health/{probe}").status_code == 200
        assert client.get(f"/not-a-probe/health/{probe}").status_code == 404
        assert client.get(f"/health/{probe}%3Fnot-a-query").status_code == 404

    spans = [
        span
        for batch in decode(received, "/v1/traces", ExportTraceServiceRequest)
        for resource in batch.resource_spans
        for scope in resource.scope_spans
        for span in scope.spans
    ]
    assert len(spans) == 3
    assert {span.name for span in spans} == {"GET /nested/health/{probe}", "GET"}
    records = [
        record
        for batch in decode(received, "/v1/logs", ExportLogsServiceRequest)
        for resource in batch.resource_logs
        for scope in resource.scope_logs
        for record in scope.log_records
    ]
    assert len(records) == 3
    assert {(record.trace_id, record.span_id) for record in records} == {
        (span.trace_id, span.span_id) for span in spans
    }
    points = [
        point
        for batch in decode(received, "/v1/metrics", ExportMetricsServiceRequest)
        for resource in batch.resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
        for point in metric.exponential_histogram.data_points
    ]
    assert sum(point.count for point in points) == 3


def test_repeated_factories_and_sampler(settings, receiver):
    endpoint, received = receiver
    options = dict(otel_enabled=True, otel_exporter_otlp_endpoint=endpoint)
    for _ in range(2):
        app = create_app(configured(settings, **options))
        with TestClient(app) as client:
            assert client.get("/api/v1/me").status_code == 401
        assert not any(
            thread.name.startswith("Otel") for thread in threading.enumerate()
        )
    logs = decode(received, "/v1/logs", ExportLogsServiceRequest)
    assert (
        sum(
            len(s.log_records)
            for b in logs
            for r in b.resource_logs
            for s in r.scope_logs
        )
        == 2
    )
    received.clear()
    app = create_app(configured(settings, **options, otel_traces_sampler_arg=0.0))
    with TestClient(app) as client:
        assert client.get("/api/v1/me").status_code == 401
    assert not decode(received, "/v1/traces", ExportTraceServiceRequest)
    assert decode(received, "/v1/logs", ExportLogsServiceRequest)
    assert decode(received, "/v1/metrics", ExportMetricsServiceRequest)
    received.clear()
    app = create_app(configured(settings, **options, otel_traces_sampler_arg=0.0))
    with TestClient(app) as client:
        assert (
            client.get(
                "/api/v1/me",
                headers={
                    "traceparent": "00-11223344556677889900112233445566-1122334455667788-01"
                },
            ).status_code
            == 401
        )
    assert decode(received, "/v1/traces", ExportTraceServiceRequest)


def test_overlapping_apps_export_only_their_own_logs(settings, receiver, monkeypatch):
    def fail_readiness(*args, **kwargs):
        raise SQLAlchemyError("sql-SENTINEL")

    monkeypatch.setattr(Session, "execute", fail_readiness)
    endpoint_a, received_a = receiver
    with make_receiver() as (endpoint_b, received_b):
        app_a = create_app(
            configured(
                settings,
                otel_enabled=True,
                otel_service_name="app-a",
                otel_exporter_otlp_endpoint=endpoint_a,
            )
        )
        app_b = create_app(
            configured(
                settings,
                otel_enabled=True,
                otel_service_name="app-b",
                otel_exporter_otlp_endpoint=endpoint_b,
            )
        )
        with TestClient(app_a) as client_a:
            with TestClient(app_b) as client_b:
                assert client_a.get("/api/v1/me").status_code == 401
                assert client_b.get("/not-found").status_code == 404
                assert client_b.get("/health/ready").status_code == 503
            assert client_a.get("/api/v1/me").status_code == 401

    def resources_statuses_and_bodies(received):
        resources = [
            resource
            for batch in decode(received, "/v1/logs", ExportLogsServiceRequest)
            for resource in batch.resource_logs
        ]
        names = {
            attr.value.string_value
            for resource in resources
            for attr in resource.resource.attributes
            if attr.key == "service.name"
        }
        statuses = [
            attr.value.int_value
            for resource in resources
            for scope in resource.scope_logs
            for record in scope.log_records
            for attr in record.attributes
            if attr.key == "http.response.status_code"
        ]
        bodies = [
            record.body.string_value
            for resource in resources
            for scope in resource.scope_logs
            for record in scope.log_records
        ]
        return names, statuses, bodies

    assert resources_statuses_and_bodies(received_a) == (
        {"app-a"},
        [401, 401],
        ["HTTP request completed", "HTTP request completed"],
    )
    assert resources_statuses_and_bodies(received_b) == (
        {"app-b"},
        [404],
        ["HTTP request completed", "Database readiness probe failed"],
    )
    assert b"SENTINEL" not in b"".join(payload for _, payload in received_b)


def test_readiness_event_uses_active_trace_context(settings, receiver):
    endpoint, received = receiver
    app = create_app(
        configured(settings, otel_enabled=True, otel_exporter_otlp_endpoint=endpoint)
    )

    @app.get("/report")
    def report():
        app.state.telemetry.readiness_failed()
        return {"ok": True}

    with TestClient(app) as client:
        assert client.get("/report").status_code == 200
    records = [
        record
        for batch in decode(received, "/v1/logs", ExportLogsServiceRequest)
        for resource in batch.resource_logs
        for scope in resource.scope_logs
        for record in scope.log_records
    ]
    warning = next(r for r in records if r.event_name == "database.readiness.failed")
    completion = next(
        r for r in records if r.event_name == "http.server.request.completed"
    )
    assert warning.trace_id == completion.trace_id and warning.trace_id
    assert warning.span_id == completion.span_id and warning.span_id


def test_readiness_event_failure_does_not_change_response(
    settings, receiver, monkeypatch
):
    endpoint, _ = receiver
    app = create_app(
        configured(settings, otel_enabled=True, otel_exporter_otlp_endpoint=endpoint)
    )

    def fail_readiness(*args, **kwargs):
        raise SQLAlchemyError("database failure")

    def fail_emit(*args, **kwargs):
        raise RuntimeError("telemetry failure")

    monkeypatch.setattr(Session, "execute", fail_readiness)
    monkeypatch.setattr(app.state.telemetry.event_logger, "emit", fail_emit)
    with TestClient(app) as client:
        assert client.get("/health/ready").status_code == 503


def test_collector_outage_preserves_responses(settings):
    app = create_app(
        configured(
            settings,
            otel_enabled=True,
            otel_exporter_otlp_endpoint="http://127.0.0.1:1",
            otel_exporter_otlp_timeout=0.1,
        )
    )
    with TestClient(app) as client:
        assert client.get("/api/v1/me").status_code == 401
