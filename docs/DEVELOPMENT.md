# Development guide

Both apps run locally without a GitHub remote. Run commands from the
repository root unless a different directory is shown.

## Prerequisites

- Docker with Compose, [uv](https://docs.astral.sh/uv/) (CI uses 0.11.21), Python
  3.13 (uv can install it), and Node.js 22.12 or newer within Node 22.
- Access to a Microsoft Entra tenant where you can register applications, for
  interactive sign-in only. Automated tests use locally generated signing keys.
- Access to `packagefeedproxy.microsoft.io` and its artifact endpoints for
  Python and npm dependencies. In particular, npm's lockfile records tarball
  URLs at `ms-feed-25.pkgs.visualstudio.com`. If hosted runners cannot reach
  the feeds, use an approved runner with access.

## Configure Microsoft Entra ID

1. Register an **API** with **Accounts in this organizational directory only**.
   Record the directory (tenant) ID and this registration's application (client)
   ID. In the manifest set `api.requestedAccessTokenVersion` to `2` (shown as
   `accessTokenAcceptedVersion` in the legacy manifest format).
2. Under **Expose an API**, set its Application ID URI to `api://<api-client-id>`
   and add and enable the delegated scope `access_as_user`.
3. Register a separate **SPA**, also single-tenant. In **Authentication**, add a
   **Single-page application** platform with redirect URI
   `http://localhost:5173/auth-popup.html`. This page is also used as the
   post-logout return URI. Do not configure a client secret or enable implicit
   grants. Under **API permissions**, add the API's delegated `access_as_user`
   permission; grant consent as required by tenant policy.
4. Copy `src/app/backend/.env.example` to `src/app/backend/.env` and set `ENTRA_TENANT_ID` and
   `ENTRA_API_CLIENT_ID` from the API registration. Copy `src/app/frontend/.env.example`
   to `src/app/frontend/.env`; set `VITE_ENTRA_TENANT_ID` to the same tenant ID,
   `VITE_ENTRA_SPA_CLIENT_ID` to the **SPA** client ID, and
   `VITE_ENTRA_API_SCOPE` to `api://<api-client-id>/access_as_user`. Vite
   variables are public and must never contain secrets.

## Run locally

Start the database from the repository root:

```sh
docker compose up -d --wait db
```

In one terminal:

```sh
cd src/app/backend
uv sync --locked
uv run --locked alembic upgrade head
uv run --locked uvicorn app.main:create_app --factory --reload
```

In another terminal:

```sh
cd src/app/frontend
npm ci
npm run dev
```

Open `http://localhost:5173`, sign in, and create, edit, and delete a project.
If you have a second tenant user with access to the SPA, sign in as that user
to confirm the first user's projects aren't visible. The API docs are at
`http://localhost:8000/docs`; `/health/live` and `/health/ready` are public,
while `/api/v1/me` and `/api/v1/projects` require an API access token.
The Compose credentials are for local development only. `docker compose down`
stops the database and keeps its data.

## Troubleshooting

- **Sign-in fails:** Check that the SPA redirect URI exactly matches
  `http://localhost:5173/auth-popup.html`. Verify that the frontend uses the
  SPA client ID and that its API scope uses the separate API client ID.
- **The API isn't ready:** Check `/health/live` and `/health/ready` to
  distinguish a stopped API from a database problem. Inspect
  `docker compose logs db`, verify `DATABASE_URL`, and make sure you've
  applied the migrations.
- **PostgreSQL port conflict:** Copy the root `.env.example` to `.env`, change
  `POSTGRES_PORT`, and update the backend's `DATABASE_URL` to match.

## Validation and CI

Backend, from `src/app/backend/`:

```sh
uv run --locked ruff check
uv run --locked ruff format --check
uv run --locked alembic check
TEST_DATABASE_URL='postgresql+psycopg://enterprise:local-dev-only@127.0.0.1:5432/enterprise' \
  uv run --locked pytest --cov
```

Point `TEST_DATABASE_URL` only at a disposable PostgreSQL database migrated to
`head`. Without it, the PostgreSQL lifecycle and owner-isolation cases are
skipped. `--cov` enforces the backend coverage floor (80%, lines and branches)
configured in [`src/app/backend/pyproject.toml`](../src/app/backend/pyproject.toml); omit it for
quick runs of individual tests.

Frontend, from `src/app/frontend/`:

```sh
npm run lint
npm run typecheck
npm run test:coverage
npm run build
```

`npm run test:coverage` enforces the frontend floors in
[`src/app/frontend/vite.config.ts`](../src/app/frontend/vite.config.ts)
(75% lines and statements, 65% branches, 55% functions; `src/main.tsx` is
excluded). `npm test` runs the tests without coverage. CI enforces both floors.

Separate GitHub Actions workflows run on pushes to `main` and on pull requests. The backend
workflow provisions its own PostgreSQL service; neither workflow needs Entra
credentials or deploys anything.

Dashboard and factory-policy CI additionally run the dashboard Python/Node
suites and factory scope/review regressions. Locally:

```sh
python3 -m unittest discover -s src/factory/dashboard -p 'test_*.py'
python3 -m unittest discover -s src/factory/relay
node --test src/factory/dashboard/test_*.cjs
python3 -m unittest discover -s .github/aw
node --test .github/aw/test_factory_review.cjs
```

The [worker scope guide](factory/worker-scope.md) defines Tier 1 routine and
Tier 2 sensitive draft proposals, protected Tier 3 responsibilities, and the
mandatory branch-protection activation steps. Tier 2 is not permission to
change authentication or credential handling. The `factory-review` check uses
trusted main-branch workflow/code and requires fresh designated-owner approval
for sensitive factory PRs. Its dedicated App and main-only secret environment
must be configured, and its head-bound check required from that App on `main`.
Ordinary PR workflow checks with the same name must not satisfy the requirement.
The **Publish review decision** job can succeed while the required App check
fails awaiting owner approval: successful publication is not approval.
Review refreshes update the App decision; infrastructure/evaluation failures
still fail the publisher. Use the required `factory-review` check to judge
review readiness, alongside the other required CI and human review controls.
Public repositories also require an Actions event policy allowing
`pull_request_target` and `workflow_run` only for
`.github/workflows/factory-review-gate.yml`; otherwise GitHub blocks the target
event before any job starts. See the
[GitHub event policy guidance](https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target#default-policy-for-pull_request_target).

## Issue research

After the Issue Researcher workflow is merged into `main`, an admin, maintainer,
write, or triage collaborator can apply the `research` label to an issue. A
collaborator with permission to manually run workflows can instead select
**Issue Researcher** in Actions, choose `main`, and enter the issue number,
or run the following command. An existing `research` label does not
automatically trigger a run when the workflow is first merged; remove and
reapply it, or use manual dispatch.

```sh
gh workflow run research-issue.lock.yml --ref main -f issue_number=62
```

Each completed research result adds a new findings comment; earlier comments
are not replaced. Recommendations are suggestions for people, not automatic
changes to other issues. A run can fail or report incomplete without posting a
comment, for example if its issue is inaccessible. Manual input must identify
an issue, not a pull request. Non-`research` label events can appear as skipped
runs.
As with other Actions workflows, events produced by the repository's
`GITHUB_TOKEN` generally do not trigger another workflow; use a human-applied
label or manual dispatch.

The researcher requires the existing `COPILOT_GITHUB_TOKEN` Actions secret.
It reads repository material through the approved-integrity GitHub gateway,
and can fetch public documentation only from the domains in the
[research source catalog](factory/research-sources.md) and its matching
workflow network allowlist. It does not have general web search. Maintainers
must review changes to both the catalog and the allowlist. Agent access is
read-only; a separate Safe Outputs job may add one comment to the validated
issue. Network host restrictions are not a content filter: review proposed
sources and avoid sensitive issue content. Live source availability, token
access and finding quality still need to be verified after merge.

For workflow changes, compile with `gh aw compile research-issue --strict` and
run `python3 -m unittest discover -s .github/aw` with Node.js available. The
workflow source is loaded from `main`; test the merged workflow on a separate
issue or manual run.
