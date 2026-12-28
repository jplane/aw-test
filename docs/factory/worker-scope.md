# Factory implementation scope

The coding worker proposes draft PRs; it never approves or merges. The intended
policy has one worker scope, optional approvals for all PRs and manual merges
by a maintainer. Required CI remains in effect.

**Transition:** `main` currently requires the existing `factory-review` App
check, which can still require designated-owner approval for some worker PRs.
When the publisher is `jplane`, those PRs cannot satisfy that requirement:
the gate rejects approval by the PR author. Leave them unmerged until the
old required check is removed; do not bypass the gate to unblock them.
The validation-only replacement is required alongside it and has passed
separate probes, but the new publisher has not been tested end to end.
Do not remove the existing check or relay before that test. Automated Copilot
review of an actual factory-created PR also remains to be verified.

## Boundaries

The compiled Safe Outputs `allowed_files` policy is the publication boundary.
The local `check_worker_scope.py` provides early feedback using that policy;
it is not a second authority. A permitted path is not permission to change
protected responsibilities. File rules cannot detect every indirect change.

- Frontend: feature components and styles, HTML shell, manifests and locks,
  and non-security changes to the mixed `App.tsx` and `api.ts` files.
  Authentication, sign-in, tokens, credentials, protected security tests and
  build, lint and coverage configuration remain maintainer-only.
- Backend: feature logic and tests, application composition, models, new
  route modules, migration versions, manifests and locks, and non-security
  changes to `project_routes.py`. Authentication, authorization, tenant and
  owner isolation, credentials, database configuration, shared fixtures and
  security regressions remain maintainer-only.
- Dashboard: presentation, HTML, documentation, shared UI tests and bounded,
  read-only server/data plumbing. Credential handling, request security,
  launchers and protected `test_dashboard.py` and `test_security.cjs` remain
  maintainer-only. Pass sanitized data and narrow operations to features;
  presentation code must not acquire credentials or perform network access.
- Root README and development guidance are writable. Factory policy,
  workflow files, ownership, agent instructions, secrets, environment files,
  release tooling and security/validation gates remain maintainer-only.

Use focused data-exposure, route, schema/migration and dependency regressions
when applicable. Do not lower coverage floors or weaken existing tests.
Migration checks use a disposable PostgreSQL database. Feature boundaries are
not security sandboxes; never move protected responsibilities or tests merely
to fit the worker policy.

The current review gate also protects frontend package scripts and backend
`tool.*` settings when dependency manifests change. The replacement
`factory-validation` App check preserves this comparison against merge-base
content from trusted `main`; missing or ambiguous evidence fails closed.
These checks are attached to a commit, not a PR: a result from another PR
sharing the same head may affect the displayed check. They are not a
PR-specific security boundary.

For a blocked task, the worker requests a comment on the triggering issue
describing the blocked responsibility and a maintainer next step, then reports
the task incomplete. Publication of that comment still depends on threat
detection and the unchanged-issue recheck.

## Admission

The worker acts only on a newly labeled, open `factory:ready` issue. It
rechecks the label, open state and approved title/body before publication.
Retain the label on closed issues as historical metadata. Reopening does not
dispatch work: a maintainer must review and remove/reapply the label. An
existing worker PR, including a closed or merged one, prevents re-admission
for the same issue; use a separate reviewed issue for further work.

## Publication identity

Before deploying this worker revision, a maintainer must create an expiring
fine-grained token owned by `jplane`, restricted to this repository with
Contents: read and write and Pull requests: read and write. Store it as the
environment secret `FACTORY_WORKER_PUBLICATION_TOKEN` in `aw-test-dev-otel`;
that environment must remain restricted to `main`. Never put the token in
repository files or agent input. Do not reuse the Copilot inference token.

The compiled workflow references this token only in the trusted issue recheck
and Safe Outputs jobs, not the agent job. The recheck rejects a missing,
non-fine-grained, or differently owned token before publication. It cannot
verify all token grants: the maintainer must verify scope and expiry when
creating it and rotate it before expiration. The token can write repository
contents within its grants; it is not inherently limited to worker branches.
Branch protection, the workflow's admission and Safe Outputs path policy
remain necessary.

The dashboard recognizes the designated maintainer as well as the previous
Actions bot on the fixed worker branch pattern to preserve issue linkage.
That association is operational metadata, not proof that a PR was produced
by the worker. Test CI, the independent validation check, and automatic
Copilot review on a newly worker-created PR before relying on this identity.
Pause the worker and rotate or revoke the token if it is compromised.

## Transition and operation

Keep backend, frontend, dashboard and factory-policy CI required, and keep
auto-merge disabled. Preserve the active Copilot review ruleset. The
workflow-specific Actions event policy and App-bound `factory-validation`
required check are in place and have passed separate probes. Verify the
publisher on a new worker-created PR before removing the old required
`factory-review` check. Do not retire the relay or review credentials until
nothing active depends on them.

Factory-created PRs have not yet demonstrated automatic Copilot review under
the current publication identity. App-authored publication triggered CI in a
probe, but automatic Copilot review was not observed. Test both on a separate
factory PR before removing any potentially needed publication or review
identity. A manually requested review is not proof of automatic review.

When the transition is complete, approvals are optional and a maintainer
merges each PR manually. A maintainer can pause the worker with
`FACTORY_CODING_WORKER_ENABLED=false`; a paused or absent CI run is not a
passing check.
