# Lineage collector scheduling options

> **Research for future consideration.** Nothing in this document is approved,
> planned or implemented. It does not change factory policy, workflows or Azure
> resources. Observations date from 2026-12-29; recheck them before acting.

## Problem

[Factory lineage](../../.github/workflows/factory-lineage.yml) asks GitHub to run
the collector every 15 minutes (`7,22,37,52 * * * *`). GitHub has not delivered
that cadence.

The collector reads GitHub and Azure deployment records, then writes the
`factorylineage` Azure Table and its checkpoint. The dashboard depends on that
data. It also runs after source workflows complete (`workflow_run`) and by
manual dispatch (`workflow_dispatch`).

## Observations

- Seven scheduled runs were recorded between the workflow reaching `main`
  (2026-12-27, about 14:18 UTC) and 2026-12-29, 13:37 UTC. That window contains
  roughly 190 scheduled times. All seven runs succeeded.
- The six gaps between scheduled runs ranged from 3h 37m to 10h 38m, with a
  median of about 7h 16m.
- Counting successful runs from every trigger, the longest gap was 4h 37m.
- The workflow was active, `FACTORY_LINEAGE_ENABLED` was `true`, and sampled jobs
  started within seconds of run creation. The delay is therefore before run
  creation, not in the collector or runner queue.
- The repository's other two scheduled workflows were also late. A
  30-minute schedule checked in `cli/cli` ran close to its cadence.

Example gap:
[03:36 UTC run](https://github.com/jplane/aw-test/actions/runs/52442258741) to
[11:36 UTC run](https://github.com/jplane/aw-test/actions/runs/52512235930)
on 2026-12-29.

GitHub [documents that scheduled events can be delayed or
dropped](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule).
Run records cannot show which happened here, or why.

## Decide the freshness target first

If a few hours of lag is acceptable when the factory is quiet, no scheduler
change may be needed. If the dashboard must be at most about 30 minutes behind,
the GitHub schedule alone has not met that.

## Options

| Option | Scheduler | Collector runs in | Main benefit | Main cost |
| --- | --- | --- | --- | --- |
| A. Keep current setup | GitHub | GitHub Actions | No new parts or credentials | Unreliable cadence |
| B. Azure timer dispatches the workflow | Azure | GitHub Actions | Small change; collector unchanged | A GitHub credential with Actions write |
| C. Move the collector to Azure | Azure | Azure | No Actions dependency for collection | Larger migration |

A GitHub Support case complements any option. Include the cron expression, run
timestamps and the example gap above. It may explain or fix delivery, but the
outcome and timing are unknown.

### A. Keep the current setup

Accept that the schedule is best effort. Rely on the event triggers during
factory activity and judge data age from the collector checkpoint. Dispatch the
workflow manually when current data matters.

More cron entries or a higher frequency are not recommended: nothing observed
suggests they would make delivery reliable.

### B. Azure timer dispatches the workflow

```text
Azure Container Apps job (cron */15, UTC)
  -> obtains a short-lived GitHub App token
  -> POSTs workflow_dispatch for factory-lineage.yml on main
      -> GitHub Actions runs the existing collector
          -> writes factorylineage and the checkpoint
```

New parts:

- A scheduled Container Apps job in the existing environment. The repository
  currently defines manual jobs there.
- A GitHub App installed only on this repository, with Actions write
  permission. Store its private key in Key Vault and define rotation.
- A separate managed identity that can read that secret, with no table write
  access.
- Bounded retries for failed dispatches.

The GitHub `schedule:` block could then be removed. Keep `workflow_dispatch`,
`workflow_run` and the `factory-lineage` concurrency group. Do not disable the
whole workflow, which would block every trigger. Run both schedulers together
until the Azure timer has proven reliable, then remove the GitHub cron. Overlap
is safe because runs are serialized, a newer pending run may replace an older
one, and each pass resumes from the checkpoint.

**Credential risk.** Actions write is not limited to one workflow. A leaked key
could start, cancel or rerun other workflows. This includes
[image publication](../../.github/workflows/publish-images.yml) and
[Azure deployment](../../.github/workflows/deploy-azure.yml). A manual deployment
dispatch deploys or rolls back even when `AZURE_DEPLOY_ENABLED` is not `true`.
On 2026-12-29, the deployment environments had branch policies but no required
reviewers. Decide on additional protection before adopting this option.

GitHub must still accept the dispatch and run the job. An accepted dispatch does
not prove that the checkpoint advanced.

### C. Move the collector to Azure

A scheduled Container Apps job would run the collector directly. This needs:

- A container image built from trusted `main`, with a release path.
- A change from `AzureCliCredential` to managed identity, and the `gh` CLI or a
  replacement for the calls that use it.
- A GitHub credential with read access to repository metadata and artifacts.
  This avoids Actions write access.
- Table roles for the job identity matching the current lineage identity.
- A replacement for the `workflow_run` updates, or acceptance of up to one
  schedule interval of lag.
- A single-writer guarantee, including cutover from the Actions workflow and
  manual runs. Never run both writers without coordination.

## Freshness monitoring

Consider this with any option, including A. A scheduler can fire while
collection still fails.

- Read the checkpoint with read-only table access and log its age.
- Alert in Azure Monitor when no fresh result is logged within the agreed
  threshold. Alerting on the missing log also catches a monitor that stops.
- Keep the monitor independent of GitHub scheduling.

## Tentative recommendation

1. Agree a freshness target and open a GitHub Support case.
2. If a few hours is acceptable, choose A.
3. If about 30 minutes is required, evaluate B with monitoring, after resolving
   the credential risk.
4. Consider C if that risk is unacceptable or GitHub Actions itself proves too
   unreliable.

No option guarantees freshness.

## Unverified

- The cause of the missed or delayed scheduled events.
- Outbound access from a Container Apps job to GitHub in this environment.
- Start latency for dispatched runs.
- Azure Container Apps schedule reliability for this workload.
- Cost and implementation effort.
- The current checkpoint value; this research used run history, not the table.

## If an option is chosen

Get separate rollout authorization. Treat workflow, identity and infrastructure
changes as sensitive, add focused tests, update the
[Azure runbook](../AZURE.md#factory-lineage-cutover) and add an entry to the
[agentic evolution diary](../agentic-evolution-diary.md). Long outages can exceed
the available deployment history and require operator review.
