# Enterprise Projects

A FastAPI and PostgreSQL API with a separate React frontend. Microsoft Entra ID
signs users in to the single-tenant SPA; projects belong to individual users,
not the entire tenant. Both apps run locally without a GitHub remote.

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
4. Copy `backend/.env.example` to `backend/.env` and set `ENTRA_TENANT_ID` and
   `ENTRA_API_CLIENT_ID` from the API registration. Copy `frontend/.env.example`
   to `frontend/.env`; set `VITE_ENTRA_TENANT_ID` to the same tenant ID,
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
cd backend
uv sync --locked
uv run --locked alembic upgrade head
uv run --locked uvicorn app.main:create_app --factory --reload
```

In another terminal:

```sh
cd frontend
npm ci
npm run dev
```

Open `http://localhost:5173`, sign in, and create, edit, and delete a project.
If you have a second tenant user with access to the SPA, sign in as that user
to confirm the first user's projects aren't visible. The API docs are at
`http://localhost:8000/docs`; `/health/live` and `/health/ready` are public,
while `/api/v1/me` and `/api/v1/projects` require an API access token.
For a PostgreSQL port conflict, copy the root `.env.example` to `.env`, change
`POSTGRES_PORT`, and update `DATABASE_URL` to match. The Compose credentials are for local
development only. `docker compose down` stops the database and keeps its data.

## Validation and CI

Backend, from `backend/`:

```sh
uv run --locked ruff check
uv run --locked ruff format --check
uv run --locked alembic check
TEST_DATABASE_URL='postgresql+psycopg://enterprise:local-dev-only@127.0.0.1:5432/enterprise' \
  uv run --locked pytest --cov
```

Point `TEST_DATABASE_URL` only at a disposable PostgreSQL database migrated to
`head`. Without it, only the PostgreSQL lifecycle test is skipped. `--cov`
enforces the backend coverage floor (80%, lines and branches) configured in
`pyproject.toml`; omit it for quick runs of individual tests.

Frontend, from `frontend/`:

```sh
npm run lint
npm run typecheck
npm run test:coverage
npm run build
```

`npm run test:coverage` enforces the frontend floors in `vite.config.ts`
(75% lines and statements, 65% branches, 55% functions; `src/main.tsx` is
excluded). `npm test` runs the tests without coverage. CI enforces both floors.

Separate GitHub Actions workflows run on pushes to `main` and on pull requests. The backend
workflow provisions its own PostgreSQL service; neither workflow needs Entra
credentials or deploys anything.
