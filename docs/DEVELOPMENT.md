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

## Security visibility rollout

Stages 2 and 3 combine informational CodeQL with dependency-graph visibility,
Dependabot alerts and manual triage. This guide prepares that rollout; it does
not establish that repository settings are enabled or analysis has succeeded.
After reviewed publication to `main`, a maintainer activates the individual
repository controls and records live evidence in the
[evolution diary](agentic-evolution-diary.md). Do not use account-wide enablement
or an "enable all" control.

Existing required checks and manual merges remain unchanged. Keep Dependabot
security-update PRs disabled until proxy-compatible remediation is verified
separately. No new required security check, automatic fix application,
auto-merge, agent assignment or dependency upgrade is part of this rollout.
Secret scanning and push protection remain unchanged; secret-protection
operations and a dependency-review workflow are later stages.

### Informational CodeQL

Use the repository's
[CodeQL default setup](https://docs.github.com/en/code-security/how-tos/find-and-fix-code-vulnerabilities/configure-code-scanning/configure-code-scanning)
with Python, JavaScript/TypeScript and Actions selected where supported,
the default query suite and standard hosted runners. Default setup needs no
maintained CodeQL workflow file. Do not make its checks required for merge or
silently replace it with advanced setup; justify any necessary coverage change
through separate review.

Inspect the initial hosted analysis for every selected language and its source
revision. Verify coverage of app and factory Python, repository scripts,
frontend JavaScript/TypeScript and supported Actions files rather than assuming
that language detection covers the monorepo. A configured state, a successful
wrapper job or no alerts does not prove that every language analysis succeeded.
Record failures and unsupported assets explicitly. This is not scanning
coverage for GH-AW Markdown prompts, Bicep, container/OS packages or secrets.

[Default setup triggers](https://docs.github.com/en/code-security/concepts/code-scanning/setup-types)
include pushes and same-repository PRs targeting default/protected branches;
fork PRs are excluded. Its weekly schedule starts only after qualifying
post-enablement push/PR activity, not the initial configuration scan. Verify
ordinary PR and scheduled behavior when available, or record it as pending.
Do not create vulnerable changes or weaken trust boundaries to demonstrate
coverage.

Maintainers, initially the repository owner, review Code scanning alerts and
prioritize confirmed exposure and impact. Triage findings before proposing
separate remediation PRs; do not automatically assign agents or apply fixes.
If analysis needs pausing, change CodeQL independently and document the reason.
Do not weaken required CI or disable unrelated dependency visibility to quiet
analysis errors.

## Security remediation through the factory

Stage 3A connects CodeQL and Dependabot to regular issues without making
GitHub Security public. The lineage collector counts open alerts that still
have no open, mapped security issue after 24 hours. The HUD displays one
**Needs attention** entry linking to GitHub Security; it has no alert token.
Counts expire after 12 hours to tolerate observed GitHub schedule gaps; a
trusted manual dispatch can refresh them sooner.
Use `status:security` for the issue view. A linked issue remains in
**Finalize** after deployment while verification is pending.

The feature is off by default. The trusted lineage identity has data access
to `factorysecurity`; the dashboard identity must have none. In the approved
lineage and security-writer environments configure repository-scoped, expiring Dependabot-alert
read access as `FACTORY_DEPENDABOT_READ_TOKEN` if the Actions token cannot
read that endpoint. Use only that permission (no issue writes or other alert
permissions). Verify CodeQL and Dependabot read access on `main` before
enabling writes. Never put restricted payloads or credentials in issues,
PRs, repository commits, logs or Actions artifacts.

Authorized maintainers manage these records in the private Azure Table:

| Partition | Row key | JSON `payload` |
| --- | --- | --- |
| `rules` | Random, opaque 32-character lowercase hex key | `source`, `template`, `match`. CodeQL matches exact rule ID and file path; Dependabot matches exact ecosystem, manifest path, package and first patched version. Approve a rule only when all matches share a fix and the template is safe to publish. |
| `groups` | Opaque key; discovered groups use the rule's key | `alerts` as `[source, number]` pairs, `template`, optional `issue` for existing work, `pulls` as PR number strings mapped to reviewed head SHAs, for PRs not linked automatically. The collector marks discovered groups `rule_generated: true`; the writer requires that rule and its exact alert match to remain current. To opt a manual group into publication set `publish: true`; dependency templates also require `package`, `version` and, for Python, `project`. |
| `control` | `preview` | Collector-owned decisions for review: issues it would create or close. |

Supported templates are `frontend-npm` (frontend npm lockfile), `python`
(backend or factory uv lockfile) and `maintainer-hardening` (no public alert
details; the maintainer uses the private fix specification). Unknown or
uncertain findings stay in GitHub Security and contribute to the HUD count.
Don't reuse a closed group's key for a different remediation. To resume
unresolved work, reconcile the previous mapping privately before creating a
new group. The collector never retries an ambiguous create blindly; it looks
for the exact opaque marker on a GitHub Actions bot issue. If none exists,
an operator must reconcile the reservation before retrying. Use conditional
table updates for operator edits.

1. After approved Azure rollout, set repository variable
   `FACTORY_SECURITY_COLLECT=true`, keep `FACTORY_SECURITY_PUBLISH` and
   `FACTORY_SECURITY_CLOSE` unset, and run **Factory lineage** from `main`.
   Verify both alert reads, private preview, HUD count and table isolation.
2. Ensure the repository has a `security` label. After preview review set
   `FACTORY_SECURITY_PUBLISH=true` for bounded daily or manual issue creation.
   The writer stops if `main` no longer matches its workflow revision before
   reserving issue creation or closure.
   Maintainers still control `factory:ready`, protected changes and merges.
   The required integrity check rejects closing references in reviewed PRs.
   Do not add closing references after validation or in the final merge
   message. If links or issue labels change, refresh the integrity check
   before merging: a GitHub check is attached to the commit, not the labels
   or the final message entered at merge.
   Generated issues tell contributors to write `Related to #N` instead.
   A same-repository PR to `main` whose author has the maintain or admin role
   and whose description says `Related to #N` is bound to issue N at its
   current head by the collector and the closure writer. Use that phrase
   only in a PR that is part of the fix: every bound PR must merge before the
   alert is fixed, so an unrelated one blocks closure until its description
   is edited. An open PR blocks closure; a closed, unmerged PR is ignored. A reviewed private `pulls` entry
   for the same PR takes precedence, and closure stores discovered bindings
   with its attempt. Factory worker PRs link through admission receipts. Other
   PRs still need a private `pulls` binding. Discovery runs only for open
   `security` issues and repeats, uncached, just before closure; a new or
   moved link aborts that closure. Discovery fails closed: a read error or
   more than 10 cross-referencing PRs marks security data unavailable and
   skips closure.
3. Verify a real fix from each source with closure off. CodeQL requires a
   successful analysis on `main` for the alert's category and analysis key,
   created at or after both the alert's fix and the last bound merge, at a
   commit that contains every bound merge. The verifier checks analyses
   newest first and uses the first that also meets the serving or current
   `main` requirement below, so no `serving_evidence` is needed when an
   analysis exists at the serving revision. GitHub
   keeps the last commit where the alert was seen in its instance, so that
   commit is not the evidence.
   Dependabot does not supply a revision-bound graph receipt: after confirming
   the refreshed dependency inventory, add private `dependency_evidence` to
   the group keyed by alert number, with `sha` and ISO `observed_at`. GitHub
   must still report the alert fixed. For each affected component, use alert
   evidence for the exact serving revision. If the scan or graph receipt is
   for a different commit, a maintainer must independently verify the actual
   serving revision and record private `serving_evidence` keyed by component
   (`app` or `dashboard`), with `sha`, ISO `observed_at`, and the verified
   `alerts` as `[source, number]` pairs. The observation must be at least as
   recent as each mapped alert's current fix. If no deployment applies,
   alert evidence must match the current `main` revision. Ancestry alone
   is insufficient in either case.
   Only after both pilots pass review, set `FACTORY_SECURITY_CLOSE=true`.
   The writer requires a stable, complete lineage checkpoint and records a
   deployment claim for each affected component through the final check and
   issue update. The separately federated `security-writer` identity has
   table-scoped write access for the claims, not Azure deployment privileges;
   the ordinary collector remains read-only on deployment tables.
   A deployment waits up to two minutes for a security closure claim.
   If interrupted, wait for the writer to stop before using the deployment
   claim recovery runbook. A recovered claim is not proof of serving state:
   closure waits for a successful rollout or verified no-op to clear
   `last_error`. Settled bindings stop replaying after 30 days;
   a reopened issue needs reviewed current bindings before rearming.
   After the final reads pass, the writer conditionally records `close_attempt`
   and sends the write without another read between them. It records `closed_at`
   after confirmation.
   Reopening does not rearm it. To rearm, review current evidence and clear
   both fields in a conditional private-table update. An unconfirmed attempt
   requires operator reconciliation before rearming. Dismissals, missing
   proof and rollback never count as fixes.

To stop writes, unset publication and closure and cancel any in-flight
writer run. Leave collection enabled for HUD visibility, or unset it as
well to remove the projection and its private PR links on the next successful
lineage run. When collection is enabled, a successful binding read also
removes saved links that no longer match. Preserve the private mappings
for reconciliation. This rollout does not change required checks,
package feeds, alert settings or Dependabot security-update PRs.

## Dependency maintenance

The [Dependabot configuration](../.github/dependabot.yml) proposes weekly
version updates for GitHub Actions and the three Dockerfiles only. Frontend npm
and both Python/uv projects are deferred pending supported proxy access.
Minor/patch updates are grouped per entry; major updates remain separate.
Each of the four entries allows five open version PRs, not five globally.
Security-fix PRs, if separately enabled, are independent of this weekly schedule
and version-PR limit; GitHub applies its own separate security-PR limit.
Auto-merge is not enabled. Existing required checks, independent validation
and manual maintainer merge decisions remain unchanged.

Backend and dashboard Docker updates keep Python within the supported 3.13
series, matching both projects' `requires-python` declarations. Their update
entries ignore Python versions below 3.13 or at/above 3.14; uv image updates
remain eligible independently. A wider Python upgrade requires a deliberate
project/lockfile migration, runtime validation, and review of these bounds.
Minor-version grouping alone does not establish runtime compatibility.

Dashboard container CI also runs the built image as its default non-root user,
verifies Python 3.13 and the uvicorn/dashboard imports, and checks that its
default command serves `/health/live`. A successful image build alone does not
prove that its installed interpreter is accessible to the runtime user.

Dependabot-triggered workflows can have restricted token and secret access
([event restrictions](https://docs.github.com/en/code-security/reference/supply-chain-security/dependabot-on-actions)).
If **Factory PR Integrity Gate** cannot access its App key or does not publish
the required `factory-pr-integrity-gate` check for a Dependabot PR, a maintainer must
start a fresh dispatch from trusted `main`:

```sh
gh workflow run factory-pr-integrity-gate.yml --repo jplane/aw-test --ref main \
  -f pull_request_number=PR_NUMBER
```

Replace `PR_NUMBER` with the PR number and verify that the check succeeds on
the current head. Repeat after each head update if automatic publication is
unavailable; rerunning the restricted Dependabot-triggered run does not change
its secret access. Do not copy the App key into Dependabot secrets, weaken the
required check, or execute PR code in a privileged context.

Maintainers, initially the repository owner, consume alerts in the repository's
**Security and quality > Dependabot alerts** view. Configure personal security
notifications in GitHub's notification settings. Review the initial backlog
explicitly: enabling alerts does not send notifications for every existing
vulnerable dependency. For each alert, review the advisory, affected manifest,
severity, dependency relationship and available fixed versions. Prioritize
confirmed exposure and impact; a severity score alone does not establish
reachability. Security-update PRs remain disabled in this rollout. After triage,
propose manual dependency and lockfile fixes in separate PRs, run the relevant
checks in this guide, and merge manually. GitHub closes an alert when it detects
the vulnerable dependency has been fixed. Track no-fix alerts and update-job
failures; dismiss only with a recorded reason. Never put secret values or
private alert payloads in public issues.

Alerts, security updates, and version updates have separate controls.
After reviewed publication, enable only the individual repository
[dependency-graph](https://docs.github.com/en/code-security/how-tos/secure-your-supply-chain/secure-your-dependencies/enable-dependency-graph)
and [Dependabot alerts](https://docs.github.com/en/code-security/how-tos/secure-your-supply-chain/secure-your-dependencies/configure-dependabot-alerts)
controls under **Settings > Advanced Security**, or their documented API
equivalents. Keep **Dependabot security updates** disabled and read back that
state before and after activation. Omitting npm/uv version-update entries is
not a security-update blocklist: enabling security updates can immediately
propose fixes for patchable alerts, including ecosystems without version-update
entries. Scheduled version updates instead require default-branch configuration.
Neither configuration in a branch nor an enabled alert setting proves usable
inventory. Graph generation is asynchronous; inspect actual manifests and
**Insights > Dependency graph > Dependabot** processing jobs before claiming
coverage.

Local development and CI retain the configured `packagefeedproxy.microsoft.io`
feeds and existing lockfiles. Post-merge validation of
[PR #183](https://github.com/jplane/aw-test/pull/183) confirmed that
[GitHub's hosted validator rejects the anonymous npm registry](https://github.com/jplane/aw-test/runs/163303857685),
preventing update jobs from registering despite passing local schema checks.
This matches
[dependabot/dependabot-core#15149](https://github.com/dependabot/dependabot-core/issues/15149).
The npm/uv update entries and both registry declarations are removed together
so the Actions/Docker rollout can proceed without changing application feeds.

Before restoring npm/uv updates, establish supported proxy metadata and artifact
access and verify hosted acceptance of both npm and Python entries:
[GitHub's egress guidance](https://docs.github.com/en/code-security/how-tos/secure-your-supply-chain/manage-your-dependency-security/resolve-a-blocked-host)
requires a referenced registry declaration to allow a non-default host; `.npmrc`
or a uv index alone does not grant network access. SchemaStore validation and
local HTTP success are insufficient. Resolve the incompatibility through a
reviewed, supported configuration or GitHub support, not dummy credentials,
an unreviewed feed switch, a broader token, or removal of the network declaration
alone. Review lockfile URLs and consistency in proposed updates.

Coverage has important boundaries:

- npm and both uv projects have no scheduled version-update entries in this
  stage. Independently inspect graph manifests, versions and available SBOM
  data for `src/app/frontend/package-lock.json`, the backend
  `pyproject.toml`/`uv.lock` and the factory `pyproject.toml`/`uv.lock`.
  Dependency graph and advisory coverage remain unverified until observed;
  updater support alone does not establish either. Verify direct, transitive,
  and development dependencies where observable. Zero manifests, an unavailable
  SBOM, unsupported lockfiles or failed processing are gaps, not evidence of
  no vulnerabilities. Do not silently add dependency-submission workflows,
  credentials, registry overrides or updater entries to fill them.
- Docker updates maintain Dockerfile base-image references. They are not
  Dependabot security updates or image/OS-package vulnerability scans. The
  PostgreSQL references in Compose and Backend CI are outside these Dockerfile
  entries. Publication and any enabled deployment follow manual PR merge.
- Scheduled Actions updates exclude generated GH-AW `*.lock.yml` workflows.
  Update their Markdown sources and recompile with the approved GH-AW version
  as maintainer work. The exclusion is for version updates, not a guarantee
  about security-update PRs: never merge generated-lock-only changes.
  Preserve SHA pins in ordinary workflow updates. Dependabot alerts do not
  provide advisory coverage for SHA-pinned Actions, even though version updates
  can update those references.

To pause version PRs, set the relevant entry's `open-pull-requests-limit` to
zero through review. Disable **Dependabot security updates** separately to
pause security PRs; keep alerts enabled for visibility. Existing PRs and merged
changes require separate handling. Disabling **Dependabot alerts** or the
dependency graph is a separate rollback decision with consequences for
dependent features; restore only a known prior state.

See [alert behavior](https://docs.github.com/en/code-security/concepts/supply-chain-security/dependabot-alerts),
[security updates](https://docs.github.com/en/code-security/concepts/supply-chain-security/dependabot-security-updates),
and [ecosystem support](https://docs.github.com/en/code-security/reference/supply-chain-security/supported-ecosystems-and-repositories).
Track rollout evidence and gaps in [#43](https://github.com/jplane/aw-test/issues/43).
The organization-level assessments in [#53](https://github.com/jplane/aw-test/issues/53)
are not prerequisites for this personally owned repository.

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
and [acceptance gate](AZURE.md#acceptance-and-activation).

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
| `GET /api/snapshot` | Cached GitHub projections, `flow` schema 1, usage, component counts, serving revisions and resource links. |
| `GET /api/run-phases?run=ID:ATTEMPT` | Focus jobs for up to five observed workflow attempts; repeat `run` per attempt. |
| `GET /api/observe?source=metrics&window=15m` | Application rate, errors and latency. Use `source=factory` for dashboard metrics. Both accept `15m`, `1h` or `24h`. |
| `GET /api/learn` | Recent verified finding references, collection and learner runs. |

Flow and Age group the same issue records. Focus pages them locally. GitHub
issue/PR/check reads follow continuation up to ten pages of 100 under a shared
snapshot budget. A missing link, partial source or stale checkpoint must never
create an approval or a deployment. Check the GitHub source, permissions and
collector checkpoint before interpreting an empty queue. Unconfigured preview
has no durable ages or cycles. [Azure activation](AZURE.md#factory-lineage-cutover)
is a separate operator step.

The lineage collector scans run history in seven-day windows, subdividing any
window above GitHub's 1,000-result limit into nonoverlapping, whole-second
ranges. Each range is fully paginated before its runs are processed, including
when the reported count grows between pages. The existing 30-day retry
lookback and refresh of unfinished attempts are retained.

Subdivision shares a budget of 100 run-list requests per pass and the existing
eight-minute collector deadline. An overfull single second, exhausted budget
or unavailable source fails the pass without advancing its checkpoint.
Previously saved evidence remains available for recovery, but the HUD can
become stale. Do not remove the completeness guard or reset the checkpoint to
clear a failure. After a reviewed fix reaches trusted `main`, verify successful
collection and subsequent checkpoint advancement.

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

Deployment and lineage checks use their dedicated Azure Tables.
There is no HUD-owned PostgreSQL schema. See the [operator checklist](AZURE.md#factory-lineage-cutover)
before removing any live grant or resource.

## Local container deployment

The image launcher supports the local app and PostgreSQL only. For cloud
deployment use the [Azure runbook](AZURE.md); for dashboard preview use the
loopback command above.

The [image publication workflow](../.github/workflows/publish-images.yml)
runs on pushes to `main` and manual dispatch from `main`. It waits up to 30
minutes for the latest push runs of Backend CI, Frontend CI and Dashboard CI
to pass for that exact commit, then builds and pushes the three app and dashboard
images. Immediately before publishing the release, it checks CI again. It
publishes a versioned OCI release artifact containing the source SHA and all
three image digests only after every image push succeeds. After pushing it,
publication waits up to five minutes for GHCR to resolve the tag to the exact
pushed manifest digest. Release readers retain support for historical
four-image releases. A failed run can leave images or an artifact in GHCR; do
not treat them as a completed release.
Rerun the original publication workflow run if CI was rerun after the wait
expired; manual dispatch from `main` instead targets the then-current head.
Publication itself is not deployment. A separate main-only
[component workflow](../.github/workflows/deploy-azure.yml) consumes its verified
per-attempt manifest receipt, stages changed Azure revisions and checks actual
serving provenance. Automatic deployment is enabled per component through
GitHub environment variables after acceptance; see the
[Azure runbook](AZURE.md#acceptance-and-activation). The local
launcher retains its existing public release-reader behavior.

The experimental unattended-delivery report and controller are retired.
Publication and deployment still have their independent release and lineage
checks; a PR's merged state alone is not proof of deployment.

The experimental automation App workflow and its manual preflight, publication
and review probes are retired. The current worker's publication identity and
automatic Copilot review were verified on [PR #171](https://github.com/jplane/aw-test/pull/171).
See the [worker scope guide](factory/worker-scope.md#publication-identity)
for the active credentials and operational boundaries.

The owner should confirm that `aw-test-factory-automation` (App ID 6427084)
has no other consumers, then uninstall or delete it and revoke its private keys.
The owners of the former review-requester and relay-dispatch GitHub tokens
must revoke them at their issuers; removing stored copies does not revoke them.
Do not remove the independent validation App, its key, the `factory-review`
environment, or the worker publication token.

The shared factory-data account still has a historical `deployments` table
outside the current Bicep declarations. Its contents and ownership are
unverified; preserve it until an operator has inspected its data and consumers
and decided whether it can be removed. Historical GitHub deployments and
four-image release artifacts are retained as evidence. Package inventory was
not available to the cleanup credential; an owner can inspect it in GitHub
package settings without deleting artifacts needed for historical releases.

The three image packages and `aw-test-release` are intended to be **public**.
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
Only app images are pulled/exported to Compose; historical four-image releases
remain readable. The app is at `http://localhost:5173`. Container ports are published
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
stops the app and database without deleting volumes.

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
uv run --project src/factory --locked python -m unittest discover -s scripts -p 'test_*.py'
node --test src/factory/dashboard/test_*.cjs
python3 -m unittest discover -s .github/aw
node --test .github/aw/test_factory_pr_integrity_gate.cjs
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
smoke workflow. Never point tests at the live app database or active state
tables. Existing backend/frontend coverage floors are unchanged.

The [worker scope guide](factory/worker-scope.md) defines the worker's allowed
paths and maintainer-only responsibilities. `factory-pr-integrity-gate` is the
required App-bound manifest guard; `factory-review` is no longer required.
Approvals are optional and maintainers merge manually. The App credential is
still required by validation; retain the `factory-review` environment as well.
The validation check is commit-bound, not a reliable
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
