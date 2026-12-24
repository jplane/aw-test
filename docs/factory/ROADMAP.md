# Software factory roadmap

This roadmap progressively reduces human work on the delivery hot path while
keeping people responsible for direction, risk boundaries, and autonomy
increases. Each stage is a separate implementation effort. Review outcomes and
explicitly approve each transition; do not enable a later stage automatically.

## 1. Establish guardrails

No agent delivery automation yet. Require backend and frontend CI on pull
requests, assign human Code Owners to sensitive paths, and measure current test
coverage before choosing and enforcing coverage expectations. Document the
repository's architecture and definition of done in `AGENTS.md`.

**Advance when:** required checks are stable, owners have accepted their
responsibilities, and coverage expectations are based on a recorded baseline.
**Undo:** restore the prior branch rules or coverage settings; keep the
repository guidance.

## 2. Observe and report

Add read-only GH-AW Researchers that open evidence-backed issues, and a
comment-only PR reviewer. People triage all findings and continue to write and
merge code. All three workflows use the fine-grained
[`COPILOT_GITHUB_TOKEN` Actions secret](https://github.github.com/gh-aw/reference/auth/#copilot_github_token).

The proposed Issue Researcher adds on-demand, comment-only research using
approved public documentation. See the [development guide](../DEVELOPMENT.md#issue-research)
for triggers and limits. It does not create implementation issues automatically;
maintainers review its recommendations. Live operation remains to be verified.

The reviewer runs when a same-repository PR is marked ready for review; PRs
opened as non-drafts and PRs from forks are not reviewed. It keeps
`min-integrity: approved`: GitHub diff APIs return PR changes at `none`
integrity, so it reads the diff from the checked-out merge commit instead. It
can post only `COMMENT` reviews. Do not lower integrity to widen its inputs.
When a stable GH-AW release supports `require-fresh-snapshot`, enable it so
reviews of superseded commits are not posted.

The UX screenshot pipeline separately captures synthetic Projects and factory
dashboard views with Playwright for same-repository PRs targeting `main` when
frontend, dashboard or Projects API paths change, or when `factory:ux` is
applied. A trusted `workflow_run` dispatcher reclassifies the PR before
starting GH-AW; the publisher validates artifact provenance and uses GH-AW's
PR Artifact safe output. It does not review, approve or affect merge decisions.
The PR **Artifacts** tab links to the screenshots in the Actions artifact.
Preview attachments are disabled until GH-AW grants the safe-output job the
permissions required by GitHub's attachment upload. The GH-AW PR Artifact output
is a public-preview feature and currently requires the GH-AW 1.5.6 prerelease;
linked-artifact publication after this fix and account preview enablement remain
to be verified. See the
[development guide](../DEVELOPMENT.md#automated-ux-screenshot-evidence).

**Advance when:** people have reviewed a representative run of findings and
judge their usefulness and noise acceptable. **Undo:** disable the individual
workflows.

## 3. Propose changes

Allow a coding workflow to act only on issues explicitly marked `factory:ready`.
It opens draft pull requests with a plan and test evidence. A bounded finisher
may address CI failures or review feedback for at most two attempts before
handing the work back. People approve and merge every change.

Disable the existing GH-AW reviewer during Stage 3 and pilot Copilot code review
on draft PRs. Assess useful findings, noise, cost, and review freshness. The
finisher may address feedback within its two-attempt limit; people still approve
and merge.

Start with the [GH-AW coding worker](../../.github/workflows/factory-coding-worker.md).
An admin or maintainer applies `factory:ready` to an open issue with concrete
acceptance criteria. The worker checks that the issue is still open, labeled,
and unchanged in title and body, and that no worker PR already exists for it
(including closed PRs). It repeats these checks just before publishing. To
approve a revised issue, remove and reapply the label.

The proposed [tiered implementation scope](worker-scope.md) permits routine
UI/business logic/documentation changes (standard worker scope) and server/data,
composition, model, migration and dependency changes (elevated worker scope). Both produce
drafts with required CI and human review; elevated scope additionally requires fresh
designated-owner approval and risk-specific regressions. Authentication,
authorization, credential handling, ownership isolation, protected security
tests, workflow/config gates and worker authority remain maintainer-only scope
work. Existing ownership routes and token-transport files are not writable.

The dashboard HTML, README and shared UI tests can change; its server can
receive reviewed elevated-scope data-path changes. Presentation features still receive
only sanitized data and narrow operations. Credential handling, request
security and protected security regressions remain unchanged. The policy is
not a runtime sandbox or a detector of every indirect security effect.

Before requesting a draft, the worker runs
`python3 .github/aw/check_worker_scope.py` against `origin/main`. This feedback
does not replace Safe Outputs' independent publication check. Recompile policy
changes and run `python3 -m unittest discover -s .github/aw` plus
`node --test .github/aw/test_factory_review.cjs`. Follow the scope guide's
activation checklist: require dashboard/policy checks, the dedicated App's
head-bound review check, and independent human review for broader dispatch.
The [solo-maintainer exception](../agentic-evolution-diary.md) removes the
repository-wide human/Code Owner approval gates, leaving standard-scope review as a
working agreement rather than an enforced branch gate. Keep the App key in a
main-only environment. These repository files do not themselves change live
branch protection.

Later, explore a "fuzzy allowlist" between allowing every file and a strict
file list: a GH-AW check that interprets a proposed change's intent (for
example, touching authorization logic inside an allowed file) and at minimum
gives reviewers guidance. It would add to the strict allowlist, not replace it.

Create the `factory:ready` label and set the Actions variable
`FACTORY_CODING_WORKER_ENABLED` to `true` only after the scope guide's
review-gate activation checks pass. Tiered scope is the default.
Check that Actions can create PRs with its repository token. Label one fresh
issue, inspect the resulting draft and its check evidence, and verify
Backend CI and Frontend CI against the final PR head. GitHub may require a
maintainer to approve Actions runs for an Actions-token-created PR; absent
checks are not passes. Unset the variable to pause new work, and cancel any
in-flight run if publication must stop immediately.

To switch later, a GH-AW dispatcher could instead use
[`assign-to-agent`](https://github.github.com/gh-aw/reference/copilot-cloud-agent/)
to assign eligible issues to Copilot cloud agent. That requires a separately
scoped assignment token and equivalent eligibility, file-scope, retry, CI, and
human-approval safeguards; verify them before switching.

Also add a weekly GH-AW workflow, separate from the Stage 2 Researchers, that
compares the factory configuration with the README's factory diagram and opens
a README-only draft PR against `main` when it finds drift. It skips runs when
it finds an open diagram PR. The comparison uses only repository files, not
settings such as branch protection. On the first draft, verify the required CI
checks run against its head commit, approving the Actions runs if prompted.
To return to previews, restore `safe-outputs.staged: true` and regenerate
the workflow lock.

**Advance when:** draft pull requests are consistently reviewable and rework is
manageable. **Undo:** remove the dispatch label or disable the coding and
finisher workflows; re-enable the GH-AW reviewer if needed.

## 4. Automate bounded low-risk changes

At Stage 4 kickoff, if the Stage 3 pilot shows useful feedback, enable and
verify a branch ruleset that automatically requests Copilot code review for
pull requests targeting `main`, including drafts and new pushes. Keep merge
decisions manual; do not enable auto-merge during the initial rollout. The
current `main` protection requires CI checks but zero approving reviews; this
rollout does not add an approval requirement. Assess review quality before
considering any merge requirement.

Define a narrower allowlist for auto-merge than for draft creation. Permit eligible changes to
merge only after required checks and independent review pass. Keep
authentication, authorization, migrations, workflow/security changes, and
anything outside the allowlist under human approval. Track reverts, escaped
bugs, and stalled work.

Define and enforce what counts as independent review of the final change before
enabling auto-merge. Do not treat a clean AI review as proof of safety.
Explicitly approve any use of Copilot approvals as a merge requirement.

**Advance when:** observed outcomes meet thresholds agreed by maintainers, who
also approve the next autonomy increase. **Undo:** disable auto-merge and return
to human approval.

### Post-Stage 4 follow-up: CI approval for worker PRs

PRs created or updated with `GITHUB_TOKEN` trigger PR workflows in an
approval-required state, regardless of draft status. Maintainers currently
approve CI execution separately from deciding whether to merge. After Stage 4,
revisit that friction and choose among:

- Keep manual workflow approval: no additional credentials, but a maintainer
  must authorize CI execution.
- Publish through a dedicated GitHub App: preferred if automatic CI startup is
  needed, with repository-scoped permissions and short-lived installation
  tokens confined to Safe Outputs. Requires app setup and credential management.
- Publish through a dedicated fine-grained PAT: less setup, but tied to a user
  account and token expiry/rotation. Do not reuse the Copilot inference token.

These are deferred options, not approval to change credentials or merge policy.
Keep agent jobs read-only and preserve Safe Outputs checks. Changing draft
status or first-time-contributor settings does not remove this token-specific
gate; do not switch to privileged `pull_request_target` execution to bypass it.
See [GitHub's token-trigger behavior](https://docs.github.com/en/actions/concepts/security/github_token#when-github_token-triggers-workflow-runs)
and [GH-AW publisher credentials](https://github.github.com/gh-aw/reference/safe-outputs-pull-requests/).

## 5. Deliver small-to-medium features

Accept bounded feature work from a human-approved spec with acceptance
criteria, scope limits, and explicit exclusions. A planner proposes a task
breakdown; people approve the plan and acceptance tests before implementation.
Agents implement the tasks using stage 4's merge boundaries. Keep new behavior
off until a person verifies it in a preview or behind a feature flag and
approves activation.

**Advance when:** the stage 4 outcomes remain acceptable and maintainers approve
the feature pilot's scope and checkpoints. **Undo:** stop dispatching feature
work, disable the relevant workflows, or leave the feature flag off.

## Operating rules

The roadmap describes intended direction, not blanket authorization. Design,
review, and enable each stage separately; verify current GitHub and workflow
capabilities before relying on them. Keep human decisions on priorities, risk
boundaries, stage transitions, and high-risk changes.

Implement agent automation (researchers, reviewers, dispatchers, finishers,
planners, and reporting) as [GitHub Agentic Workflows](https://github.github.com/gh-aw/)
whenever possible, using safe outputs for any writes. Use another mechanism
only when gh-aw cannot support the need, and record why in the pull request.
Deterministic checks such as CI and coverage gates remain standard GitHub
Actions, and repository settings such as rulesets and `CODEOWNERS` stay as
configuration.
