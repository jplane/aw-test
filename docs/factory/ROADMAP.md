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

The reviewer runs when a same-repository PR is marked ready for review; PRs
opened as non-drafts and PRs from forks are not reviewed. It keeps
`min-integrity: approved`: GitHub diff APIs return PR changes at `none`
integrity, so it reads the diff from the checked-out merge commit instead. It
can post only `COMMENT` reviews. Do not lower integrity to widen its inputs.
When a stable GH-AW release supports `require-fresh-snapshot`, enable it so
reviews of superseded commits are not posted.

**Advance when:** people have reviewed a representative run of findings and
judge their usefulness and noise acceptable. **Undo:** disable the individual
workflows.

## 3. Propose changes

Allow a coding workflow to act only on issues explicitly marked `factory:ready`.
It opens draft pull requests with a plan and test evidence. A bounded finisher
may address CI failures or review feedback for at most two attempts before
handing the work back. People approve and merge every change.

Pilot Copilot code review on draft PRs alongside the existing GH-AW reviewer.
Compare useful findings, noise, cost, and review freshness. The finisher may
address feedback within its two-attempt limit; people still approve and merge.

Also add a weekly GH-AW workflow, separate from the Stage 2 Researchers, that
compares the factory configuration with the README's factory diagram and opens
a draft PR when they differ. It can read only files, not repository settings
such as branch protection. Before enabling it, verify that its PRs trigger the
required CI checks.

**Advance when:** draft pull requests are consistently reviewable and rework is
manageable. **Undo:** remove the dispatch label or disable the coding and
finisher workflows.

## 4. Automate bounded low-risk changes

Define an explicit allowlist of low-risk work and permit eligible changes to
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
