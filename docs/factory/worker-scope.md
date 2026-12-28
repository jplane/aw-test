# Factory implementation scope

The coding worker may propose standard and elevated scope changes as draft PRs. It never
approves or merges. Admission, unchanged-issue rechecks, read-only agent
permissions, sandbox egress restrictions, threat detection, and Safe Outputs
publication remain unchanged. The compiled `allowed_files` policy is the
authoritative path boundary; a permitted path is not permission to alter
protected responsibilities.

| Scope | Examples | Required review and checks |
| --- | --- | --- |
| Standard worker scope | Frontend feature/components and styles, backend feature logic, dashboard presentation, documentation, non-security tests | Normal required CI and independent human review |
| Elevated worker scope | Non-security changes to frontend `App.tsx` and `api.ts` and backend `project_routes.py`; dashboard server/data acquisition, HTML shell and shared UI fixture, backend composition/new route modules/models, migration versions, dependency manifests and lockfiles | Standard requirements plus designated-owner approval on the current PR head and risk-specific regressions |
| Maintainer-only scope | Workflows, ownership, worker policy, agent instructions, authentication/authorization, token transport, owner/tenant isolation, credential handling, security regressions, validation gates | Maintainer work; no worker publication |

Independent human review remains a working agreement, but the solo-maintainer
configuration of `main` no longer requires a human or code-owner approval for
every PR. In particular, branch protection alone does not enforce that review
for standard-scope proposals. The App check described below still enforces the
current-head owner approval for applicable elevated-scope factory branches.

Unattended standard-scope merge and deployment are **not enabled**. A proposed
positive allowlist is narrower than the worker's publication policy; it does not
change the review requirements above. The separate automation App, bounded
repair workflow, trustworthy required merge gate and live end-to-end verification
remain prerequisites. Keep the existing factory-review App and designated-owner
approval for elevated work. See the [evolution diary](../agentic-evolution-diary.md)
for the current blockers; do not activate the experimental gate or App wiring.

Mixed PRs are elevated scope. The deterministic **factory-review** check reads the
complete changed-file list (including rename sources) and effective reviews
through GitHub APIs. Both the evaluator workflow and helper execute from trusted
`main`, never PR code. `pull_request_target` evaluates PR changes. The protected
[local review relay](../../src/factory/relay/README.md) receives signed GitHub owner
review events and dispatches the main-only gate with a validated PR number.
Webhook state is not evidence: the evaluator rereads the live PR and reviews,
then publishes the result against the exact evaluated head. The old
PR-merge-context review notifier is removed because bot-triggered workflow
approval can happen before its human-only job condition.
The relay has a separate, repository-scoped dispatch credential; the read-only
dashboard and worker cannot edit its authority or acquire that credential.
This is a file/process boundary, not a security sandbox for arbitrary local code.
If delivery fails, maintainers can run the same gate manually on `main`.
An independent GitHub App publishes the check, allowing branch protection to
reject checks with the same name from ordinary PR workflows. Its private key
belongs only in the `factory-review` environment, restricted to `main`.
The **Publish review decision** Actions job reports whether evaluation and
publication worked, not whether the PR is approved. Missing elevated-scope approval
leaves that job successful with a warning while the required App check fails
with **Awaiting current-head owner approval**. A review refresh updates the
head-bound App decision without leaving an obsolete failed publisher job.
API/evaluation errors, head races and publishing failures still fail visibly;
no error is converted into a successful review check.
For elevated-scope factory branches, it fails without an independent human approval
from `@jplane` on the current head. Comments, bot approvals, author approvals,
dismissed approvals, and stale approvals do not qualify. A later changes-requested
review revokes the owner's approval. Decisive owner reviews are ordered by
submission time, not creation IDs; missing, invalid or tied submission times
fail closed. Classification is conservative by path,
not an AI judgment. Dependency proposals are also checked against base content:
frontend package scripts and Python `tool.*` sections cannot change relative to
the GitHub compare API's merge-base commit, not the moving target-branch tip.
This avoids rejecting unrelated changes already made on `main`. This keeps
test commands, coverage floors and lint/test configuration protected even
though their enclosing manifests permit dependency updates.
During the source-layout transition, review classification and validation
comparisons also recognize the former root-level paths, so older worker branches
remain subject to the same checks.

## Boundaries

- Frontend: feature directories under `src/`, styles, HTML shell, and
  package manifest/lockfile. `App.tsx` and `api.ts` are elevated for
  non-security changes, not for changing authentication, token transport, or
  credentials. The app shell receives account display data and callbacks;
  project request construction uses an injected operation, not a token.
  `App.security.test.tsx`, `api.security.test.ts`, `AppRoot.test.tsx`,
  `main.tsx`, auth popup, test setup and lint/build/coverage configuration
  remain protected. New directories do not authorize authentication code.
- Backend: feature modules, `main.py` composition, `project_model.py`,
  project tests and new `test_feature_*.py` modules, migration versions,
  manifest/lockfile. `project_routes.py` is elevated for non-security changes;
  owner and tenant filters remain protected responsibilities. Existing
  auth/config/database dependencies, shared root fixtures, auth/access
  regressions and migration setup remain protected. Changes to `main.py` or models must not change token
  validation, CORS security, authorization or owner/tenant isolation.
  Only the existing `src/app/backend/app/projects/__init__.py` routine-logic module
  is standard scope; all other backend application modules, including new
  files inside `projects/`, are elevated scope. New routine modules can receive
  a reviewed policy exemption later, never an automatic directory exemption.
- Dashboard: server-side read-only data plumbing, HTML, presentation, README,
  UI tests and shared UI fixture. `test_dashboard.py` and `test_security.cjs`
  remain protected because
  it holds sanitization, credential, request-validation and read-only security
  regressions; add ordinary behavior tests in `test_feature_*.py`/`.cjs`.
  Launchers remain protected. New summary fields/endpoints must be bounded and
  sanitized, never raw credentials/logs or unsafe HTML. Keep network and
  credential operations out of presentation features.
- Root README and development guidance are writable. Factory policy,
  evolution diary, `.github/`, `AGENTS.md`, environment files and secrets are
  not. Dependency exceptions apply only to the listed application manifests
  and lockfiles; they are not repository-wide protected-file exemptions.
- Release scripts, Compose files, container definitions, runtime configuration
  and registry access remain maintainer-only. Their presence does not expand the
  compiled worker allowlist or permit changes to validation and release gates.

## Closed issues and `factory:ready`

Retain `factory:ready` on closed issues as historical maintainer-approval
metadata. The label alone does not admit work: the worker requires the issue to
be open in both the triggering event and a fresh GitHub API recheck. Regression
tests cover a closed issue that still has the label, including an issue closed
after the event snapshot. Reopening an issue does not dispatch the worker,
because only label events trigger it. Before requeueing reopened work, a
maintainer must review its acceptance criteria and remove then reapply
`factory:ready` while the issue is open. Relabeling starts an admission run but
cannot re-admit an issue with an existing worker PR: the worker rejects matching
PRs even when they are closed or merged. Use a separate reviewed issue for any
additional work after a worker PR already exists.

Elevated-scope regressions must cover the affected risk: data exposure and unavailable
sources for server reads, authorization/isolation for new routes, schema
behavior and disposable-database upgrade/Alembic checks for migrations, and
locked restoration/build/tests for dependencies. Existing protected security
tests must continue to pass unchanged. Do not lower coverage floors, disable
checks, or change credential handling through an allowed file. A file policy
cannot mechanically detect every indirect security effect; owner review is
essential. Report genuinely protected requirements with a concrete handoff,
not a partial PR claiming completion.

For a policy-blocked task, the worker requests a comment on the triggering
issue explaining the blocked path or responsibility and a maintainer next step,
and reports the task incomplete in the run. Comment publication still requires
successful threat detection and the unchanged-issue recheck. An agent startup
failure or rejected output cannot guarantee an issue comment; inspect the run
summary and logs in that case. No pre-dispatch prediction is performed.

## Activation and enforcement

Tiered scope is the worker's default; repository files alone do not configure
live branch protection. Before enabling the worker in an installation, a
maintainer must:

1. Keep `FACTORY_CODING_WORKER_ENABLED` unset or `false` and pause any in-flight
   work as needed. Review and merge the scope, CODEOWNERS, tests, and
   review/check workflows together.
2. Create a dedicated GitHub App installed only on `jplane/aw-test`, with
   Contents/read, Pull requests/read, and Checks/write. Create the
   `factory-review` environment with deployment branches restricted to `main`
   (not PR refs or arbitrary branches). Store `FACTORY_REVIEW_APP_CLIENT_ID`
   as its variable and `FACTORY_REVIEW_APP_PRIVATE_KEY` as its environment
   secret, never a repository secret. Verify that a PR workflow cannot access
   this environment or key. No credential is exposed to the coding agent.
   For public repositories, also configure an active Actions event policy
   scoped only to `.github/workflows/factory-review-gate.yml`, allowing
   `pull_request_target` and `workflow_dispatch`. GitHub otherwise blocks the target
   event by default. Do not allow the event repository-wide or change the
   evaluator's main-only checkout and secret boundary.
3. Require **backend**, **frontend**, **dashboard**, and **factory-policy**
   from GitHub Actions, and **factory-review** from the dedicated App on `main`.
   Bind the review check to that App's numeric ID; a same-named GitHub Actions
   check must not satisfy it. The original activation plan required independent
   human and Code Owner review on every PR; The solo-maintainer exception and
      its resulting enforcement gap are recorded in the
   [evolution diary](../agentic-evolution-diary.md). Dismiss stale approvals
   and do not use bypass privileges to merge worker proposals.
4. Test separate standard-scope and elevated-scope drafts after merge. Verify that
   missing/stale/wrong-owner approval blocks elevated scope, current-owner approval
   passes it, and all required CI runs apply to the final head.
5. Set `FACTORY_CODING_WORKER_ENABLED=true` only after these controls are
   verified. Absent or
   approval-paused CI is not a pass; Actions-token-created PRs can require
   human approval before workflows run.

At authoring time, `main` required only backend/frontend checks and did not
require human or Code Owner approval. Until the above branch settings are
enabled, the tiers are **not an enforced merge policy**. The review workflow
uses its main-branch implementation, so it cannot validate the PR introducing
it; validate the merged policy on separate PRs. A review-event refresh must be
observed on the final head; do not treat a job summary alone as a merge gate.

Rollback: pause the worker, revert the scope source and regenerate its lock,
then review affected pending PRs. Do not relax the review/check gates merely
to unblock publication.
