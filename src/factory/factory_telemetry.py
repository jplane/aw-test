"""Bounded, optional telemetry for the hosted factory services."""

import os
import time
from urllib.parse import urlsplit
from uuid import uuid4

from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import Counter, Histogram, MeterProvider
from opentelemetry.sdk.metrics.export import (
    AggregationTemporality,
    PeriodicExportingMetricReader,
)
from opentelemetry.sdk.metrics.view import ExponentialBucketHistogramAggregation, View
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Status, StatusCode

_OPERATIONS = frozenset(("dashboard.request", "relay.webhook", "relay.dispatch"))
_OUTCOMES = frozenset(("success", "rejected", "retry", "failure"))


class FactoryTelemetry:
    def __init__(self, service, endpoint, version):
        parsed = urlsplit(endpoint)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or ".internal." not in parsed.hostname
            or parsed.path not in ("", "/")
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Factory telemetry requires the internal collector")
        endpoint = endpoint.rstrip("/")
        resource = Resource.create(
            {
                "service.name": service,
                "service.version": version,
                "service.instance.id": str(uuid4()),
                "deployment.environment.name": "development",
            }
        )
        self.traces = TracerProvider(resource=resource, shutdown_on_exit=False)
        self.traces.add_span_processor(
            BatchSpanProcessor(
                OTLPSpanExporter(endpoint=f"{endpoint}/v1/traces", timeout=2),
                max_queue_size=512,
                max_export_batch_size=128,
                schedule_delay_millis=1000,
            )
        )
        self.metrics = MeterProvider(
            resource=resource,
            metric_readers=[
                PeriodicExportingMetricReader(
                    OTLPMetricExporter(
                        endpoint=f"{endpoint}/v1/metrics",
                        timeout=2,
                        preferred_temporality={
                            Counter: AggregationTemporality.DELTA,
                            Histogram: AggregationTemporality.DELTA,
                        },
                    ),
                    export_interval_millis=10000,
                    export_timeout_millis=2000,
                )
            ],
            views=[
                View(
                    instrument_name="factory.operation.duration",
                    aggregation=ExponentialBucketHistogramAggregation(),
                )
            ],
            shutdown_on_exit=False,
        )
        self.logs = LoggerProvider(resource=resource, shutdown_on_exit=False)
        self.logs.add_log_record_processor(
            BatchLogRecordProcessor(
                OTLPLogExporter(endpoint=f"{endpoint}/v1/logs", timeout=2),
                max_queue_size=512,
                max_export_batch_size=128,
                schedule_delay_millis=1000,
            )
        )
        self.tracer = self.traces.get_tracer("aw-test.factory")
        meter = self.metrics.get_meter("aw-test.factory")
        self.count = meter.create_counter("factory.operation.count", unit="{operation}")
        self.duration = meter.create_histogram("factory.operation.duration", unit="s")
        self.logger = self.logs.get_logger("aw-test.factory")

    def record(self, operation, outcome, duration):
        if operation not in _OPERATIONS or outcome not in _OUTCOMES:
            return
        attributes = {"factory.operation": operation, "factory.outcome": outcome}
        with self.tracer.start_as_current_span(
            operation,
            start_time=time.time_ns() - int(max(0.0, duration) * 1_000_000_000),
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            span.set_attributes(attributes)
            if outcome == "failure":
                span.set_status(Status(StatusCode.ERROR))
            self.count.add(1, attributes)
            self.duration.record(max(0.0, duration), attributes)
            self.logger.emit(body="Factory operation completed", attributes=attributes)

    def close(self):
        for provider in (self.traces, self.metrics, self.logs):
            try:
                provider.shutdown()
            except Exception:
                pass


_telemetry = None


def configure(service):
    global _telemetry
    if os.environ.get("FACTORY_OTEL_ENABLED") != "true":
        return
    try:
        _telemetry = FactoryTelemetry(
            service,
            os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"],
            os.environ.get("FACTORY_SERVICE_VERSION", "unknown"),
        )
    except Exception:
        _telemetry = None


def record(operation, outcome, started):
    if _telemetry is not None:
        try:
            _telemetry.record(operation, outcome, time.monotonic() - started)
        except Exception:
            pass


def close():
    global _telemetry
    telemetry, _telemetry = _telemetry, None
    if telemetry is not None:
        try:
            telemetry.close()
        except Exception:
            pass
