# Development guide

Both apps run locally without a GitHub remote. Run commands from the
repository root unless a different directory is shown.

## Prerequisites

- Docker with Compose, [uv](https://docs.astral.sh/uv/) (CI uses 0.11.21), Python
  3.13 (uv can install it), and Node.js 22.12 or newer within Node 22.
- Access to a Microsoft Entra tenant where you can register applications, when
  using Entra sign-in. Automated tests use locally generated signing keys.
- Access to `packagefeedproxy.microsoft.io` and its artifact endpoints for
  Python and npm dependencies. In particular, npm's lockfile records tarball
  URLs at `ms-feed-25.pkgs.visualstudio.com`. If hosted runners cannot reach
  the feeds, use an approved runner with access.

## Choose an authentication mode

Entra is the default. For an isolated local environment without Entra, set
`AUTH_MODE=local` in the root `.env` for container deployment. For separately
run development servers, set `AUTH_MODE=local` in `src/app/backend/.env` and
`VITE_AUTH_MODE=local` in `src/app/frontend/.env`. Start with the corresponding
`.env.example` files if those files do not exist.

Local mode **disables authentication**: every caller uses the same fixed
development identity and no Entra tokens are requested or verified. Anyone
able to reach the API can read and modify that identity's data. Use it only on
an isolated local machine with disposable or non-sensitive data; never expose
it to a shared network or use it for production. The supplied Compose ports
bind to loopback, but other local processes can still access them. Use a
separate database or Compose project from Entra-backed deployments.

Use the same mode for frontend and backend. Before enabling the app, the
frontend checks the API's unauthenticated, non-cacheable `/api/v1/auth-mode`
endpoint; mismatches or an unavailable endpoint block the interface. Local
mode also rejects requests carrying an Authorization header rather than
mistaking an Entra session for the local identity. These checks do not secure
the unauthenticated local API against other callers. Any other mode is
rejected. In Entra mode, configure the registrations below; local mode needs
no Entra IDs. Run matching versions of the frontend and backend.

## Configure Microsoft Entra ID

1. Register an **API** with **Accounts in this organizational directory only**.
   Record the directory (tenant) ID and this registration's application (client)
   ID. In the manifest set `api.requestedAccessTokenVersion` to `2` (shown as
   `accessTokenAcceptedVersion` in the legacy manifest format).
2. Under **Expose an API**, set its Application ID URI to `api://<api-client-id>`
   and add and enable the delegated scope `access_as_user`.
3. Register a separate **SPA**, also single-tenant. In **Authentication**, add a
   **Single-page application** platform with redirect URI
   `http://localhost:5173/auth-popup.html`. This page is also used as the
   post-logout return URI. Do not configure a client secret or enable implicit
   grants. Under **API permissions**, add the API's delegated `access_as_user`
   permission; grant consent as required by tenant policy.
4. Copy `src/app/backend/.env.example` to `src/app/backend/.env` and set `ENTRA_TENANT_ID` and
   `ENTRA_API_CLIENT_ID` from the API registration. Copy `src/app/frontend/.env.example`
   to `src/app/frontend/.env`; set `VITE_ENTRA_TENANT_ID` to the same tenant ID,
   `VITE_ENTRA_SPA_CLIENT_ID` to the **SPA** client ID, and
   `VITE_ENTRA_API_SCOPE` to `api://<api-client-id>/access_as_user`. Vite
   variables are public and must never contain secrets.

## Run locally

Start the database from the repository root:

```sh
docker compose up -d --wait db
```

In one terminal:

```sh
cd src/app/backend
uv sync --locked
uv run --locked alembic upgrade head
uv run --locked uvicorn app.main:create_app --factory --reload
```

In another terminal:

```sh
cd src/app/frontend
npm ci
npm run dev
```

Open `http://localhost:5173` and create, edit, and delete a project. In Entra
mode, sign in first. If you have a second tenant user with access to the SPA,
sign in as that user to confirm the first user's projects aren't visible. The
API docs are at `http://localhost:8000/docs`; `/health/live` and `/health/ready` are public,
while `/api/v1/me` and `/api/v1/projects` require an API access token in Entra
mode and are unauthenticated in local mode.
The Compose credentials are for local development only. `docker compose down`
stops the database and keeps its data.

## Backend observability

Azure deployment and native Observe are described in the
[Azure runbook](AZURE.md). The cloud foundation and isolated ingestion contract
are verified; application/factory cutover remains pending. The local stack below
is transitional and retained for the existing integration gate until that
cutover succeeds, not a second long-term observability implementation.

Telemetry is optional and disabled by default. The frontend is not
instrumented. The backend uses standard OpenTelemetry traces, HTTP request
metrics, and trace-correlated application logs, exported over OTLP/HTTP
protobuf to a local Collector.

Start the optional container profile:

```sh
docker compose --profile observability up -d
```

Enable telemetry in the backend's `.env`, then restart the backend:

```dotenv
OTEL_ENABLED=true
OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318
OTEL_SERVICE_NAME=enterprise-api
OTEL_DEPLOYMENT_ENVIRONMENT=development
```

The [example settings](../src/app/backend/.env.example) also cover service
version, export timeout, and sampling. The supported protocol is
`http/protobuf`; local sampling defaults to
`OTEL_TRACES_SAMPLER=parentbased_traceidratio` with
`OTEL_TRACES_SAMPLER_ARG=1.0`. Sampling affects traces, not request metrics or
application logs. Outbound export timeouts default to two seconds, with bounded
batch queues rather than synchronous per-request network export.
The default Collector intake is `http://127.0.0.1:4318`. This is a base URL;
the exporters add `/v1/traces`, `/v1/metrics`, and `/v1/logs`.
The app must remain usable when the Collector or a telemetry store is offline.

Open the factory dashboard with its local store ports:

```sh
python3 src/factory/dashboard/server.py \
  --observe-jaeger-port 16686 \
  --observe-prometheus-port 9090 \
  --observe-loki-port 3100
```

Select **Observe** and use the app to generate requests. It displays request
rate, 5xx error rate, p50/p95 latency, recent request traces, and correlated logs.
Readiness/liveness probes are excluded from HTTP telemetry. An explicit
readiness-failure warning is still exported without its exception details.
Authentication, ownership checks, CORS,
and database behavior do not change; the telemetry stack does not grant API
access. Health and telemetry availability are separate signals.

The Collector sends traces to persistent Jaeger/Badger, exposes metrics for
Prometheus to scrape, and sends logs to Loki's native OTLP endpoint.
Named Docker volumes preserve all three signals across normal restarts.
Each store targets 24-hour retention; expiration/compaction is asynchronous,
and retention does not impose a hard disk quota.
See the [stack guide](../src/factory/observability/README.md) for ports,
readiness checks, resource limits, persistence/reset commands and the isolated
integration smoke check. Never reset the database volume to clear telemetry.

Only sanitized application events and HTTP metadata are exported. No
authorization headers, cookies, user/tenant identifiers, project contents,
concrete resource paths, query values, SQL, raw exception messages or stacks
are intended for export. Do not add them in custom spans, labels, or logs.
Local console logging remains separate. These loopback services are
development tooling, not tenant-isolated telemetry access for end users.
Application log export is explicit and allowlisted: request completion and
readiness-failure events. Ordinary Python logger calls are not automatically
exported. Add future safe event templates to the telemetry helper rather than
attaching an exporter to the root logger.

### Azure Monitor / Application Insights

The backend emits one standard OTLP/HTTP stream. Request metrics now use delta
exponential histograms with a unique per-provider service instance; traces and
allowlisted logs retain their correlation. The cloud Collector uses managed
identity and verified per-signal native Azure endpoints. The legacy Collector
temporarily converts histograms to cumulative classic buckets for Prometheus;
the application has no legacy/cloud emitter switch.

The Azure dashboard queries native `OTelSpans`, `OTelLogs`, resource attributes
and native histogram windows through its managed identity. It preserves
partial/stale results, bounded queries and aggregate metrics independent of
trace selection. An Application Insights connection string is not an OTLP URL.
No Azure credentials or direct Azure exporters enter app instrumentation.
See the [verified schema and ingestion record](AZURE.md#verification-record)
and [acceptance gate](AZURE.md#acceptance-activation-and-webhook-cutover).

Cloud database connections use `DATABASE_AUTH_MODE=managed-identity` with the
dedicated `DATABASE_MANAGED_IDENTITY_CLIENT_ID` and a password-free
`DATABASE_URL`. Physical connections obtain fresh tokens and verify TLS.
Local PostgreSQL keeps the default `DATABASE_AUTH_MODE=password`; ordinary
development and disposable CI need no Azure identity. Cloud templates always
use Entra application authentication, never `AUTH_MODE=local`.

## Local container deployment

This legacy image launcher remains available during Azure acceptance. For new
cloud deployments use the [Azure runbook](AZURE.md); retain local app/PostgreSQL
development and loopback dashboard preview after the factory cutover.

The [image publication workflow](../.github/workflows/publish-images.yml)
runs on pushes to `main` and manual dispatch from `main`. It waits up to 30
minutes for the latest push runs of Backend CI, Frontend CI and Dashboard CI
to pass for that exact commit, then builds and pushes the four app and factory
images. Immediately before publishing the release, it checks CI again. It
publishes a versioned OCI release artifact containing the source SHA and all
four image digests only after every image push succeeds. After pushing it,
publication waits up to five minutes for GHCR to resolve the tag to the exact
pushed manifest digest. A failed run can leave images or an artifact in GHCR;
do not treat them as a completed release.
Rerun the original publication workflow run if CI was rerun after the wait
expired; manual dispatch from `main` instead targets the then-current head.
Publication itself is not deployment. A separate main-only
[component workflow](../.github/workflows/deploy-azure.yml) consumes its verified
per-attempt manifest receipt, stages changed Azure revisions and checks actual
serving provenance. Automatic deployment is disabled until live acceptance;
the local launcher retains its existing release-reader behavior.

The four image packages and `aw-test-release` are intended to be **public**.
GitHub initially may create new packages as private: after the first publish,
an owner must check and, if necessary, change each package's visibility in its
GitHub package settings. Verify public anonymous pulls before relying on them.
The release reader deliberately uses anonymous GHCR access; a private release
artifact is reported as unavailable. Until the image packages are public,
Docker must be authenticated to pull them. The GitHub Actions runner also
needs access to the package feeds described above.

Copy the root `.env.example` to `.env` if needed. Set `AUTH_MODE=local` for
isolated development without Entra, or leave `AUTH_MODE=entra` and set the four
`ENTRA_` values using the registrations above. `ENTRA_SPA_CLIENT_ID` is the SPA
client ID; `ENTRA_API_SCOPE` is `api://<api-client-id>/access_as_user`. These values are
public identifiers, not credentials. The frontend receives them at container
startup; do not put secrets in frontend settings. The existing popup redirect
URI remains `http://localhost:5173/auth-popup.html`. The same `AUTH_MODE`
configures both containers. Local mode requires images built from a revision
that includes it; earlier releases still require Entra.

From a checkout whose HEAD has been published:

```sh
sh scripts/deploy-local.sh app       # app and local PostgreSQL
sh scripts/deploy-local.sh factory   # read-only dashboard
sh scripts/deploy-local.sh all       # both
```

The launcher fetches the public release artifact, validates its contents, and
pulls each image by digest. It validates app configuration before pulling or
running migrations. By default it resolves the checkout's full commit SHA;
only committed, published content is included. To select a release, set
`RELEASE_REF` to its full source SHA or its OCI manifest digest:

```sh
RELEASE_REF=sha256:<manifest-digest> sh scripts/deploy-local.sh all
```

The publication run's job summary shows the manifest digest. A source-SHA
tag can be overwritten by a rebuild; save and use the manifest digest for a
repeatable deployment. The launcher prints the resolved digest and warns
about tracked local changes. If a SHA has not been published or the release
package is not public, the launcher stops before changing containers. The
published images currently target the GitHub-hosted Linux runner architecture.
App and factory have separate networks and can be launched independently.
The dashboard is at `http://127.0.0.1:8765`; the app remains at
`http://localhost:5173`. Container ports are published only on loopback.

Compose runs Alembic migrations after PostgreSQL is healthy and before starting
the API. Database data persists in the `postgres-data` volume. An older image
does not undo a migration; back up data and check schema compatibility before
rolling back. For example, with the local database running, create a private
backup outside the repository:

```sh
umask 077
docker compose --profile app exec -T db pg_dump -U enterprise -d enterprise > /path/to/private-backup.sql
```

Treat backups as sensitive. Test restoration into a separate disposable
database before relying on it; never restore over a shared database. Roll back
the release only after confirming schema compatibility, or restore a matching
backup under an explicit recovery plan. `docker compose --profile app stop`
stops the app and database. To stop the dashboard, use
`docker compose --profile factory stop`. Neither deletes volumes or stops the
independent relay.

The relay has a separate lifecycle. Its lifecycle manager requires Linux with
accessible procfs; the standalone Python relay also supports other Unix hosts.
Configure its private state, existing devtunnel and webhook as described in the
[relay guide](../src/factory/relay/README.md), then run:

```sh
sh scripts/relay-local.sh start --tunnel-id YOUR_EXISTING_TUNNEL_ID
sh scripts/relay-local.sh stop
```

The relay launcher uses the current UID and the same validated release artifact
as the app launcher. It starts only the relay and existing tunnel; it does not
create a tunnel or webhook. The dashboard and relay join a shared Docker status
network; any local Docker user able to join it can read sanitized relay status.
Only signed intake is published on host loopback port 8767; never tunnel the
status or dashboard ports. Set the public `RELAY_TUNNEL_URL` in the root `.env`
to the existing tunnel's HTTPS base URL for the dashboard's indicator. The
dashboard and app can start or stop independently of the relay. The old
`--relay` flag now exits with a migration message instead of changing the relay.

If upgrading from the previous shared-network deployment, identify the old
relay and dashboard containers with `docker ps`. Stop the old relay first, then
stop the old dashboard: the dashboard container, not the relay, owns host port
8767 in that deployment. Redeploy the dashboard without the old overlay with
`sh scripts/deploy-local.sh factory` before starting the independent relay.
Reuse the private `.factory-relay` directory and existing webhook; do not run
two relays against the same queue.

Reuse a persistent tunnel only after stopping its existing host process.
The former `devtunnel host -p 8767 --allow-anonymous` command creates a
temporary tunnel that disappears when stopped. For that case, create a
persistent single-port tunnel, update the existing webhook and indicator URL,
then redeploy the dashboard to pick up the changed `.env` and verify a signed
ping as described in the relay guide. Check missed deliveries and use the
manual gate fallback if needed.

The dashboard image contains workflow files from its image build, not the
operator's working tree; checkout revision can therefore be unknown. Its
optional `FACTORY_DASHBOARD_GITHUB_TOKEN` may be supplied in the server
environment as described in the [dashboard guide](../src/factory/dashboard/README.md).
The relay's separate dispatch token stays in its private state or process
environment. Never put either token in an image or frontend configuration.
The Deploy view reads public GHCR release artifacts independently of the
GitHub API token and does not check whether each referenced image still exists.

## Troubleshooting

- **Sign-in fails:** Check that the SPA redirect URI exactly matches
  `http://localhost:5173/auth-popup.html`. Verify that the frontend uses the
  SPA client ID and that its API scope uses the separate API client ID.
- **The API isn't ready:** Check `/health/live` and `/health/ready` to
  distinguish a stopped API from a database problem. Inspect
  `docker compose logs db`, verify `DATABASE_URL`, and make sure you've
  applied the migrations.
- **PostgreSQL port conflict:** Copy the root `.env.example` to `.env`, change
  `POSTGRES_PORT`, and update the backend's `DATABASE_URL` to match.

## Validation and CI

Backend, from `src/app/backend/`:

```sh
uv run --locked ruff check
uv run --locked ruff format --check
uv run --locked alembic check
TEST_DATABASE_URL='postgresql+psycopg://enterprise:local-dev-only@127.0.0.1:5432/enterprise' \
  uv run --locked pytest --cov
```

Point `TEST_DATABASE_URL` only at a disposable PostgreSQL database migrated to
`head`. Without it, the PostgreSQL lifecycle and owner-isolation cases are
skipped. `--cov` enforces the backend coverage floor (80%, lines and branches)
configured in [`src/app/backend/pyproject.toml`](../src/app/backend/pyproject.toml); omit it for
quick runs of individual tests.

Frontend, from `src/app/frontend/`:

```sh
npm run lint
npm run typecheck
npm run test:coverage
npm run build
```

`npm run test:coverage` enforces the frontend floors in
[`src/app/frontend/vite.config.ts`](../src/app/frontend/vite.config.ts)
(75% lines and statements, 65% branches, 55% functions; `src/main.tsx` is
excluded). `npm test` runs the tests without coverage. CI enforces both floors.

Separate GitHub Actions workflows run on pushes to `main` and on pull requests. The backend
workflow provisions its own PostgreSQL service; neither workflow needs Entra
credentials or deploys anything.

Dashboard and factory-policy CI additionally run the dashboard Python/Node
suites and factory scope/review regressions. Locally:

```sh
uv sync --project src/factory --locked
uv run --project src/factory --locked python -m unittest discover -s src/factory/dashboard -p 'test_*.py'
uv run --project src/factory --locked python -m unittest discover -s src/factory/relay
uv run --project src/factory --locked python -m unittest discover -s scripts -p 'test_*.py'
node --test src/factory/dashboard/test_*.cjs
python3 -m unittest discover -s .github/aw
node --test .github/aw/test_factory_review.cjs
```

The `observability` job in Dashboard CI also runs the isolated container smoke
test. Locally, after `uv sync --locked` in `src/app/backend/`, run there:

```sh
uv run --locked python ../../factory/observability/smoke.py
```

It uses a unique Compose project and dynamically allocated loopback ports, with
no application database or Entra credentials. It verifies all three signals,
the live dashboard API, empty-store handling, store restart persistence and
outage recovery, then removes only its own containers and volumes.

Dashboard CI also lint/format-checks cloud control modules and compiles every
`infra/azure/*.bicep` without cloud credentials. Its
[file selectors](../.github/workflows/dashboard-ci.yml) are the canonical Ruff
scope. The [Azure runbook](AZURE.md) separates deterministic PR tests from
isolated operator Table/native contracts and the read-only post-deployment
smoke workflow. Never point tests at the live app database or active relay
delivery partition. Existing backend/frontend coverage floors are unchanged.

The [worker scope guide](factory/worker-scope.md) defines standard and elevated
worker-scope draft proposals, maintainer-only responsibilities, and the
mandatory branch-protection activation steps. Elevated worker scope is not permission to
change authentication or credential handling. The `factory-review` check uses
trusted main-branch workflow/code and requires fresh designated-owner approval
for sensitive factory PRs. Its dedicated App and main-only secret environment
must be configured, and its head-bound check required from that App on `main`.
Ordinary PR workflow checks with the same name must not satisfy the requirement.
The **Publish review decision** job can succeed while the required App check
fails awaiting owner approval: successful publication is not approval.
Review refreshes update the App decision; infrastructure/evaluation failures
still fail the publisher. Use the required `factory-review` check to judge
review readiness, alongside the other required CI and human review controls.
Public repositories also require an Actions event policy allowing
`pull_request_target` and `workflow_run` only for
`.github/workflows/factory-review-gate.yml`; otherwise GitHub blocks the target
event before any job starts. See the
[GitHub event policy guidance](https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target#default-policy-for-pull_request_target).

## Issue research

After the Issue Researcher workflow is merged into `main`, an admin, maintainer,
a collaborator with write access or higher can manually select **Issue
Researcher** in Actions, choose `main`, and enter the issue number, or run the
following command. Manual dispatch is the sole trigger; applying or reapplying
a label does not start a run.

```sh
gh workflow run research-issue.lock.yml --ref main -f issue_number=62
```

Each completed research result adds a new findings comment; earlier comments
are not replaced. Recommendations are suggestions for people, not automatic
changes to other issues. A run can fail or report incomplete without posting a
comment, for example if its issue is inaccessible. Manual input must identify
an issue, not a pull request.

The researcher requires the existing `COPILOT_GITHUB_TOKEN` Actions secret.
It reads repository material through the approved-integrity GitHub gateway,
and can fetch public documentation only from the domains in the
[research source catalog](factory/research-sources.md) and its matching
workflow network allowlist. It does not have general web search. Maintainers
must review changes to both the catalog and the allowlist. Agent access is
read-only; a separate Safe Outputs job may add one comment to the validated
issue. Network host restrictions are not a content filter: review proposed
sources and avoid sensitive issue content. Live source availability, token
access and finding quality still need to be verified after merge.

For workflow changes, compile with `gh aw compile research-issue --strict` and
run `python3 -m unittest discover -s .github/aw` with Node.js available. The
workflow source is loaded from `main`; test the merged workflow on a separate
issue or manual run.
