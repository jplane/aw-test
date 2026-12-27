# Repository guide

## Project shape

- `src/app/backend/` is a FastAPI API backed by PostgreSQL, with SQLAlchemy models,
  Alembic migrations, and Microsoft Entra ID token validation.
- `src/app/frontend/` is a React and TypeScript single-page app built with Vite. It
  signs users in with Microsoft Entra ID and calls the API.
- `.github/workflows/backend-ci.yml` and `frontend-ci.yml` run the respective
  validation suites on pushes to `main` and on pull requests.
- `README.md` introduces the sample app and software factory.
  `docs/DEVELOPMENT.md` covers local setup, environment variables, service
  behavior, and troubleshooting.

## Working agreements

- Keep changes focused and follow the existing patterns in the relevant app.
- Never commit secrets, local `.env` files, or credentials. Frontend `VITE_`
  variables are public and must not contain secrets.
- Treat authentication, authorization, tenant configuration, database
  migrations, and GitHub Actions changes as sensitive; explain their impact
  and include focused tests where practical.
- Use a disposable PostgreSQL database for tests that need one. Do not point
  tests or migrations at a shared or production database.
- Update tests and documentation when behavior or setup changes.
- Build agent-driven automation as GitHub Agentic Workflows (gh-aw) whenever
  possible; see `docs/factory/ROADMAP.md` for the exceptions.
- Update the [agentic evolution diary](docs/agentic-evolution-diary.md) in the
  same PR as any material change to factory workflows, agent scope, safety
  gates, review or merge policy, or stage rollout. Add a dated entry with
  the decision, what failed or changed and why, links to evidence, and what
  remains planned or unverified. Never include secret values or raw logs.
- Before designing or implementing a GH-AW workflow, check the
  [GH-AW Gallery](https://github.github.com/gh-aw/gallery/) for a suitable
  starting point. Follow `.github/aw/instructions.md` when adapting examples.
- Keep GH-AW agent jobs read-only and route writes through safe outputs. Do not
  weaken integrity gates to make untrusted pull request content available.
  To review PR changes, read the diff from the checked-out merge commit.
- GH-AW loads a workflow's prompt from `main`, so a new PR-triggered workflow
  cannot run on the PR that adds it. Merge it first, then test it on a
  separate PR.

## Design features and tiered agent changes

- Keep routine changes and their tests inside one feature boundary. For
  Projects, use `src/app/frontend/src/projects/` for UI, CSS modules and component
  tests, `src/app/backend/app/projects/` for application logic, and
  `src/app/backend/tests/projects/` for behavior tests. Follow this layout for new
  features; worker access follows the compiled policy and the
  [worker scope](docs/factory/worker-scope.md), not directory creation alone.
- Pass narrow operations into features. Keep credentials, sign-in, token
  handling, ownership filters and security regressions protected. Models,
  server data plumbing, new route modules and non-security changes to the mixed
  `App.tsx`, `api.ts`, and `project_routes.py` files can receive elevated-scope
  draft proposals with designated-owner review; this does not authorize changes
  to authentication, authorization or credential handling. Never move a sensitive
  responsibility or its tests into a feature just to make a change fit.
- Dashboard workers can propose UI, HTML, documentation and shared UI-test
  changes, plus elevated-scope read-only server/data plumbing changes. Keep credential
  handling, request security and protected `test_dashboard.py` and
  `test_security.cjs` regressions
  unchanged. Pass sanitized data and narrow operations into presentation
  features; feature code must not acquire credentials or perform network
  operations. In-process feature code is not a security sandbox.
- Assert copy, styling and feature behavior in feature tests. In protected
  integration tests, assert stable outcomes such as request authorization,
  tenant isolation and returned data, not incidental UI wording.
- Before dispatch, check which tests depend on the proposed change. If the
  boundary must change, have a maintainer review the layout, CODEOWNERS,
  worker policy and regression coverage together before enabling access.
- Standard worker scope requires normal CI and human review; elevated worker scope additionally requires
  designated-owner approval on the current head and risk-specific checks.
  Workflows, ownership, agent instructions and security/validation gates remain
  maintainer-only work. Follow the scope guide's branch-protection activation
  steps; CODEOWNERS or a workflow alone does not enforce review.

## Before considering work done

Run the relevant checks from `docs/DEVELOPMENT.md`. For backend changes, run
Ruff checks, format validation, Alembic checks, and `pytest --cov` with a
disposable test database when available. For frontend changes, run lint,
typecheck, `npm run test:coverage`, and build. Coverage must stay at or above
the floors documented in `docs/DEVELOPMENT.md`; do not lower them to make a
change pass. Report any check that could not be run and why.
