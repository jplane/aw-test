#!/usr/bin/env python3
"""Exercise the local stack with real backend requests in an isolated project."""

import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "src/app/backend"), str(ROOT / "src/factory/dashboard")]

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from observe_status import ObserveConfig, read_observe  # noqa: E402
from server import DashboardServer  # noqa: E402


def check_dashboard(config, trace_id):
    server = DashboardServer(("127.0.0.1", 0), None, observe_config=config)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        url = f"http://127.0.0.1:{server.server_port}/api/observe?window=15m&trace_id={trace_id}"
        with opener.open(url, timeout=10) as response:
            data = json.load(response)
        assert all(source["available"] for source in data["sources"].values())
        assert any(item["trace_id"] == trace_id for item in data["sources"]["logs"]["data"])
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def main():
    project = "otel-smoke-" + uuid.uuid4().hex[:12]
    env = os.environ.copy()
    env.update(
        {
            name: "0"
            for name in (
                "OTEL_HTTP_PORT",
                "OTEL_GRPC_PORT",
                "JAEGER_PORT",
                "PROMETHEUS_PORT",
                "LOKI_PORT",
            )
        }
    )
    compose = [
        "docker", "compose", "-f", str(ROOT / "compose.yaml"),
        "--env-file", os.devnull, "-p", project, "--profile", "observability",
    ]
    services = ["otel-collector", "jaeger", "prometheus", "loki"]
    paused = set()

    def run(*args, capture=False):
        return subprocess.run(
            [*compose, *args],
            cwd=ROOT,
            env=env,
            check=True,
            text=True,
            capture_output=capture,
            timeout=120,
        ).stdout

    def port(service, container_port):
        value = run("port", service, str(container_port), capture=True).strip()
        host, number = value.rsplit(":", 1)
        if host != "127.0.0.1":
            raise RuntimeError(f"Unexpected published address: {value}")
        return int(number)

    def wait_for(description, predicate, timeout=120):
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            try:
                last = predicate()
                if last:
                    return last
            except (OSError, ValueError):
                pass
            time.sleep(2)
        raise RuntimeError(
            f"Timed out waiting for {description}; last result: {last!r}"
        )

    try:
        run("up", "-d", *services)

        def query_config():
            return ObserveConfig(
                jaeger_port=port("jaeger", 16686),
                prometheus_port=port("prometheus", 9090),
                loki_port=port("loki", 3100),
            )

        config = query_config()
        endpoint = f"http://127.0.0.1:{port('otel-collector', 4318)}"

        def all_available():
            result = read_observe(config)
            return (
                result
                if all(
                    result["sources"][name]["available"]
                    for name in ("traces", "metrics", "logs")
                )
                else None
            )

        def ready():
            for url in (
                f"http://127.0.0.1:{config.jaeger_port}/api/v3/services",
                f"http://127.0.0.1:{config.prometheus_port}/-/ready",
                f"http://127.0.0.1:{config.loki_port}/ready",
            ):
                with urllib.request.urlopen(url, timeout=2) as response:
                    if response.status != 200:
                        return False
            with socket.create_connection(
                ("127.0.0.1", port("otel-collector", 4318)), 2
            ):
                return True

        wait_for("query and ingestion listeners", ready)
        empty = wait_for("empty Observe stores", all_available)
        assert empty["sources"]["traces"]["data"] == []
        assert empty["sources"]["logs"]["data"] == []
        settings = Settings(
            database_url="postgresql+psycopg://localhost/unused",
            auth_mode="entra",
            entra_tenant_id="11111111-1111-4111-8111-111111111111",
            entra_api_client_id="22222222-2222-4222-8222-222222222222",
            otel_enabled=True,
            otel_service_name="enterprise-api",
            otel_service_version="smoke",
            otel_deployment_environment="development",
            otel_exporter_otlp_endpoint=endpoint,
            otel_exporter_otlp_protocol="http/protobuf",
            otel_exporter_otlp_timeout=2,
            otel_traces_sampler="parentbased_traceidratio",
            otel_traces_sampler_arg=1,
        )
        app = create_app(settings)

        @app.get("/smoke/success")
        def success():
            return {"status": "ok"}

        @app.get("/smoke/failure")
        def failure():
            raise HTTPException(status_code=503, detail="synthetic failure")

        def requests(client):
            assert client.get("/smoke/success").status_code == 200
            assert client.get("/api/v1/me").status_code == 401
            assert client.get("/smoke/failure").status_code == 503

        def observed():
            result = all_available()
            if not result:
                return None
            sources = result["sources"]
            traces = sources["traces"]["data"]
            logs = sources["logs"]["data"]
            trace_ids = {
                item["trace_id"]
                for item in traces
                if item["operation"] == "GET /api/v1/me"
            }
            correlated = [
                item
                for item in logs
                if item["trace_id"] in trace_ids
                and item["message"] == "HTTP request completed"
            ]
            metrics = sources["metrics"]["data"]
            if (
                correlated
                and metrics["request_rate"] is not None
                and metrics["request_rate"] > 0
                and metrics["error_rate"] is not None
                and metrics["error_rate"] > 0
                and metrics["p50_ms"] is not None
                and metrics["p95_ms"] is not None
                and metrics["p95_ms"] >= metrics["p50_ms"]
            ):
                if not any(
                    item["operation"] == "GET /smoke/failure"
                    and item["status"] == "error"
                    for item in traces
                ):
                    return None
                return correlated[0]["trace_id"]
            return None

        with TestClient(app) as client:
            requests(client)
            telemetry = app.state.telemetry
            for provider in (
                telemetry.tracer_provider,
                telemetry.meter_provider,
                telemetry.logger_provider,
            ):
                assert provider.force_flush(timeout_millis=2000)
            time.sleep(7)
            requests(client)
            trace_id = wait_for("correlated backend signals and request rate", observed)
            filtered = read_observe(config, trace_id=trace_id)
            assert any(
                item["trace_id"] == trace_id
                and item["operation"] == "GET /api/v1/me"
                and item["http_status"] == 401
                for item in filtered["sources"]["logs"]["data"]
            )
            assert any(
                item["trace_id"] == trace_id and item["http_status"] == 401
                for item in filtered["sources"]["traces"]["data"]
            )
            print(
                f"PASS: actual backend traces, metrics and correlated logs through Observe ({trace_id})",
                flush=True,
            )
            check_dashboard(config, trace_id)
            print("PASS: live dashboard Observe API without GitHub access", flush=True)

            other_app = create_app(
                settings.model_copy(update={"otel_deployment_environment": "staging"})
            )
            with TestClient(other_app) as other_client:
                for _ in range(60):
                    assert other_client.get("/api/v1/me").status_code == 401
                assert other_app.state.telemetry.tracer_provider.force_flush(
                    timeout_millis=2000
                )
            other_config = ObserveConfig(
                jaeger_port=config.jaeger_port, environment="staging"
            )

            def other_environment_full():
                source = read_observe(other_config)["sources"]["traces"]
                return (
                    source["available"]
                    and len(source["data"]) == 50
                    and source["truncated"]
                )

            wait_for("more than 50 newer staging traces", other_environment_full)
            assert any(
                item["trace_id"] == trace_id
                for item in read_observe(config)["sources"]["traces"]["data"]
            )
            print(
                "PASS: environment filtering precedes the Jaeger search limit",
                flush=True,
            )

            run("pause", "otel-collector")
            paused.add("otel-collector")
            run("restart", "jaeger", "prometheus", "loki")
            config = query_config()

            persistence_state = {}

            def persisted():
                result = all_available()
                if not result:
                    return False
                sources = result["sources"]
                persistence_state.update(
                    traces=any(
                        item["trace_id"] == trace_id
                        for item in sources["traces"]["data"]
                    ),
                    logs=any(
                        item["trace_id"] == trace_id for item in sources["logs"]["data"]
                    ),
                    metrics=sources["metrics"]["data"]["request_rate"] is not None,
                )
                return all(persistence_state.values())

            try:
                wait_for("signals after store restart", persisted)
            except RuntimeError as error:
                raise RuntimeError(
                    f"{error}; persisted: {persistence_state}"
                ) from error
            print("PASS: all three stores retained signals after restart", flush=True)
            run("unpause", "otel-collector")
            paused.remove("otel-collector")

            run("pause", "loki")
            paused.add("loki")

            def partial():
                sources = read_observe(config)["sources"]
                return (
                    sources["traces"]["available"]
                    and sources["metrics"]["available"]
                    and not sources["logs"]["available"]
                )

            wait_for("isolated Loki outage", partial)
            requests(client)
            run("unpause", "loki")
            paused.remove("loki")
            wait_for("Loki recovery", all_available)
            print(
                "PASS: store outage produces partial availability and recovers",
                flush=True,
            )

            run("pause", "otel-collector")
            paused.add("otel-collector")
            requests(client)
            run("unpause", "otel-collector")
            paused.remove("otel-collector")

            def recovered():
                requests(client)
                result = all_available()
                if not result:
                    return False
                return any(
                    item["trace_id"] != trace_id
                    and item["operation"] == "GET /api/v1/me"
                    and item["trace_id"] not in previous_ids
                    for item in result["sources"]["traces"]["data"]
                )

            available = wait_for("stores before recovery check", all_available)
            previous_ids = {
                item["trace_id"]
                for item in available["sources"]["traces"]["data"]
            }
            wait_for("new traces after collector recovery", recovered)
            print(
                "PASS: backend responds during collector outage and recovers",
                flush=True,
            )
    finally:
        if paused:
            subprocess.run(
                [*compose, "unpause", *paused],
                cwd=ROOT,
                env=env,
                check=False,
                timeout=120,
            )
        subprocess.run(
            [*compose, "down", "-v", "--remove-orphans"],
            cwd=ROOT,
            env=env,
            check=False,
            timeout=120,
        )


if __name__ == "__main__":
    main()
