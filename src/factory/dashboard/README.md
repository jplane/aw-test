# Factory dashboard

A read-only view of `jplane/aw-test` automation: the factory flow, workflow runs,
checkout triggers, issues and pull requests. Hosted Observe reads native Azure
telemetry; Deploy separates actual serving revisions from publication history.
The dashboard cannot start workflows, retry deliveries, approve or merge.

The [Azure runbook](../../../docs/AZURE.md) covers the accepted POC deployment,
tenant-protected hosting, managed-identity reads and independent releases.
The proposed factory service telemetry uses the private Collector and is
not yet deployed or verified; see its
[rollout notes](../../../docs/AZURE.md#factory-telemetry-rollout).
Authenticated hosted document navigation can arrive from GitHub or Entra;
cross-site API, subresource, iframe and unsafe requests remain rejected.
Host, Origin and tenant checks remain independent.

## Loopback preview

Use Python 3.13 and the locked factory dependencies:

```sh
uv sync --project src/factory --locked
uv run --project src/factory --locked python src/factory/dashboard/server.py
```

Open <http://127.0.0.1:8765>; stop with Ctrl+C. `--port 8766` selects another
loopback port, including its exact Host/Origin checks. This launcher uses the
same ASGI app as Azure, but explicitly disables Azure Observe, deployment and
relay integrations even when cloud variables are present in the environment.
It binds only to `127.0.0.1`. Preview is not an authentication boundary and must
not be exposed on a shared network.

The public repository works without a token, subject to GitHub's anonymous
rate limit. For a higher limit and the worker activation variable, optionally
provide a separate, expiring fine-grained token restricted to this repository
with **Variables: read-only** and only other necessary read permissions:

```sh
read -rs -p "GitHub token: " FACTORY_DASHBOARD_GITHUB_TOKEN; echo
export FACTORY_DASHBOARD_GITHUB_TOKEN
uv run --project src/factory --locked python src/factory/dashboard/server.py
unset FACTORY_DASHBOARD_GITHUB_TOKEN
```

Never put credentials in tracked files, URLs, frontend settings or command
arguments. The server sends its token only to fixed GitHub read endpoints;
the browser never receives it. The plaintext-token launcher template and
local factory Compose profile have been retired. Existing ignored user files
are not deleted by the code cleanup.

## Reading the view

- The dashboard opens as a compact factory HUD. The top metric strip reports
  bounded 24-hour AI spend and verified component deployments, median issue-to-merge
  cycle time when available, ready queue length and active runs. Counts from
  incomplete sources are marked. The right rail contains actionable attention
  items and aggregate application health.
- The 7-stage flow is the primary navigation: Find, Triage, Build, Verify,
  Review, Deploy and Learn. Build opens first. Selecting a stage replaces the
  detail below the flow with stage-specific live evidence. Expand an issue's
  context in Find or a PR row to see associated worker runs, PRs and checks.
  Associations are inferred from observed titles, branches and PR references;
  missing or truncated sources mean related work may not be shown.
  Review includes drafts as well as PRs ready for human approval; drafts are
  not treated as approval-ready and also remain visible in Verify.
- Each active or waiting Actions or GH-AW run row shows the run title and
  compact job phases in start order when observed, with timestamps and duration
  or elapsed time. The list is not time-scaled; overlapping phases can be
  identified by their timestamps. Missing timing remains explicit. Hover a
  phase for its full label and timing.
  Per-run AIC and reported input plus output tokens
  appear when GH-AW usage artifacts are available. Token counts are not
  necessarily cache-inclusive totals. Missing or truncated phase and usage data
  remains explicitly unknown or incomplete. Known conventional workflows are
  labeled non-GH-AW; their AI usage is not tracked by this dashboard. Usage
  artifact listing and downloads
  share an eight-second read budget per snapshot; unfinished usage is partial.
  Visible run phases load progressively in batches of up to five, each with an
  eight-second read budget; failed or incomplete reads remain explicit. During
  refresh, previously loaded phases remain visible and are marked until revalidated.
  Learn reads share a twelve-second budget and project sanitized jobs for
  active attempts in the first ten learner runs. The latest run still supplies
  collection evidence; budget exhaustion and failed job reads are shown per run.
  The health rail requests metrics only, not logs or traces.
  Ambiguous or over-budget usage archives are treated as unavailable; missing
  agent usage or conflicting spend summaries make spend unknown.
  Missing detection or eval usage is shown as partial, not assumed to be zero.
  Failed or truncated workflow mappings make usage unavailable or partial.
  The 24-hour window covers run starts; rerun and unknown-attempt usage is
  omitted and marked partial when it may fall within the window, because
  GitHub's artifact listing does not identify the producing attempt.
- The header combines manual and timed GitHub refresh plus relay status, and
  offers persisted light/dark themes. Light is the first-visit default.
- The attention queue summarizes observed data, not a complete health or
  merge-readiness assessment. Truncated, missing or stale data is marked;
  run alerts cover mapped factory workflows only, and approval-required review
  gates are not treated as failed checks.
- Inline phase data reads one page of up to 100 jobs per visible mapped run,
  including runs loaded from older pages. Batches are sequential and use
  conditional GitHub reads. Failures, truncated job lists and runs without
  matching attempts remain explicit. Job steps, logs and arbitrary job URLs
  are not exposed.
- GitHub sources load their first 100 results and at most 20 PR heads; source
  limits and failures remain visible. Previous/Next navigates loaded items.
  Check counts are not a complete audit of status contexts or merge rules.
- Triggers come from workflow files in the checkout or hosted image, not live
  GitHub settings. Dynamic or missing workflows show unknown triggers.
- Issue/run/PR associations are inferred from available identifiers; missing
  data stays unknown. Workflow enabled state does not establish worker activation
  or prove that a run produced an issue or PR.
- GitHub snapshots have a bounded shared cache. Auto-refresh is off by default;
  conditional reads do not guarantee avoiding GitHub rate limits.
- Deploy shows validated public GHCR publication artifacts and, when hosted,
  independently verified Azure serving revisions. Publication is not deployment.
  Private or unavailable artifacts stay unknown.
- The Deployments metric counts newly recorded verified changes to the app,
  dashboard and relay over 24 hours, one per component. Rollbacks, no-ops,
  skipped and failed operations do not count. Coverage starts when each
  updated component deployer first runs; earlier history cannot be reconstructed.
- Relay status comes from a separate sanitized Azure Table heartbeat, refreshed
  independently of the GitHub cache. Stale heartbeat means unknown/stale, not
  healthy; failed/retrying deliveries need attention. It does not prove delivery,
  current-head approval or a passing review check.
- Learn reads the most recently updated 20 bot-authored finding issues from a
  bounded first page, including closed issues, and checks their first comment page
  for recorded evidence. Missing or truncated history is marked incomplete.
  The latest collection step is reported separately from workflow run status;
  a successful step does not establish source completeness. No observed run or
  finding is not evidence of healthy operation.

## Application health

Application health is a read-only summary, not an OTLP receiver. The backend exports
sanitized OTLP to the internal cloud Collector; Azure Monitor stores the native
signals. The dashboard managed identity queries fixed configured resources.
There is no maintained Jaeger, Prometheus or Loki backend or local fallback.
Loopback preview deliberately shows health as not configured.

The rail shows aggregate request rate, 5xx fraction and p95 latency over a
15-minute window. It does not embed traces or logs; Azure Monitor and
Application Insights deep links provide the analysis workspace. Sparse traffic
can legitimately show no data. Health probes do not count as HTTP activity;
readiness-failure warnings exclude exception details.

Health refreshes independently of GitHub and stage selection. Source failures
and last-good stale data remain explicit; successful queries do not establish
application health. Ingestion/query latency can delay new activity. The
browser receives bounded safe display fields, not arbitrary attributes,
credentials or query access. See the
[native contract and evidence](../../../docs/AZURE.md#verification-record).

Factory health separately shows dashboard and relay operation rate, failure
fraction and p95 duration over 15 minutes. A successful empty metrics query
shows no samples, not a healthy zero; a failed query is reported per service.
Factory telemetry must be deployed and verified before values can appear.

## Checks

```sh
uv run --project src/factory --locked python -m unittest discover -s src/factory/dashboard -p 'test_*.py'
node --test src/factory/dashboard/test_*.cjs
```
