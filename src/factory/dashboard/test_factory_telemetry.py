import os
import unittest
from unittest.mock import Mock, patch

import hosted
from fastapi.testclient import TestClient
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import (
    InMemoryLogRecordExporter,
    SimpleLogRecordProcessor,
)
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

factory_telemetry = hosted.factory_telemetry


class FactoryTelemetryTests(unittest.TestCase):
    def tearDown(self):
        factory_telemetry.close()

    def test_records_only_bounded_operation_and_outcome(self):
        exporter = InMemorySpanExporter()
        provider = TracerProvider(shutdown_on_exit=False)
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        telemetry = factory_telemetry.FactoryTelemetry.__new__(
            factory_telemetry.FactoryTelemetry
        )
        telemetry.tracer = provider.get_tracer("test")
        telemetry.count = Mock()
        telemetry.duration = Mock()
        telemetry.logger = Mock()
        telemetry.record("dashboard.request", "failure", 0.25)
        telemetry.record("private issue content", "failure", 0.1)
        spans = exporter.get_finished_spans()
        self.assertEqual(len(spans), 1)
        self.assertEqual(spans[0].name, "dashboard.request")
        self.assertEqual(
            dict(spans[0].attributes),
            {"factory.operation": "dashboard.request", "factory.outcome": "failure"},
        )
        self.assertGreaterEqual(spans[0].end_time - spans[0].start_time, 250_000_000)
        telemetry.count.add.assert_called_once()
        self.assertNotIn("private issue content", str(telemetry.logger.mock_calls))
        provider.shutdown()

    def test_unavailable_exporter_does_not_affect_requests(self):
        with patch.object(
            factory_telemetry, "_telemetry", Mock(record=Mock(side_effect=RuntimeError))
        ):
            factory_telemetry.record("dashboard.request", "failure", 0)

    def test_metrics_and_logs_have_only_bounded_dimensions(self):
        reader = InMemoryMetricReader()
        metrics = MeterProvider(metric_readers=[reader], shutdown_on_exit=False)
        logs = LoggerProvider(shutdown_on_exit=False)
        exporter = InMemoryLogRecordExporter()
        logs.add_log_record_processor(SimpleLogRecordProcessor(exporter))
        traces = TracerProvider(shutdown_on_exit=False)
        spans = InMemorySpanExporter()
        traces.add_span_processor(SimpleSpanProcessor(spans))
        telemetry = factory_telemetry.FactoryTelemetry.__new__(
            factory_telemetry.FactoryTelemetry
        )
        telemetry.tracer = traces.get_tracer("test")
        meter = metrics.get_meter("test")
        telemetry.count = meter.create_counter("factory.operation.count")
        telemetry.duration = meter.create_histogram("factory.operation.duration")
        telemetry.logger = logs.get_logger("test")
        telemetry.record("dashboard.request", "rejected", 0.1)
        attributes = {
            "factory.operation": "dashboard.request",
            "factory.outcome": "rejected",
        }
        records = exporter.get_finished_logs()
        self.assertEqual(len(records), 1)
        self.assertEqual(dict(records[0].log_record.attributes), attributes)
        span = spans.get_finished_spans()[0]
        self.assertNotEqual(span.context.trace_id, 0)
        self.assertEqual(records[0].log_record.trace_id, span.context.trace_id)
        self.assertEqual(records[0].log_record.span_id, span.context.span_id)
        data = reader.get_metrics_data().resource_metrics[0].scope_metrics[0].metrics
        self.assertEqual(len(data), 2)
        for metric in data:
            self.assertEqual(dict(metric.data.data_points[0].attributes), attributes)
        traces.shutdown()
        metrics.shutdown()
        logs.shutdown()

    def test_noninternal_collector_is_rejected(self):
        with self.assertRaises(ValueError):
            factory_telemetry.FactoryTelemetry(
                "dashboard", "https://example.com", "test"
            )

    def test_internal_collector_configures_and_shuts_down(self):
        telemetry = factory_telemetry.FactoryTelemetry(
            "aw-test-factory-dashboard", "https://collector.internal.example", "test"
        )
        telemetry.close()

    def test_shutdown_continues_after_provider_failure(self):
        telemetry = factory_telemetry.FactoryTelemetry.__new__(
            factory_telemetry.FactoryTelemetry
        )
        telemetry.traces = Mock(shutdown=Mock(side_effect=RuntimeError))
        telemetry.metrics = Mock()
        telemetry.logs = Mock()
        telemetry.close()
        telemetry.metrics.shutdown.assert_called_once()
        telemetry.logs.shutdown.assert_called_once()

    def test_dashboard_records_bounded_outcomes_but_not_health_probes(self):
        with patch.dict(os.environ, {}, clear=True):
            app = hosted.create_app()
        with (
            patch.object(factory_telemetry, "record") as record,
            TestClient(app, base_url="http://127.0.0.1:8765") as client,
        ):
            self.assertEqual(client.get("/health/live").status_code, 200)
            record.assert_not_called()
            self.assertEqual(client.get("/missing?secret=private").status_code, 404)
            self.assertEqual(
                record.call_args.args[:2], ("dashboard.request", "rejected")
            )
            self.assertNotIn("private", str(record.call_args))


if __name__ == "__main__":
    unittest.main()
