# Azure development environment

The target is Azure Container Apps, private PostgreSQL and native Azure Monitor
OTLP, with **GHCR as the only registry**. The Learn workflow and its activation
variable are enabled; live finding publication remains a separate verification.

**POC cutover status:** the application, private database, dashboard and
internal Collector are deployed in `centralus`. Application sign-in, CRUD,
persistence, database privilege separation, frontend readiness and hosted
Observe have passed. The former review relay was retired after the
independent validation check replaced the required review gate.
See the acceptance evidence and explicitly deferred hardening below.
Automatic component deployment and periodic validation were enabled after
retirement and live smoke; their current state is controlled by the GitHub
environment variables described below. Local factory hosting, SQLite relay and
observability stores/adapters are removed; local app/PostgreSQL and the
explicitly cloud-disabled loopback dashboard preview remain supported.

## Boundaries and authority

| Lifecycle | Resources | Changes independently of |
| --- | --- | --- |
| Platform | VNet, delegated subnets, private DNS, Container Apps environment, identities, Key Vault, Monitor resources, Collector | Application and factory releases |
| Application data | PostgreSQL server, database, Entra roles, seven-day backups | Application revisions |
| Application release | Backend/frontend revisions and migration Job | Dashboard and database resource lifecycle |
| Dashboard | Tenant-authenticated dashboard revision | Application revisions |
| Factory state | Lineage and app/dashboard deployment-state tables | All container revisions |

These are separate resource groups under the `aw-test-dev` prefix. A component
deployment never reapplies the platform or data templates. Infrastructure
deployment is an explicit maintainer operation, not a component deployment job.
There is no ACR, registry mirror or image-pull identity.

The API uses a managed identity with application DML, not schema ownership.
Only the separate migration identity owns the application schema. Runtime
access to Alembic metadata is revoked after each migration. The administrative
bootstrap identity runs only in an explicit in-network Job; it is not assignable
by the application deployer. Database access uses a fresh Entra token for each
new physical SQLAlchemy connection and verifies the TLS server hostname.
The backend image sets `SSL_CERT_FILE` to Debian's system CA bundle so the
bundled libpq/OpenSSL can load trusted roots with `sslrootcert=system`.
Python's own default trust paths do not configure libpq's separate OpenSSL
build. The container contract checks that libpq actually loads certificate
authorities; do not replace full verification with `require` or disable TLS.

Dashboard credentials have GitHub read access only and are separate from the
independent validation App credential.
Storage shared-key authentication and PostgreSQL password/public access are
disabled. Storage, Key Vault and Monitor have authenticated public service
endpoints; the database and Collector are private to the application network.

## Initial operator setup

Use Azure CLI, Bicep, `gh`, Docker and the locked Python 3.13 environments.
Python and npm dependencies use the feeds in [DEVELOPMENT.md](DEVELOPMENT.md).
The operator needs resource/RBAC administration, Entra registration rights and
repository environment/webhook administration. Tenant consent may require an
administrator. Component deployers do not receive those administrative rights.

Select the exact subscription and tenant before provisioning. The initial
development subscription is `1c14d8e4-f039-4d5c-8953-74f52c46ec09`, tenant
`34228754-5bf2-4b90-ba44-b6b4e3ac98d5`. PostgreSQL provisioning was rejected in
`eastus2`, `eastus` and `westus2` for this subscription; `centralus` worked.
Recheck regional service availability before selecting another environment.

```sh
az login --tenant 34228754-5bf2-4b90-ba44-b6b4e3ac98d5 --use-device-code
az account set --subscription 1c14d8e4-f039-4d5c-8953-74f52c46ec09
az account show --query '{subscription:id,tenant:tenantId}' -o json
uv sync --project src/factory --locked
```

For a new environment, compile every `infra/azure/*.bicep`, then run
`az deployment sub validate` and `az deployment sub what-if` against
`infra/azure/main.bicep`, with `--location centralus` and
`--parameters location=centralus prefix=aw-test-dev`. Review replacement/deletion
effects before running the corresponding `az deployment sub create`.
Use incremental deployments; do not use complete mode on a state group.
Keep the prefix at most 15 characters so the generated Key Vault name stays
within Azure's 24-character limit.

Save `properties.outputs.configuration.value` from the subscription deployment
as an operator-owned JSON file outside the repository, with permissions `0600`.
In each shell session, use the default path unless `AZURE_CONFIGURATION_FILE`
is already set to another file:

```sh
export AZURE_CONFIGURATION_FILE="${AZURE_CONFIGURATION_FILE:-$HOME/.config/aw-test/azure-configuration.json}"
```

The file contains resource identifiers, not credentials. Subsequent foundation
updates must merge refreshed outputs into the existing configuration, preserving
the identity helper's `entra` and `origins` fields; do not overwrite the file
with incomplete foundation-only output. Review any changed resource IDs.
The Python helpers reject a different active Azure subscription or tenant.
When using Windows Azure CLI from WSL, translate CLI file arguments with
`wslpath -w`; the Python helpers do this automatically.

Dashboard and validation identities receive **Monitoring Data Reader** on the
Azure Monitor workspace for its Prometheus-compatible metrics query API.
Monitoring Reader alone does not grant that data access. Upgrading an earlier
foundation creates new role-assignment names because an existing assignment's
role cannot be changed in place. Incremental deployment leaves the old
Monitoring Reader assignments intact. After applying the updated foundation
and verifying metric queries with both managed identities, remove only their
superseded Monitoring Reader assignments at that workspace scope; preserve
unrelated and inherited grants.

Configure the distinct API, SPA and dashboard registrations:

```sh
python3 scripts/azure_identity.py --configuration "$AZURE_CONFIGURATION_FILE" \
  --dashboard-env /private/path/to/existing-dashboard-launcher
```

The optional file is read locally; values are not printed. Alternatively
supply `FACTORY_DASHBOARD_GITHUB_TOKEN` through the process environment.
Never pass its value as a CLI argument. Missing secret
names are reported. This helper initializes absent secrets; it deliberately
does not rotate existing values.

The helper uses dedicated prefix-named registrations. Do not point it at
unrelated registrations: it sets their supported redirect and permission lists.
The SPA uses only public configuration and delegated `access_as_user`.
Review tenant consent for that permission. The dashboard uses its own
confidential registration and tenant issuer, with all intended tenant users
eligible to sign in; no assignment-only policy is installed.

Deploy `collector.bicep` separately into the platform group using the
configuration's `location`, `prefix`, `environmentId`, `identities.collector`
and `collector` ingestion outputs. Its internal URL includes `.internal.`:
`https://aw-test-dev-collector.internal.<environmentDomain>`. Application
templates use that internal URL, not a public ingestion endpoint.

Configure main-only federation after the foundation and identity setup:

```sh
python3 scripts/azure_oidc.py --configuration "$AZURE_CONFIGURATION_FILE"
```

This verifies exact `main` branch policies on the three component environments,
`aw-test-dev-validation` and, with the new foundation, `aw-test-dev-lineage`
**before** creating federation. It refuses wildcard
or tag policies and preserves existing reviewer/wait protections. The deployers
have their own resource group, required identity assignment rights and only
their own deployment-state table. The validation identity has read-only rights,
not Job, migration, bootstrap, delivery-write or deployment authority.
Public configuration is stored in environment variables. Activation variables
are initialized to `false` only if absent.

The helper reads the repository's default OIDC subject settings. When immutable
subjects are enabled, it verifies the repository/owner IDs and uses
`repo:jplane@3279259/aw-test@1497104379:environment:<environment>`, rather than the
legacy `repo:jplane/aw-test:environment:<environment>`. It rejects custom or
inconsistent subject settings before creating federation. Existing credentials
with different subjects are still rejected, not silently rewritten.

For an existing legacy installation, inspect the default subject settings with
`gh api repos/jplane/aw-test/actions/oidc/customization/sub` and confirm all
environment policies still allow only the `main` branch. Explicitly migrate
each existing `github-main-environment` credential's subject to the verified
ID-bound prefix and its own environment, keeping its issuer and audience
unchanged. Do not add a second, broader credential or disable immutable GitHub
subjects to make login succeed. Then rerun the identity setup check and manual
deployment. The setup helper does not perform this trust migration implicitly.

## Factory lineage cutover

**Separate rollout authorization required.** Publishing from `main` can
automatically deploy both components. Before a merge that could deploy,
review the exact changes, inspect `AZURE_DEPLOY_ENABLED` on each component
environment and pending publications, and record prior flags, serving revisions
and rollback receipts. Coordinate an approved hold or protected environment
gate. Do not activate the collector as a side effect of a foundation update.

1. After approval, apply the reviewed foundation change and merge refreshed
   outputs into the operator configuration. Check `infra/azure/state.bicep`:
   `factorylineage` is a dedicated Azure Table. Only the `-lineage` identity
   gets table-scoped write access for collection; it reads the app and dashboard
   deployment tables. The dashboard gets read-only access. The agent and
   application get no new rights. Verify with isolated operator fixtures,
   not live state tables. Shared keys stay disabled.
2. Run the main-only OIDC setup above. Verify `aw-test-dev-lineage` has
   `LINEAGE_ENDPOINT` and the expected Azure client, tenant and subscription
   identifiers. Leave the **repository** variable `FACTORY_LINEAGE_ENABLED`
   absent or false until the reviewed workflow and producer versions are on
   `main`. No secrets belong in variables. Inspect the updated dashboard
   environment configuration before deploying via a verified publication.
3. Verify that a changed component saves a schema-2 history event atomically
   with its serving receipt. The event carries the source SHA, publication run
   and attempt, manifest digest, revision names/images and verification time,
   never the full controller state. Legacy rows still contribute to observed
   component counts only. Rollbacks and no-ops generate no delivery events.
   After an unchanged component passes revision and public smoke checks,
   verify its separate `unchanged:` receipt and unchanged serving SHA.
4. With operator authorization, set `FACTORY_LINEAGE_ENABLED=true` and run
   [Factory lineage](../.github/workflows/factory-lineage.yml) from `main`.
   Its first successful initialization creates the `control/current` UTC
   cutover. Never reset that marker to manufacture history. Existing work
   remains visible without invented timings. The workflow reconciles after
   source workflows, on schedule and by manual dispatch. Inspect the control
   row's `checked`, `writing` and `partial` fields via a scoped reader.
5. Deploy the approved dashboard revision. Sign in as an intended tenant
   user, run the existing smoke procedure and follow a separately approved
   post-cutover issue through a real component release. Match the admission
   receipt, safe-output PR, current-head review, merge SHA, verified revision
   and first-ready time to Focus and the cycle drill-down. Reconcile totals
   against usage artifacts. Check all three health windows, direct resource
   links and Learn. Record live evidence or outstanding gaps in the diary.

**Data and recovery.** The collector uses repository read permissions and
Azure OIDC, not the worker's credentials. It reconciles changed issue events
with an overlap, GitHub closing links, worker receipts, attempts and immutable
deployment history. Run collection replays from the previous checkpoint with
overlap, covering at least the current 24-hour reporting window since cutover.
GitHub filters by original creation time, so collection also scans the
30-day rerun horizon in bounded slices and refreshes unfinished attempts by
ID. Only post-cutover attempts enter storage. An unreadable attempt leaves
the checkpoint unchanged. Replay skips saved attempts but continues looking
for missing earlier attempts within the recovery window. The merge commit
must be the release source or its ancestor. The collector reads both
`event:` (changed) and `unchanged:` (no-op) rows. The first verified outcome
for each required component settles its wait. Only changed components
contribute a deployment timestamp or increment the deployment count.

Usage and admission are independent. The collector retries unreadable
attempt-specific admission receipts even if spend was already recorded.
On a rerun, run-wide artifacts cannot identify which attempt created a PR.
After a verified admission, only a unique GitHub Actions bot PR created
during that attempt from the same repository's `factory/issue-N` branch
to `main` can supply the fallback link. Ambiguous matches remain unresolved.

Each pass rechecks previously open PRs even if they disappeared from both
GitHub listings. A confirmed move off `main` clears the active issue links
without recording a closure or deployment. If the PR returns to `main`, the
collector reads its links again. A failed lookup leaves the checkpoint in place.

The collector scans paged Table records under its own deadline, independently
of the dashboard's 5,000-row limit per partition. The HUD shows what it can
read, keeping the last 5,000 rows in key order for each partition, including
while a collector write is in progress or after a recorded gap. The read also
has an eight-second budget. If the budget cuts it off or a partition fails, the
HUD keeps the rows it read and reports that some data could not be loaded.
Reaching the row limit is not reported. Totals and cycles are best effort.
Check the `control/current` checkpoint and let subsequent passes drain old
records. If the active working set alone exceeds the limit, retain the
evidence and review capacity rather than deleting active work.

Cleanup prunes up to 100 old records per partition per pass.
Issue-linked runs, closed PRs and
delivered merges are eligible only after **every** linked issue has been
closed for 30 days, with no active worker, open PR, incomplete rollout or
delivery in that window. Unknown issue state preserves the evidence. Once no
dependent rows remain, the collector saves the first-ready timestamp and event
ID, when known, in `factorylineage`'s `anchors` partition before removing the
old issue row. Reopened issues recover their anchor by issue number. The HUD
does not scan this partition. Audit records and unlinked terminal runs age
out after 30 days. Component history is pruned separately
after seven days. A failed pass retains its checkpoint: fix access or input
errors and rerun. A gap beyond available deployment history requires operator
review. Do not convert missing evidence into a completion.

**Rollback and retirement.** Disable the lineage repository switch, let any
running collection finish, and restore the prior verified dashboard via
[component rollback](#rollback-and-interrupted-deployment-recovery) if needed.
Preserve the cutover and all evidence. Recheck scoped access and smoke before
restoring approved flags. The new HUD uses metrics-only reads. Once the old
dashboard is no longer a rollback target, verify and remove only its obsolete
direct Log Analytics Reader grant on the logs workspace. Incremental Bicep
does not remove previous grants. Keep the validation reader, metrics grants
and Azure links. Check provider inventory and access logs against the
[retirement inventory](DEVELOPMENT.md#dashboard-retirement-inventory).
`deploymentsapp`, `deploymentsdashboard` and `factorylineage` remain active
deployment, rollback and lineage state. Never delete them or shared storage
when retiring relay-only tables.

## Publication and first deployment

The existing [publisher](../.github/workflows/publish-images.yml) remains
`main`-only and requires Backend, Frontend and Dashboard CI for the exact
commit. All three image packages and `aw-test-release` must permit anonymous
public pulls. The operator does not need `write:packages`; do not broaden a
local token or add a second registry to bypass publication.

The publisher reuses unchanged image digests when the trusted source comparison
is complete. It publishes the app and dashboard image digests, verifies
registry readback, then uploads `release-receipt-<attempt>` containing the exact
manifest digest. Deployment validates the fixed repository/workflow/main event,
successful run **and attempt**, receipt and embedded source SHA before Azure
login. It pulls manifests/images by digest, never deploying from mutable image
tags. Receipts expire after 90 days; missing/expired receipts fail closed for
deployment. Optional publisher image reuse instead falls back to rebuilding
all three images when the prior release receipt is unavailable or ineligible.
Readers retain support for historical four-image releases and rollback receipts.
Older publisher runs without receipts are not eligible for this deployment
path. Archive accepted deployment receipts for longer-term reviewed recovery.

GitHub's Actions event policy must permit `workflow_run` specifically for
`.github/workflows/deploy-azure.yml` and `azure-smoke.yml`. The independent
validation gate retains its required event permissions. Do not solve startup rejection by allowing
privileged events for arbitrary workflows; retain exact producer validation,
main-only environment policies and purpose-scoped OIDC.

New workflow/runtime files must first reach reviewed `main` and its successful
publication. Do not widen OIDC to a PR, deploy unreviewed PR artifacts, merge
without authorization or claim an old image contains the new runtime.
After that publication, initialize database principals explicitly:

```sh
uv run --project src/factory --locked python scripts/azure_deploy.py bootstrap \
  --configuration "$AZURE_CONFIGURATION_FILE" --publication-run PUBLICATION_RUN_ID
```

Bootstrap uses the administrative identity, then removes its temporary Job.
Deploy each component separately, initially by manual Actions dispatch:

```sh
gh workflow run deploy-azure.yml --ref main \
  -f publication_run=PUBLICATION_RUN_ID -f component=app
gh workflow run deploy-azure.yml --ref main \
  -f publication_run=PUBLICATION_RUN_ID -f component=dashboard
```

The application runs migrations before staging. Previous traffic remains
routed until candidates pass bounded revision-health and endpoint checks;
then traffic switches and public checks plus actual routed provenance are
verified, including the exact ready candidate revision name, not just its image
and source SHA. The first dashboard deployment stays internal until mandatory
Entra ingress configuration is verified. Public health is the sole excluded dashboard
path; dashboard assets/APIs require authentication.

Each component's Table record separates `desired`, `applied`, `verified`,
`previous` and the publication watermark. ETags and an operation claim serialize
mutations. Behind/diverged releases cannot overwrite newer accepted work.
The deployment metric records verified changed non-rollback component
deployments in the existing component tables, atomically with verified state.
The dashboard identity needs Storage Table Data Reader on each component
deployment table; rerun the documented OIDC setup to apply the scoped grants.
History begins when the updated deployer first acquires each component state;
earlier activity cannot be reconstructed. Events older than seven days are
pruned in bounded batches after successful deployment operations. The
dashboard reads at most 1,000 events per component per 24-hour window and
reports unavailable access or recording coverage.
The SHA watermark also records `watermark_publication` with the producer run
ID and attempt. For the same source SHA, normal deployments are ordered by run
ID first, then attempt; superseded generations are skipped, including manually
requested normal deployments. Use an explicit recorded rollback to restore an
older generation. Unchanged releases atomically record the checked publication
and its serving SHA alongside the watermark without rewriting the serving
receipt. Changed releases save the watermark before possible
Azure mutation. Rollback preserves both watermarks. Existing same-SHA verified
and previous receipts provide a generation floor when reading legacy state.
Unchanged inputs verify the existing serving revision without restarting it
only when every traffic-selected revision name matches the stored verified
receipt. A missing receipt or different serving revision requires full staging
and verification, even when image digests and source SHA match. This restores
the requested configuration after an inspected recovery from a failed
configuration-only rollout instead of accepting the failed candidate as unchanged.
Requests rejected before mutation do not create a recovery-blocking error or
erase one left by an earlier mutation.
If the initial desired-state save fails before Azure mutation, releasing the
claim preserves the prior desired state, rollback target, watermark, rollback
hold and health error, including when the write committed but its response
was lost.
Deploy shows traffic-selected Azure revisions separately from image publication.

## Acceptance and activation

### POC acceptance and deferred hardening

The development installation is a POC, not a production-readiness claim.
Recorded live evidence includes:

- SPA sign-in and Projects CRUD, private managed-identity database access,
  runtime-versus-migration privileges and project persistence after
  [backend/frontend replacement](https://github.com/jplane/aw-test/actions/runs/51476130279).
- Dashboard tenant sign-in and hosted Observe, plus independent
  [older-release rollback](https://github.com/jplane/aw-test/actions/runs/51470302783)
  and [roll-forward](https://github.com/jplane/aw-test/actions/runs/51473608694).
- [Post-cutover read-only live smoke](https://github.com/jplane/aw-test/actions/runs/51574789204)
  verifying immutable serving receipts, ingress, fresh relay status and actual
  application span/log correlation and native request metrics.
- The former hook `727386993` changed to the Azure relay without changing its
  event, signing secret, JSON or TLS policy. GitHub's signed ping returned 200;
  a genuine owner COMMENT review from PR #99 was redelivered and durably queued
  with 202. The [protected main gate](https://github.com/jplane/aw-test/actions/runs/51574658516)
  succeeded, rereading the now-merged PR and correctly publishing no review
  check. This proved transport/refresh, not approval of an open PR. The hook,
  relay and review gate have since been removed.

The historical relay drills are no longer applicable. Cloud telemetry outage
injection and different-version application rollback remain deferred.
Deterministic failure coverage and the disposable real Azure Table contract
have passed; they are not substitutes for claiming those deferred live drills
ran. Different-version rollback can accompany suitable subsequent releases.
The former approval gate and its approval-specific drills are retired.

These deferred hardening items do not block POC acceptance. Legacy retirement
and automation activation were separate operator decisions.
The fuller validation checklist is retained below for future hardening:

1. Sign in through the SPA, perform authorized Projects CRUD and confirm
   unauthorized API rejection. Check private database connectivity, persistence
   after a revision change and runtime-versus-migration permissions.
2. Verify dashboard anonymous rejection and intended-tenant interactive sign-in.
   Generate safe application traffic and verify correlated logs/spans and
   aggregate metrics in hosted Observe, including unavailable/stale states.
   Verify metrics access through both dashboard and validation managed
   identities; an operator-credential query does not prove their permissions.
3. Prove independent app/dashboard rollouts and component rollback without
   replacing the database or lineage store.

App readiness acceptance includes full manual restaging **after** the initial
deployment. The previous frontend revision must retain 100% of public traffic
while the new candidate passes the existing `Healthy` check and its
revision-specific HTTP probe. The frontend permits scale-to-zero, and CI doubles
do not establish Azure's health reporting for a zero-replica candidate. Record
the candidate/routed revision names and verified receipt after the switch.
If the readiness wait times out, leave automation disabled and inspect the
candidate's replicas and health before reviewing a warm-up strategy or replica
minimum. Do not bypass readiness or switch traffic to an unverified candidate.
This live check passed in the
[same-image readiness drill](https://github.com/jplane/aw-test/actions/runs/51476130279).
Azure started one replica for the zero-public-traffic candidate with
`minReplicas: 0`; it became Healthy before traffic switched. The normal
controller performed its own revision-specific probes; the observer sent no
candidate HTTP requests. Images, configuration and readiness gates were
unchanged. This does not establish different-version application rollback.

Run the read-only machine gate after both components are accepted:

```sh
gh workflow run azure-smoke.yml --ref main
```

It compares serving revisions with stored verified immutable manifests, checks
ingress/auth configuration, and sends a safe
`GET /api/v1/auth-mode` with synthetic trace context. It waits boundedly for
correlated native logs/spans and the matching instance's request histogram.
It does not create Jobs, mutate projects, dispatch reviews or replace interactive
Entra acceptance.

The relay webhook, dedicated Azure resources, table-scoped grants and relay-only
tables have been removed after the retirement was merged and deployed.
Incremental Bicep does not delete removed resources. The two relay Key Vault
secrets are soft-deleted; deletion of the stored dispatch token does not revoke
the GitHub credential at its issuer. Preserve shared storage, app/dashboard
resources, and the independent validation App, its key and the
`factory-review` environment it still uses.

After acceptance and a separate explicit operator decision, automatic component
deployment and six-hour live checks were enabled. For a new installation, enable
them only after acceptance:

```sh
for component in app dashboard; do
  gh variable set AZURE_DEPLOY_ENABLED --env "aw-test-dev-$component" --body true
done
gh variable set AZURE_SMOKE_ENABLED --env aw-test-dev-validation --body true
```

Only successful trusted publication triggers automatic deployment. Manual
component operations and manual smoke remain available while automatic flags
are false. To pause automation, set the respective flags to `false`; that does
not cancel an in-flight deployment or stop existing workloads.

## Rollback and interrupted deployment recovery

Read the selected component's `previous` receipt in its deployment-state table.
The controller preserves the last verified release there before a changed
forward rollout mutates Azure, including when it later fails public smoke.
An explicit rollback keeps its requested target until verification, required
revision cleanup and the promoted receipt save succeed; only then are the new
`verified` and `previous` values adopted. Receipt/history promotion is staged
separately so a failed save is not inadvertently promoted by the final
claim/error update, including when the save committed but its response was lost.
Cleanup and receipt-save failures retain the recovery path to retry the target
after inspected claim recovery, even when traffic selects the restored release.
Full-rollout and unchanged-component success reports are printed after state
persistence and claim release; an output failure cannot turn a committed
deployment into a blocking health error.
Use its publication run and attempt, not the current source-SHA tag:

```sh
gh workflow run deploy-azure.yml --ref main \
  -f component=dashboard -f publication_run=PREVIOUS_RUN_ID \
  -f publication_attempt=PREVIOUS_ATTEMPT -f rollback=true
```

Application rollback additionally requires `-f schema_compatible=true` after
checking compatibility with the current schema. It never runs migration
downgrades. Rollback restores the recorded component configuration, affects no
other component and holds automatic reapplication of the rolled-back watermark.
A manual roll-forward or newer main release can proceed. If the component
template changed, restore/review the matching template before rollback; the
controller rejects a mismatched fingerprint rather than guessing.

A failure after possible mutation retains its operation claim. Inspect actual
traffic, candidate revisions, deployment status and migration executions;
`applied` is not proof of `verified`. Do not delete the Table entity or wait
for an unsafe lease takeover. Recovery needs control-plane read access and
Table Data Contributor on the **selected deployment-state table**; subscription
Contributor alone does not grant Table data access. Use an explicitly scoped
operator assignment and remove temporary access afterward. After the prior
process has stopped:

```sh
uv run --project src/factory --locked python scripts/azure_deploy.py recover \
  --configuration "$AZURE_CONFIGURATION_FILE" --target-component app \
  --recover-claim EXACT_INSPECTED_CLAIM
```

Recovery refuses a different claim or in-flight Azure deployment, app update or
database execution. It clears only the operation marker, not traffic, deployment
history or application state. Then rerun the chosen reviewed deployment or
explicitly roll back to the preserved last verified release and verify it.
Rollback re-stages that release even if it still appears in `verified`: the
failed rollout may already have changed traffic. Failed migrations require
schema inspection before retry.

## Dashboard credential rotation

Rotate dashboard-read GitHub credentials without broadening repository
permissions. Write replacements directly to the existing Key Vault secret
through a private file or secret-aware operator tool; never paste values into
commands, chat or logs. Refresh the dashboard, verify reads, then revoke the
old credential. For `dashboard-auth`, create a replacement dashboard
registration credential, update Key Vault, verify a fresh browser sign-in,
then remove the prior credential. Entra/runtime identity tokens rotate through
their SDKs.

## Learn rollout and operation

The [Learn workflow](../.github/workflows/factory-learn.md) is active and
`FACTORY_LEARN_ENABLED` is `true` in the current repository. Inspect actual
runs and findings separately; enabled does not mean collection or publication
succeeded. Review the workflow, pinned `azure/login` action, generated job
graph and remaining feedback limitations before changing activation.
The workflow runs every six hours, serializes runs, and can request at most two
issue creations and two comments per run. It cannot close issues, apply
`factory:ready`, or change code or policy. It publishes only through GH-AW
safe outputs after a fresh issue-history and active-revision recheck. The
compiled agent job uses the separate, DCR-scoped telemetry identity described in
the [rollout notes](#factory-telemetry-rollout).

The platform template defines a dedicated `aw-test-dev-learn` managed identity
with Azure Monitor Metrics Data Reader on the metrics workspace. After reviewed
platform deployment, an administrator can use the existing protected
configuration file from the platform deployment:

```sh
uv run --project src/factory --locked python scripts/learn_identity.py --configuration "$AZURE_CONFIGURATION_FILE"
```

This configures a main-only GitHub environment and OIDC federation, assigns
Reader on the application resource group for serving-revision provenance, and
sets environment variables. It does not enable the workflow. Review all role
assignments and branch policies before running it; never put the configuration
file or credentials in the repository. Configure GitHub labels `learn`,
`learn:app`, `learn:factory`, `learn:expected`, `learn:rejected`,
`learn:duplicate`, `learn:accepted`, and `learn:fixed` before activation. Once reviewed and
ready, repository variable `FACTORY_LEARN_ENABLED=true` enables the scheduled
workflow; set it to `false` to disable new runs. Disabling does not cancel an
already running execution.

Application error findings require two adjacent 15-minute bins with at least
100 requests, five 5xx responses and a 1% 5xx fraction each. Latency requires
at least 100 requests in both the current and prior baseline windows, p95 at
least one second and twice baseline. These are pilot thresholds, not SLOs.
The factory detector requires three distinct failed workflow/job runs in seven
days. Friction checks require an enabled worker, attributable executed attempts
or an active 45-minute agent dwell, and no existing worker-branch PR; approval waits
are excluded. Missing data, disabled integrations and incomplete history must
not be read as healthy. Azure native histogram data uses the existing workspace
retention and billing; GH-AW inference and GitHub API calls add cost.

The `learn` label identifies findings; `learn:app` and `learn:factory` identify
their source. Maintainers use `learn:expected`, `learn:rejected`, or
`learn:duplicate` to suppress a finding, and `learn:accepted` to record human
acceptance without granting worker authority. Use only one disposition label at
a time; conflicting dispositions fail closed. Mark a completed issue `learn:fixed`
only when a linked merged PR is the fix. A qualifying recurrence after a
verified fix creates a linked issue instead of reopening the old one.
Post-fix checks report improved, persists or insufficient evidence; improved
means the detector no longer qualifies in sufficiently observed conditions, not
proof of health. Worker-friction rechecks require subsequent attributable
attempts and cannot interpret disabled or paused work as recovery. Correct
labels or reopen issues manually if disposition changes.

Inspect the run's collection summary, jobs and safe-output results; a green run
alone does not establish that collection or publishing executed. A missing
identity, unavailable source, truncated history, missing labels or changed
main/revision prevents the affected output. After reviewed merge and setup,
verify a real scheduled run and a legitimate finding and deduplication when
evidence exists. Do not fabricate incidents. Low traffic, external approvals,
and future incidents can leave live publication, recurrence and recovery
unverified.

## Observe contract, retention and costs

### Factory telemetry rollout

The deployed dashboard exports traces, metrics and bounded operation
logs through the existing private Collector. The four GH-AW workflow
definitions enable built-in detection-issue reporting alongside native Azure
OTLP. The previous deployment opted out of issue reporting; the reporting
change requires reviewed-main deployment before it is active. The dedicated
writer identity and main-only environment are in place.
[#47](https://github.com/jplane/aw-test/issues/47) is closed; live detection
and signal coverage across all four workflows remains unverified. No Azure
alerts are added.

The maintainer accepted `id-token: write` on generated GH-AW jobs, including
the agent and safe-output jobs, and the availability impact of the blocking
token exchange. The separate `aw-test-dev-otel` identity is scoped to
Monitoring Metrics Publisher on the existing DCR, with a main-only GitHub
environment. The compiled sandbox excludes OIDC request and OTLP header
environment variables, but the job itself has OIDC permission. Anyone who can
change trusted main workflows can request that environment's identity.

The maintainer accepted actor metadata, workflow-run URLs and issue titles in
telemetry, including the possibility of other details in free-form errors.
Session logs are disabled, but the pinned GH-AW exporter can still send those
fields and error text in spans. Its key-based OTLP redaction is not a guarantee
that credentials embedded in arbitrary text are removed. Artifact redaction
runs before the agent conclusion span, but the span step is not conditional on
redaction succeeding; avoid placing credentials, headers, prompts or bodies
in errors and inspect telemetry access and content during rollout. See the pinned
[exporter implementation](https://github.com/github/gh-aw-actions/blob/29b01478ccbdb65ea27177feaa565e847ff2c698/setup/js/send_otlp_span.cjs).
With a top-level environment, GH-AW 1.5.6 omits its built-in token validation.
Each workflow restores a fine-grained `COPILOT_GITHUB_TOKEN` format check in
activation; failures stop activation and the conclusion job still runs, but
the former secret-specific conclusion output is not generated. The UX reusable
workflow no longer declares the unused default OTLP secrets, so its caller
must not pass them.

The isolated `infra/azure/factory-otel.bicep` template and
`scripts/factory_otel_identity.py` prepare the writer without reapplying the
whole platform. Local validate and what-if showed only creation of the identity
and its DCR-scoped assignment; the full platform what-if also showed unrelated
existing-resource changes, so do not substitute a full platform redeployment.
For initial setup or recovery, deploy the reviewed isolated template
incrementally, merge its `identity` output into the protected operator
configuration as `identities.otel`, then run:

```sh
uv run --project src/factory --locked python scripts/factory_otel_identity.py \
  --configuration "$AZURE_CONFIGURATION_FILE"
```

The helper validates endpoint shapes, protects the main-only environment,
federates the dedicated identity, and updates nonsecret repository variables.
Verify issue reporting, signals and actual detector execution and outcome for
each workflow; an absent outcome is unknown, not a clean verdict. GH-AW prompts
load from `main`, so separate post-merge runs are necessary.

After service deployment, inspect `OTelSpans` and `OTelLogs` filtered by
service resource attributes and query `factory.operation.count` and
`factory.operation.duration` in the metrics workspace. Verify privacy and
allow for ingestion delay; missing telemetry is not a clean verdict. Service
dimensions contain allowlisted operation and outcome values, not request
payloads, headers, URLs or issue text. Use normal
trusted-main release and rollback gates, and never expose the Collector.

For example, in the Log Analytics workspace:

```kusto
OTelSpans
| where TimeGenerated > ago(1h)
| where ServiceName == "aw-test-factory-dashboard"
| project TimeGenerated, ServiceName, DurationMs, StatusCode, Attributes
| order by TimeGenerated desc
```

In the metrics workspace, an example PromQL count is:

```promql
sum(histogram_count(sum_over_time({__name__="factory.operation.duration","service.name"="aw-test-factory-dashboard"}[15m])))
```

The app has one OTLP emitter: sanitized traces/logs plus **delta exponential**
HTTP histograms, with a unique `service.instance.id` per provider. The internal
pinned Collector forwards native Azure OTLP using its managed identity.
Azure credentials and vendor exporters do not enter application instrumentation.
Backend access logging and frontend access/request-error logging are disabled
to avoid copying raw request URLs into console telemetry. Diagnose frontend
availability with HTTP probes and operator configuration checks, not request
payload logging.

Native queries use `OTelSpans`, `OTelLogs` and `OTelResources`, with environment
filtering on `ResourceAttributes['deployment.environment.name']`. Request metrics
retain `http.server.request.duration` and dotted label names. Window counts use
`histogram_count(sum_over_time(selector[15m]))`, not counter `rate`/`increase`.
Latency quantiles aggregate native histograms and convert seconds to
milliseconds. Trace selection filters spans/logs, never aggregate metrics.
Resource indexing can lag ingestion; an empty query is not proof of failure or
health. Observe bounds queries/results, caches briefly and labels partial or
stale data. It accepts no arbitrary query text or backend URL from the browser.

PostgreSQL is development-sized PostgreSQL 17/B1ms, 32 GB, no HA and seven-day
non-geo backups. Restore point-in-time to a **new** private server, verify roles,
schema and data from an in-network administrative client, then review the
configuration/identity changes before redirecting the app. Never run pytest,
test migrations or restore tests against the live database. A container rollback
is not a database recovery plan. Table LRS replication is not a point-in-time
backup: preserve operator-controlled state exports and GitHub redelivery
information for recovery, without raw payloads or credentials.

Log Analytics is configured for 30-day retention and a 1 GB/day ingestion cap.
Metrics, Application Insights and other Azure services have their own retention
and charging behavior. Monitor ingestion, query volume, storage and Container
Apps replicas; quotas and budgets are not hard billing caps. PostgreSQL,
minimum replicas, storage and retained telemetry can cost money without users.

To pause an environment, disable deployment/smoke flags. Inspect and deactivate only
the named active Container Apps revisions; stop PostgreSQL using its supported
operator operation and recheck Azure's automatic-resume behavior. Data, backups,
storage and telemetry retention can still incur charges. Do not delete data
groups, Key Vault or user Docker volumes as a shutdown shortcut. A subsequent
startup must verify database readiness and live smoke before
re-enabling automation.

## Verification record

To repeat isolated service contracts with operator authority after a new
receipt-bearing publication:

```sh
uv run --project src/factory --locked python scripts/azure_validate.py tables \
  --configuration "$AZURE_CONFIGURATION_FILE"
uv run --project src/factory --locked python scripts/azure_validate.py telemetry \
  --configuration "$AZURE_CONFIGURATION_FILE" --publication-run PUBLICATION_RUN_ID \
  --evidence-file /private/path/native-otlp-evidence.json
```

These are not the read-only periodic smoke: they create isolated tables/roles
or a temporary validation Job, verify service semantics/ingestion, then clean
up their own resources. They do not use the live application database or queue.

The initial foundation and native contract were verified on 2026-12-23:

- Resource groups: `aw-test-dev-platform`, `aw-test-dev-data`,
  `aw-test-dev-factory-data`, `aw-test-dev-app`, `aw-test-dev-dashboard`,
  `aw-test-dev-relay`; the empty temporary ACR and unused pull identity were
  removed. No registry roles remain.
- Private PostgreSQL: `aw-test-dev-3zudpy6yhyt6a`; internal Collector:
  `aw-test-dev-collector`. Reapplication preserved database, storage, vault and
  environment IDs. All nine Bicep templates compile.
- Isolated telemetry Job execution:
  `aw-test-dev-telemetry-validation-3lb59tx`; instance
  `dfae03da-8a00-421c-9a6e-bc3eb5344959`. Native queries found 30 spans, 30 logs,
  30 correlated pairs and 30 histogram observations. Job cleanup was confirmed.
  Selected-trace Observe reads preserved aggregate metrics.
- The [isolated real Table contract](../scripts/azure_validate.py) passed and
  removed its disposable tables/roles. Deterministic
  [historical queue tests](https://github.com/jplane/aw-test/blob/1ab50802b14c3e94c5f60c705ef6ac94922c4057/src/factory/relay/test_table_queue.py),
  [database privilege tests](../src/app/backend/tests/test_database_identity.py),
  [deployment tests](../scripts/test_azure_deploy.py) and
  [Azure adapter tests](../src/factory/dashboard/test_azure_observe.py) cover
  the corresponding contracts without granting ordinary PR CI cloud access.

Subsequent reviewed-main publication, real database bootstrap/migrations and
privilege audit, interactive SPA/dashboard acceptance, native application Observe,
independent dashboard rollout/rollback, frontend zero-traffic readiness and
signed webhook cutover passed; see the
[POC acceptance evidence](#acceptance-and-activation). Historical relay
transport evidence does not establish anything about the retired gate.
Cleanup images must pass reviewed-main deployment and smoke; local image
tests are not live acceptance.

## Retired local infrastructure

After the accepted cloud cutover, the local telemetry Compose profile, stores,
histogram compatibility bridge, local Observe/relay adapters, SQLite runtime,
tunnel manager and local factory release targets are removed. Native cloud
Collector configuration remains under `infra/azure/`. CI retains native query,
safe projection, deadline/failure, request-security and durable Table contracts;
the removed local-store smoke is not claimed as an Azure outage drill.

Local development still supports app/PostgreSQL Compose and
`sh scripts/deploy-local.sh app`. The launcher uses only app digests and no
external relay-status network.
The [dashboard preview](../src/factory/dashboard/README.md#loopback-preview)
uses the same ASGI runtime, binds only to loopback and explicitly disables cloud
integrations even with ambient Azure settings.

No existing containers, Docker volumes, private `.factory-relay` data, ignored
token launchers, tunnel records or credentials are automatically removed.
For optional operator cleanup:

1. Inventory exact old containers and their Compose labels with `docker ps -a`
   and `docker inspect CONTAINER_ID`. Stop only confirmed obsolete container IDs.
   Identify an old tunnel host from its private record and inspect the exact
   process before stopping that PID. Do not stop unrelated processes/tunnels.
2. Keep app `postgres-data` and any required private backup. Inspect each named
   obsolete telemetry volume before explicitly removing that volume; do not use
   broad prune, wildcard removal or `down -v`. Keep private relay configuration
   and recovery records until no longer needed, then dispose of them securely.

The existing Azure hook, database, tables and secrets are not part of local
cleanup. Automation activation is a separate operator mutation, using the
commands above only after the cleanup's trusted-main rollout and smoke.

## Future enhancement: portable deployment configuration

The current Azure runbook and automation describe this repository's POC
environment. They are not yet a turnkey deployment for another Azure tenant,
repository owner or fork. In particular, subscription/tenant/region/prefix
examples, GitHub repository identity, Environment names and GHCR package names
must not be mistaken for universal defaults.

Make the reusable instructions and tools consume an explicit deployment
configuration rather than embedding the current installation's values:

- Keep one committed, value-free profile template that documents the required
  Azure subscription and tenant, region, resource prefix, GitHub repository,
  deployment Environment names and image/release package names.
- Have an explicit setup command create a private local profile from that
  template and populate or validate it against the selected Azure account.
  Preserve the existing `AZURE_CONFIGURATION_FILE` override or an equivalent
  explicit profile selector. Never silently choose a deployment target for
  provisioning or deployment.
- Move the current installation's active configuration values into the
  operator's private local profile. Keep committed acceptance and verification
  evidence only as clearly labeled historical records, not as instructions or
  defaults consumed by setup.
- Remove fixed `aw-test-` and `jplane/aw-test` assumptions from reusable
  provisioning and release tooling. Validate resource naming constraints and
  the selected GitHub repository identity instead; keep OIDC trust restricted
  to the configured repository, protected branch and intended GitHub
  Environments.
- Keep cloud deployment disabled for a new checkout or fork until an operator
  explicitly configures and verifies its Azure resources, GitHub Environments,
  OIDC federation, package access and branch protections. Preserve current
  least-privilege role scopes and fail-closed checks while making their
  resource names configurable.
- Distinguish the operator's local profile from configuration available to
  GitHub-hosted runners: those runners cannot read a workstation file. Decide
  whether setup should explicitly copy validated, non-secret values into the
  selected GitHub Environments or whether operators configure those values
  there manually. Workflows must consume runner-accessible Environment
  configuration, not assume the local profile exists on the runner.
- Keep credentials out of the profile template and local profile wherever
  possible. Continue to store secrets in GitHub Secrets or Azure Key Vault;
  never print them, commit them, or copy them into public frontend settings.

The implementation should also make the development guide clear about
dependency-feed access and owner-specific GitHub settings such as `CODEOWNERS`.
Update both authored GH-AW workflow sources and their compiled lock files when
their repository or Environment configuration changes; do not broaden
repository or OIDC permissions to make a fork work.

Validate portability by using a disposable test profile and a fork-like
repository identity: a fresh checkout should configure its own local profile
without changing the committed template, reject an accidental mismatch
between Azure CLI subscription/tenant and the selected profile, and keep cloud
jobs skipped until explicitly opted in. Test that enabled jobs use only the
configured repository, branch, Environments and immutable image references.
