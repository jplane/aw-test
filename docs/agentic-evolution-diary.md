# Agentic evolution diary

This is the record of how agent-assisted engineering has been introduced into
Enterprise Projects, including what failed and what we changed in response.
The [software factory roadmap](factory/ROADMAP.md) defines intended stages and
approval gates. The [development guide](DEVELOPMENT.md) explains how to work on
the app. Neither a roadmap entry nor a workflow file proves that a capability
is enabled or has worked in a live run.

## 2026-12-31: Close the first verified security issues

Both Stage 3A closure pilots passed. In a dry run with `FACTORY_SECURITY_CLOSE`
unset, the closure preview listed both issues; after maintainer approval, the
writer closed each one exactly once.

- [#202](https://github.com/jplane/aw-test/issues/202), a CodeQL alert, was
  fixed by maintainer PR [#203](https://github.com/jplane/aw-test/pull/203).
  The evidence was the `main` CodeQL analysis of the #203 merge, which is
  also the revision the dashboard serves.
- [#201](https://github.com/jplane/aw-test/issues/201), two Dependabot alerts
  for `ws`, was fixed by maintainer PR
  [#205](https://github.com/jplane/aw-test/pull/205). The hosted worker could
  not refresh the lockfile because the package proxy returned HTTP 403 in its
  sandbox. The evidence was a private dependency receipt at the commit the
  app serves, recorded after the lockfile and GitHub's dependency inventory
  both showed the patched version.

Both PRs were linked automatically from `Related to #N`
([#204](https://github.com/jplane/aw-test/pull/204)). The CodeQL pilot first
exposed a verifier defect, fixed in
[#206](https://github.com/jplane/aw-test/pull/206) before closure was enabled.
The writer then closed both issues as completed and recorded `close_attempt`
and `closed_at`. Deployment claims were released, and a repeat run planned no
further actions. Neither issue received a comment that exposed alert details.

Recording Dependabot evidence still needs an operator, with a temporary
data-write grant limited to the private table and removed afterwards. Hosted
workers still cannot reach the npm and Python package proxy, so dependency
fixes remain maintainer work. `FACTORY_SECURITY_CLOSE` stays enabled; unset it
to pause closure.

## 2026-12-31: Accept the CodeQL analysis that actually observed a fix

After [#204](https://github.com/jplane/aw-test/pull/204) merged, a live
lineage run linked [#203](https://github.com/jplane/aw-test/pull/203) to
[#202](https://github.com/jplane/aw-test/issues/202) and the open
[#205](https://github.com/jplane/aw-test/pull/205) to
[#201](https://github.com/jplane/aw-test/issues/201) without a private
table edit. The workflow token could read issue timelines and collaborator
roles. The closure preview still had no decision for #202, although its
CodeQL alert was fixed.

Verification required an analysis at the commit in the alert's most recent
instance. For a fixed alert GitHub keeps the last commit where the alert was
seen there, which predates the fix, so a CodeQL closure could never verify.
The fixing analysis was the `main` scan of the #203 merge, created at the
alert's `fixed_at`. Verification now accepts a successful analysis of the
same category and analysis key created at or after both the fix and the last
bound merge, at a commit containing every bound merge. Review of
[#206](https://github.com/jplane/aw-test/pull/206) found that choosing a
scan before the serving and current-`main` checks could hide a valid one,
and that reading the whole history could hit the page limit. The verifier
now checks analyses newest first against every requirement and stops at the
first match or once analyses predate the fix. A reappearance would reopen the alert, so a later clean
analysis is valid while the alert stays fixed.

The #202 and #201 closure dry runs and the separate approval for
`FACTORY_SECURITY_CLOSE` remain pending.

## 2026-12-31: Link maintainer security fixes without a private table edit

The first live security issues showed that a fix written by a maintainer
did not count toward closure unless someone also added a hidden binding to
the private Azure Table. The hosted worker could not refresh the npm
lockfile for [#201](https://github.com/jplane/aw-test/issues/201) because
the package proxy returned HTTP 403 inside its sandbox, and
[#202](https://github.com/jplane/aw-test/issues/202) is maintainer-only by
template, so both pilots depend on maintainer PRs such as
[#203](https://github.com/jplane/aw-test/pull/203). A maintainer is unlikely
to remember an off-GitHub step at merge time.

The collector and the closure writer now discover same-repository PRs to
`main` that reference a security issue with `Related to #N`, and bind those
whose author has the maintain or admin role at the PR's current head.
Reviewed private bindings still win. An open linked PR blocks closure and a
closed, unmerged one is ignored. Discovery errors fail closed. Generated
issue bodies now state the `Related to` convention. Closure still requires
fixed alerts, analysis or dependency evidence and serving evidence; the
binding only says which merged PRs must be part of that proof.

The phrase has to be reserved for fix PRs. This change's own PR first
mentioned both pilot issues that way; once merged, it would have become a
required fix PR merged after the alerts were fixed and blocked both closures.
Such a mistake fails closed and clears when the description is edited.

A user with write access can edit a maintainer's PR description to add the
reference. That PR still needs a maintainer merge and full verification, so
the change does not let a non-maintainer close an issue. The closure pilots
for #201 and #202 remain pending, and `FACTORY_SECURITY_CLOSE` stays unset.

## 2026-12-31: Route eligible security fixes through the existing factory

Stage 3A follows [the informational rollout](https://github.com/jplane/aw-test/pull/198).
The design keeps raw alerts in GitHub and associations in a collector-only
table. The HUD receives a count and verification state rather than a second
security feed. Normal worker admission, validation, shipping metrics and
manual merges stay in place; security issues do not close on merge.

The [GH-AW Issue Triage pattern](https://github.github.com/gh-aw/gallery/ai-issue-triage/)
was evaluated. Unlike open-issue triage, restricted security intake uses
exact maintainer-approved grouping rules and fixed public templates. The
collector and separately gated issue writer are deterministic so an agent
does not receive alert data or choose what to disclose. The existing GH-AW
worker retains its safe outputs and gains the non-closing relationship rule.

[Review of PR #199](https://github.com/jplane/aw-test/pull/199) found that
worker instructions did not enforce that rule and a descendant deployment
could contain a revert. The existing integrity check now validates closing
references; closure requires evidence at the exact serving revision, remains
one-shot even after a reopen, and is isolated from intake and HUD refresh
failures. The live proof and verification pilots remain pending.

The follow-up review found that deployments could still race closure and
that optional private lookups competed with the ordinary checkpoint budget.
Closure now shares the deployment claim through the issue write using a
separate table-scoped Azure identity. Private lookup and preview work is
bounded independently, preserving the HUD count and tracked issues.

Subsequent review of PR #199 tightened non-deployment verification to the
current `main` revision, rotated all private PR reads separately from the
ordinary pass, and added a bounded deployment wait for closure claims.

Another review of PR #199 found that a new linked PR could arrive after
collection and that private links could affect delivery metrics. The writer
now rechecks open links on GitHub before closure. Private bindings remain
visible in Flow without changing Ready-to-deployed or Waiting to ship.
Follow-up restricts intake to CodeQL (excluding other SARIF producers)
and gives ordinary linked PRs first access to the HUD provenance budget.
Recovery now rotates its bounded batch so reservations without a matching
issue cannot indefinitely block later reservations.
The next review found that pre-write checks could strand a closure reservation
and that alert state could change without a new `main` revision. Closure now
releases owned reservations on pre-write failure and rereads the issue and
mapped alert evidence before sending the close request.
A follow-up keeps previously verified private links on the same PR head
when a read fails, and completes all closure checks before conditionally
reserving the write so a failed read cannot strand the reservation.
Saved private-only PR links now refresh their timing only in the bounded
private pass, so a timing read failure cannot interrupt the ordinary checkpoint.
[Publication review](https://github.com/jplane/aw-test/pull/199#discussion_r5111270505)
found that an alert could close after the batch was selected. New issues
now require a fresh open-state check for every mapped alert before reservation.
The [next review](https://github.com/jplane/aw-test/pull/199#pullrequestreview-6576965034)
found stale rule approvals, stale serving receipts, and a commit inventory
limit in the integrity gate. Rule-generated issues now require a current
exact match and the approved template values. Serving proofs must cover the
current fix, and the gate validates complete commit inventories beyond the
REST limit using GraphQL pagination.
The [follow-up review](https://github.com/jplane/aw-test/pull/199#pullrequestreview-6577046588)
found stale approvals could crowd out valid creates and malformed security
state could stall the ordinary checkpoint. Preview and batch selection now
exclude stale approvals, and invalid security state falls back to a load warning
without interrupting ordinary lineage.
The [subsequent review](https://github.com/jplane/aw-test/pull/199#pullrequestreview-6577279127)
flagged stale private links in archived PR and merge rows. The collector now
removes those links after a successful binding read or when collection is
disabled, so they no longer drive Finalize. Ordinary links are preserved.
The [writer review](https://github.com/jplane/aw-test/pull/199#discussion_r5112036009)
found that `main` could advance after planning. The writer now aborts if its
workflow revision is no longer current immediately before either issue write
reservation.
The [rollout review](https://github.com/jplane/aw-test/pull/199#discussion_r5112143176)
found that recovery could leave a stale verified revision after traffic moved.
Closure now rejects deployment state with `last_error` until verification clears it.

Collection, publication and closure remain off. The
[operator sequence](DEVELOPMENT.md#security-remediation-through-the-factory)
requires private preview, live permission and table-isolation checks, and
one real fix per alert source before enabling closure. No alert or deployment
was changed by this implementation.

## 2026-12-30: Activate informational CodeQL and dependency visibility

After [PR #197](https://github.com/jplane/aw-test/pull/197) was manually merged,
CodeQL default setup for Python, JavaScript/TypeScript and Actions, plus
Dependabot alerts, were enabled. The
[initial analysis](https://github.com/jplane/aw-test/actions/runs/52822935673)
and [ordinary PR analysis](https://github.com/jplane/aw-test/actions/runs/52824334100)
succeeded; dependency inventory was verified for all three package projects.
Keep analysis informational, existing required CI and manual merges unchanged,
and security-update PRs disabled until proxy-compatible remediation is verified.
No feeds, lockfiles, credentials or secret protections changed.

This is a one-time rollout decision. Native security alerts and Actions run
history are the ongoing records, not recurring evidence PRs or diary updates.
Automatic issue creation for actionable CodeQL findings is a separate proposed
follow-up. The first actual weekly scan remains unobserved.

## 2026-12-30: Prepare combined CodeQL and dependency visibility

Combine stages 2 and 3 from the research in
[#43](https://github.com/jplane/aw-test/issues/43) and
[#53](https://github.com/jplane/aw-test/issues/53): informational CodeQL,
dependency-graph verification, Dependabot alerts and manual triage. Prefer
[CodeQL default setup](https://docs.github.com/en/code-security/how-tos/find-and-fix-code-vulnerabilities/configure-code-scanning/configure-code-scanning)
for Python, JavaScript/TypeScript and Actions, with the default query suite and
standard runners, rather than adding a maintained workflow. Preserve existing
required checks, manual merges, credentials and secret protections.

Keep automated security-update PRs disabled. The
[hosted proxy-registry rejection](https://github.com/jplane/aw-test/runs/163303857685)
still blocks verified npm/uv remediation automation; removing those version
entries does not prevent security-update PRs if that separate feature is enabled.
Actions/Docker version maintenance and native package feeds/lockfiles remain
unchanged. No application upgrades, new enforcement gate or automatic fixes
are included.

The pre-activation readback reports CodeQL unconfigured, Dependabot alerts and
security updates disabled, zero graph manifests and an unavailable SBOM export.
Empty inventory is an unverified dependency-security baseline, not evidence of
no vulnerable dependencies. The [operating guide](DEVELOPMENT.md#security-visibility-rollout)
defines activation after reviewed publication and requires real per-language
analysis, separate frontend/backend/factory inventory inspection, initial
manual triage and settings readback. Missing coverage needs an explicit record,
not an unreviewed submission workflow or registry/credential change.

The stage 1A prerequisite now has successful trusted-main reconciliation after
[PR #194](https://github.com/jplane/aw-test/pull/194), including
[this pass](https://github.com/jplane/aw-test/actions/runs/52814174889) and
[the following pass](https://github.com/jplane/aw-test/actions/runs/52814242004)
at the merged revision. Direct Azure Table checkpoint values were not separately
queried.

This documentation does not activate either feature. Live CodeQL analyses,
dependency coverage and backlog triage remain pending publication and activation.
Default setup excludes fork PRs; its weekly schedule needs qualifying
post-enablement push/PR activity, so initial analysis alone cannot verify those
triggers. Secret-protection operations and dependency-review automation remain
later stages.

## 2026-12-30: Subdivide crowded lineage run-history queries

The [10:20 EST](https://github.com/jplane/aw-test/actions/runs/52779463499)
and [10:24 EST](https://github.com/jplane/aw-test/actions/runs/52780100878)
lineage runs authenticated and cleaned up successfully with Azure Login v3,
but reconciliation failed when fixed seven-day run-history queries exceeded
GitHub's 1,000-result cap. The
[preceding scheduled success](https://github.com/jplane/aw-test/actions/runs/52779084413)
did not establish continued collector health. This is a collection-volume
failure, not evidence that the authentication upgrade needs rollback.

As stage 1A of the security rollout, split oversized windows into disjoint
whole-second ranges and fully read each range before processing its runs.
Retain the completeness guard, 30-day retry lookback, unfinished-attempt
refresh and checkpoint recovery behavior. Bound subdivision to 100 run-list
requests per pass under the existing eight-minute deadline. Fail without
advancing the checkpoint if even one second exceeds the cap or a budget/source
prevents complete collection; never silently truncate history.

Regression tests cover the exact cap, nested subdivision, boundary inclusion,
count growth between pages, interrupted-child recovery and budget exhaustion.
The oversized-window regressions failed against the original implementation
and pass locally with the fix. Live trusted-main recovery and subsequent
checkpoint advancement remain unverified until reviewed publication.
Workflow triggers, credentials, permissions, HUD behavior and later security
stages are unchanged.

## 2026-12-30: Rename the validation gate to Factory PR Integrity Gate

The trusted PR integrity check is now named **Factory PR Integrity Gate** at
the workflow level and publishes `factory-pr-integrity-gate` from the existing
review App. This is a coordinated identity rename for the workflow file,
concurrency key, implementation script, dashboard recognition and required
check context. The anti-tampering behavior and independent App credential are
unchanged.

The old `factory-validation` required context remains in place until a fresh
merge proves that trusted-main dispatch publishes the new context. Branch
protection must then replace the old required check without enabling
approvals or auto-merge.

## 2026-12-30: Prepare Azure Login v3 with live rollout verification

[PR #188](https://github.com/jplane/aw-test/pull/188) updates Azure Login from
v2 to v3.1.1 in deployment, live smoke and factory-lineage workflows. Retain
the full commit pin, existing environment-bound OIDC identities, trusted-main
conditions, permissions and manual merge policy. No credentials, federation
settings or rollout switches change.

The automated review could not access upstream metadata. Direct review of the
[pinned action metadata](https://github.com/Azure/login/blob/dd104cccd42cbd608de2c6d3d0c5822097a29b4e/action.yml)
and [v3.1.1 release](https://github.com/Azure/login/releases/tag/v3.1.1)
confirmed the release commit and compatibility of the existing OIDC inputs
and defaults. The v3 Node 24 action runtime is supported by `ubuntu-latest`
and does not change application runtime requirements. v3.1.1 passes the login
token through standard input; client-ID masking is enabled by default.
PowerShell-only input additions are unused here.

Required PR CI passed before this diary update, but it does not exercise the
main-only Azure logins. Live v3 authentication remains unverified. At review
time, automatic app/dashboard deployment, smoke checks and lineage collection
were enabled: merging is a live rollout, not an isolated canary. After merge,
verify successful login and workflow completion for both deployment
environments, live validation and lineage, using trusted-main runs and
recording their evidence. Do not execute privileged PR-branch code or widen
identity permissions to obtain that evidence.

If authentication fails, revert the three action pins through normal review.
A failed login before deployment does not itself change application revisions.
If deployment steps have already run, inspect release state and use the
existing component rollback procedure if needed; reverting an action pin is
not an application or database rollback.

## 2026-12-30: Keep Docker runtime proposals within supported Python versions

[PR #191](https://github.com/jplane/aw-test/pull/191) grouped uv 0.14.0 with
Python 3.15, although the factory project requires Python 3.13. The
[review](https://github.com/jplane/aw-test/pull/191#discussion_r5099111267)
identified that uv downloads a compatible interpreter beneath root's home,
which the non-root dashboard process cannot access. Container CI only built
the dashboard image, so its successful result did not establish runtime health.

Keep the uv upgrade but restore the dashboard base image to Python 3.13,
without changing project requirements, proxy feeds or dependency lockfiles.
Extend the existing release tests and container-build job to verify Python,
uvicorn and dashboard imports as the default non-root user, then start the
image with its default command and verify local liveness without cloud
credentials. Keep existing application and security regressions unchanged.

Constrain backend/dashboard Dependabot Python proposals to the supported
3.13 series; uv remains independently eligible. Minor-version groups can
contain unsupported runtime upgrades, so widening Python support requires
an explicit project/lockfile migration and review of the bounds. This policy
takes effect only after reviewed publication to `main`; existing proposals
still need separate maintainer decisions. Both new runtime tests fail against
the original image and pass against the corrected image; the local release
suite, Ruff checks, Dependabot schema and existing policy/validation tests pass.
Updated PR CI, hosted policy acceptance and post-merge deployment remain to
be verified.

## 2026-12-30: Limit initial dependency maintenance to Actions and Docker

After [PR #183](https://github.com/jplane/aw-test/pull/183) merged, the
[hosted Dependabot configuration check](https://github.com/jplane/aw-test/runs/163303857685)
rejected the anonymous npm registry declaration. The
[post-merge validation record](https://github.com/jplane/aw-test/issues/43#issuecomment-8222784244)
confirms that no tested update entry registered, even though local schema,
policy and validation tests passed. The previously documented registry risk
is an observed rollout blocker, not an accepted working configuration.

Narrow the initial rollout to GitHub Actions and the three Dockerfiles.
Remove the npm/uv entries and both registry declarations together; retain
weekly checks, grouped minor/patch version updates, separate majors, five open
version PRs per remaining entry, and the generated GH-AW lock exclusion.
Existing required checks and manual merges remain unchanged.

Local development must keep the proxy feeds. Package-manager settings,
application lockfiles and CI feed selection are unchanged; no public-registry
migration or dependency upgrade is included. Restoring npm/uv automation needs
supported anonymous-proxy configuration and verified hosted metadata/artifact
access, without dummy credentials or dropping network declarations alone.
Hosted acceptance and job discovery for the four remaining entries still
need verification after reviewed publication to `main`. Dependency graph
coverage and alert/security-update activation remain deferred under
[#43](https://github.com/jplane/aw-test/issues/43).

## 2026-12-30: Prepare dependency alerts and update proposals

Research in [#43](https://github.com/jplane/aw-test/issues/43) found Dependabot
alerts and security updates disabled. The organization assessments researched
in [#53](https://github.com/jplane/aw-test/issues/53) do not directly apply to
this personally owned repository. Prepare a repository-scoped dependency
baseline rather than adopting an organization product or changing merge policy.

Add weekly version-update proposals for frontend npm, both uv projects, Actions
and the three Dockerfiles, retaining the package proxy feeds. Group minor/patch
version updates per entry, leave majors separate, and cap open version PRs at
five per entry. Security updates are a separate repository setting and are not
restricted to that schedule. All changes still need existing CI, independent
validation and manual merge; no agent authority or required check is changed.
Exclude generated GH-AW lock workflows from scheduled version updates and keep
their source/recompile path maintainer-owned.

The [operating guide](DEVELOPMENT.md#dependency-maintenance) explains alert
triage, manual and automated fixes, coverage limits and rollback. Configuration
must reach reviewed `main` before scheduled jobs are active. Local schema and
factory-policy checks passed, and both proxy metadata endpoints allowed anonymous
reads. Dependabot-runner feed access, Python graph coverage, update jobs, and
actual alert/security-update activation remain unverified. Docker base-image
version updates are not image scanning; additional coverage remains separate
planned work.

Review of [PR #183](https://github.com/jplane/aw-test/pull/183) identified that
schema validation does not establish hosted acceptance of anonymous registry
entries: [dependabot/dependabot-core#15149](https://github.com/dependabot/dependabot-core/issues/15149)
reports npm rejection. Retain the declarations because GitHub's documented
egress policy requires them for non-default hosts; removing only the declaration
is not a verified fix. Hosted acceptance of npm and Python entries remains a
rollout prerequisite, with no dummy credentials or feed bypass.

Also document a fresh trusted-main dispatch of Factory Validation Gate when
Dependabot event restrictions prevent automatic publication of the required
head-bound check. Repeat on head updates as needed rather than copying the
App key into Dependabot secrets or weakening validation. No workflow or
credential boundary changes are included.

## 2026-12-29: Show finalization and the collector checkpoint

The HUD's optional-review lane omitted work awaiting merge or verified
deployment. Rename it Finalize and include those states, including closed
issues awaiting rollout; keep validation blockers and the existing optional
approval and manual-merge policy unchanged. Remove the generic Partial and
Stale labels and show the last collector checkpoint instead. The collector
records failed usage reads and retries them.

Metrics are now best effort: history gaps, in-progress collector writes and
unlinked PRs no longer hide loaded values, so they can be incomplete without a
marker. Review rounds showed that a message and rule per failure kept growing
and missing cases. Use one rule instead: show what loaded, and for any failed
load show one warning and treat the Needs attention count as a lower bound.
Size and count limits are not failures: an earlier version of the rule warned
on them, and the newest-runs list is always truncated, so the warning never
cleared. Totals beyond a limit can be silently low. Old usage failures that the
collector no longer retries also no longer keep the warning on
([review](https://github.com/jplane/aw-test/pull/178)).
[Scheduler options](factory/collector-scheduling-research.md) are recorded as
research only.

The collector is configured for every 15 minutes, but scheduled runs at
[03:36](https://github.com/jplane/aw-test/actions/runs/52442258741) and
[11:36 UTC](https://github.com/jplane/aw-test/actions/runs/52512235930)
were eight hours apart; both succeeded. Another scheduled workflow also ran
late. GitHub documents that [scheduled runs may be delayed or dropped](https://docs.github.com/en/actions/how-tos/troubleshoot-workflows#scheduled-workflows-running-at-unexpected-times),
but the specific cause is unverified. Keep the existing triggers and investigate
with GitHub if the gap persists; do not assume a 15-minute freshness guarantee.
The changed projection and hosted display still need post-deployment verification.

## 2026-12-28: Remove abandoned automation probes

The unattended-delivery App probes were left on `main` after the manual-merge
cutover. The [actual worker probe](https://github.com/jplane/aw-test/pull/171)
already verified publication, CI, independent validation and automatic Copilot
review, so the App preflight, publication and review-request probes and their
dedicated tests are retired. Their workflows were disabled, their GitHub-stored
credentials and the obsolete tier switch were removed, and the active worker
publication token and validation App credentials were retained. Removing a
stored key or token does not revoke it at its issuer; owner actions are listed
in the [development guide](DEVELOPMENT.md).

Verified merged task branches and the unchanged, empty automation ledger
branch were deleted with expected-head checks. Closed unmerged work branches,
historical GitHub deployments and release artifacts remain. The three Azure
deployment configurations no longer include deleted relay resources; a
[dashboard deployment](https://github.com/jplane/aw-test/actions/runs/52377995996)
applied the cleaned configuration; subsequent
[live smoke](https://github.com/jplane/aw-test/actions/runs/52378322252) and
[lineage](https://github.com/jplane/aw-test/actions/runs/52378322708) passed.
An obsolete dashboard reader grant on the unmanaged historical `deployments`
table was removed, but the table remains: its contents and ownership need
operator review. No full foundation deployment was applied; the earlier what-if
limitations remain. The cleanup credential could not list installed Apps or
packages, so their owner must verify the old App and package inventory before
removing anything else.

## 2026-12-28: Remove the retired relay infrastructure

The [relay retirement](https://github.com/jplane/aw-test/pull/174) merged.
The [new publication](https://github.com/jplane/aw-test/actions/runs/52368507382)
contains only frontend, backend and dashboard images; their
[deployment](https://github.com/jplane/aw-test/actions/runs/52368877094)
and [live smoke](https://github.com/jplane/aw-test/actions/runs/52369628865)
passed. Disposable [PR #175](https://github.com/jplane/aw-test/pull/175)
passed CI and the independent App-bound validation check before being closed.
[Lineage reconciliation](https://github.com/jplane/aw-test/actions/runs/52369628876)
also passed.

After acceptance, the review webhook, relay Container App and empty resource
group, dedicated managed identities, relay-only role assignments and tables
were removed. The relay Key Vault secrets were soft-deleted. Shared storage,
app and dashboard resources, and the validation App, its key and the
`factory-review` environment remain. Deleting the stored dispatch token does
not revoke the GitHub credential at its issuer; issuer-side revocation remains
an operator task. The Actions event policy now names only the surviving
validation gate and retains its previous allowed events. A separate
[post-cleanup lineage run](https://github.com/jplane/aw-test/actions/runs/52370517944)
and [live smoke](https://github.com/jplane/aw-test/actions/runs/52370511558)
passed. The earlier full foundation what-if still has unresolved table-role
expressions and unrelated platform differences; it was not applied.

## 2026-12-28: Retire the obsolete review relay

The [release-reader compatibility PR](https://github.com/jplane/aw-test/pull/173)
merged before the producer transition. Its
[deployment](https://github.com/jplane/aw-test/actions/runs/52361445304)
succeeded and the compatible dashboard revision serves all traffic. The old review check is no longer
required, so the review-only workflow and relay can be removed while keeping
the App-bound `factory-validation` guard, its credentials and its
`factory-review` environment. Producers now emit three images; readers retain
historical four-image releases. Legacy Azure component-group configuration
continues to work during transition.

The lineage collector preserves verified relay receipts and records unresolved
relay parts as retired rather than inventing a deployment or indefinitely
blocking new work. Such incomplete historical deliveries are excluded from
cycle samples. Local deployment tests now exercise the dashboard component,
including rollout, recovery and rollback, rather than deleting that coverage.

Subscription what-if reported no resource deletions but included unrelated
platform differences and unresolved expressions. Existing collector,
dashboard, validation and Learn role-assignment principals were checked against
their named identities; existing dashboard and lineage table grants were also
verified. The table role expressions remain unsupported by what-if, so do not
apply the full foundation automatically. A temporary table-scoped reader grant
found no relay parts in the current lineage merge records; the grant was then
removed. The disposable Azure Table conditional-write contract also passed.
Post-merge deployment, smoke, and deletion of the identified relay-only webhook,
resources and data remain unverified. Shared storage and validation credentials
must not be deleted.

## 2026-12-28: Prepare release compatibility for relay retirement

The merged [dashboard cutover](https://github.com/jplane/aw-test/pull/168)
retains the independent validation guard and optional reviews. A disposable
[PR probe](https://github.com/jplane/aw-test/pull/172) passed CI, and a
[lineage reconciliation](https://github.com/jplane/aw-test/actions/runs/52360122787)
succeeded shortly after its dashboard CI completed; timing alone does not
prove which completion triggered it. A main-push
[run](https://github.com/jplane/aw-test/actions/runs/52359908190) was skipped.
The probe was closed without merging.

Release readers now accept either the existing four-image manifest or the
exact app-and-dashboard three-image manifest, validating every retained image
repository and digest. Producers still publish four images. This compatibility
step must be deployed before changing the producer, so older release receipts
remain verifiable during relay retirement and rollback. The three-image
producer, live deployment, historical lineage handling and relay removal
remain planned and unverified.

## 2026-12-28: Verify the publisher and cut over required checks

The [worker run](https://github.com/jplane/aw-test/actions/runs/52343630920)
published [probe #171](https://github.com/jplane/aw-test/pull/171) using the
new identity. Backend, frontend, dashboard, factory-policy and the App-bound
validation check passed on its head. Copilot
[reviewed that head automatically](https://github.com/jplane/aw-test/pull/171#pullrequestreview-6533807105).
The probe was closed without merging. Branch protection now requires those
four CI checks and `factory-validation`, not `factory-review`; admin
enforcement remains enabled, approvals remain optional and auto-merge is off.

The lineage workflow now also listens for completion of Factory Validation
Gate and the backend, frontend and dashboard CI workflows, so reconciliation
can observe each check before a subsequent push. Following the
[review finding](https://github.com/jplane/aw-test/pull/168#discussion_r5076889423),
CI completions only reconcile for pull request events, avoiding three extra
scans for pushes to `main`. Concurrency is job-scoped to prevent skipped push
events from displacing queued reconciliation. PRs targeting other branches
may still trigger runs; reconciliation checks out trusted default-branch code
and reads fresh metadata rather than executing producer content. Concurrent
events or rapid pushes can still be missed, and hosted behavior remains to be
verified after merge. The old review workflow and relay remain until their
consumers are removed.

## 2026-12-28: Publisher transition limitation

[Copilot review of #169](https://github.com/jplane/aw-test/pull/169#discussion_r5076410536)
identified that the still-required old review gate rejects the designated
owner's approval when the publisher is also that owner. Consequently, worker
PRs classified as elevated by that gate cannot pass until the old check is
removed. Leave those PRs unmerged; the validation check and real publisher
test must succeed before removing the old check. Automatic review of a
worker-created PR and the hosted publisher credentials remain unverified.

## 2026-12-28: Stage the independent validation check

The trusted validation workflow rejected a manifest-script edit on
[probe #165](https://github.com/jplane/aw-test/pull/165), accepted the restored
script, and ran again after retargeting. The independent App also passed an
[ordinary PR probe #166](https://github.com/jplane/aw-test/pull/166). Both
probes were closed without merging. Branch protection now requires
`factory-validation` from App 6304265 alongside the existing `factory-review`
and four CI checks; the old gate remains required during the transition.
The three disabled experimental branch-integrity, ledger-only and worker-only
rulesets were removed; the active Copilot review ruleset remains enabled.

The dashboard change in this PR targets the **subsequent** cutover, when
`factory-review` is no longer required: it recognizes the App-bound validation
check and labels explicit review requests as optional. Do not deploy this
dashboard change before that branch-protection change, or it could report
readiness while the old required gate is absent. Shared-head checks remain
commit-bound, not PR-specific.

The [real worker run](https://github.com/jplane/aw-test/actions/runs/52336342460)
created [draft #167](https://github.com/jplane/aw-test/pull/167) as
`github-actions[bot]`. Its frontend, backend, and dashboard PR runs entered
`action_required`; no validation check or Copilot review was visible in the
initial observation. Do not treat this as proof that automatic review works.
Publication identity and downstream event delivery still need resolution
before the cutover. The relay and existing credentials remain active.

## 2026-12-28: Simplify factory merge policy

The maintainer chose optional approvals for all PRs and manual merges, with
no standard/elevated distinction. The earlier unattended-merge experiment is
retired; its evidence remains below. In particular, the
[shared-head probe](https://github.com/jplane/aw-test/actions/runs/52319724474)
showed that the old approval check was not PR-specific.

The worker retains its existing publication boundaries and protected
responsibilities. A validation-only App check has been added alongside the
existing review gate to preserve the manifest guard without requiring an
approval. Neither the new check nor a change to live branch protection is
verified yet. The existing required review gate and Azure relay remain in
service until the replacement is tested on a separate PR and activated.

The [Copilot review ruleset](https://github.com/jplane/aw-test/rules) remains
active, but automatic review for factory-created PRs has not been demonstrated:
the App-authored [probe #144](https://github.com/jplane/aw-test/pull/144)
received no observed automatic review during its observation window. Keep
publication and review-request credentials until a representative end-to-end
test determines what is needed. The GH-AW Gallery was reviewed; this is a
bounded update to the existing coding worker rather than a new gallery workflow.

## 2026-12-28: Prepare a maintainer publication identity

The real [worker probe #167](https://github.com/jplane/aw-test/pull/167) was
created with `GITHUB_TOKEN`. Its frontend, backend, and dashboard CI runs
entered `action_required`, and no independent validation check was observed
on its head. No automatic Copilot review was observed initially. The
maintainer selected a dedicated fine-grained publication token rather than an
App publisher plus a separate requester. The compiled worker confines token
references to the issue recheck and Safe Outputs jobs; the existing path
policy and manual merge remain unchanged.

The token's repository-wide write grants and account lifecycle remain an
operator responsibility. This change is not evidence that CI or Copilot review
will work automatically: configure the main-restricted environment first,
then verify a separate worker PR after the reviewed workflow is merged. The
dashboard's fixed-branch association is not provenance. Retain the old gate
and relay until the replacement and publication behavior are verified.

The following experimental entries are historical descriptions, not current
operating instructions. Superseded local helpers have been removed.

## 2026-12-28: Shared-head check isolation failed

Two disposable drafts, [elevated #149](https://github.com/jplane/aw-test/pull/149)
and [ordinary #150](https://github.com/jplane/aw-test/pull/150), shared one
commit. The elevated PR first received a failing factory-review App check for
missing owner approval in [run 52319630665](https://github.com/jplane/aw-test/actions/runs/52319630665).
The ordinary PR then received a passing check in
[run 52319724474](https://github.com/jplane/aw-test/actions/runs/52319724474);
both PRs' status rollups displayed the later passing check. Both drafts were
closed without merging, and their unchanged branches were conditionally deleted.
We did not attempt a merge, so this is not a test of GitHub's final merge
decision. It does show the existing check alone cannot establish that the
displayed result was evaluated for a particular PR.

The experimental standard merge helper now rejects a head shared by another
open PR and repeats the check before requesting a merge. Inventory failures
also stop it. That is not atomic against a new PR appearing afterward, is not
wired into production, and does not protect human-initiated merges or repair
the existing App check. Do not enable unattended automation on this evidence;
the PR-specific elevated-owner enforcement boundary still needs a solution.

On a separate disposable protected base, GitHub accepted
`require_code_owner_reviews: true` with zero required approvals. Both an
[unowned-file PR #152](https://github.com/jplane/aw-test/pull/152) and an
[owned-file PR #151](https://github.com/jplane/aw-test/pull/151) merged into
that disposable base without reviews. As a negative control, changing only
the test base to one required approval blocked the unowned-file
[PR #153](https://github.com/jplane/aw-test/pull/153) without approval. The
test never merged into `main`; the control PR was closed, and all test
branches and their temporary protection were removed. In this repository,
zero required approvals with the code-owner flag did not provide the desired
PR-specific owner gate, while one approval also blocked an unowned change.
Do not treat this configuration as a fix.

The same isolated experiment with a repository ruleset and no bypass actors
also allowed an unowned [#154](https://github.com/jplane/aw-test/pull/154)
and owned [#155](https://github.com/jplane/aw-test/pull/155) change to merge
into the disposable base with zero required approvals. Changing that test
ruleset to one approval blocked unowned [#156](https://github.com/jplane/aw-test/pull/156).
The temporary ruleset and branches were removed; `main` was unchanged.
GitHub's [ruleset documentation](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets#required-reviewers)
also states that path-specific required-reviewer rules need teams and are not
available on user-owned repositories. A PR-specific elevated-owner boundary
compatible with unattended standard merges remains unresolved.

Another isolated test compared two PRs sharing a head but having different
GitHub-generated test-merge commits. A failing test-merge status blocked
[#158](https://github.com/jplane/aw-test/pull/158), even after a success was
posted on the shared head, while [#157](https://github.com/jplane/aw-test/pull/157)
merged into the disposable base. However, GitHub allowed
[#159](https://github.com/jplane/aw-test/pull/159) to merge into another
disposable base with only a shared-head success and no test-merge status: a
test-merge check alone cannot safely replace an existing head-bound check.
With a fresh context absent from the head, failures and missing statuses
blocked [#161](https://github.com/jplane/aw-test/pull/161) and
[#162](https://github.com/jplane/aw-test/pull/162). The positive control
[#160](https://github.com/jplane/aw-test/pull/160) was inconclusive: GitHub
regenerated its test merge during the merge attempts, so the posted success
no longer referred to the current test merge. These were commit-status probes,
not App-bound check-run probes. All temporary protection and branches were
removed; `main` was unchanged.

GitHub also marked #158 merged after #157's shared commit reached their test
base, despite blocking #158's own merge request. A PR's merged flag and merge
SHA alone therefore do not prove that the controller merged that particular
PR. The local, unwired delivery helper now requires an authenticated
PR-specific merge receipt before reporting publication or deployment. Its
durable receipt writer and reader remain unimplemented; uncertain merges must
fail closed rather than be inferred from GitHub's PR state.

## 2026-12-28: Observe a maintainer-requested review lifecycle

The [maintainer-token probe](https://github.com/jplane/aw-test/actions/runs/52317222944)
ran against the verified App-authored draft
[#147](https://github.com/jplane/aw-test/pull/147). GitHub recorded a
maintainer review request during the successful request step, and Copilot
submitted a `COMMENTED` review on the probe head after that step. CI passed;
the PR was closed without merging and its unchanged branch was conditionally
deleted. Timing and the matching head are evidence, not an atomic link between
the request and review.

During that review, REST's requested-reviewers list was empty while GraphQL
`reviewRequests` contained the Copilot bot; after completion GraphQL returned
an empty inventory. The experimental
request reader (local experiment, since removed) paginates this
GraphQL inventory and fails on incomplete, malformed or changed revisions.
Against a separate App-authored [probe #148](https://github.com/jplane/aw-test/pull/148)
and [maintainer request](https://github.com/jplane/aw-test/actions/runs/52317969460),
the reader returned false before the request, true while pending and false
after a current-head `COMMENTED` review. CI passed; that PR was also closed
without merge and its unchanged branch was conditionally deleted.
The reader is not connected to an automated gate: two observed lifecycles do
not establish complete pending-state coverage, freshness, or successful review.
The existing gate still requires an `APPROVED` review and therefore does not
accept this `COMMENTED` result. Review feedback integrity, approval semantics,
protected provenance and merge authority remain unresolved.

## 2026-12-28: Start standard-scope automation with fail-closed primitives

The proposed unattended standard-scope flow needs a positive path boundary and
a conditional PR-branch publication, not just the existing review classifier's
list of elevated paths. The new
[scope helper](https://github.com/jplane/aw-test/blob/f2fabcf/.github/aw/standard_scope.cjs) intersects a narrower standard
allowlist with the compiled worker policy and rejects incomplete file lists and
out-of-scope rename sources. The
[publication helper](https://github.com/jplane/aw-test/blob/f2fabcf/.github/aw/standard_publish.cjs) validates the patch and
uses GitHub's expected-head commit mutation. The
[round accounting helper](https://github.com/jplane/aw-test/blob/f2fabcf/.github/aw/standard_rounds.cjs) defines separate
two-round CI and five-round review limits. Focused tests run in factory-policy
CI. None of the helpers is connected to a workflow or authorizes a merge.

The worker now records a versioned digest of the admitted issue and, after
successful Safe Output publication, a separate receipt binding the run and
attempt to the PR returned by Safe Outputs. The
[admission verifier](https://github.com/jplane/aw-test/blob/f2fabcf/.github/aw/standard_admission.cjs) checks those
receipts, the unchanged issue and current PR against an activation boundary,
expected bot identity and complete ancestry evidence. A caller must still fetch
the unique artifacts for the correct run and attempt. Until the repair receipt
chain is connected to trusted, protected storage, only the original published
head is accepted; ancestry alone cannot authenticate later commits. The
[artifact helper](https://github.com/jplane/aw-test/blob/f2fabcf/.github/aw/standard_artifacts.cjs) checks their run,
repository and revision metadata and decodes only one bounded JSON member.
The [evidence evaluator](https://github.com/jplane/aw-test/blob/f2fabcf/.github/aw/standard_evidence.cjs) treats a PR's
run marker only as a lookup hint, rechecks live issue, PR and file data, and
rejects admission revocation events. Event propagation and later changes can
still race the check; this helper does not itself enforce merge policy.

The worker's PR Safe Output can use a separate GitHub App only when
`FACTORY_STANDARD_AUTOMATION_ENABLED` is `true`; it remains off by default.
Missing App credentials stop publication rather than silently enrolling a
different author. The generated handler requests contents, issues and
pull-request write permissions, scoped to this repository. The new
`FACTORY_AUTOMATION_APP_PRIVATE_KEY` secret is referenced only by the trusted
pre-publication check and the pinned
`actions/create-github-app-token@f418cff399f7aef4c2f0ad47e25ca7a6abbdd6fc`
Safe Output step, not the agent job. Both jobs use the existing
main-restricted `aw-test-dev-otel` environment. When enabled the App would
publish all new worker PRs, including elevated drafts; the independent
branch-based factory-review gate still requires the designated owner's
approval for elevated files. The owner has registered and installed the
separate App and configured the protected environment; its permissions, event
triggers and signed publication still need a live test.

The owner created the ledger branch and three disabled App-only and
no-bypass rulesets. A main-only
[App preflight](https://github.com/jplane/aw-test/blob/c7c0ca9e4aaf19c0da0e44cd74ed4e80964d5c10/.github/workflows/factory-app-preflight.yml) will verify a
repository-scoped token against the App ID recorded in both bypass lists
(`6427084`) and the intended permissions without making repository writes.
The preflight was merged in [#142](https://github.com/jplane/aw-test/pull/142)
and [passed from `main`](https://github.com/jplane/aw-test/actions/runs/52285063372).
The App is `aw-test-factory-automation` and its bot ID is `374531183`. This
does not prove App signing, branch rules, or downstream events. The ledger genesis
commit `2e717335b7f92065191f5dfef2e3ae044dd96f1c` was read back with an empty
`ledger/issues` tree; its protection and future history remain unverified. A
read-only live invocation of the history auditor confirmed the same head and
tree `62c7467d0dc8411e44bdce8b450b0287ec14908e` with no later commits; it does
not validate authenticated writes or active protection.

The [publication probe](https://github.com/jplane/aw-test/actions/runs/52286760570)
created draft [PR #144](https://github.com/jplane/aw-test/pull/144) with a
GitHub-verified commit authored by that App. CI passed for the App-created
PR, but no automatic Copilot review was visible during a ten-minute
observation. The separate [review-request probe](https://github.com/jplane/aw-test/actions/runs/52292169407)
failed with `ACTOR_INELIGIBLE`: GitHub reported that the App actor lacks an
eligible Copilot license or is blocked by policy. A request using the
authenticated maintainer instead produced a current-head `COMMENTED` review
with no open issues. The probe PR was closed without merging and its unchanged
branch was conditionally deleted. These probes do not exercise protected worker
branches or merging.

GitHub documents [Copilot approvals](https://docs.github.com/en/copilot/how-tos/use-copilot-agents/use-code-review#pull-request-approvals-from-copilot)
as a current-review signal that is dismissed on new commits. The
[review helper](https://github.com/jplane/aw-test/blob/f2fabcf/.github/aw/standard_review.cjs) requires such an approval,
complete review and thread inventories, and no unresolved threads; it rejects
explicit incomplete-review messages. It is not a proof of file coverage.
The [review evidence reader](https://github.com/jplane/aw-test/blob/f2fabcf/.github/aw/standard_review_evidence.cjs)
paginates threads, checks pending requests and rechecks the PR revision.
Recent reviews on [#140](https://github.com/jplane/aw-test/pull/140) and
[#138](https://github.com/jplane/aw-test/pull/138) used `COMMENTED`, not
`APPROVED`. GitHub documents that approvals are off by default and require
repository configuration. The owner's UI presents an approval setting that
may also allow those approvals to count toward merge requirements; it remains
disabled until its effect is verified without weakening human-review policy.
The existing helper consequently cannot accept the observed `COMMENTED`
reviews. A trustworthy unattended completion signal, incomplete-review
behavior and freshness still need verification.

On [preflight PR #142](https://github.com/jplane/aw-test/pull/142), GitHub's
[Copilot review request API](https://docs.github.com/en/rest/pulls/copilot-code-review)
reported an existing pending request while the REST requested-reviewer list and
submitted reviews were empty. A missing list entry is therefore not evidence
that review has completed or that another request is safe. The request response
alone does not bind completion to the current head; the eventual review and
thread evidence still need validation. An in-progress GitHub Actions check
named `copilot-pull-request-reviewer` was visible for that head and PR, but
one observation does not establish that checks cover every pending request.
The eventual review on that PR was `COMMENTED` with no open issues, not an
approval; it called for maintainer verification of the external environment
and post-merge preflight.
The [review evidence reader](https://github.com/jplane/aw-test/blob/f2fabcf/.github/aw/standard_review_evidence.cjs) now
fails closed without an independently verified pending-status reader; no
production implementation is connected yet.

The [GH-AW finisher guidance](https://github.com/github/gh-aw/blob/main/.github/aw/pr-finisher.md)
requires verified team-member feedback. The repository collaborator-permission
API returned `none` for `copilot-pull-request-reviewer[bot]`. A supported way
to authorize Copilot feedback without weakening integrity filtering remains
unverified; do not expose the comments to an agent as a workaround.
The [gateway pinned by the worker](https://github.com/github/gh-aw-mcpg/blob/v0.6.0/guards/github-guard/rust-guard/src/labels/helpers.rs)
trusts the Copilot coding agent but does not list the distinct code-review bot
among its built-in trusted actors; the review API reports that bot as
`CONTRIBUTOR` on [#140](https://github.com/jplane/aw-test/pull/140).
The newer [gateway v0.6.1](https://github.com/github/gh-aw-mcpg/blob/v0.6.1/guards/github-guard/rust-guard/src/labels/helpers.rs)
also omits that reviewer from its built-in trusted actors, so upgrading alone
does not establish the missing authorization.
[Copilot automations](https://docs.github.com/en/copilot/concepts/agent-capabilities/agent-powered-workflows-and-operations/about-automations)
are documented for private and internal repositories only; this repository
is public.

The [CI evidence reader](https://github.com/jplane/aw-test/blob/f2fabcf/.github/aw/standard_ci.cjs) classifies the four
required GitHub Actions checks for an exact PR head, distinguishing failures
that might be repaired from pending, canceled and ambiguous results. It
rechecks the PR revision and is not connected to a finisher. The classifier
accepted the existing successful checks on
[#140](https://github.com/jplane/aw-test/pull/140). The required checks also
passed on App-created [#144](https://github.com/jplane/aw-test/pull/144);
reruns and event timing still require further testing.

The [standard gate prototype](https://github.com/jplane/aw-test/blob/f2fabcf/.github/workflows/factory-standard-gate.yml)
is hard-disabled. GitHub check results attach to commits, so a pass-through
success for a non-enrolled PR could also apply to an automation candidate
with the same head. The prototype deliberately fails non-App PRs and must not
be made required or enabled until this isolation issue, elevated and ordinary
PR behavior, event reconciliation and external-state races are resolved and
tested. It neither enrolls PRs in auto-merge nor resolves review feedback.

The [ledger helper](https://github.com/jplane/aw-test/blob/f2fabcf/.github/aw/standard_ledger.cjs) reserves rounds using
an expected-head commit to a separate branch, so concurrent reservations do
not silently overwrite one another. It can record a reserved repair only after
checking the current PR head, App-authored verified commit and direct parent;
the [chain matcher](https://github.com/jplane/aw-test/blob/f2fabcf/.github/aw/standard_repair_chain.cjs) requires a receipt
for every later commit. These helpers are not connected to a workflow and
cannot establish ledger trust on their own. Before use, the ledger branch must
be protected against unauthorized writes. Recovery after a crash
between publication and recording checks a signed commit's reservation
fingerprint and exact parent; it has only been tested with mocked GitHub
responses. Until ledger protection, App signing and recovery are verified
live, the admission verifier rejects every later head.
The [protection audit](https://github.com/jplane/aw-test/blob/f2fabcf/.github/aw/standard_protection.cjs) requires
effective creation, update and deletion rules with only the automation App
allowed to bypass them, on separate exact ledger and worker-branch patterns.
Reading bypass actors requires a ruleset administrator; do not grant the
automation App administration permissions just to run this audit. Its checks
do not establish the ledger's initial history or protect against an
administrator later changing the rules, and have not yet been verified
against the automation App. An isolated ruleset on the unused ledger
ref was created with the existing review App solely to verify the API schema,
then removed; no App permissions were changed. GitHub omitted the update
rule's fork-sync parameter even when explicitly supplied. The audit therefore
requires this repository to remain a non-fork, rejects an explicit enabled
value and unknown update parameters, and does not rely on that omitted
parameter to protect a fork. A second isolated probe rejected creation by the
repository administrator with App-only bypass, while the same creation
succeeded after removing the rule; the temporary branch and rule were removed.
App-authorized bypass and ledger history are still unverified.

The proposed merge path has since changed: a
PR-specific controller helper (local experiment, since removed) rechecks
admission, CI, review, base and PR state before requesting a GitHub merge with
the evaluated head as a precondition. The helper is not wired to a workflow:
its required authority check has no production implementation yet, and App
identity, branch protection, review access and live merge behavior remain
unverified. This replaces neither the existing factory-review gate nor
GitHub's required checks. A head precondition cannot atomically guard an
issue edit or review change, and cancellation after the final decision is
best-effort. The planned strict base requirement also affects human PRs and
must not be enabled until protected worker-branch updates and their provenance
are verified. A read-only
base-evidence helper (local experiment, since removed) distinguishes current,
behind, conflicted and pending PRs without updating a branch; its use in the
unwired merge helper does not establish a safe update mechanism. The separate
base-update request helper (local experiment, since removed) requires
a durable, mutually exclusive ledger reservation and an expected head before
requesting GitHub's asynchronous update. A 202 response is only a request,
not evidence of an updated branch. A reserved test-merge tree, signed
two-parent receipt and interrupted-request recovery have focused mock tests;
the mixed-history verifier (local experiment, since removed) follows
recorded repair and base-update parents. These helpers are not wired into
admission or a workflow: actual App signing, test-merge retention, protected
ledger trust and recovery remain unverified live. A separate
ledger ancestry audit (local experiment, since removed) checks
mocked App-signed, single-file commits and reservation/receipt transitions
back to an empty, pinned genesis. It does not establish branch protection,
and an exact-head audited reader exists but is not used by the existing ledger
writers or verified against a live App. Full history is reread for each audit;
its rate-limit and scaling behavior remain unverified. A separate
worker-protection audit (local experiment, since removed)
requires the existing narrowly scoped App-bypass rules plus separate
no-bypass deletion and force-push rules for ledger and worker branches.
It checks declarations and the effective rules on existing branches, but is
integrated into the administrator audit and rejects the currently disabled
rulesets. Positive live verification remains outstanding. This conservative
design prevents automatic worker-branch deletion.
A separate
main-protection evidence evaluator (local experiment, since removed)
rejects non-strict protection, missing required App-bound checks and incomplete
or bypassable main ruleset evidence while allowing the separate, narrowly
scoped factory-branch bypass rules. It is not connected to the merge helper and
cannot establish the live caller's identity or prevent later rule changes.
An administrator-read probe confirmed that the current non-strict `main`
configuration is rejected; App-authorized operation remains untested.

The [publication reader](https://github.com/jplane/aw-test/blob/f2fabcf/.github/aw/standard_publication.cjs) selects the
exact-commit push run and reuses the existing immutable release verifier. It
distinguishes missing, pending, failed and canceled publication; the verifier
also read the receipt and registry manifest for
[run 52181010914](https://github.com/jplane/aw-test/actions/runs/52181010914).
The [deployment classifier](https://github.com/jplane/aw-test/blob/f2fabcf/.github/aw/standard_deployment.cjs) correlates
an independently verified publication with complete Azure component receipts
for the exact merge commit and publication attempt. It distinguishes verified
deployment, verified unchanged inputs and missing evidence; it does not treat
a successful workflow as deployment. A
[bounded read-only Table reader](https://github.com/jplane/aw-test/blob/f2fabcf/.github/aw/standard_deployment_evidence.py)
and [delivery evaluator](https://github.com/jplane/aw-test/blob/f2fabcf/.github/aw/standard_delivery.cjs) connect those
steps. A manual [delivery report](../.github/workflows/factory-delivery-report.yml)
uses the existing lineage identity, but is not an unattended controller. The
deployment workflow now
records a bounded per-component outcome tied to its verified publication,
without treating a successful job as proof of deployment. The
[outcome reader](https://github.com/jplane/aw-test/blob/f2fabcf/.github/aw/standard_deploy_outcomes.cjs) can distinguish
failed, canceled and not-started automatic deployments. These new artifacts
need a post-merge live test; old runs will not have them. The local Azure
account lacked permission to read the deployment tables, so the Table reader
has only mock tests and needs live verification with the existing lineage
identity. Superseded publications still need explicit reconciliation.

The [GH-AW v1.5.6 PR-push handler](https://github.com/github/gh-aw/blob/v1.5.6/actions/setup/js/push_to_pull_request_branch.cjs)
does not pass the evaluated PR head as an expected remote head to its signed
push helper, so the proposed finisher cannot rely on that handler alone for
the required atomic publication. The custom primitive still needs a trusted
caller, real App credentials, and live concurrency testing. Copilot review
completion and coverage evidence, durable admission and atomic retry state, the
App-bound auto-merge gate, and deployment reporting also remain unverified
or unimplemented. Unattended operation is not enabled; existing standard and
elevated review policies remain unchanged.

## 2026-12-28: Verify the separate automation identity before rollout

The unattended standard-scope design needs a separate App, but its key is
restricted to `main`, so a PR branch cannot prove the installation. The owner
registered App `6427084` and selected it in the disabled
[ledger](https://github.com/jplane/aw-test/rules/30678029) and
[worker](https://github.com/jplane/aw-test/rules/30678085) rulesets. A manual,
main-only [preflight](https://github.com/jplane/aw-test/blob/c7c0ca9e4aaf19c0da0e44cd74ed4e80964d5c10/.github/workflows/factory-app-preflight.yml) requests
a repository-scoped token and checks App identity and permissions without
writing repository content. [Run 52285063372](https://github.com/jplane/aw-test/actions/runs/52285063372)
passed from `main` and verified the App and its repository-scoped token.

The separate, manually dispatched
[publication probe](https://github.com/jplane/aw-test/blob/c7c0ca9e4aaf19c0da0e44cd74ed4e80964d5c10/.github/workflows/factory-app-publication-probe.yml)
is designed to create a signed, App-authored draft PR with a fixed temporary
file. [Run 52286760570](https://github.com/jplane/aw-test/actions/runs/52286760570)
created [draft PR #144](https://github.com/jplane/aw-test/pull/144) with a
verified App-authored commit; CI passed. No automatic Copilot review appeared
during ten minutes. The [App review-request probe](https://github.com/jplane/aw-test/actions/runs/52292169407)
failed with `ACTOR_INELIGIBLE`; a maintainer-requested review completed as
`COMMENTED` instead. The PR was closed without merging and its branch was
conditionally deleted. Protected branch updates, review feedback handling and
automated merging remain unverified; the new rulesets and unattended
automation remain disabled.

The [App review-request probe](https://github.com/jplane/aw-test/actions/runs/52292169407)
returned `ACTOR_INELIGIBLE`, while the licensed maintainer's direct request
produced a current-head `COMMENTED` review on #144. The probe PR was closed
without merging and its unchanged branch was conditionally deleted. A separate
manual probe path now accepts a repository-scoped maintainer fine-grained token
in a dedicated main-restricted environment, not shared with agent jobs. Only
the designated maintainer can dispatch or rerun it. The request's head checks
are best-effort; a separate manual review-commit and timing check is documented,
but cannot atomically attribute a review to a particular request.
Requester jobs have separate concurrency groups so an App dispatch cannot
replace a pending maintainer probe. Live scope, eligibility and rotation remain
unverified. The repository UI indicates that enabling Copilot approval may
also make it count toward merge requirements, so that behavior needs
verification before enabling it. None of this resolves the integrity gateway
or merge controller.

## 2026-12-27: Separate app responsibilities and expand reviewed worker drafts

The coding worker could not complete [issue #130](https://github.com/jplane/aw-test/issues/130):
[run 52158151629](https://github.com/jplane/aw-test/actions/runs/52158151629)
reported that presenting an already selected account required a protected app
shell file. The app shell and project request construction now have feature
boundaries, while sign-in, authenticated transport, and owner/tenant filtering
remain protected responsibilities. Security regressions remain outside the
worker allowlist, including paginated cross-owner and cross-tenant checks.

The worker can propose non-security changes to `App.tsx`, `api.ts`, and
`project_routes.py` as elevated drafts. The trusted review classifier requires
designated-owner approval on the current head; a path gate cannot determine
whether an allowed edit changes security behavior, so the owner must review
that invariant. Standard-scope human review remains a working agreement, not
an enforced branch-protection requirement. A policy-blocked agent now requests
an issue comment and reports incomplete, subject to detection and issue recheck.
The [scope guide](factory/worker-scope.md) records the boundaries and the
limitations of this handoff. Live verification on separate post-merge issues,
including the elevated approval and blocked-comment path, remains planned.

## 2026-12-27: Close only explicitly resolved worker issues

Run [52134967141](https://github.com/jplane/aw-test/actions/runs/52134967141)
correctly reported incomplete work on [issue #68](https://github.com/jplane/aw-test/issues/68)
because the requested change touched protected worker policy and tests; no PR
was created. The worker's generic `Refs` body text could not close completed
issues, while enabling automatic closure would also close issues left open by
partial or research-only work. Keep `auto-close-issue: false` and require a
dedicated relationship section: `Closes #N` only for issues fully resolved by
the PR, `Related to #N` for unresolved related issues, and no relationship for
incidental mentions. Closing references stay out of narrative text because
even a negated closing phrase can close an issue; [PR #77](https://github.com/jplane/aw-test/pull/77)
demonstrated that failure mode. Focused prompt-contract regressions cover
resolved, partial/research, incidental, and multiple-issue cases. The
historical review found that merged [PR #65](https://github.com/jplane/aw-test/pull/65)
used reference-only wording for [issue #46](https://github.com/jplane/aw-test/issues/46);
a maintainer later closed #46, and its `factory:ready` label remains.

Retain `factory:ready` on closed issues as historical maintainer-approval
metadata. The worker requires an open issue both at the triggering event and
in a fresh GitHub API recheck, including when closure races the event. The
[admission regressions](../.github/aw/test_worker_scope.py) cover those cases.
Reopening does not trigger the label-only workflow; maintainers must review
the updated acceptance criteria and remove then reapply the label to requeue.
This policy is documented in the [worker scope guide](factory/worker-scope.md).

The supervised trial confirmed the emitted relationship and merge-time behavior.
Worker [run 52141309952](https://github.com/jplane/aw-test/actions/runs/52141309952)
created [PR #125](https://github.com/jplane/aw-test/pull/125) for disposable
[issue #123](https://github.com/jplane/aw-test/issues/123), with a native
GitHub closing reference for #123 in its dedicated issue-relationships section.
GitHub reported #123 as a closing reference. Merging PR #125 into `main`
closed #123, and the issue retains `factory:ready` as historical approval
metadata.

Reapplying `factory:ready` to closed #123 triggered
[run 52142554951](https://github.com/jplane/aw-test/actions/runs/52142554951).
The admission check did not record or publish an admission receipt, and the
agent, detection, recheck, and safe-output jobs were skipped. No additional PR
was created. This verifies rejection at event-time admission for a closed issue;
the regression tests also cover an issue closed after the event snapshot.
[PR #124](https://github.com/jplane/aw-test/pull/124) merged the final
documentation and admission-test follow-up; #68's acceptance criteria are complete.

## 2026-12-27: Test worker requeue admission boundaries

Review of [PR #124](https://github.com/jplane/aw-test/pull/124#discussion_r5067464166)
found the eligibility harness lacked a closed-event/open-live case, which could
not independently protect the event-state guard. The regression now checks this
case for both admission checks. A related
[review note](https://github.com/jplane/aw-test/pull/124#discussion_r5067464183)
identified that relabeling cannot admit an issue with an existing worker PR.
The worker already rejects any PR on the issue's factory branch regardless of
state; the test now covers open, closed and merged PRs, and the worker-scope
guide makes this requeue limitation explicit. No runtime workflow behavior
changed. A live requeue with a prior worker PR was not separately exercised;
the closed-issue rejection was verified by run
[52142554951](https://github.com/jplane/aw-test/actions/runs/52142554951).

## 2026-12-27: Treat a merged PR as a UX publication no-op

[Issue #120](https://github.com/jplane/aw-test/issues/120) reported a
pre-agent failure in the UX screenshot publisher. Its capture run succeeded,
but PR #119 merged while publication was starting, so the trusted validator
rejected the now-closed PR instead of emitting the configured no-op. The
[validator](../.github/aw/ux_artifact_validation.cjs) now returns no-op for a
PR that is no longer eligible, and the [publisher classifier](../.github/workflows/ux-screenshot-publish.yml)
skips closed or otherwise ineligible PRs. Publication remains limited to open,
same-repository PRs targeting `main`; live verification on a later capture
remains unverified.

## 2026-12-27: Keep requeued issues out of completed cycles

The [review summary](https://github.com/jplane/aw-test/pull/117#pullrequestreview-6521663795)
identified two ways an old merge could hide active work. The HUD now checks
the return to Backlog as well as ready and reopen times. When live GitHub
state contradicts the collector, the issue stays visible without a stale
age or cycle sample. [Projection](../src/factory/dashboard/test_lineage.py)
and [event replay](../scripts/test_collect_lineage.py) tests cover collector
lag, pending rollouts, label cleanup after closure and delivery of rework.
Live verification remains pending.

## 2026-12-27: Exclude closed PR intervals and cover keyboard refresh

The [review summary](https://github.com/jplane/aw-test/pull/117#pullrequestreview-6521607329)
identified waits that could include time when a PR was closed. The
[collector](../scripts/test_collect_lineage.py) and
[HUD](../src/factory/dashboard/test_lineage.py) now read event history for
each linked open PR and use the latest confirmed reopen as the earliest
possible stage start. Live event timing remains unverified.

The [UI tests](../src/factory/dashboard/test_ui.cjs) now exercise focus
restoration across automatic refresh. Chromium confirmed that the existing
UI focuses replacement controls and links, falls back to the panel when a
control disappears, and leaves focus outside the panel alone.

## 2026-12-27: Recover review rounds between collector passes

The [review summary](https://github.com/jplane/aw-test/pull/117#pullrequestreview-6521551324)
identified a stale Validate age when approval and a renewed change request
arrived between polls on the same head. The HUD and collector now use the
new block's start when checks had already cleared. [Projection](../src/factory/dashboard/test_lineage.py)
and [collector](../scripts/test_collect_lineage.py) regressions cover the
missed round without resetting continuous waits. Review policy is unchanged;
live verification remains pending.

## 2026-12-27: Keep overlapping review waits continuous

The [review summary](https://github.com/jplane/aw-test/pull/117#pullrequestreview-6521486755)
led to two reproducible timing errors. A dismissed request could hide the
start of an overlapping block, or restart the wait after a newer approval.
The HUD and collector now use the earlier of dismissal and the reviewer's
next decision, then combine overlapping requests. [HUD](../src/factory/dashboard/test_lineage.py)
and [collector](../scripts/test_collect_lineage.py) regressions cover both
clocks. Approval policy is unchanged. Live verification remains pending.

## 2026-12-27: Retire stale links when a PR leaves main

The [review summary](https://github.com/jplane/aw-test/pull/117#pullrequestreview-6521446513)
identified a verified cycle that could stay hidden after a PR changed base.
The collector now rechecks previously open PRs and clears active links on a
confirmed move off `main`. The HUD excludes those PRs even if their head SHA
is unchanged. [Collector](../scripts/test_collect_lineage.py) and
[snapshot](../src/factory/dashboard/test_feature_heads.py) regressions cover
missed updates, failed reads and a return to `main`. Live verification remains
pending.

## 2026-12-27: Exclude dismissed change requests from approval wait

The [review summary](https://github.com/jplane/aw-test/pull/117#pullrequestreview-6521401587)
identified an inflated wait when GitHub replaced a sole change request with
`DISMISSED`. The HUD now matches the review ID to the
[dismissal event](https://docs.github.com/en/rest/using-the-rest-api/issue-event-types#review_dismissed)
and uses the last blocker clearance, or shows an unknown age if evidence is
incomplete. [Regression cases](../src/factory/dashboard/test_lineage.py)
cover sole and overlapping blockers. Review policy is unchanged; live
dismissal timing remains unverified.

## 2026-12-27: Preserve blockers during partial reads

The [review summary](https://github.com/jplane/aw-test/pull/117#pullrequestreview-6521333650)
prompted tests where incomplete check results hid a known failure or a
reviewer's change request. Both remain visible without advancing the PR.
Explicit owner requests now affect the wait clock, and a prior review round
cannot supply a new request's age. [Projection](../src/factory/dashboard/test_lineage.py)
and [Focus](../src/factory/dashboard/test_ui.cjs) regressions cover these
cases. The review gate is unchanged; live acceptance remains pending.

## 2026-12-27: Reconcile human decisions and newer worker attempts

The [review summary](https://github.com/jplane/aw-test/pull/117#pullrequestreview-6521271644)
prompted tests of a human requesting changes after checks passed and a
newer worker finishing between polls. The collector and HUD now use the
same human decisions. The HUD distinguishes mandatory waits from explicit
requests and suppresses superseded failures only for matching admissions.
The review gate and worker permissions are unchanged. See the
[collector](../scripts/test_collect_lineage.py), [projection](../src/factory/dashboard/test_lineage.py)
and [attention](../src/factory/dashboard/test_ui.cjs) regressions. Live
verification remains pending rollout approval.

## 2026-12-26: Reconcile missing PRs before counting a delivery

The [review summary](https://github.com/jplane/aw-test/pull/117#pullrequestreview-6519098107)
prompted a replay of GitHub and collector snapshots that disagreed. A PR
leaving the open list could prematurely restore a previous cycle, while closing
the issue could hide a still-open PR. Defer the affected sample until the
collector confirms the PR outcome, and derive shipping readiness from PRs.
Match worker timeouts to the admitted attempt rather than showing Ready.
[Projection](../src/factory/dashboard/test_lineage.py) and
[attention](../src/factory/dashboard/test_ui.cjs) tests cover these cases.
Live acceptance remains pending rollout approval.

## 2026-12-26: Distinguish unchanged releases from pending work

The [review summary](https://github.com/jplane/aw-test/pull/117#pullrequestreview-6519005993)
identified missing startup alerts and ambiguous delivery waits. A new PR
could hide an earlier pending release, and an unchanged component left no
durable outcome for the collector. Keep pending PRs independent of rework.
Record verified no-ops separately from changed deployments, without updating
the serving receipt or counting a cycle for no-op-only work. Surface failed
workflow starts even before admission. [Deployment](../scripts/test_azure_deploy.py),
[lineage](../src/factory/dashboard/test_lineage.py) and
[UI](../src/factory/dashboard/test_ui.cjs) fixtures exercise these paths.
Live receipt verification still requires the separate rollout.

## 2026-12-26: Recover worker links and qualify attention counts

The [review summary](https://github.com/jplane/aw-test/pull/117#pullrequestreview-6518955267)
flagged missing worker links and incomplete reads. Cached spend could prevent
a second admission read, and a retry could lack a closing reference.
[PR #114](https://github.com/jplane/aw-test/pull/114) illustrates the
non-closing branch convention. Recheck the attempt receipt and require a
unique same-repository bot PR within the admitted retry before linking it.
The HUD now distinguishes partial alert coverage from an empty queue.
[Collector](../scripts/test_collect_lineage.py) and [UI](../src/factory/dashboard/test_ui.cjs)
regressions cover these paths. A live post-cutover retry remains unverified.

## 2026-12-26: Keep lineage maintenance independent of HUD limits

[Review of #117](https://github.com/jplane/aw-test/pull/117#discussion_r5064231669)
identified a recovery loop: the dashboard read limit stopped the collector
before it could prune records or clear the writing flag. The collector now
pages through evidence under its own deadline and archives first-ready
anchors before retiring resolved issue rows. The HUD keeps its read limit
and suppresses incomplete cycles. [Local regressions](../scripts/test_collect_lineage.py)
exercise oversized partitions, interrupted cleanup and reopening. Live
Table behavior remains pending the [approved cutover](AZURE.md#factory-lineage-cutover).

## 2026-12-26: Recover attempt gaps and preserve review decisions

[Interrupted collection](https://github.com/jplane/aw-test/pull/117#discussion_r5064188052)
could leave a missing attempt behind a saved retry. Replay now continues
past saved attempts within the recovery window. The HUD also uses each
reviewer's [latest decisive review](https://github.com/jplane/aw-test/pull/117#discussion_r5064188063)
before checking the approval SHA, so a push cannot hide requested changes.
The independent review gate is unchanged. [Replay](../scripts/test_collect_lineage.py)
and [review transitions](../src/factory/dashboard/test_lineage.py) are covered
locally; live cutover remains pending.

## 2026-12-26: Keep issue evidence through resolution

[Retention review](https://github.com/jplane/aw-test/pull/117#discussion_r5064141780)
showed that pruning individual records could erase handoffs and earlier
deliveries while an issue was still open. The collector now checks all
linked issues before deleting those records. [Approval timing](https://github.com/jplane/aw-test/pull/117#discussion_r5064141800)
uses current review requests rather than counting time spent waiting to merge.
[Nested GitHub reads](https://github.com/jplane/aw-test/pull/117#discussion_r5064141813)
share the snapshot deadline without shortening independent Learn reads.
The [retention test](../scripts/test_collect_lineage.py) uses an isolated
Table double. Live cleanup remains unverified pending rollout approval.

## 2026-12-26: Keep rework and retries in the delivery record

[Review of #117](https://github.com/jplane/aw-test/pull/117#discussion_r5064082025)
found that the reporting window could hide missed runs and retries. Replay
from the checkpoint, refresh unfinished attempts, and keep ambiguous rerun
usage out of totals. [Reopened work](https://github.com/jplane/aw-test/pull/117#discussion_r5064082069)
now remains active until a later merge and verified delivery. Unknown PR
links suppress cycle samples, and stale Learn responses cannot replace newer
findings. See the [collector](../scripts/test_collect_lineage.py),
[projection](../src/factory/dashboard/test_lineage.py) and
[refresh](../src/factory/dashboard/test_ui.cjs) regressions.
Live reconciliation remains gated by the original cutover approval.

## 2026-12-26: Track an issue through deployment

The former HUD mixed runs, issues and PRs; drafts could appear twice and
the cycle metric had no complete inputs. [Issue #76](https://github.com/jplane/aw-test/issues/76)
links to [merged PR #77](https://github.com/jplane/aw-test/pull/77) before the
deployment history contract. [Worker run](https://github.com/jplane/aw-test/actions/runs/52020671144)
created [PR #114](https://github.com/jplane/aw-test/pull/114), which closed
without merge. Neither is a new delivery sample.

Choose forward-only [lineage](../scripts/collect_lineage.py) with an admission
receipt, trusted PR results and verified component events. The
[gallery metrics example](https://github.github.com/gh-aw/gallery/metrics-analytics/)
informed bounded collection. Use a deterministic, main-only OIDC job instead
of an agent or repo memory for the joins. The worker still uses safe outputs;
review policy is unchanged. The [HUD](../src/factory/dashboard/README.md)
stays read-only and sends log/trace investigation to Azure.

Local evidence: [collector replay](../scripts/test_collect_lineage.py),
[stage tests](../src/factory/dashboard/test_lineage.py) and
[synthetic Flow](images/factory-dashboard.png). Separate rollout approval,
role verification, deployed cleanup and a new issue through its actual
release remain pending. Follow the [cutover procedure](AZURE.md#factory-lineage-cutover).

## 2026-12-26: Restore detection reporting alongside telemetry

The maintainer chose to retain GH-AW's detection tracking issue as a visible
review queue alongside Azure telemetry. The four workflow sources restore
`report-as-issue` without disabling telemetry or detection. The generated
conclusion jobs need issue-write permission; agent jobs remain read-only, and
the UX reusable caller already grants the required permission. This changes
reporting, not detection enforcement or merge policy. No gallery workflow was
used: this is a targeted configuration change to existing workflows.

The [coding worker](https://github.com/jplane/aw-test/actions/runs/52020671144)
was triggered by [#113](https://github.com/jplane/aw-test/issues/113), and
the [research workflow](https://github.com/jplane/aw-test/actions/runs/52020638660)
was dispatched for [#43](https://github.com/jplane/aw-test/issues/43). Both
runs succeeded, executed detection with no threats reported, and exported
spans visible in Azure. The worker created
[draft #114](https://github.com/jplane/aw-test/pull/114), and the researcher
[commented on #43](https://github.com/jplane/aw-test/issues/43#issuecomment-8105548310).
These runs use the previous main configuration, which does not report detection
to issues. The reporting change requires review, merge and a separate
post-merge run; actual warning/failure reporting remains unverified. Azure
alerts are not configured.

## 2026-12-26: Verify the factory telemetry rollout

The dashboard and relay telemetry revisions are deployed, and the dedicated
writer has DCR-scoped Metrics Publisher access and main-only GitHub federation.
Azure contains bounded service spans and logs; the factory dashboard metric
query returned samples, while the relay had no samples in the latest 15-minute
window. A dashboard read error was observed, but its underlying exception was
not retained and its cause remains unverified. The
[live smoke](https://github.com/jplane/aw-test/actions/runs/52019147982) passed.
The isolated telemetry validation job `aw-test-dev-telemetry-validation-ny7v4jp`
verified 30 spans, 30 logs, 30 correlated pairs and 30 histogram observations;
its cleanup succeeded.

The [UX artifact run](https://github.com/jplane/aw-test/actions/runs/51960310235)
executed detection and exported spans. A recent Learn run exchanged the
identity token, but skipped its agent and detection; Learn coverage remains
unverified. [#47](https://github.com/jplane/aw-test/issues/47) was already
closed, so its closure is not evidence that all replacement signals were
verified. No policy or workflow authority changed.

## 2026-12-26: Dashboard deployment evidence and presentation

The dashboard replaces publication counts with verified component deployment
events, excludes rollbacks and unchanged operations, and makes source limits
explicit. It also simplifies stage runs and refresh controls and exposes
factory service metrics. Events share component state tables and are recorded
with verified receipts; the dashboard identity needs read grants. See the
[Azure runbook](AZURE.md) and [dashboard guide](../src/factory/dashboard/README.md).
Live rollout, event coverage and Azure telemetry queries remain unverified.

## 2026-12-26: Factory telemetry pilot blocked by job identity boundaries

The dashboard and relay now have an un-deployed implementation for bounded
operation signals through the private Collector; no alerts are added. An
attempt to configure native GH-AW Azure workload identity and opt out of
detection-issue reporting compiled, but it gave the Learn agent and safe-output
jobs `id-token: write`, contrary to the protected
[workflow boundary test](../src/factory/learn/test_workflow.py). Its token
exchange also blocked job startup on identity failure. The attempted workflow
changes were removed rather than weakening the boundary.

See the [rollout notes](AZURE.md#factory-telemetry-rollout) and
[#47](https://github.com/jplane/aw-test/issues/47). GH-AW export, tracker
retirement, live ingestion, privacy inspection and detection coverage remain
unverified. Keep #47 open and reporting until a safe replacement has been
reviewed and observed. No merge or review policy changed.

## 2026-12-26: Accept native identity and telemetry tradeoffs

The maintainer chose native GH-AW Azure identity despite the generated agent
and safe-output jobs receiving OIDC permission and the token exchange blocking
job startup on failure. The branch now configures the four workflows with
that identity and preserves detection while disabling its issue reporting.
The proposed dedicated writer has only DCR-scoped Monitoring Metrics Publisher
and a main-only environment; the [updated boundary test](../src/factory/learn/test_workflow.py)
also checks sandbox exclusion of OIDC and exporter-header variables.

Review of the pinned [GH-AW exporter](https://github.com/github/gh-aw-actions/blob/29b01478ccbdb65ea27177feaa565e847ff2c698/setup/js/send_otlp_span.cjs)
found actor metadata, run URLs and potentially free-form agent error messages
in native spans. The maintainer accepted these operational details and the
possibility of other details in errors. Key-based redaction and disabled
session logs do not guarantee that credentials embedded in arbitrary text are
removed; avoid putting secrets or prompts in errors and inspect live signals.
A narrow identity-template what-if showed
only the new identity and assignment; a full platform what-if reported
unrelated existing-resource changes and was not applied. The workflows,
identity and service telemetry remain un-deployed; #47 remains open. See the
[rollout notes](AZURE.md#factory-telemetry-rollout).
The top-level environment causes GH-AW 1.5.6 to omit its built-in Copilot-token
validation. An activation hook restores a fine-grained-token format check;
the general activation-failure conclusion remains, but the old secret-specific
conclusion output does not. Live failure behavior remains unverified.

## 2026-12-24: Fit UX previews to the live attachment budget

The post-merge [capture](https://github.com/jplane/aw-test/actions/runs/51637088173)
and [publisher](https://github.com/jplane/aw-test/actions/runs/51637194621)
created a head-bound PR Artifact on [the trial](https://github.com/jplane/aw-test/pull/107),
but hosted screenshots exceeded the 32 KiB preview limit despite fitting in
the local container. Previews now shrink progressively from 320 to 128 pixels
wide to target 16 KiB per image; if they still exceed the combined limit the
full-size files remain available in the Actions artifact. Capture changes do
not alter the GH-AW Gallery-derived publisher, safe outputs, agent access, or
review and merge policy.

The `factory:ux` opt-in label is configured. A [second hosted capture](https://github.com/jplane/aw-test/actions/runs/51638459578)
passed with the adaptive previews, but its [publisher](https://github.com/jplane/aw-test/actions/runs/51638562277)
failed to reserve an attachment upload. GitHub's
[extension documentation](https://github.com/github/gh-pr-artifact#markdown-attachments)
requires both `contents: write` and `pull-requests: write` for Actions
attachments, whereas the GH-AW compiler grants the safe-output job only
PR write. To avoid a failed publication, the validator now requests no image
attachments and the PR Artifact links to the seven-day Actions artifact.
The read-only agent and validation gates are unchanged. Restore attached
previews only after the compiler supports the necessary safe-output permission
and that broader job permission has been reviewed. The link-only change needs
a separate post-merge trial; reviewer account preview rendering remains unverified.

## 2026-12-24: Publish synthetic UX evidence as PR Artifacts

Same-repository PRs targeting `main` now receive synthetic Projects and factory
dashboard screenshots when relevant paths change, with `factory:ux` as an
override. Playwright capture runs in a read-only Actions workflow; a trusted
`workflow_run` dispatcher reclassifies the current PR before starting GH-AW,
which validates the artifact and invokes GH-AW's
`create-pull-request-artifact` safe output. The GH-AW Gallery's
[Automated PR Review](https://github.github.com/gh-aw/gallery/automated-pr-review/)
informed the read-only agent and safe-output pattern, but no Gallery workflow
covered screenshot capture and PR Artifact publication end to end. Capture stays
outside the agent job so PR-controlled app code is not executed by the publisher.

The stable GH-AW 1.4.8 compiler did not support PR Artifacts, so compilation
requires prerelease 1.5.6 and still reports the output as experimental. A direct
GH-AW `workflow_run` trigger also failed branch-scope validation because PR
source branch names are open-ended; a regular trusted dispatcher now performs
that event handling and calls the reusable publisher. Full-page screenshots
exceeded the 32 KiB combined preview attachment limit. Initial 256x144 viewport
captures cropped out important content, as
[Copilot review](https://github.com/jplane/aw-test/pull/106#discussion_r5048092918)
noted. Previews are now color-reduced, 320-pixel-wide thumbnails of the complete
desktop captures and are attached only when they fit; full-size images remain
in the seven-day Actions artifact. The review also caught a misplaced step
environment and a missing reusable-workflow permission; both were corrected.
A [follow-up](https://github.com/jplane/aw-test/pull/106#discussion_r5048156091)
aligned the matched-path limit with inventories containing both sides of renames.

Evidence: [capture workflow](../.github/workflows/ux-screenshot-capture.yml),
[trusted publisher](../.github/workflows/ux-screenshot-publish.yml),
[GH-AW artifact source and lock](../.github/workflows/ux-pr-artifacts.md),
[scope tests](../.github/aw/test_ux_screenshot_scope.cjs),
[artifact validation tests](../.github/aw/test_ux_artifact_validation.cjs),
and [GH-AW PR Artifact documentation](https://github.github.com/gh-aw/reference/safe-outputs-pull-requests/#pull-request-artifacts-create-pull-request-artifact).
Ten focused Node tests passed, GH-AW strict compilation passed, and the local
Playwright run produced both previews within the attachment budget. Live
publication remains unverified until these workflows are merged, the Actions
event policy permits the publisher, and GitHub's Pull Request Artifacts preview
is enabled for reviewers. The artifact is review evidence only, not a check,
approval, or merge decision.

## 2026-12-24: Prepare evidence and identity boundaries for Learn

The Learn implementation starts with bounded Azure histogram evidence and
trusted-main GitHub workflow/job history, while keeping finding decisions in
GitHub issues. A separate main-only identity is provisioned in the platform
template with metrics-read access; its bootstrap grants only application
resource-group Reader for deployment provenance. The identity has not
been provisioned or federated in the live environment by this change.

The collector and detector tests exercise sparse data, error and latency
thresholds, repeated run deduplication, issue suppression and incomplete
history. A read-only operator query verified Azure's historical histogram count
and quantile query shapes. The scheduled [workflow](../.github/workflows/factory-learn.md)
gates credentialed collection before activation and rechecks issue history before
safe outputs. GH-AW removes hidden HTML comments from agent output, so finding
identifiers are visible text instead. The read-only dashboard reports bounded
history and checks the collection step separately from the workflow conclusion;
missing or stale step evidence remains unknown and does not establish source
completeness. Its bounded request budget can leave history or run status
unavailable rather than presenting a partial response as complete.
Worker dwell is measured from the agent job's start, not the workflow run's
creation, so time spent waiting before the agent starts is not reported as
active work. [PR review](https://github.com/jplane/aw-test/pull/104#pullrequestreview-6497126478)
identified an unreachable dwell threshold, unavailable repository-variable
reads, recurrence history mistakes, and a dashboard feature boundary violation.
The revised design uses a 45-minute threshold, a trusted worker-enabled input,
fresh qualifying run windows, issue-bound rechecks, and maintainer-owned
dashboard data plumbing. Scheduled publication and real recurrence are still
unverified. A [follow-up review](https://github.com/jplane/aw-test/pull/104#pullrequestreview-6497243923)
also tightened the recurrence history gate and fixed order-dependent handling
of unmerged closing references.
After the tiered-scope switch was removed on `main`, Learn's friction checks
were aligned with the remaining worker pause switch so deleting the obsolete
variable cannot silently disable detection.

The workflow and identity have not been deployed or enabled. Friction and
post-fix detectors use bounded subsequent attempts and report insufficient
evidence rather than inferring recovery from a pause. End-to-end publication and
real scheduled operation remain unverified; do not activate the workflow yet.
Azure/login is pinned to a full commit and used only in the isolated collection
and recheck jobs; the compiler's new-action security-review warning needs
maintainer review.

## 2026-12-24: Make tiered worker scope the default

The tiered-scope activation switch was a temporary guard while review gates
were being installed. Remove it from worker activation and admission: standard
and elevated scope are now the worker's default, while
`FACTORY_CODING_WORKER_ENABLED` remains the pause switch and is rechecked
before publication. File restrictions, designated-owner review, CI and
maintainer-only boundaries are unchanged. The existing
[Code Improvement gallery pattern](https://github.github.com/gh-aw/gallery/code-improvement/)
still applies; no new workflow is needed.

The Azure runbook previously described automation as disabled after its
activation. The [automatic deployment](https://github.com/jplane/aw-test/actions/runs/51595836332)
and [live smoke](https://github.com/jplane/aw-test/actions/runs/51596251046)
steps succeeded; current flag values can change independently. The changed
worker workflow still needs a reviewed merge and a separate live issue trial.
Remove the obsolete repository variable only after the updated workflow reaches
`main`; deleting it earlier would stop the current worker.

## 2026-12-24: Retire local factory infrastructure after accepted Azure cutover

Following the accepted POC below, the operator requested one PR for the final
evidence, obsolete local-code retirement, validation and subsequent cloud
deployment/automation activation. Local Collector/Jaeger/Prometheus/Loki,
their query adapters/smoke, SQLite/file-lock relay, tunnel manager and local
factory Compose/launcher targets are removed. The native cloud Collector,
private database, Table queue and immutable release schema are retained.

Local app/PostgreSQL and digest-pinned app deployment remain supported without
the old external relay-status network. Dashboard preview now uses the hosted
ASGI runtime through one loopback-only launcher, with exact port Host/Origin
checks and cloud integrations explicitly disabled even with ambient Azure
configuration. The plaintext-token launcher template is retired; existing
ignored private files, volumes and tunnel records are not deleted.

Signature/provenance, tenant/ownership, request security, queue fencing and
protected review semantics are not relaxed. Existing behavior tests now use
ASGI and the production Table queue with transactional in-memory service doubles,
rather than preserving alternate legacy implementations. Native Observe,
sanitization and failure/deadline regressions remain; removing the old local-store
smoke does not establish a cloud outage drill. The
[runbook](AZURE.md#retired-local-infrastructure) separates optional, explicitly
scoped user-resource cleanup from repository changes. Historical links below
retain immutable pre-retirement source evidence.

Local validation passed: 47 dashboard Python tests, 23 relay tests (one opt-in
real Azure contract skipped), the 70-test script suite, 11 policy tests and all
78 dashboard/review Node tests. The script suite's initial optional backend-image
skip was covered by a subsequent successful 12-test release/container run using
both reviewed-main immutable app images. A disposable app-only Compose project
also passed actual migrations, API readiness/local Projects access, frontend
health and matching runtime configuration without an external relay network;
only that validation project's labelled resources were removed.
The expanded 33-file Ruff scope,
format validation, actionlint/ShellCheck, app-only Compose configuration and all
nine Bicep builds passed. Both affected images built. Actual process/image probes
verified loopback binding, ambient-cloud isolation, hosted anonymous rejection,
security headers, request boundaries and the reduced non-root relay CLI/ports.
Changed documentation has no missing relative-link targets. No live database
or active delivery partition was used for cleanup tests.

Affected dashboard and relay deployment must use a successful reviewed-main
immutable receipt;
PR images are never deployed. Automatic app/dashboard/relay deployment and
periodic smoke remain disabled until that rollout passes live smoke. The user
has authorized activation after this gate, not a bypass of merge review or
OIDC. Full production-hardening drills, Learn and fresh-fork rehearsal remain
deferred.

## 2026-12-24: Accept the Azure POC and cut over genuine review delivery

The operator chose a POC acceptance boundary rather than a production-readiness
claim. Full live relay restart/overlap/dispatch-outage drills, cloud telemetry
outage injection and different-version app/relay rollback are explicitly
deferred. Existing deterministic and disposable Azure Table coverage remains;
the deferred drills are not recorded as passed. Approval-specific live proof
waits for the next legitimate current-head owner approval. Authentication,
tenant/ownership checks, signed intake, trusted-main publication, strict
readiness and protected approval semantics are unchanged.

After [the trust correction merged](https://github.com/jplane/aw-test/pull/100),
reviewed-main publication `51468780704`, attempt 1, passed strict receipt
inspection. Actual private managed-identity bootstrap/migration and the
runtime/migration privilege audit passed. The operator confirmed SPA sign-in,
Projects CRUD, dashboard sign-in and hosted Observe. Independent dashboard
[rollback](https://github.com/jplane/aw-test/actions/runs/51470302783) and
[roll-forward](https://github.com/jplane/aw-test/actions/runs/51473608694) passed
without changing app/relay revisions.

The authorized [frontend readiness drill](https://github.com/jplane/aw-test/actions/runs/51476130279)
used unchanged reviewed images and configuration. Direct ARM observations
showed the normal controller's new frontend become Healthy with one replica and
`minReplicas: 0` while the previous revision retained 100% of public traffic.
The observer sent no candidate HTTP requests. Normal controller probes,
traffic switch, receipt promotion and clone deactivation passed; dashboard and
relay stayed unchanged. The operator confirmed the saved project survived the
backend/frontend replacement and then removed the test project.
[Live smoke](https://github.com/jplane/aw-test/actions/runs/51476820647) verified
the current immutable receipts and new-backend native span/log/metric signals.
This is readiness/persistence evidence, not different-version rollback.

The one existing review hook was moved from the local tunnel to the Azure
relay. A URL-only REST update initially reset JSON content type to form
encoding; the policy guard caught this before test delivery and restored the
old URL. The corrected operation explicitly preserved the complete public
configuration and existing canonical Key Vault signing secret through private
input, without printing or rotating the secret. Events and TLS policy stayed
unchanged. GitHub's genuinely signed ping returned 200, and redelivery of an
actual owner COMMENT review from PR #99 returned 202/queued. The
[protected main workflow](https://github.com/jplane/aw-test/actions/runs/51574658516)
succeeded and reread the now-merged PR, correctly publishing no review check.
No new PR, review or approval was fabricated to obtain this evidence.
[Post-cutover live smoke](https://github.com/jplane/aw-test/actions/runs/51574789204)
also passed immutable receipt, ingress, fresh relay status and native
application span/log/metric checks.

The [Azure runbook](AZURE.md) records POC acceptance and the deferred hardening.
Automatic component deployment and periodic smoke remain disabled; local
factory/observability retirement and automation activation are separate steps.
Learn and a from-zero fork rehearsal remain outside this POC verification.

## 2026-12-23: Correct live database trust and immutable OIDC subjects

After [the Azure implementation merged](https://github.com/jplane/aw-test/pull/99),
strict release inspection verified the first receipt-bearing main publication
`51457648903`, attempt 1. Scoped platform validation/application succeeded,
including the corrected metrics data-reader roles. Live acceptance then
identified two failures that deterministic database and inactive workflow runs
had not exercised.

The database bootstrap Job failed certificate verification. The published
backend's bundled libpq/OpenSSL used a different default CA directory than
Python/Debian and loaded zero trusted roots. The backend image now points
`SSL_CERT_FILE` at Debian's system bundle, retaining `verify-full` hostname and
certificate checks and `sslrootcert=system`. A real-image regression fails on
the published image and passes on the corrected build. The backend image CI
job now runs that trust-loading contract rather than relying on Python's SSL
configuration or mocked database credentials.

The first [dashboard](https://github.com/jplane/aw-test/actions/runs/51465545040/attempts/1)
and [relay](https://github.com/jplane/aw-test/actions/runs/51465550033/attempts/1)
deployments passed publication checks but failed Azure login. GitHub emitted
immutable, owner/repository-ID-bound subjects while the provisioned credentials
used the older name-only format. Setup now verifies the repository's default
subject mode and IDs and constructs the matching exact environment subject.
Custom/inconsistent settings fail closed; existing credential drift still
requires explicit operator migration. New regressions cover both default
formats, invalid identity/subject metadata and refusal to rewrite legacy trust.

The four existing Azure federation records were explicitly migrated to the
verified ID-bound subjects after checking their issuer, audience and main-only
environment policies. No alternate trust subjects, PR federation, grants or
activation flags were added. Dashboard/relay deployment retries succeeded,
with running ready revisions, anonymous dashboard rejection and relay health
HTTP 200. This is separate from interactive and application acceptance.
The [runbook](AZURE.md) documents the CA and
federation requirements. The corrected backend still needs reviewed-main
publication and successful bootstrap/application rollout; interactive sign-in,
application telemetry, webhook cutover, subsequent changed frontend readiness
and independent rollback remain unverified. Legacy paths remain available.

Validation passed: Ruff/format, 84 script tests including the actual backend
image trust contract (one unrelated optional frontend-image test skipped),
and 59 backend tests at 95.77% coverage with disposable PostgreSQL, Alembic
upgrade/check and backend lint/format, plus actionlint/ShellCheck. The new trust
and subject regressions reproduced the failures before the fixes.

## 2026-12-23: Order same-source publication generations

The [next review](https://github.com/jplane/aw-test/pull/99#discussion_r5039436691)
identified a gap in SHA-only deployment ordering. Rerunning the same publication
can produce different image digests, but a delayed earlier attempt was still
accepted after a later attempt for that source had been verified.

The controller now persists producer run/attempt evidence alongside the SHA
watermark. Commit ancestry still takes precedence; identical-source normal
deployments compare run ID, then attempt. Superseded generations are skipped
before inspecting or mutating components, including manually requested normal
deployments. An explicit rollback remains the route to a recorded older release
and preserves both watermarks and the existing automatic rollback hold.
Same-source verified/previous receipts provide a floor for legacy state.

Unchanged releases also advance the generation watermark without changing the
running verified receipt. Changed rollouts persist it before mutation, retaining
the ordering barrier after failed smoke and inspected recovery. The
[regressions](../scripts/test_azure_deploy.py) cover successful, failed and
unchanged second attempts followed by delayed first attempts, run/attempt
ordering, legacy receipt fallback, commit ancestry, rollback preservation and
failed initial saves. The new ordering and persistence cases reproduced the
old behavior before the fix.

The [runbook](AZURE.md) documents the ordering policy. No live resources,
webhook, activation flags, worker authority or merge policy changed. Live
deployment and acceptance remain pending.

Validation passed: Ruff/format and 79 script tests (one unrelated optional
frontend-image test skipped). The new same-source ordering and persistence
regressions failed before the fix and pass afterward, including failure/recovery
and unchanged-input cases.

## 2026-12-23: Retry concurrent pruning and finish unchanged reports safely

The [next review overview](https://github.com/jplane/aw-test/pull/99#pullrequestreview-6487735873)
raised two failure paths that were reproduced during merge-readiness assessment.
Concurrent relay intakes could plan to prune the same completed delivery.
The losing transaction attempted the missing delete before its metadata ETag
check, producing a non-retried 404, unpersisted intake and HTTP 503. It was not
falsely acknowledged, but required GitHub redelivery.

The queue now checks the conditional metadata update first within the same
atomic transaction. A competing writer causes the existing bounded 412 retry
before pruning. No broader 404 retry or storage-error suppression was added.
The [queue regression](https://github.com/jplane/aw-test/blob/1ab50802b14c3e94c5f60c705ef6ac94922c4057/src/factory/relay/test_table_queue.py) interleaves two
real queue instances over a transactional in-memory table and verifies both
incoming deliveries and their deduplication rows persist with correct bounded
counts. The double now reports a missing-delete 404 rather than a Python
dictionary error.

The earlier reporting fix covered full rollouts but not the unchanged shortcut.
Its success message now also follows state persistence and claim release,
outside mutation error handling. The
[broken-output regression](../scripts/test_azure_deploy.py) verifies the
unchanged path keeps its verified receipt, clears an earlier health error and
releases the claim without deploying or migrating. Both new regressions failed
before these fixes.

The [relay guide](https://github.com/jplane/aw-test/blob/1ab50802b14c3e94c5f60c705ef6ac94922c4057/src/factory/relay/README.md) and
[runbook](AZURE.md#rollback-and-interrupted-deployment-recovery) document the
behavior. No live resources, webhook, activation flags, worker authority or
merge policy changed. Live cloud acceptance remains pending.

Validation passed: Ruff/format, 77 script tests and 21 relay tests (one optional
frontend-image test and one opt-in real Azure Table test skipped), plus relay
image build and `--help` startup. The temporary image tag was removed. Both new
regressions failed before the production fixes and pass afterward.

## 2026-12-23: Commit rollback receipts before adopting promoted history

The [latest review](https://github.com/jplane/aw-test/pull/99#discussion_r5039132763)
identified another persistence boundary in rollback recovery. Final receipt
promotion changed the in-memory verified release and previous target before
saving. If that save failed, the final error update could persist the promoted
history anyway, blocking retry of the intended rollback while its source
remained behind the publication watermark.

The controller now stages receipt/history promotion in a copy and adopts it
only after saving successfully. Failure handling retains the prior receipt and
rollback target, the applied revision and the recovery claim. The
[rollback regression](../scripts/test_azure_deploy.py) now injects failures
before receipt persistence and after persistence with a lost response, then
performs exact-claim recovery and retries the same target successfully.
Both failure cases reproduced the old history corruption before the fix.

The success report also runs outside mutation error handling, after receipt
persistence and claim release. A focused broken-output regression reproduced
the related case where reporting could poison an already committed deployment;
reporting failure now leaves its verified state healthy and claim released.
The [runbook](AZURE.md#rollback-and-interrupted-deployment-recovery) documents
these boundaries. No live resources, webhook, activation flags, worker authority
or merge policy changed. Live rollback acceptance remains pending.

Validation passed: Ruff/format and 76 script tests (one unrelated optional
frontend-image test skipped). Both receipt-failure cases and the broken-output
regression failed before the fix and pass afterward; the receipt cases also
complete inspected recovery and successful retry of the original target.

## 2026-12-23: Restore verified configuration after inspected recovery

The [next PR review](https://github.com/jplane/aw-test/pull/99#discussion_r5039007111)
found a second configuration-only recovery edge case. After traffic switched
to a differently configured revision and public smoke failed, inspected claim
recovery followed by a request for the old configuration could take the
unchanged-image/source shortcut. That cleared the health error and could
deactivate the original revision without restoring its configuration, while
the verified receipt still named that original revision.

The shortcut now requires every traffic-selected revision name to match its
stored verified receipt, in addition to the existing fingerprint and live
provenance checks. Different or missing revision receipts take the full
staging path. The [regressions](../scripts/test_azure_deploy.py) reproduce the
failed configuration-only rollout, exact-claim recovery and restoration of the
requested configuration with matching ready/routed/verified revision names.
They retain the error until smoke succeeds, verify cleanup selects the restored
revision, cover missing receipt metadata and preserve the true unchanged fast
path. Both new regressions failed before the fix.

The [runbook](AZURE.md) documents this recovery behavior. No live resources,
webhook, activation flags, worker authority or merge policy changed. Live
configuration-only recovery and the previously recorded scale-to-zero rollout
acceptance remain pending trusted-main publication and manual deployment.

Validation passed: Ruff/format and 75 script tests (one unrelated optional
frontend-image test skipped), including the unchanged-release, inspected
recovery, rollback-retry and failed-initial-save regressions.

## 2026-12-23: Correct metrics query access and preserve failed-save history

The [latest PR review](https://github.com/jplane/aw-test/pull/99#discussion_r5038751207)
identified an Azure metrics permission gap, not a local Prometheus dependency.
Dashboard and validation now receive Monitoring Data Reader at the Azure Monitor
workspace scope. Its metrics data action is absent from Monitoring Reader.
New assignment names avoid an unsupported in-place role change. The
[runbook](AZURE.md#initial-operator-setup) describes foundation reapplication,
managed-identity query validation and scoped cleanup of legacy assignments;
the existing live assignments have not been changed by this patch.

The requested rubber-duck review also found that a failed initial state save
could persist unapplied history edits during claim release, losing the real
rollback target without changing Azure. The controller now stages those edits
in a copy and adopts it only after saving successfully. The
[regression](../scripts/test_azure_deploy.py) covers forward and rollback
requests, failures before persistence and lost responses after persistence,
preserving history, watermark, rollback hold and an existing health error.
It also verifies the real previous release remains eligible for rollback and
no deployment or migration begins.

The [acceptance gate](AZURE.md#acceptance-and-activation) now
explicitly requires a subsequent manual app rollout to check the scale-to-zero
frontend candidate while traffic remains on its predecessor. This Azure behavior
is unverified, not a confirmed defect. Readiness remains strict; no replica
minimum, deployment activation, live resources, webhook or merge policy changed.
Runtime-identity metrics access and live rollout acceptance remain pending.

Validation passed: Ruff/format, 73 script tests (one unrelated optional
frontend-image test skipped), and compilation of the platform and subscription
templates. The compiled assignment was checked for the data-reader role,
workspace scope and new name seed. All four save-failure subcases failed before
the controller fix and pass afterward.

## 2026-12-23: Keep rollback cleanup failures recoverable

The [latest review](https://github.com/jplane/aw-test/pull/99#pullrequestreview-6486894337)
identified a remaining recovery edge case: required revision cleanup ran after
the restored release and rotated history were saved. If cleanup failed,
`last_error` blocked live smoke while the restored release was skipped as older
on normal deployment and rejected as the rollback target. Required cleanup now
precedes final receipt/history promotion. Its failure preserves the requested
target and prior verified receipt, with `applied` still describing the staged
release and the operation claim retained for inspected recovery.

The [rollout regression](../scripts/test_azure_deploy.py) now exercises cleanup
failure in addition to deployment, readiness and public-smoke failures. Recovery
observes the restored serving revision when traffic already switched, then
retries the same rollback target and verifies receipt/history promotion, error
clearing, watermark preservation and the automatic rollback hold.

The review also identified missing tests, not a reproduced authentication
bypass. Persistent controller tests now accept both supported authentication
actions and reject all eight policy-check failures before public ingress can
be enabled. They verify the initial template stays internal and rejected
policies never proceed to readiness, public smoke or release verification.
Production authentication requirements are unchanged.

Validation passed: Ruff/format, 72 script tests (one optional frontend-image
test skipped), 72 dashboard Python tests and 60 dashboard Node tests. These
deterministic regressions do not replace pending live Azure rollback and
interactive sign-in acceptance. No live resources, webhook, deployment
activation, worker authority or merge policy were changed.

## 2026-12-23: Preserve rollback retries and safe dashboard navigation

The next [PR #99 review](https://github.com/jplane/aw-test/pull/99#pullrequestreview-6486633906)
found five more warranted issues. The earlier recovery fix saved the current
release before every mutation, inadvertently replacing an explicit rollback's
requested target before that rollback succeeded. Now forward rollout still
saves its recovery target first, but
[rollback](https://github.com/jplane/aw-test/pull/99#discussion_r5038348278)
retains its requested target until verification, then rotates `previous`.
Regressions inject deployment, readiness and public-smoke failures and exercise
claim recovery followed by retry of the same target.

[Traffic verification](https://github.com/jplane/aw-test/pull/99#discussion_r5038348338)
now requires the selected revision name to match the ready candidate before
recording verification or deactivating revisions. Image/source matching alone
could accept an old revision during a configuration-only rollout.
[Rejected preflight requests](https://github.com/jplane/aw-test/pull/99#discussion_r5038348450)
no longer manufacture recovery-blocking deployment errors; genuine mutation
errors remain blocking and are not cleared by a later invalid request.

The [foundation prefix limit](https://github.com/jplane/aw-test/pull/99#discussion_r5038348393)
is now 15 characters at both subscription and platform entry points, keeping
the existing generated vault name within 24 characters without renaming live
resources. Bicep compilation accepts the 15-character boundary and rejects
16 with `BCP332`. The
[navigation fix](https://github.com/jplane/aw-test/pull/99#discussion_r5038348499)
allows cross-site top-level `GET /` document navigation, such as a GitHub link
or Entra return, while retaining tenant authentication, Host/Origin checks and
cross-site API, subresource, iframe and unsafe-request rejection. The retained
local-relay comment is already covered by the preceding fix and passing tests.

Validation passed: 70 script tests (one optional frontend-image test skipped),
72 dashboard Python tests, 60 dashboard Node tests, Ruff/format, changed Bicep
compilation and prefix boundary compilation. A rebuilt dashboard image passed
document-navigation and rejection probes with a simulated platform principal.
These checks do not replace interactive Azure sign-in or live rollback
acceptance, which remain pending. No live infrastructure, webhook, deployment
activation, worker authority or merge policy was changed.

## 2026-12-23: Harden Azure handoff after PR review

All six Copilot findings on [PR #99](https://github.com/jplane/aw-test/pull/99)
were warranted. A failed public smoke could leave traffic on an unverified
candidate without preserving the last verified release as an eligible rollback
target. The controller now saves that target before mutation, and explicit
rollback re-stages it instead of mistaking stale `verified` metadata for
unchanged running inputs. The
[recovery regression](https://github.com/jplane/aw-test/pull/99#discussion_r5038041554)
exercises failed smoke, exact-claim recovery and restoration while retaining the
publication watermark and automatic rollback hold.

The [reuse finding](https://github.com/jplane/aw-test/pull/99#discussion_r5038041630)
exposed a first-publication/expired-artifact dead end. Missing or ineligible
prior receipts now disable optional image reuse and rebuild all four images;
deployment receipt validation remains strict. The
[bootstrap](https://github.com/jplane/aw-test/pull/99#discussion_r5038041672)
and [telemetry](https://github.com/jplane/aw-test/pull/99#discussion_r5038041726)
temporary Job cleanup scopes now include ARM deployment failures, not just
execution failures. Persistent migration Jobs retain their existing lifecycle.

The [database finding](https://github.com/jplane/aw-test/pull/99#discussion_r5038041787)
identified observable intermediate runtime access to migration metadata during
bootstrap reruns. Application-database grants and revokes now run in one
transaction. A real disposable PostgreSQL regression reads privileges through
a separate connection during an injected failure and after rollback; neither
read sees the temporary grant. The
[dashboard finding](https://github.com/jplane/aw-test/pull/99#discussion_r5038041841)
identified lost local relay settings in the ASGI transition. Compose now opts
into the existing bounded read-only reader, and snapshot/Observe refreshes read
fresh status independently of the GitHub cache. Plain preview stays disabled
by default; Azure status remains authoritative without local fallback.

Validation passed: 59 backend tests with 95.77% coverage, backend Ruff/format and
Alembic checks, 67 script tests (one optional frontend-image test skipped),
70 dashboard Python tests, 60 dashboard Node tests, cloud Ruff/format and Compose
configuration. The rebuilt dashboard image reached the allowlisted local relay
endpoint on an isolated network; an absent tunnel stayed unknown rather than
healthy, and Host/no-store protections passed. These are deterministic and
isolated container/database checks, not new live Azure acceptance. Trusted-main
publication, actual workload rollout, webhook cutover and legacy retirement
remain pending; no deployment activation or review/merge authority changed.

## 2026-12-23: Stage Azure deployment and native Observe before Learn

The Learn discussion exposed an operational dependency: exporting local
telemetry and manually starting a learner would add friction. Move application,
database, dashboard and relay hosting to Azure first, retaining their distinct
release/state lifecycles. Learn and issue creation remain deferred. The
[Azure runbook](AZURE.md) records setup, authority, activation, rollback,
recovery and the live acceptance gate.

The development foundation is provisioned in `centralus`: the subscription
rejected PostgreSQL provisioning in the initially preferred regions. An
operator GHCR push failed for lack of package-write scope. A temporary empty
ACR was provisioned, then removed after choosing the existing GHCR publisher
as the sole registry. No token scope or PR publication trust was broadened.
Runtime images must come through reviewed, exact-commit CI-gated `main`.

The [component controller](../scripts/azure_deploy.py) stages revisions, keeps
previous traffic during health checks, and records desired/applied/verified
state in isolated per-component Tables. Readiness is polled because Azure
provisioning can precede healthy replicas. Rollback restores only a recorded
component release/configuration; app rollback requires schema compatibility
and never downgrades the database. Interrupted mutations retain a claim until
explicit inspected recovery. The [publisher](../scripts/publish_release.py)
now saves a per-attempt immutable manifest receipt so deployment/rollback
cannot silently follow a moved source-SHA tag. Main-only OIDC environments
and scoped identities are configured, but automatic deployment is disabled.

The [hosted dashboard](../src/factory/dashboard/hosted.py) uses ASGI behind
mandatory tenant Entra ingress. Its credentials remain server-side and separate
from relay dispatch. Deploy reads actual traffic-selected Azure revisions,
not publication success. The [Table queue](https://github.com/jplane/aw-test/blob/1ab50802b14c3e94c5f60c705ef6ac94922c4057/src/factory/relay/table_queue.py)
uses atomic deduplication/capacity changes, fenced claims and durable retries;
cloud mode has no public status or retry endpoint. The independent review
App, designated-owner approval rules, worker scope and human merge decision
are unchanged. New infrastructure, helpers and regression paths remain
maintainer-owned.

Native Azure ingestion required correcting the actual OTLP stream URL names,
native histogram window queries, dotted labels and resource/environment field
handling. The app now emits one sanitized delta/exponential OTLP metric path;
no vendor exporter or alternate local emitter was introduced. Cold credential
acquisition initially consumed a source deadline; the
[adapter regression](../src/factory/dashboard/test_azure_observe.py) now covers
that budget. A temporary validation Job cleanup failed once, was completed
explicitly, and the next all-signal run verified cleanup before recording
success. The [verification record](AZURE.md#verification-record) identifies
30 spans, 30 logs, 30 correlated pairs and 30 metric observations from the
isolated native run, plus a real disposable Azure Table contract. These do not
prove the new application is deployed.

The native metric change also broke the retained local-store smoke. A
temporary [legacy Collector bridge](https://github.com/jplane/aw-test/blob/050b8ccef1b5387bfa1d067d80abfdf1d96fdeb3/src/factory/observability/collector.yaml)
converts/accumulates histograms without changing the cloud pipeline. Its full
correlation, persistence and outage-recovery smoke now passes; do not remove a
failing CI gate to claim migration success. Disposable PostgreSQL tests caught
missing migration database-CREATE authority before schema transfer; the
[database regression](../src/app/backend/tests/test_database_identity.py) uses
a non-superuser owner and verifies DML/DDL separation and metadata protection.

Deterministic deployment/receipt, dashboard, relay and protected factory-gate
tests pass, as do Bicep compilation, workflow lint, image builds and isolated
runtime probes. Backend coverage remains above its existing floor. The
[Nginx container contract](../scripts/test_release.py) also verifies escaped
public-only runtime settings, popup delivery, consistent headers and cache
policy; Dashboard CI runs it against the actual built frontend. The
[read-only live smoke](../.github/workflows/azure-smoke.yml) checks accepted
receipts, ingress, fresh relay status and correlated application ingestion
without writing app data or dispatching reviews; its automatic activation is
also disabled.

Still pending: new trusted-main publication and actual component deployment,
Azure database bootstrap/migrations, interactive Entra acceptance, hosted app
Observe, independent live rollout/rollback, signed webhook cutover and a real
current-head owner-approval refresh. The existing webhook remains unchanged.
Only after that gate succeeds should local stores/adapters, SQLite relay and
tunnels be retired, preserving local app/PostgreSQL and one loopback preview.

## 2026-12-23: Separate local relay lifecycle

The dashboard and review relay previously shared a network namespace, so
stopping or redeploying the dashboard could interrupt owner-review refreshes.
The [independent relay launcher](https://github.com/jplane/aw-test/blob/050b8ccef1b5387bfa1d067d80abfdf1d96fdeb3/scripts/relay_local.py) now reuses an
existing tunnel and webhook, while the dashboard shows only an operational
indicator. The relay retains its private queue and dispatch credential, and
the [review policy](factory/worker-scope.md) is unchanged. The local machine
and tunnel are still availability dependencies, with manual recovery for missed
deliveries. Focused [launcher tests](https://github.com/jplane/aw-test/blob/050b8ccef1b5387bfa1d067d80abfdf1d96fdeb3/scripts/test_relay_local.py) and
[status tests](https://github.com/jplane/aw-test/blob/050b8ccef1b5387bfa1d067d80abfdf1d96fdeb3/src/factory/dashboard/test_relay_status.py) cover the new
boundaries; a live approval refresh with the new deployment remains unverified.
Review identified that extra tunnel ports could accidentally expose local
services, and that stale cached health could reappear after pagination. The
launcher now rejects multi-port tunnels and the dashboard invalidates cached
health on refresh failure; migration guidance also distinguishes persistent
tunnels and the old dashboard-owned port. See the
[review](https://github.com/jplane/aw-test/pull/98#discussion_r5034557343).
Integrating the independent Observe view keeps both dashboard settings and
Compose profiles; its refresh now also updates the relay indicator without
fetching GitHub data. [Integration tests](https://github.com/jplane/aw-test/blob/050b8ccef1b5387bfa1d067d80abfdf1d96fdeb3/src/factory/dashboard/test_observe_status.py)
and [UI tests](../src/factory/dashboard/test_feature_relay.cjs) cover the shared
dashboard and failed refresh. Live approval dispatch remains unverified.
Further [review](https://github.com/jplane/aw-test/pull/98#discussion_r5035062259)
found the manager's process ownership checks depend on Linux procfs and that
interrupting startup could leave newly started resources running. Reject
unsupported hosts before making changes and roll back new resources on Ctrl+C;
the standalone relay remains usable on other Unix systems. Focused
[launcher tests](https://github.com/jplane/aw-test/blob/050b8ccef1b5387bfa1d067d80abfdf1d96fdeb3/scripts/test_relay_local.py) cover both cases.

## 2026-12-23: Exclude only exact health probe paths from tracing

The latest [PR review](https://github.com/jplane/aw-test/pull/95#pullrequestreview-6482106145)
identified a trace-correlation gap: the health exclusion matched non-probe URLs
ending in a health path, suppressing spans while retaining completion logs and
metrics. Anchor the exclusion to the full HTTP(S) URL and exact probe path.
The installed ASGI instrumentation omits query strings from its match URL,
so remove the optional query suffix too; otherwise encoded question marks in
non-probe paths could still suppress spans.

[Wire regressions](../src/app/backend/tests/test_telemetry.py) cover successful
nested routes, unmatched paths and encoded question marks for both probe names,
including HTTPS with a port. They verify matching trace/span IDs in completion
logs and metric counts, while exact probes remain excluded with or without
query strings. Production/Azure observation remains unverified; worker scope,
authentication and merge policy are unchanged.

## 2026-12-23: Enforce Observe deadlines across all HTTP reads

The latest [PR review](https://github.com/jplane/aw-test/pull/95#pullrequestreview-6481664411)
identified two reproducible gaps. Socket inactivity timeouts allowed slow
headers and bodies to consume the shared read budget before healthy Loki was
queried. Apply each source's absolute deadline at every socket receive,
including header and chunk-framing reads, while retaining proxy bypass,
redirect rejection, bounded bodies and per-source failure handling.
[Real HTTP regressions](https://github.com/jplane/aw-test/blob/050b8ccef1b5387bfa1d067d80abfdf1d96fdeb3/src/factory/dashboard/test_observe_status.py) cover
split headers/body, error bodies, trickled headers and chunk-size framing.

The backend's [test settings](../src/app/backend/tests/conftest.py) now explicitly
pin all application telemetry options and ignore developer `.env` files.
Developer service names and zero sampling previously invalidated the wire
test's assertions; those assertions remain unchanged. The telemetry suite
passes with conflicting ambient resource, exporter and sampler settings.
The isolated container smoke verifies compatibility with the pinned stores,
persistence and outage recovery. Production/Azure observation and frontend
instrumentation remain unverified or deferred; worker authority and merge
policy are unchanged.

## 2026-12-23: Isolate malformed trace resources and test configuration

[PR review](https://github.com/jplane/aw-test/pull/95#discussion_r5033952805)
identified a null Jaeger resource entry bypassing per-source failure handling.
Validate each resource object before accessing it instead of catching unrelated
programming errors. [Adapter regressions](https://github.com/jplane/aw-test/blob/050b8ccef1b5387bfa1d067d80abfdf1d96fdeb3/src/factory/dashboard/test_observe_status.py)
cover malformed entries alone and mixed with valid resources while metrics and
logs remain available.

The same assessment reproduced an earlier review warning: the disabled-mode
[telemetry test](../src/app/backend/tests/test_telemetry.py) inherited
`OTEL_ENABLED=true` and failed during configuration validation. Explicitly
disable telemetry for that opt-out case; enabled-path tests keep their own
settings. Application defaults, worker authority and merge policy are unchanged.

## 2026-12-23: Keep Observe refresh independent of GitHub loading

The latest [PR #95 review](https://github.com/jplane/aw-test/pull/95) identified
that a pending GitHub snapshot left manual Observe refresh disabled. Derive
the shared button's label and disabled state from the selected stage's request,
so background completions cannot override the active view's loading state.
[UI regressions](../src/factory/dashboard/test_feature_observe.cjs) cover both
completion orders, failed reads, and switching back to GitHub while telemetry
is pending. No worker authority or merge policy changes.

## 2026-12-22: Add local backend observation without delivery authority

Replace the dashboard's disabled Observe placeholder with an opt-in,
read-only view of backend traces, HTTP metrics, and correlated application logs.
The placeholder provided no runtime evidence. Keep instrumentation portable:
the backend sends standard OTLP to a Collector, which routes to containerized
Jaeger, Prometheus, and Loki. Jaeger uses persistent embedded Badger rather
than losing trace history on restart; all three stores target 24-hour retention.
This is local development observation, not production deployment or an
automated feedback-to-issue loop.

The [Observe adapter](https://github.com/jplane/aw-test/blob/050b8ccef1b5387bfa1d067d80abfdf1d96fdeb3/src/factory/dashboard/observe_status.py) queries fixed
local read APIs and returns bounded display fields, independently of GitHub.
It does not accept OTLP or forward the dashboard's GitHub credential.
[Focused adapter tests](https://github.com/jplane/aw-test/blob/050b8ccef1b5387bfa1d067d80abfdf1d96fdeb3/src/factory/dashboard/test_observe_status.py) and
[UI regressions](../src/factory/dashboard/test_feature_observe.cjs) cover
source failures, stale evidence, filtering and text-only rendering. Existing
dashboard request-security regressions remain unchanged.

The [isolated container smoke test](https://github.com/jplane/aw-test/blob/050b8ccef1b5387bfa1d067d80abfdf1d96fdeb3/src/factory/observability/smoke.py)
verified actual backend signal correlation, the live dashboard API, persistence
across store restarts and outage recovery. It also exposed Jaeger's legacy HTTP
status attribute and empty-search 404 response; the adapter now normalizes both,
rather than losing status or treating an empty store as offline.
[Dashboard CI](../.github/workflows/dashboard-ci.yml) gains an isolated
observability job; it needs no application/cloud credentials and has no
deployment or write authority.
The [initial hosted observability run](https://github.com/jplane/aw-test/actions/runs/51226379140/job/158228689658)
passed on [PR #95](https://github.com/jplane/aw-test/pull/95).

Rubber-duck review identified missing infrastructure ownership coverage and an
exact-limit truncation warning. Add `@jplane` coverage in
[CODEOWNERS](../.github/CODEOWNERS) for Compose and the observability directory,
and add 49/50/51-entry regressions for traces and logs so exactly 50 entries no
longer imply truncation. These ownership rules route review; they do not
change branch protection or expand coding-worker scope.

PR review found three gaps: leaving Observe before any GitHub snapshot left its
panel visible, Jaeger empty-search error bodies bypassed the read deadline, and
environment filtering after Jaeger's search limit could hide valid traces.
Clear the old panel on that stage transition, share bounded body reads across
successful and error responses, and send the environment attribute in the
Jaeger search itself while retaining client-side checks. Focused UI and adapter
regressions cover these cases, including slow error-body EOF and preserving
metrics/log reads after a trace timeout. The isolated smoke test also generates
more than 50 newer traces in another environment to exercise pre-limit filtering
against the pinned Jaeger image. See the review evidence for
[stage switching](https://github.com/jplane/aw-test/pull/95#discussion_r5026787545),
[deadlines](https://github.com/jplane/aw-test/pull/95#discussion_r5026787585), and
[environment selection](https://github.com/jplane/aw-test/pull/95#discussion_r5026787612).

Further [review](https://github.com/jplane/aw-test/pull/95#discussion_r5026994195)
identified truncated chunked responses bypassing per-source isolation. Treat
HTTP protocol errors as upstream failures too; regressions cover truncated
successful and 404 bodies while metrics and logs remain available.

Concurrent [local deployment work](https://github.com/jplane/aw-test/pull/94)
caused merge conflicts and prevented pull-request CI from starting. Integrate
both sets of Compose profiles and documentation, keep Deploy and Observe
selectable, and cover switching between their separate detail views.

Keep frontend instrumentation, Azure provisioning/query adapters, incident
routing, and automated learning deferred. The
[development guide](DEVELOPMENT.md#backend-observability) distinguishes Azure
OTLP ingestion from the separate authorization and query integration needed
to display cloud data here. No worker scope, workflow
write authority, or merge policy is expanded by enabling Observe. Production
and Azure behavior remain unverified.

## 2026-12-22: Retry GHCR release readback

The [first publication run](https://github.com/jplane/aw-test/actions/runs/51230666417)
pushed all images and the release artifact, but GHCR returned not found on the
immediate manifest lookup. This is consistent with the read-after-write delay
reported in [NVIDIA/aicr#4106](https://github.com/NVIDIA/aicr/issues/4106),
though that cause has not been confirmed for this run. Publication now retries
readback for up to five minutes and succeeds only when the tag resolves to the
exact pushed digest. [Release tests](../scripts/test_release.py) cover transient
failures, mismatches and timeouts. Live GHCR publication with the change,
package visibility, Entra sign-in and relay delivery remain unverified.

## 2026-12-22: Publish local deployment images

Add an [image publication workflow](../.github/workflows/publish-images.yml)
for the app, dashboard and relay. Following architecture review, wait for
the latest Backend CI, Frontend CI and Dashboard CI push runs on the exact
`main` commit before building and recheck them before publishing a GHCR OCI
release artifact containing all four image digests. A manual Compose launcher
validates that artifact and pulls by digest. This prevents a mutable tag or a
partial image push from being mistaken for a complete tested release. The
read-only dashboard reports workflow-specific publication history and the
public release artifact; it does not claim local deployment. This does not
change merge policy or enable cloud
hosting. Entra remains required, and the dashboard and relay retain separate
credentials and private status. CODEOWNERS routes release scripts, container
definitions and Compose configuration to the maintainer; the existing worker
allowlist does not grant access to release gates, and CODEOWNERS alone does not
enforce approval. The [release gate tests](../scripts/test_release.py),
[launcher tests](../scripts/test_deploy.py) and
[registry tests](../src/factory/dashboard/test_feature_release_registry.py)
cover the release contract; an isolated Compose smoke test passed locally.
Initial GHCR publication, package visibility, real Entra sign-in and
relay webhook delivery remain to be verified after merge.

## 2026-12-22: Relocate application and factory code

Move application code under `src/app/` and the dashboard and relay under
`src/factory/`. Update [worker scope](factory/worker-scope.md), review
classification, ownership, CI and workflow paths so the same boundaries follow
the files; this is not an expansion of worker authority. The dashboard and
relay continue to resolve their repository-root resources from the new paths.
Local migration, coverage, policy and dashboard checks passed; the relocated
workflow paths and review gates still require live verification after merge.
[Copilot review](https://github.com/jplane/aw-test/pull/92#discussion_r5018730776)
found that the relay's new default path crashed when imported from the shallow
container path; path resolution now supports both layouts and CI starts the
container as a smoke check.
Further [review](https://github.com/jplane/aw-test/pull/92#discussion_r5019080105)
identified older worker branches whose legacy paths would evade review and
validation checks after the move. Both layouts remain protected, and the old
local launcher remains ignored to prevent accidental credential commits.

## 2026-12-22: Name worker scopes by authority

The numeric tier names did not clearly describe worker authority. Standard
worker scope replaces Tier 1, elevated worker scope replaces Tier 2, and
maintainer-only scope replaces Tier 3. The [scope guide](factory/worker-scope.md)
and [review gate](https://github.com/jplane/aw-test/blob/1ab50802b14c3e94c5f60c705ef6ac94922c4057/.github/aw/factory_review.cjs) retain the existing
boundaries and review requirements; mixed worker proposals remain elevated.
The `factory:ready` dispatch label and `FACTORY_TIERED_SCOPE_ENABLED` variable
are unchanged. Historical entries retain their original terminology.

The updated worker prompt and review-check messages require deployment to
`main`; live behavior after deployment remains unverified. The review gate
classifies worker PR paths as standard or elevated, not maintainer-only; the
separate publication policy and protected-responsibility rules remain in force.

## 2026-12-22: Retire selected research and assistant workflows

At maintainer request, remove the weekday `research-test-gaps` and
`research-api-frontend-drift` workflows, the `pr-review` comment-only reviewer,
and the weekly `factory-diagram-drift` proposer, together with their compiled
lock files. Also make the retained `research-issue` workflow manual-only by
removing its issue-label trigger while keeping the `workflow_dispatch` input.
This is a scope decision, not a reported workflow failure. The researchers were
introduced in [#12](https://github.com/jplane/aw-test/pull/12),
the reviewer in [#13](https://github.com/jplane/aw-test/pull/13) and refined in
[#16](https://github.com/jplane/aw-test/pull/16), and the diagram proposer in
[#20](https://github.com/jplane/aw-test/pull/20).

The test-gap workflow's existing findings, including
[#88](https://github.com/jplane/aw-test/issues/88), remain unchanged and still
require normal issue triage. No `[factory:api-contract]` issue was found during
this change. Retiring `pr-review` stops its non-blocking GH-AW comment review
when a PR becomes ready; the separate, active
[Copilot review ruleset](https://github.com/jplane/aw-test/rules/29688429)
continues to request reviews on drafts and pushes. No approval or merge gate
was changed. Retiring `factory-diagram-drift` ends weekly draft-PR proposals
for README diagram changes; maintainers must identify and make those updates.

The first PR run exposed two dashboard tests whose fake workflow still pointed
to the removed test-gap lock file
([failed Dashboard CI](https://github.com/jplane/aw-test/actions/runs/51057366618)).
Update the protected fixture to use the retained `research-issue` workflow and
assert its manual-dispatch trigger without weakening the
security checks.

Copilot review also found the development guide still described a label
trigger ([review comment](https://github.com/jplane/aw-test/pull/89#discussion_r5017286732)).
Update it to document manual dispatch as the sole trigger.

Manual dispatch requires repository write access
([GitHub documentation](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow));
triage-only collaborators cannot use it. Remove `triage` from the workflow's
role allowlist and update the development guide to state the actual access
requirement ([Copilot review](https://github.com/jplane/aw-test/pull/89#discussion_r5017327654)).

The README now describes the manual-only issue researcher and distinguishes
the active Copilot review ruleset from the retired GH-AW reviewer. After this
change is merged, verify that retired schedules and the ready-for-review
trigger no longer run, and that issue labeling alone no longer starts research.
Manual dispatch remains available. This change does not cancel any workflow
run already in progress.

## 2026-12-19: Remove mandatory branch review approvals for a sole maintainer

The sole code owner opened [#82](https://github.com/jplane/aw-test/pull/82)
and could not approve their own PR. The maintainer authorized removing the
repository-wide approval and code-owner approval requirements on `main`.
The pull-request protection remains configured with zero required approvals;
admin enforcement, the five App-bound required checks, and the automatic
Copilot review ruleset remain enabled.

This removes the independent-human-review branch gate for all PRs, including
Tier 1 worker proposals. The separate `factory-review` check still requires
current-head owner approval for applicable Tier 2 factory branches; it is not
a general substitute for human review. Human review remains a working
agreement, not a branch-protection guarantee. Adding another eligible reviewer
and restoring required independent review remain future options. A direct-push
attempt was not performed, so live enforcement of the retained PR protection
has not been independently tested.

## 2026-12-19: Correlate coding workers with issue flows

[Issue #67](https://github.com/jplane/aw-test/issues/67) exposed that the
factory dashboard had no reliable association between issue-triggered coding
worker runs and their parent issue. A worker run can be `success` in the agent
job while explicitly reporting that the task could not be completed, so run
success is not itself a delivery result.

The coding worker now names issue-triggered runs as
`Factory Coding Worker - Issue #N`. The dashboard uses that title, the
`factory/issue-N` branch, and sanitized PR `Refs #N`/branch references to group
workers, runs, PRs and checks. Unassociated activity remains separate rather
than being attributed to an unrelated issue.

This is a correlation and presentation change, not evidence that issue #67 has
been implemented or that the worker run is healthy. Live dispatch and publication
remain maintainer-controlled.

## 2026-12-19: Verify relay execution, not just accepted delivery

[#79](https://github.com/jplane/aw-test/pull/79) deployed the local relay.
The explicitly authorized, one-PR review exception was used only for its
validated head; the complete original main protection and both factory flags
were restored immediately. No other PR was merged.

The first real signed owner-review dismissal was accepted and dispatched,
but [the run failed before jobs started](https://github.com/jplane/aw-test/actions/runs/50572748746):
the existing exact-workflow Actions policy allowed the old `workflow_run`
trigger, not `workflow_dispatch`. API acceptance alone was insufficient proof.
With [explicit maintainer authorization](https://github.com/jplane/aw-test/pull/79#issuecomment-7879396099),
replace only that obsolete event with `workflow_dispatch`, retaining
`pull_request_target`, the exact gate workflow path and active enforcement.
Do not expand repository-wide event access or weaken integrity/approval gates.

Two real bot review deliveries on #79 were ignored without dispatch.
A signed owner COMMENT on #77 then ran the trusted main gate successfully
while correctly leaving its current-head App check failed. The real submitted
owner approval on new head `1b463c0520aa6b63620be68be676a622dfbd6b22`
[automatically refreshed the gate](https://github.com/jplane/aw-test/actions/runs/50573916872)
and passed the exact-head check from the independent review App.
The old-head approval had been dismissed; a chat confirmation was not treated
as a GitHub review. All five checks passed, without a refresh label, workflow
approval or manual run. See the
[complete live evidence](https://github.com/jplane/aw-test/pull/79#issuecomment-7879498500).

This proves local signed transport and the Tier 2 reapproval handoff, not a new
autonomy stage. #77 remains open and unmerged. Historical held/failed runs remain
evidence, not current authority. The relay and tunnel must stay available;
production hosting, managed queue/secrets, authenticated dashboard access and
multi-replica operation remain planned. Add the event-policy prerequisite and
execution-versus-acceptance distinction to operator documentation.

The documentation follow-up has its own
[#80-only authorization](https://github.com/jplane/aw-test/pull/80#issuecomment-7879547708):
pause factory dispatch, retain all required App checks/admin enforcement,
temporarily remove the review requirement only for its validated merge, and
restore the original protection and flags immediately. The #79 exception is
not reused; verified restoration will be recorded on #80.

## 2026-12-19: Prototype a protected local review-event relay

The human-only job filter in [#78](https://github.com/jplane/aw-test/pull/78)
appeared to work on a draft, but its non-draft control produced another
[approval-held bot notification](https://github.com/jplane/aw-test/actions/runs/50563068637).
The [corrected result](https://github.com/jplane/aw-test/pull/78#issuecomment-7878006531)
stopped deployment before any review exception was applied. That experiment
remains unmerged; a job condition does not establish safe admission behavior.

Add a [protected relay](https://github.com/jplane/aw-test/blob/1ab50802b14c3e94c5f60c705ef6ac94922c4057/src/factory/relay/README.md) alongside the read-only
dashboard. Signed owner-review events persist in a bounded local queue and
dispatch the existing evaluator on trusted `main`. Remove the PR-merge-context
notifier rather than trying another bot filter. The evaluator still rereads
authoritative reviews/files and publishes the independent App check on the
exact head. Its key stays in the main-only GitHub environment; the relay uses
a separate repository-scoped dispatch credential. Manual main dispatch is
the fallback for missed delivery or a stopped local service.

This deterministic transport is not an agent job: agent execution and writes
remain in GH-AW with their existing safety gates. The new relay and its
security tests remain outside worker-editable paths. The dashboard gets only
sanitized transport metadata, not credentials, payloads or write operations.
No permanent merge, autonomy, scope or branch-protection relaxation is introduced.

Use devtunnel only for signed intake during local development; do not expose
the dashboard or status port. SQLite, one locked worker and bounded retries
provide local durability, not a production service guarantee. Container Apps
hosting, managed queue/secrets, authenticated dashboard access and delivery
monitoring remain future work. Local signed-ingress, queue/retry, protected
dashboard, main-dispatch and worker-boundary regressions pass. An isolated
non-root container passes health, signed-ping, unsigned-rejection,
endpoint-separation and graceful SIGTERM checks. Main deployment and the
live bot-owner-head-update trial remain unverified; do not yet claim automatic
refresh works.

The maintainer explicitly authorized a new
[#79-only deployment exception](https://github.com/jplane/aw-test/pull/79#issuecomment-7879257174):
pause factory dispatch, retain all five App-bound checks and admin enforcement,
temporarily remove the required review/Code Owner requirement, merge only the
validated final head, and restore reviews and the original flags immediately.
This brief review setting affects all of `main`; it is not technically per-PR.
The unused #78 authorization does not carry over. Restoration and live-delivery
evidence will be recorded on #79; this is not standing merge authorization.

## 2026-12-19: Separate review decisions from publisher execution

The Tier 2 trial [#74](https://github.com/jplane/aw-test/pull/74) correctly
failed without owner approval, then automatically passed its App check after
approval in [the refresh run](https://github.com/jplane/aw-test/actions/runs/50555303310).
However, the original Actions job stayed red because a missing approval also
failed the publisher. That obsolete job made the approved PR look unsafe to
merge. A manual rerun cleared it, but repeated maintainer reruns are not a
durable solution.

Return explicit evaluation decisions and publish the App's failed approval
decision without failing the successful publisher job. Label that job
**Publish review decision** and the blocked App check **Awaiting current-head
owner approval**. The App-bound check remains required and fails until approval
is valid on the exact head; this does not relax branch protection or reviews.
Evaluation/API errors, head races and publication failures remain visible
failures, not success-shaped fallbacks. The approval-refresh regression checks
both App decisions and the absence of a stale failed publisher job.

The change needs a maintainer PR and a separate post-merge Tier 2 validation.
Existing failed run history is not rewritten by this change. Missing-approval
and approval-success behavior has been observed live under the prior publisher;
the new job-status behavior and stale-approval/head-update trial remain
unverified until tested against the merged implementation.

For [#75](https://github.com/jplane/aw-test/pull/75), no independent reviewer
was available. The maintainer explicitly authorized a temporary human/Code
Owner review exception solely to merge this fix, with all five required checks
retained and worker dispatch paused. Restore review protection immediately
after the merge or any failure; keep dispatch paused pending the post-merge
trial. This authorization is not a standing exception for maintainer or worker
PRs and does not remove the required App check.

## 2026-12-19: Preserve runtime repository context in the review gate

The Tier 1 trial for [#71](https://github.com/jplane/aw-test/issues/71) produced
[#72](https://github.com/jplane/aw-test/pull/72), with passing ordinary CI and
human approval, but its App check failed in
[the trusted evaluator run](https://github.com/jplane/aw-test/actions/runs/50551827591).
GitHub's runtime context exposes `repo` through a prototype getter. Spreading
that context into the nested evaluator dropped the repository identity, causing
an invalid GitHub API path rather than a policy decision.

Explicitly preserve `context.repo` when forwarding the context. A regression
uses a getter-backed runtime context and verifies repository-scoped reads and
check publication for both trigger types and both implementation tiers.
The App identity, main-only environment, approval policy and required checks
remain unchanged. The regression fails before the fix; live recovery requires
deploying this maintainer patch to trusted `main` and refreshing #72.
The broken gate also blocks the patch's own PR, so deployment requires an
explicit maintainer recovery decision, not a bypass of the worker proposal.
Tier 2 live validation remains planned; local tests do not prove deployment.

The recovery PR [#73](https://github.com/jplane/aw-test/pull/73) also exposed a
separate startup blocker: [its target-event run](https://github.com/jplane/aw-test/actions/runs/50552239802)
was denied by GitHub's default public-repository event policy, before any job
started. Configure an explicit event allowance for the trusted evaluator file
only, not every repository workflow. The main-only checkout, App secret
environment and read-only default token remain unchanged.

With explicit maintainer authorization, live recovery pauses tiered dispatch
and temporarily removes only the App's `factory-review` requirement from
`main`. The four ordinary CI requirements, human/Code Owner approval, stale
approval dismissal and admin enforcement remain intact. This exception is
branch-wide; it is solely for landing the reviewed maintainer fix, not for
merging #72 or other worker proposals. After #73 merges, restore the App-bound
requirement immediately, refresh #72 and verify its final-head check before
resuming supervised trials. Restoration and post-merge validation remain
pending; a configured event policy alone does not prove successful evaluation.

No independent reviewer was available for #73, whose GitHub author is also the
designated owner. With additional explicit maintainer authorization, recovery
temporarily sets the required approval count to zero and disables Code Owner
review. All four CI checks remain required, stale-approval dismissal and admin
enforcement remain configured, and tiered dispatch stays paused. This second
branch-wide exception is only for the maintainer recovery PR. Immediately after
#73 merges, restore one independent approval, Code Owner review, and the
App-bound `factory-review` requirement before considering #72 or resuming
trials. These controls have not yet been restored; this entry is not approval
to merge any worker proposal.

## 2026-12-19: Propose tiered implementation scope and review gates

The worker's feature-only scope prevented complete dashboard proposals:
[#59](https://github.com/jplane/aw-test/issues/59) needs server summary data,
[#64](https://github.com/jplane/aw-test/issues/64) was blocked by README access,
and [#67](https://github.com/jplane/aw-test/issues/67) needs association data,
HTML and shared UI tests. The
[#67 run](https://github.com/jplane/aw-test/actions/runs/50537399727) reported
incomplete without a PR. Documentation-only and routine layout dependencies
should not automatically prevent useful implementation proposals.

The new [scope](factory/worker-scope.md) permits routine Tier 1 and sensitive
Tier 2 drafts while retaining Tier 3 auth, credential, security-regression and
automation-authority restrictions. It adds exact per-worker manifest/README
exceptions, not global protected-file exemptions. Existing admission, no
network agent access, threat detection, Safe Outputs and human merge remain.
The [Code Improvement Gallery](https://github.github.com/gh-aw/gallery/code-improvement/)
continues to inform draft-only publication; the deterministic review/CI checks
are traditional Actions, not another agent.

Sensitive PRs get a deterministic current-head designated-owner review check;
dashboard and policy regressions gain CI, and CODEOWNERS covers Tier 2 paths.
The review gate preserves frontend package scripts and Python tool configuration
while permitting dependency changes in those same manifests.
Path checks cannot detect every indirect authorization or credential change.
Protected dashboard and auth/access tests remain outside worker access.
The browser text-rendering regression is separated into protected
`test_security.cjs` so ordinary layout tests can change without deleting that
security assertion; shared UI-fixture changes are conservatively Tier 2.
At authoring time, live branch protection required only backend/frontend and
no human/Code Owner approvals. The new mandatory review policy is not enabled
until a maintainer installs the documented required checks/reviews and verifies
separate post-merge Tier 1/Tier 2 trials. A new
`FACTORY_TIERED_SCOPE_ENABLED` opt-in prevents immediate broad dispatch after
merge while those settings are incomplete. No live worker dispatch was performed
for this scope change.

Copilot review on [#69](https://github.com/jplane/aw-test/pull/69) found that
the directory-wide `projects/` exemption could misclassify new routes/models,
and creation-ID review ordering could ignore a later-submitted change request.
The policy now exempts only the vetted existing routine module, defaults new
backend modules to Tier 2, and orders decisive owner reviews by submission time
with ambiguous/missing timestamps failing closed. Focused regressions cover
new modules, rename sources, inverted IDs and timestamp failures; live review
event behavior remains a post-merge verification requirement.
The introducing PR's review check failed because it loaded a policy module
absent from its trusted base. The workflow now excludes non-worker branches
before loading that module; actual factory branches still fail closed when
the trusted policy is unavailable. A bootstrap regression covers both cases.

Further Copilot comments on #69 identified that checking out a trusted helper
does not protect a PR-controlled evaluator workflow, and target-tip comparison
can reject unrelated validation changes on `main`. The evaluator now uses
trusted `pull_request_target`/`workflow_run` definitions and publishes a
head-bound check through a dedicated App. Review signals are unprivileged hints,
not decision evidence. The App key requires a main-only environment, and branch
protection must bind the check to that App; ordinary PR workflows cannot be
allowed access to the key or satisfy the check by copying its name. This adds
explicit setup prerequisites, not credentials or permissions for the agent.
Validation comparisons now use the GitHub merge base, with divergent-base,
head-race, missing-evidence, signal and check-publication regressions. The
earlier bootstrap path is superseded by trusted-trigger execution; live App,
environment isolation, producer binding and review refresh remain unverified.

## 2026-12-19: Propose on-demand issue research

Research issues need repeatable investigation without losing previous findings.
The proposed Issue Researcher reacts to the `research` label or a manual issue
number, validates the target, and can append one comment per run with evidence
and discrete recommendations. The agent has read-only GitHub access and the
existing approved-integrity gate; a separate Safe Outputs job owns the
issue-comment permission. It does not create or update other issues.

The [Issue Triage Gallery example](https://github.github.com/gh-aw/gallery/ai-issue-triage/)
informed the evidence-based issue analysis. Unlike that example, this workflow
does not change labels or triage metadata, and it preserves each comment.
There is no configured general web search provider, so public research is
limited to the [reviewed source catalog](factory/research-sources.md) and
matching network allowlist. Network filtering does not prevent sensitive data
being sent to an allowed host; source and issue content require care.

Strict compilation validates the proposed configuration, not live inference,
documentation access, comment delivery, or research quality. After merge,
maintainers must test a separate invocation, inspect its evidence and
permissions, and review noise before relying on the workflow.

## 2026-12-19: Propose a bounded dashboard worker scope

The dashboard issues, including [#56](https://github.com/jplane/aw-test/issues/56)
and [#58](https://github.com/jplane/aw-test/issues/58), exposed that the worker
could not propose dashboard changes. This change proposes a dashboard UI and
presentation boundary, with sanitized inputs and narrow operations, while
keeping the credential-bearing server, routing, security regressions, and
shared test helpers outside the allowlist. It adds dashboard ownership and
scope regression checks without changing admission or publication gates.

The Code Improvement Gallery pattern continues to inform the existing bounded
worker; it was not copied again. In-process feature code is not a sandbox and
still needs human review for indirect security effects. A maintainer must
review the layout, CODEOWNERS, worker policy, and regressions before enabling
the new scope. The change is not yet merged or validated in a live worker run;
artifact and summary features requiring new server endpoints remain maintainer
work.

## 2026-12-15: Establish guardrails before adding agents

The starting point was a human-driven React/FastAPI app with Microsoft Entra
sign-in and owner-scoped project data in PostgreSQL. The
[Stage 1 issue](https://github.com/jplane/aw-test/issues/1) and
[roadmap PR](https://github.com/jplane/aw-test/pull/5) made the migration
incremental: establish guardrails, observe, propose, automate bounded changes,
then attempt larger features. Maintainers retain authority over scope, policy,
and advancement between stages.

- [#6](https://github.com/jplane/aw-test/pull/6) assigned human Code Owners to
  sensitive paths, including auth, migrations, and automation. `main` is
  protected. `CODEOWNERS` identifies who should review a change; the file alone
  does not prove that GitHub requires their approval.
- [#7](https://github.com/jplane/aw-test/pull/7) restricted push CI to `main`
  while keeping PR CI, avoiding duplicate checks on feature-branch pushes.
  Merge-commit CI on `main` remains a separate run.
- [#8](https://github.com/jplane/aw-test/pull/8) measured coverage before
  setting floors. The backend minimum was set at 80% against a 96.7% baseline;
  frontend floors were set at 75% for lines/statements, 65% for
  branches, and 55% for functions. Disposable PostgreSQL in backend CI lets
  lifecycle and isolation tests exercise the real database. CI and coverage
  gates remain deterministic GitHub Actions, not agent judgments.

## 2026-12-15: Observe and report without write access to code

[#12](https://github.com/jplane/aw-test/pull/12) added two weekday researchers:
one for test gaps and one for API/frontend contract drift. They read trusted
files from `main`, have no shell or edit tools or external network access, and
can each open at most one evidence-backed issue per run via Safe Outputs.
Humans triage the findings; no code changes are published. Both workflows were
registered, but no researcher runs were visible when this entry was written,
so finding quality and noise are not yet established.

**Review under an integrity gate.** GH-AW's GitHub diff APIs expose PR changes
at `none` integrity. Rather than weakening `min-integrity: approved`, the
reviewer trial in [#13](https://github.com/jplane/aw-test/pull/13) prepared a
bounded diff from the checked-out merge commit in a workflow step. The agent
treated it as untrusted data and could post comments, not approve or merge.
The trial on the PR that introduced the workflow failed before the agent
started: the prompt wasn't on `main` yet
([#14](https://github.com/jplane/aw-test/issues/14)). After merge, a separate
[throwaway trial PR](https://github.com/jplane/aw-test/pull/15) elicited an
owner-isolation finding and a missing-test finding and was closed unmerged.
[#16](https://github.com/jplane/aw-test/pull/16) narrowed the trigger to
same-repository drafts marked ready for review. Review freshness remained a
follow-up for a stable GH-AW release with `require-fresh-snapshot` support.

[#17](https://github.com/jplane/aw-test/pull/17) turned the GH-AW Gallery into a
design starting point, not a copy-and-paste policy. The repository instructions
now ask authors to document the example and its adaptations.
[#18](https://github.com/jplane/aw-test/pull/18) mapped the factory loop in the
README and moved setup and validation details into the development guide.
Deployment and production feedback were explicitly outside the implemented loop.

## 2026-12-15: Let a maintainer request a draft, not a merge

[#19](https://github.com/jplane/aw-test/pull/19) added a Copilot code review
pilot to the roadmap. The Stage 3 rollout in
[#20](https://github.com/jplane/aw-test/pull/20) chose to pause the GH-AW
reviewer so native Copilot feedback could be evaluated on its own. The old
reviewer remains installed but manually disabled; a maintainer requests
Copilot review manually during the pilot.

**Admission and publication.** The team chose a GH-AW worker adapted from the
Gallery's Code Improvement example, rather than delegating unrestricted
repository edits to a coding agent. A maintainer applies `factory:ready` with
`FACTORY_CODING_WORKER_ENABLED=true`. Admission and pre-publication checks
require an open, unchanged, still-labeled issue with no prior worker PR for
its branch. The agent edits in its checkout without GitHub write permissions.
Safe Outputs can publish one draft to `main` from the issue-specific branch.
Authorization and ownership filters, database models, and access regressions
were separated from project application logic so the worker could help with
backend changes without editing those controls.

**Separate credentials from permissions.** The Copilot inference path uses the
Stage 2 `COPILOT_GITHUB_TOKEN` secret. The publisher uses the workflow's
`GITHUB_TOKEN` and depends on the repository allowing Actions to create PRs.
Neither is the remote coding session's CLI credential. That credential could
manage the workflow and label but got HTTP 403 on Actions variables, secret
metadata, and workflow permissions. The maintainer confirmed the PR-creation
setting and set the repository variable directly; no token was shared in chat
or added to the repo. Live worker success is evidence that the workflow could
run and publish, not that the session gained settings access.

**Diagram drift.** Also in #20, the Documentation Maintenance Gallery pattern
informed a weekly workflow limited to `README.md`. Staged Safe Outputs first
offered a preview without publishing; before merge, this became one visible
draft PR to `main`, with an open-PR duplicate check. It uses repository files,
not inferred GitHub settings. No live diagram run was visible at this snapshot,
and the README diagram still described Stage 2. A draft can correct file-based
drift; it can't establish workflow enablement, protection rules, or CI behavior.

## 2026-12-15: A failed first run changed the feature layout

The first worker trial, [#21](https://github.com/jplane/aw-test/issues/21),
looked like a copy-only UI change. The
[agent job succeeded](https://github.com/jplane/aw-test/actions/runs/49569737616),
but [Safe Outputs rejected the patch](https://github.com/jplane/aw-test/actions/runs/49569737616/job/152635875121).
The app-level `App.test.tsx` asserted the old copy twice while also checking
API token use, so keeping the suite green crossed the file boundary. No branch
or PR was created. This was the allowlist working, not a credential failure.

[#22](https://github.com/jplane/aw-test/pull/22) addressed the coupling rather
than granting write access to `App.test.tsx`. Projects UI, scoped styles, and
component tests moved under `src/app/frontend/src/projects/`; backend application
logic and behavior tests moved to Projects directories as well. Protected
integration tests now assert stable outcomes instead of exact UI copy. New
files of the allowed types can be created inside the feature; sign-in, token
transport, access checks, CI, and shared setup stay outside it.

The worker prompt now calls for an early search for dependent tests and a
preflight against the compiled path policy before requesting a PR. The worker
can correct accidental edits or report a blocked path rather than publish a
partial change. Safe Outputs still enforces the final patch independently;
path checks can't prove that code in an allowed file preserves security
semantics. The refactor passed application validation and pinned-handler scope
checks. Strict compilation succeeded; the pinned Copilot CLI release date was
checked separately because the compiler couldn't confirm the cooldown metadata.
Diagnostic dry-run still reported five warnings reproduced against the
unchanged worker. Local checks did not stand in for a live run.

**Lesson:** design features and tests so routine changes don't require edits
to protection code or its regressions. Co-locate behavior and its tests, keep
security checks separate, and check both sets of dependencies before dispatch.

## 2026-12-15: Retry succeeded; Stage 4 is still gated

After #22 merged, reapplying `factory:ready` to #21 generated a fresh event on
the updated `main`. The [second run](https://github.com/jplane/aw-test/actions/runs/49586396979)
passed preflight and published [#23](https://github.com/jplane/aw-test/pull/23).
The draft changed only the Projects component and its test and verified the
empty-state copy for both first and later pages. Backend and frontend PR CI
passed on the final head after maintainer approval. Earlier post-merge CI on
#20 had also required an approval step; the exact policy behind that hold was
not established. An absent or approval-pending check is not a pass.

A maintainer promoted #23 from draft, manually requested Copilot review, and
merged. Copilot found no actionable issues on the final head. Its
recommendation was a comment, not a formal human approval. One successful,
low-risk change demonstrates the path from label to merge, not review quality
on changes that need rework or readiness for automatic merge.

## 2026-12-16: Start Stage 4 with automatic review, not auto-merge

The Stage 3 follow-up pilots [#28](https://github.com/jplane/aw-test/pull/28)
and [#29](https://github.com/jplane/aw-test/pull/29) merged with Backend CI
and Frontend CI passing. Copilot reported no actionable issues on #29; its
review of #28 failed. Maintainers treated the failure as transient for this
review-only rollout, though that cause has not been independently verified.

Maintainers enabled the active repository ruleset
[Stage 4: automatic Copilot reviews for main](https://github.com/jplane/aw-test/rules/29688429).
It targets `main` and requests Copilot reviews for drafts and new pushes, as
well as new pull requests. The effective branch rule was verified through the
GitHub API. This requests reviews; it does not enable auto-merge.

Merges remain manual. `main` still requires Backend CI and Frontend CI, but
requires zero approving reviews; this rollout did not change that setting.
Automatic review execution, freshness, usefulness, and noise remain to be
observed on subsequent pull requests. Before enabling auto-merge, maintainers
must still define a narrower eligible-change scope, final-head checks, and
what counts as independent review. Stage 5 feature delivery, deployment, and
production monitoring have not been exercised here.
