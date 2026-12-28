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

`GET /api/v1/projects` returns pagination links in the RFC 8288 `Link` header
when the corresponding page contains a project owned by the caller. `prev`
appears when the preceding page contains a project; `next` appears only when
another project follows the current page. Links are relative to the request path
and keep the requested `limit`, so clients should follow them against the same
API base URL and must not calculate offsets themselves. The JSON body shape is
unchanged.
The Compose credentials are for local development only. `docker compose down`
stops the database and keeps its data.

## Backend observability

Azure deployment and native Observe are described in the
[Azure runbook](AZURE.md). The deployed POC and genuine signed webhook cutover
have passed acceptance. Local Jaeger, Prometheus, Loki and Collector services
and their query adapters are retired; Azure is the supported Observe backend.
The [Learn rollout](AZURE.md#learn-rollout-and-operation) describes finding
signals, human dispositions and the prerequisites for scheduled publication.
The factory service and GH-AW telemetry changes, accepted data and redaction
limits are documented in the [Azure runbook](AZURE.md#factory-telemetry-rollout).
Factory service signals and some GH-AW signals have been observed in Azure;
end-to-end coverage across all four GH-AW workflows remains unverified.

Telemetry is optional and disabled by default. The frontend is not
instrumented. The backend uses standard OpenTelemetry traces, HTTP request
metrics, and trace-correlated application logs, exported over OTLP/HTTP
protobuf to the internal hosted Collector. Leave `OTEL_ENABLED=false` for local
app development; this repository no longer starts a local telemetry receiver.
The loopback endpoint in the backend example is an optional receiver example,
not a service supplied by Compose.

The [example settings](../src/app/backend/.env.example) also cover service
version, export timeout, and sampling. The supported protocol is
`http/protobuf`; local sampling defaults to
`OTEL_TRACES_SAMPLER=parentbased_traceidratio` with
`OTEL_TRACES_SAMPLER_ARG=1.0`. Sampling affects traces, not request metrics or
application logs. Outbound export timeouts default to two seconds, with bounded
batch queues rather than synchronous per-request network export.
The configured OTLP endpoint is a base URL; exporters add `/v1/traces`,
`/v1/metrics`, and `/v1/logs`.
The app must remain usable when the Collector or a telemetry store is offline.

Open the loopback dashboard preview:

```sh
uv run --project src/factory --locked python src/factory/dashboard/server.py
```

Preview uses the same ASGI runtime, binds only to loopback and disables all
Azure integrations even with ambient cloud settings. `--port` selects its exact
loopback port. Use the tenant-authenticated hosted dashboard for application
health and the cloud app to generate requests. See the
[dashboard guide](../src/factory/dashboard/README.md) for Flow, Focus, Age,
health windows and local fixtures. Inspect traces and logs in Azure.
Readiness/liveness probes are excluded from HTTP telemetry. An explicit
readiness-failure warning is still exported without its exception details.
Authentication, ownership checks, CORS,
and database behavior do not change; the telemetry stack does not grant API
access. Health and telemetry availability are separate signals.

Only sanitized application events and HTTP metadata are exported. No
authorization headers, cookies, user/tenant identifiers, project contents,
concrete resource paths, query values, SQL, raw exception messages or stacks
are intended for export. Do not add them in custom spans, labels, or logs.
Local console logging remains separate.
Application log export is explicit and allowlisted: request completion and
readiness-failure events. Ordinary Python logger calls are not automatically
exported. Add future safe event templates to the telemetry helper rather than
attaching an exporter to the root logger.

### Azure Monitor / Application Insights

The backend emits one standard OTLP/HTTP stream. Request metrics now use delta
exponential histograms with a unique per-provider service instance; traces and
allowlisted logs retain their correlation. The cloud Collector uses managed
identity and verified per-signal native Azure endpoints. There is one native
histogram path and no maintained local-store compatibility bridge.

The dashboard queries native histogram windows through its managed identity.
The browser receives projected metrics, never a log or trace query interface.
An Application Insights connection string is not an OTLP URL.
No Azure credentials or direct Azure exporters enter app instrumentation.
See the [verified schema and ingestion record](AZURE.md#verification-record)
and [acceptance gate](AZURE.md#acceptance-activation-and-webhook-cutover).

Cloud database connections use `DATABASE_AUTH_MODE=managed-identity` with the
dedicated `DATABASE_MANAGED_IDENTITY_CLIENT_ID` and a password-free
`DATABASE_URL`. Physical connections obtain fresh tokens and verify TLS.
Local PostgreSQL keeps the default `DATABASE_AUTH_MODE=password`; ordinary
development and disposable CI need no Azure identity. Cloud templates always
use Entra application authentication, never `AUTH_MODE=local`.

## Factory HUD development

`src/factory/dashboard/hosted.py` serves the same-origin, read-only contract.
Static resources are `/`, `/app.js` and `/style.css`. Only `/health/live` is
exempt from hosted sign-in. The fragment selects the view, stage, issue and
filter locally. Do not put credentials in URLs or browser storage.

| Request | Consumer and result |
| --- | --- |
| `GET /api/snapshot` | Cached GitHub projections, `flow` schema 1, usage, component counts, serving revisions, relay and resource links. |
| `GET /api/run-phases?run=ID:ATTEMPT` | Focus jobs for up to five observed workflow attempts; repeat `run` per attempt. |
| `GET /api/observe?source=metrics&window=15m` | Application rate, errors and latency. Use `source=factory` for dashboard and relay. Both accept `15m`, `1h` or `24h`. |
| `GET /api/learn` | Recent verified finding references, collection and learner runs. |

Flow and Age group the same issue records. Focus pages them locally. GitHub
issue/PR/check reads follow continuation up to ten pages of 100 under a shared
snapshot budget. A missing link, partial source or stale checkpoint must never
create an approval or a deployment. Check the GitHub source, permissions and
collector checkpoint before interpreting an empty queue. Unconfigured preview
has no durable ages or cycles. [Azure activation](AZURE.md#factory-lineage-cutover)
is a separate operator step.

To refresh the three guide screenshots from the repository root, use
`npm run --prefix src/app/frontend capture:ux -- --dashboard-docs` with
the frontend dependencies and pinned Chromium installed. This local mode
uses synthetic data at 1440×900, writes only the guide PNGs and leaves the
reference concepts and the CI artifact manifest alone.

### Dashboard retirement inventory

| Removed or replaced | Current owner |
| --- | --- |
| Seven-stage navigation, duplicate draft lists, title matching, old selectors, placeholder cycle and publication counts | `lineage.py` and the three views; component events alone supply deployments. |
| `/api/runs` and `/api/publication-runs`, their caches and paging controls | Activity and Deployments link to GitHub history; Focus loads observed jobs only. Retired routes return 404. |
| `trace_id`, log/trace proxy, workspace ID input and dashboard log-reader declaration | Metrics-only Observe; follow resource links to Azure. Unsupported selectors return 400. Validation keeps its own log access. |
| Per-refresh agent artifact totals when tracking is active | Collected usage; bounded direct read remains for unconfigured preview. |
| Old screenshots and fixture-specific stage tests | Synthetic integrated captures, issue-based tests and unchanged protected security assertions. |

Relay, deployment and smoke checks still use all original Azure Tables.
There is no HUD-owned PostgreSQL schema. See the [operator checklist](AZURE.md#factory-lineage-cutover)
before removing any live grant or resource.

## Local container deployment

The image launcher supports the local app and PostgreSQL only. For cloud
deployment use the [Azure runbook](AZURE.md); for dashboard preview use the
loopback command above.

The [image publication workflow](../.github/workflows/publish-images.yml)
runs on pushes to `main` and manual dispatch from `main`. It waits up to 30
minutes for the latest push runs of Backend CI, Frontend CI and Dashboard CI
to pass for that exact commit, then builds and pushes the four app and factory
images. Immediately before publishing the release, it checks CI again. It
publishes a versioned OCI release artifact containing the source SHA and all
four image digests only after every image push succeeds. After pushing it,
publication waits up to five minutes for GHCR to resolve the tag to the exact
pushed manifest digest. Release readers also accept the exact app-and-dashboard
three-image set for the planned relay retirement, while retaining support for
four-image releases. A failed run can leave images or an artifact in GHCR; do
not treat them as a completed release.
Rerun the original publication workflow run if CI was rerun after the wait
expired; manual dispatch from `main` instead targets the then-current head.
Publication itself is not deployment. A separate main-only
[component workflow](../.github/workflows/deploy-azure.yml) consumes its verified
per-attempt manifest receipt, stages changed Azure revisions and checks actual
serving provenance. Automatic deployment is enabled per component through
GitHub environment variables after acceptance; see the
[Azure runbook](AZURE.md#acceptance-activation-and-webhook-cutover). The local
launcher retains its existing public release-reader behavior.

The experimental unattended-delivery report and controller are retired.
Publication and deployment still have their independent release and lineage
checks; a PR's merged state alone is not proof of deployment.

The installed factory automation App's probe uses the main-restricted
`aw-test-dev-otel` environment, with `FACTORY_AUTOMATION_APP_CLIENT_ID` and
the `FACTORY_AUTOMATION_APP_PRIVATE_KEY` environment secret. Run
`gh workflow run factory-app-preflight.yml --ref main` and inspect the run.
This main-only preflight requests a repository-scoped App token, verifies the
pinned App and bot identities and configured permissions, and makes no
repository writes. It does not prove signed publication, event delivery,
branch protections, or merge behavior; those remain separate live gates.

The manual `factory-app-publication-probe.yml` workflow can create one
temporary, App-authored draft PR per run attempt from `main`. It verifies the
App and a signed, expected-head commit before opening the PR. Do not merge the
probe PR. Inspect its CI and review events, then close it and delete its
`factory/app-probe-<run>-<attempt>` branch only with a conditional ref deletion
against the verified probe head. Failed runs can leave a branch or PR for
inspection; they never delete one automatically. The probe does not test the
worker's protected branch rules or merging and does not enable unattended
automation.

The manual `factory-app-review-probe.yml` workflow requests a Copilot review
for an open App-authored draft probe PR, using its PR number and exact head
SHA. Its `app` requester was ineligible in the live test. The separate
`maintainer` requester needs a finite-lived fine-grained token owned by `jplane`,
restricted to this repository with Pull requests: write. Store it as
`FACTORY_COPILOT_REVIEW_TOKEN` in the dedicated
`factory-copilot-review-requester` environment, explicitly restricted to
`main`; do not share that environment with agent jobs. The job runs only when
both its dispatcher and rerunner are the designated maintainer. A repository
administrator must verify token scope when creating or rotating it; the probe
checks its format and owner, not its complete grants. The token can act as that
maintainer within its grants and must never be exposed to an agent. Rotate it
before expiry and pause the requester if its owner loses eligibility.

Head checks before and after the API request are best-effort: the request itself
does not pin a commit. A pending request is not proof of completed review; a
completed review must independently match the expected `commit_id`. Inspect
the result before retrying because an uncertain response may have created a
request. This manual probe neither exposes review text to an agent nor enables
automation.

After the review finishes, inspect its recorded commit independently, replacing
`PR_NUMBER` below with the probe PR number:

```bash
gh api --paginate repos/jplane/aw-test/pulls/PR_NUMBER/reviews \
  --jq '.[] | select(.user.login == "copilot-pull-request-reviewer[bot]") | {state, commit_id, submitted_at, html_url}'
```

For a maintainer-token live test, use a fresh probe PR with no prior Copilot
request or review, require the workflow to report `requested`, not
`already_pending`, and record the successful request step's completion time
from the Actions run. Compare `commit_id` with the expected SHA, require
`submitted_at` to be strictly later than that completion time, and inspect the
submitted review. A review at or before that cutoff is inconclusive, even if it
was actually requested by this run. Request acceptance, a mismatched or failed
review, and a preexisting request are not evidence of coverage from this test.
Requested-reviewer and review lists can omit a pending request, so missing
entries alone do not prove there was no earlier request. A matching timestamp
and commit cannot establish atomic request-to-review attribution; conflicting
or uncertain evidence is inconclusive. This manual check is not an automated
merge authorization.

The repository's Copilot approval setting may allow bot approvals to satisfy
merge requirements. Do not enable it for this design until its exact behavior
is verified and the existing human-review policy remains protected.

Automatic review of an actual factory-created PR has not yet been verified.
Retain the probe identities and credentials until a separate post-merge test
establishes which publication and review-request mechanism is needed.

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
```

The launcher fetches the public release artifact, validates its contents, and
pulls each image by digest. It validates app configuration before pulling or
running migrations. By default it resolves the checkout's full commit SHA;
only committed, published content is included. To select a release, set
`RELEASE_REF` to its full source SHA or its OCI manifest digest:

```sh
RELEASE_REF=sha256:<manifest-digest> sh scripts/deploy-local.sh app
```

The publication run's job summary shows the manifest digest. A source-SHA
tag can be overwritten by a rebuild; save and use the manifest digest for a
repeatable deployment. The launcher prints the resolved digest and warns
about tracked local changes. If a SHA has not been published or the release
package is not public, the launcher stops before changing containers. The
published images currently target the GitHub-hosted Linux runner architecture.
Only app images are pulled/exported to Compose; the four-image release schema
is unchanged. The app is at `http://localhost:5173`. Container ports are published
only on loopback, with no external relay-status network requirement.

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
stops the app and database without deleting volumes. The Azure relay has a
separate lifecycle; local app/preview operations cannot stop it.

The retired `factory`, `all` and `--relay` launcher arguments are rejected.
Existing local volumes, `.factory-relay`, private launchers and tunnel records
are intentionally left untouched. Follow the
[scoped retirement guidance](AZURE.md#retired-local-infrastructure) before
manually stopping old processes or removing named local resources.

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

### Automated UX screenshot evidence

The `UX Screenshot Capture` workflow captures synthetic Projects and factory
dashboard views for same-repository pull requests targeting `main` when files
under `src/app/frontend/`, `src/factory/dashboard/`, or
`src/app/backend/app/projects/` change. Add the `factory:ux` label to opt in
changes outside those paths. Playwright runs in a separate, read-only Actions
workflow with local fixtures and no application or cloud credentials.

The trusted `UX Screenshot Publish` workflow waits for capture to finish and
reclassifies the current PR before starting GH-AW, so unrelated PRs do not incur
an agent run. Its GH-AW publisher validates the capture run, PR association,
current head/base/merge revisions, screenshot names, sizes and hashes before
publishing through the `create-pull-request-artifact` safe output. The PR
Artifact appears in the PR's **Artifacts** tab, not inline in the conversation.
The report links to screenshots in the Actions artifact, retained for seven
days. Preview images are not attached: the current GH-AW compiler does not
grant the safe-output job the `contents: write` permission required by GitHub's
attachment upload. Capture still produces color-reduced thumbnails, starting
at 320 pixels wide and shrinking toward the attachment budget, for a future
restoration of previews. This evidence is not a check, review, approval or merge decision.
The publisher uses the existing `COPILOT_GITHUB_TOKEN` Actions secret; GH-AW's
compiled setup and safe-output jobs receive their required permissions while
the agent job remains read-only.

Enable GitHub's [Pull Request Artifacts public preview](https://docs.github.com/en/pull-requests/reference/pull-request-artifacts)
for reviewer accounts. On public repositories, the Actions event policy must
also allow `workflow_run` for the trusted
`.github/workflows/ux-screenshot-publish.yml` consumer. The linked-artifact
fallback must be exercised on a separate PR after this change is merged.

Separate GitHub Actions workflows run on pushes to `main` and on pull requests. The backend
workflow provisions its own PostgreSQL service; neither workflow needs Entra
credentials or deploys anything.

Dashboard and factory-policy CI additionally run the dashboard Python/Node
suites and factory scope, review, UX-screenshot selection and artifact-provenance
regressions. Locally:

```sh
uv sync --project src/factory --locked
uv run --project src/factory --locked python -m unittest discover -s src/factory/dashboard -p 'test_*.py'
uv run --project src/factory --locked python -m unittest discover -s src/factory/relay
uv run --project src/factory --locked python -m unittest discover -s scripts -p 'test_*.py'
node --test src/factory/dashboard/test_*.cjs
python3 -m unittest discover -s .github/aw
node --test .github/aw/test_factory_review.cjs
node --test .github/aw/test_factory_validation.cjs
node --test .github/aw/test_standard_*.cjs
node --test .github/aw/test_ux_screenshot_scope.cjs .github/aw/test_ux_artifact_validation.cjs
```

The coding worker can propose non-security changes to selected mixed app files;
the [worker scope guide](factory/worker-scope.md) describes protected
responsibilities and optional approvals. If policy blocks
a task, the worker reports an incomplete run and requests an issue comment with
the blocked path and maintainer handoff. Comments depend on successful threat
detection and the unchanged-issue recheck; an early failure may only have a run
diagnostic.

Dashboard CI covers native Azure query schemas, safe projection, timeouts,
partial failures, preview isolation and request security without cloud
credentials. Backend CI retains telemetry sanitization and unavailable-exporter
regressions. The obsolete local-store smoke is removed, not presented as Azure
fault-injection evidence. Manual/periodic cloud smoke checks actual serving
receipts, auth, heartbeat and correlated native application signals; see the
[Azure verification record](AZURE.md#verification-record) and POC deferrals.

Dashboard CI also lint/format-checks cloud control modules and compiles every
`infra/azure/*.bicep` without cloud credentials. Its
[file selectors](../.github/workflows/dashboard-ci.yml) are the canonical Ruff
scope. The [Azure runbook](AZURE.md) separates deterministic PR tests from
isolated operator Table/native contracts and the read-only post-deployment
smoke workflow. Never point tests at the live app database or active relay
delivery partition. Existing backend/frontend coverage floors are unchanged.

The [worker scope guide](factory/worker-scope.md) defines the worker's allowed
paths and maintainer-only responsibilities. `factory-validation` is the
required App-bound manifest guard; `factory-review` is no longer required.
Approvals are optional and maintainers merge manually. The App credential is
still required by validation; the old review workflow and relay remain until
their separate cleanup. The validation check is commit-bound, not a reliable
PR-specific enforcement boundary.
Public repositories require an Actions event policy allowing
`pull_request_target` and `workflow_dispatch` for each trusted gate workflow.
Permit `workflow_run` separately for the trusted
`.github/workflows/deploy-azure.yml` and `azure-smoke.yml` consumers, not for
arbitrary workflows. Otherwise GitHub can block an event before any job starts.
Keep main-only environments and producer validation unchanged. See the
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
