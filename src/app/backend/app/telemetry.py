"""Application-owned OpenTelemetry providers and privacy boundary."""

import logging
import threading
from time import monotonic

from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.logs import SeverityNumber
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.metrics.view import ExplicitBucketHistogramAggregation, View
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from opentelemetry.trace import SpanContext, Status, TraceState
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .config import Settings

logger = logging.getLogger(__name__)
_METHODS = frozenset(("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"))
_HEALTH = frozenset(("/health/live", "/health/ready"))


def _method(value: str) -> str:
    return value if value in _METHODS else "_OTHER"


def _context(context: SpanContext | None) -> SpanContext | None:
    if context is None:
        return None
    return SpanContext(
        context.trace_id,
        context.span_id,
        context.is_remote,
        context.trace_flags,
        TraceState(),
    )


class SafeSpanProcessor(SpanProcessor):
    """Rebuild spans from a small allowlist before the batch queue sees them."""

    def __init__(self, batch: BatchSpanProcessor, app):
        self.batch = batch
        self.app = app

    def on_end(self, span: ReadableSpan) -> None:
        try:
            self._enqueue_safe(span)
        except Exception:
            # Export processing must never affect the application response.
            pass

    def _enqueue_safe(self, span: ReadableSpan) -> None:
        attributes = span.attributes or {}
        method = _method(
            attributes.get("http.request.method", attributes.get("http.method", ""))
        )
        route = attributes.get("http.route")
        known_routes = {getattr(item, "path", None) for item in self.app.routes}
        if route not in known_routes or not isinstance(route, str):
            route = None
        safe = {"http.request.method": method}
        if route:
            safe["http.route"] = route
        status = attributes.get(
            "http.response.status_code", attributes.get("http.status_code")
        )
        if isinstance(status, int) and 100 <= status <= 599:
            safe["http.response.status_code"] = status
        version = attributes.get(
            "network.protocol.version", attributes.get("http.flavor")
        )
        if version in ("1.0", "1.1", "2", "3"):
            safe["network.protocol.version"] = version
        sanitized = ReadableSpan(
            name=f"{method} {route}" if route else method,
            context=_context(span.context),
            parent=_context(span.parent),
            resource=span.resource,
            attributes=safe,
            kind=span.kind,
            status=Status(span.status.status_code),
            start_time=span.start_time,
            end_time=span.end_time,
            instrumentation_scope=span.instrumentation_scope,
        )
        self.batch.on_end(sanitized)

    def shutdown(self) -> None:
        self.batch.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self.batch.force_flush(timeout_millis)


class CompletionMiddleware:
    def __init__(self, app: ASGIApp, telemetry: "Telemetry"):
        self.app = app
        self.telemetry = telemetry

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") in _HEALTH:
            await self.app(scope, receive, send)
            return
        start = monotonic()
        status = 500

        async def send_with_status(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_with_status)
        finally:
            try:
                route = getattr(scope.get("route"), "path", None) or "unmatched"
                attrs = {
                    "http.request.method": _method(scope.get("method", "")),
                    "http.route": route,
                    "http.response.status_code": status,
                }
                version = scope.get("http_version")
                if version in ("1.0", "1.1", "2", "3"):
                    attrs["network.protocol.version"] = version
                self.telemetry.histogram.record(max(0, monotonic() - start), attrs)
                self.telemetry.event_logger.emit(
                    severity_number=SeverityNumber.INFO,
                    severity_text="INFO",
                    body="HTTP request completed",
                    attributes=attrs,
                    event_name="http.server.request.completed",
                )
                context = trace.get_current_span().get_span_context()
                local_attrs = dict(attrs)
                if context.is_valid:
                    local_attrs["trace_id"] = f"{context.trace_id:032x}"
                    local_attrs["span_id"] = f"{context.span_id:016x}"
                logger.info("HTTP request completed", extra={"telemetry": local_attrs})
            except Exception:
                # Telemetry failure must not change the response.
                pass


class Telemetry:
    def __init__(self, app, settings: Settings):
        resource = Resource(
            {
                "service.name": settings.otel_service_name,
                "service.version": settings.otel_service_version,
                "deployment.environment.name": settings.otel_deployment_environment,
            }
        )
        endpoint = settings.otel_exporter_otlp_endpoint.rstrip("/")
        timeout = settings.otel_exporter_otlp_timeout
        self.timeout = timeout
        self.tracer_provider = TracerProvider(
            resource=resource,
            sampler=ParentBased(TraceIdRatioBased(settings.otel_traces_sampler_arg)),
            shutdown_on_exit=False,
        )
        batch = BatchSpanProcessor(
            OTLPSpanExporter(endpoint=f"{endpoint}/v1/traces", timeout=timeout),
            max_queue_size=2048,
            max_export_batch_size=256,
            schedule_delay_millis=1000,
            export_timeout_millis=int(timeout * 1000),
        )
        self.tracer_provider.add_span_processor(SafeSpanProcessor(batch, app))
        reader = PeriodicExportingMetricReader(
            OTLPMetricExporter(endpoint=f"{endpoint}/v1/metrics", timeout=timeout),
            export_interval_millis=5000,
            export_timeout_millis=timeout * 1000,
        )
        self.meter_provider = MeterProvider(
            resource=resource,
            metric_readers=[reader],
            shutdown_on_exit=False,
            views=[
                View(
                    instrument_name="http.server.request.duration",
                    aggregation=ExplicitBucketHistogramAggregation(
                        [
                            0.005,
                            0.01,
                            0.025,
                            0.05,
                            0.075,
                            0.1,
                            0.25,
                            0.5,
                            0.75,
                            1,
                            2.5,
                            5,
                            7.5,
                            10,
                        ]
                    ),
                )
            ],
        )
        self.histogram = self.meter_provider.get_meter(
            "enterprise-api.http", schema_url="https://opentelemetry.io/schemas/1.26.0"
        ).create_histogram(
            "http.server.request.duration",
            unit="s",
            description="Duration of HTTP server requests.",
        )
        self.logger_provider = LoggerProvider(resource=resource, shutdown_on_exit=False)
        self.logger_provider.add_log_record_processor(
            BatchLogRecordProcessor(
                OTLPLogExporter(endpoint=f"{endpoint}/v1/logs", timeout=timeout),
                max_queue_size=2048,
                max_export_batch_size=256,
                schedule_delay_millis=1000,
                export_timeout_millis=int(timeout * 1000),
            )
        )
        self.event_logger = self.logger_provider.get_logger("enterprise-api.http")
        app.add_middleware(CompletionMiddleware, telemetry=self)
        FastAPIInstrumentor.instrument_app(
            app,
            tracer_provider=self.tracer_provider,
            meter_provider=metrics.NoOpMeterProvider(),
            # ASGI instrumentation matches the full URL without its query string.
            excluded_urls=r"^https?://[^/?#]+/health/(?:live|ready)$",
            http_capture_headers_server_request=[r"(?!)"],
            http_capture_headers_server_response=[r"(?!)"],
            exclude_spans=["send", "receive"],
        )

    def readiness_failed(self) -> None:
        try:
            self.event_logger.emit(
                severity_number=SeverityNumber.WARN,
                severity_text="WARN",
                body="Database readiness probe failed",
                attributes={"error.type": "database_unavailable"},
                event_name="database.readiness.failed",
            )
        except Exception:
            # Telemetry failure must not change the readiness response.
            pass

    def shutdown(self) -> None:
        # SDK trace/log shutdown can wait up to 30s; never hold app shutdown that long.
        def close() -> None:
            for provider in (
                self.tracer_provider,
                self.logger_provider,
                self.meter_provider,
            ):
                try:
                    provider.shutdown()
                except Exception:
                    logger.warning("Telemetry shutdown failed")

        worker = threading.Thread(target=close, name="telemetry-shutdown", daemon=True)
        worker.start()
        worker.join(timeout=self.timeout + 1)
