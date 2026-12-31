# Factory dashboard

The HUD is read-only. Inspect work here; make changes, review and merge on
GitHub. The following screenshots use synthetic data.

## Reading the view

**Flow** opens first. Each lane counts issues, not PRs or jobs, including
closed issues awaiting deployment. The three oldest known entrants appear
first. Select a lane for its full queue.
If an issue awaiting deployment is no longer in GitHub's open-issue list,
its card uses the issue number until its title is available.

![Flow board](../../../docs/images/factory-dashboard.png)

| Stage | What belongs here |
| --- | --- |
| Backlog | Open issues without ready status or linked work. |
| Triage | `factory:ready`, waiting for work or a handoff. |
| Build | An admitted worker is active, before a PR opens. |
| Validate | A linked draft, pending checks/review, failures or changes requested. |
| Finalize | Required checks have cleared; work is awaiting review, merge or verified deployment. |

**Focus** opens when you select a card or issue alert. Select a different
stage or page through its issues. Inspect each linked PR, check duration,
current worker attempt and reported usage. Follow a failed check to GitHub,
or **Changes** to review the diff. An outstanding change request keeps the
issue in Validate across pushes. A review request is informational, not a
merge requirement. A maintainer merges manually; approval is optional.
Missing review data leaves the PR in Validate with **Review status unknown**
and incomplete attention coverage; it is not treated as a failed required check
or an approval requirement.
**Deployments** shows pending work, verified history, serving revisions and
publication links. **Activity** opens worker and workflow status.
`status:security` filters security work. When Stage 3A collection is active,
**Needs attention** can show one count of untracked security alerts with a
link to GitHub Security. **Finalize** includes open security fixes awaiting
verification after merge and any required deployment.

Every source follows one rule. The HUD shows whatever loaded, and `—` only
when there is nothing to show. If a load fails or times out, it says
**Some data could not be loaded.** and **Needs attention** becomes a lower
bound such as `2+`, or `—` with no confirmed alerts. Reads are capped in size
and count; reaching a cap is not a failure and is not reported, so totals can
be low.
Known failed checks and requested changes remain visible together. Incomplete
checks keep the PR in Validate, never Finalize or Waiting to ship.
**Failed to start** links directly to the workflow run, even when startup
failed before a worker could be associated with an issue.
**Worker timed out** opens the affected issue in Triage. A newer admitted
run replaces the previous handoff. **Awaiting sync** means the run finished
but the collector has not yet recorded its outcome.

![Focus on a failed check](../../../docs/images/factory-dashboard-focus.png)

**Age** groups the same issues by elapsed time in their current stage:
under 30 minutes, 30 minutes to 2 hours, 2 to 24 hours, or at least one day.
Select a tile to return to Focus. Finalize starts when required checks clear;
an explicit review request does not restart its age. For merged work awaiting
deployment, age starts at merge. Requested changes return work to
Validate; the Finalize wait resumes
when the last change request is approved or dismissed. Overlapping requests
count as one block. Dismissing a request already cleared by a newer approval
does not restart the wait. If changes are requested again after checks clear
and the previous block ends, Validate starts at the new request even when
both decisions arrived between refreshes. If GitHub omits the dismissal event
or only shows a previous request round, the age stays unknown. After a PR
reopens, neither Validate nor Finalize counts time before the latest reopening.
Incomplete PR event history leaves the wait unknown.
Issues with no reliable start are listed separately.

![Age matrix](../../../docs/images/factory-dashboard-age.png)

Filter by title, issue number or status. View, stage, selected issue and filter
can be bookmarked, for example `/#view=focus&stage=validate&issue=433`.
Light/dark applies to all views. Refresh manually or select 30 seconds or
one minute; automatic refresh starts off.

## Metrics and links

- **AI credits / Tokens:** reported GH-AW usage from runs started in the
  preceding 24 hours. Inspect workflow and attempt totals; input plus output
  excludes separate cache counters. Shared usage is counted once. Ambiguous
  retries or missing artifacts can limit the totals; collection errors are
  reported explicitly and retried by the collector.
- **Median cycle:** select to see completed issues in Age. The clock starts
  at the first `factory:ready` event, including delays, retries and relabels.
  It ends when all required changes have reached their first verified
  component deployments. The seven-day window is by completion. No backfill:
  pre-cutover starts and non-deployable work are excluded. Reopened or
  requeued work returns to the board even if an earlier release is pending.
  Removing `factory:ready` from an open issue after merge returns it to
  Backlog. If GitHub shows a reopen or label change before the collector
  catches up, the lane updates immediately but the age stays unknown.
  The original cycle stays open through rework. Only PRs targeting `main` count.
  When a known PR leaves that list, its issue stays out of the median until
  the collector confirms a merge, closure or change of target branch.
  An unlinked open PR targeting `main` hides the median until links are known.
- **Deployments:** verified changed components in 24 hours. Counts exclude
  publication alone, no-ops, rollbacks, skipped and failed deployments.
  A later linked PR verified as unchanged clears its wait without changing
  the original delivery time or restarting the seven-day window. An issue
  with only unchanged components has no cycle sample.
  **Waiting to ship** lists each PR ready to merge or awaiting rollout,
  even when another PR keeps the same issue in Validate or Finalize or the
  linked issue has closed.
- **Service health:** select 15m, 1h or 24h. Application shows requests/s,
  5xx fraction and p95 latency. The dashboard shows operations/s,
  failure fraction and p95 duration. Use **Monitor**, **App Insights** or
  **Log Analytics** for investigation. **Container Apps** opens individual
  deployed resources; PostgreSQL links to its Azure resource.
- **Latest insights:** open a Learn finding and follow its issue for evidence.
  **All findings** lists the repository's `learn` issues. The recent feed
  reads up to 20 bot-authored findings with a fingerprint and checks the
  first page of evidence comments. No findings may have been published yet.

The collector checkpoint is shown in UTC on every view. Browser refresh
requests a dashboard snapshot, but does not run the collector; the server can
reuse a snapshot for 60 seconds. Scheduled and workflow-completion events
trigger collection independently. GitHub may delay or drop scheduled events;
check the checkpoint and [collector runs](https://github.com/jplane/aw-test/actions/workflows/factory-lineage.yml)
when the timestamp is older than expected. Metrics are best effort: a gap in
collector history does not hide them or raise a warning. `No samples` means the
selected window was empty. `—` means a value is unknown. Check the
[Azure runbook](../../../docs/AZURE.md#factory-lineage-cutover) for activation,
permissions and recovery.

<a id="loopback-preview"></a>

## Loopback preview (local only)

Run from the repository root with Python 3.13 and the locked dependencies:

```sh
uv run --project src/factory --locked python src/factory/dashboard/server.py
```

Open <http://127.0.0.1:8765>; stop with Ctrl+C. `--port 8766` changes the
exact loopback port. The preview uses live public GitHub reads but disables
Azure integrations. It cannot provide hosted telemetry, durable timing or
verified deployment history. Do not expose the preview on a shared network.

Anonymous GitHub requests are rate limited. If needed, supply an expiring
repository-scoped read-only token via `FACTORY_DASHBOARD_GITHUB_TOKEN` in
the server environment. Use only the required repository reads (including
Actions for artifacts, Variables for the worker switch). Never put credentials
in URLs, tracked files or frontend configuration. The preview's fallback
usage scan is limited to 20 eligible first attempts and a shared read budget.

## Checks

```sh
uv run --project src/factory --locked python -m unittest discover -s src/factory/dashboard -p 'test_*.py'
uv run --project src/factory --locked python -m unittest discover -s scripts -p test_collect_lineage.py
node --test src/factory/dashboard/test_*.cjs
```

See [development](../../../docs/DEVELOPMENT.md#factory-hud-development)
for API and capture details. `ui_test_helpers.cjs` supplies the synthetic
snapshot and service responses. The [reference concepts](../../../docs/factory/hud-concepts/index.html)
are design fixtures, not served by the dashboard.
