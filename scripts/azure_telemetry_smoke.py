"""Emit fixed synthetic OTLP signals from an isolated in-network validation Job."""

import json
import os
import time
from urllib.request import Request, urlopen

from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.logs import SeverityNumber
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import SimpleLogRecordProcessor
from opentelemetry.sdk.metrics import Histogram, MeterProvider
from opentelemetry.sdk.metrics.export import (
    AggregationTemporality,
    PeriodicExportingMetricReader,
)
from opentelemetry.sdk.metrics.view import ExponentialBucketHistogramAggregation, View
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.trace import SpanKind


def main():
    endpoint = os.environ["COLLECTOR_ENDPOINT"].rstrip("/")
    with urlopen(
        Request(
            endpoint + "/v1/traces",
            data=b"",
            headers={"Content-Type": "application/x-protobuf"},
        ),
        timeout=5,
    ) as response:
        if response.status != 200:
            raise RuntimeError("The internal Collector did not accept OTLP")
    resource = Resource(
        {
            "service.name": "aw-test-validation",
            "service.version": "azure-contract-v1",
            "service.instance.id": os.environ["VALIDATION_RUN_ID"],
            "deployment.environment.name": "development",
        }
    )
    traces = TracerProvider(resource=resource, shutdown_on_exit=False)
    traces.add_span_processor(
        SimpleSpanProcessor(
            OTLPSpanExporter(endpoint=endpoint + "/v1/traces", timeout=5)
        )
    )
    logs = LoggerProvider(resource=resource, shutdown_on_exit=False)
    logs.add_log_record_processor(
        SimpleLogRecordProcessor(
            OTLPLogExporter(endpoint=endpoint + "/v1/logs", timeout=5)
        )
    )
    reader = PeriodicExportingMetricReader(
        OTLPMetricExporter(
            endpoint=endpoint + "/v1/metrics",
            timeout=5,
            preferred_temporality={Histogram: AggregationTemporality.DELTA},
        ),
        export_interval_millis=3_600_000,
    )
    metrics = MeterProvider(
        resource=resource,
        metric_readers=[reader],
        shutdown_on_exit=False,
        views=[
            View(
                instrument_type=Histogram,
                aggregation=ExponentialBucketHistogramAggregation(),
            )
        ],
    )
    histogram = metrics.get_meter("aw-test-validation").create_histogram(
        "http.server.request.duration", unit="s"
    )
    tracer = traces.get_tracer("aw-test-validation")
    logger = logs.get_logger("aw-test-validation")
    try:
        for batch in range(3):
            for number in range(10):
                attributes = {
                    "http.request.method": "GET",
                    "http.route": "/validation",
                    "http.response.status_code": 503 if number == 9 else 200,
                }
                with tracer.start_as_current_span(
                    "GET /validation",
                    kind=SpanKind.SERVER,
                    attributes=attributes,
                ):
                    histogram.record(0.01 * (number + 1), attributes)
                    logger.emit(
                        severity_number=SeverityNumber.INFO,
                        severity_text="INFO",
                        body="HTTP request completed",
                        attributes=attributes,
                        event_name="http.server.request.completed",
                    )
            if not metrics.force_flush(timeout_millis=10_000):
                raise RuntimeError("Synthetic metric export did not flush")
            if batch < 2:
                time.sleep(20)
        print(json.dumps({"service": "aw-test-validation", "emitted_requests": 30}))
    finally:
        traces.shutdown()
        logs.shutdown()
        metrics.shutdown()


if __name__ == "__main__":
    main()
