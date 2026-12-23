# Backend observability

The target runtime uses the internal cloud Collector and native Azure Monitor,
described in the [Azure runbook](../../../docs/AZURE.md). Isolated native
ingestion is verified; the new application and hosted Observe still await live
acceptance. Keep the legacy stack below until that gate passes, then remove it
and its smoke rather than maintaining a permanent local alternative. Local
app/PostgreSQL development and dashboard preview remain supported.

## Transitional local stack

The optional Compose profile runs Collector contrib 0.138.0, Jaeger 2.23.0,
Prometheus 3.7.3, and Loki 3.5.7. The existing PostgreSQL-only commands do not
start these services.

```sh
docker compose --profile observability up -d otel-collector jaeger prometheus loki
```

Ports bind only to `127.0.0.1`. Set `OTEL_HTTP_PORT` (4318),
`OTEL_GRPC_PORT` (4317), `JAEGER_PORT` (16686), `PROMETHEUS_PORT` (9090),
and `LOKI_PORT` (3100) in the root environment or root `.env` to override
defaults. Port `0` requests a dynamically allocated port; inspect it with
`docker compose port SERVICE CONTAINER_PORT`. The application uses OTLP
HTTP/protobuf, not gRPC. The stores and Collector have no authentication;
loopback publishing does not isolate them from other containers on the same
Compose network. Use this stack only for trusted local development:

```sh
export OTEL_ENABLED=true
export OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318
```

The default resource identity is `service.name=enterprise-api` and
`deployment.environment.name=development`. Start the backend as described in
`docs/DEVELOPMENT.md`. Collector routes OTLP traces to Jaeger and logs to
Loki's native `/otlp` endpoint; Prometheus scrapes its exporter every five
seconds. Trace and span IDs in Loki are structured metadata, not index labels.
Only service and environment resource attributes are indexed. The Collector
has bounded memory, batches, queues and retries, and does not print telemetry
payloads. Loki's local ingestion and stream limits bound normal usage, not disk.

The backend exports allowlisted request-completion and readiness-warning events,
not arbitrary Python console logs or third-party logging. Exception details and
application payloads remain out of telemetry.

To connect the dashboard, pass `--observe-jaeger-port`, `--observe-prometheus-port`
and `--observe-loki-port` with the respective host ports. Its read-only query
adapter uses Jaeger's stable `/api/v3`, Prometheus HTTP API and Loki HTTP API;
OTLP standardizes ingestion, not querying. The app emits native delta exponential
histograms named `http.server.request.duration`. The temporary legacy Collector
converts them to approximate classic buckets, accumulates deltas, and exposes
`http_server_request_duration_seconds_{count,bucket,sum}`, with
`service_name`, `deployment_environment_name`, and
`http_response_status_code` labels.

Use external probes, not shell or curl inside the service images:

```sh
curl -fsS http://127.0.0.1:16686/api/v3/services
curl -fsS http://127.0.0.1:9090/-/ready
curl -fsS http://127.0.0.1:3100/ready
```

Loki may take time to become ready. Start/stop/restart these services normally
to retain their named volumes. Jaeger Badger has `ephemeral: false` and a
24-hour span TTL. Prometheus has a 24-hour retention target and a 1 GB TSDB
retention size. Loki uses TSDB/v13 and filesystem storage with an enabled
24-hour retention compactor. Retention and space reclamation are asynchronous,
not immediate deletion or a hard disk quota; Prometheus WAL and other
overhead can exceed its size setting. Monitor free space, especially for the
uncapped Badger and Loki volumes.

To reset telemetry without touching the database, stop/remove **only** the
observability containers and explicitly remove **only** the three telemetry
volumes after checking their names:

```sh
docker compose --profile observability stop otel-collector jaeger prometheus loki
docker compose --profile observability rm -f otel-collector jaeger jaeger-volume-init prometheus loki
docker compose --profile observability config --format json | python3 -c 'import json,sys; v=json.load(sys.stdin)["volumes"]; print(*(v[k]["name"] for k in ("jaeger-data","prometheus-data","loki-data")), sep="\n")'
# Pass only those three printed names to docker volume rm.
```

Never use `docker compose down -v` on a project containing a database you want
to keep.

## Isolated smoke test

After installing the backend development dependencies, run from the repository
root:

```sh
src/app/backend/.venv/bin/python src/factory/observability/smoke.py
```

Alternatively, from `src/app/backend/`, use
`uv run --locked python ../../factory/observability/smoke.py`, as Dashboard CI
does.

It uses a unique Compose project and automatically allocated loopback ports,
does not start PostgreSQL or require real Entra credentials, sends requests
through the actual FastAPI app, checks correlated signals in the Observe
adapter, restarts the stores, and removes only its own containers and volumes.
It also checks an unavailable Collector does not prevent backend responses,
and queries the live dashboard API without any GitHub dependency.
Images must already be available or pullable. The first run may take minutes.

## Portability

The backend sends standard OTLP HTTP/protobuf to the Collector; a future
Collector configuration can route to Azure with appropriate Azure identity,
endpoint and resource configuration. Verify each signal, aggregation and
temporality independently; an Application Insights connection string alone
does not guarantee equivalent behavior. Reading Azure data requires a separate
authenticated dashboard query adapter. No Azure provisioning or cloud export
is included here.
