# GitHub-based Software Factories Demo

<!-- Temporary code-owner enforcement probe; do not merge. -->
<!-- Temporary required-approval negative control. -->

Enterprise-Projects is a sample project-management app: a React frontend and
FastAPI/PostgreSQL backend. Microsoft Entra ID provides single-tenant sign-in;
users see only their own projects. An unauthenticated local mode is available
for isolated development.

The accompanying software factory uses GitHub Actions and GitHub Agentic
Workflows (GH-AW) to research issues, propose bounded draft changes, collect
review and test evidence, and publish releases. Maintainers control scope and
merge decisions. Azure hosts the app, a read-only factory dashboard, a signed
review-event relay, and native Azure Monitor observability.

The [factory dashboard](src/factory/dashboard/README.md) opens in **Flow**.
Pick an issue to investigate its checks in [Focus](docs/images/factory-dashboard-focus.png)
or find stalled work in [Age](docs/images/factory-dashboard-age.png).

![Flow view with five issue lanes, attention, AI usage, service health, Azure links and Learn findings. Synthetic data.](docs/images/factory-dashboard.png)

## Quickstart

With Docker Compose, Python 3.13, uv and Node 22 installed, start an **isolated**
local app without Entra credentials:

```sh
cp src/app/backend/.env.example src/app/backend/.env
cp src/app/frontend/.env.example src/app/frontend/.env
# Set AUTH_MODE=local in src/app/backend/.env and VITE_AUTH_MODE=local
# in src/app/frontend/.env.
docker compose up -d --wait db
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

Open <http://localhost:5173>. Local mode disables authentication; use only
disposable or non-sensitive data on an isolated machine. For Entra setup,
package feeds, tests and troubleshooting, see the [development guide](docs/DEVELOPMENT.md).

## Factory architecture

Maintainers triage issues and mark eligible work `factory:ready`; the worker
proposes a draft PR. CI, review gates and human decisions govern merging.
Immutable GHCR releases deploy the app and factory components independently.
The read-only dashboard combines GitHub work, verified component releases
and Azure Monitor metrics. The optional [lineage collector](docs/AZURE.md#factory-lineage-cutover)
links issues to deployments from activation onward. The relay
accepts signed review events and dispatches a fixed review gate. Learn can
turn observed patterns into human-triaged findings, subject to its gates.
Automation settings and missing data must not be mistaken for successful runs.

[Factory roadmap](docs/factory/ROADMAP.md) ·
[Dashboard and preview](src/factory/dashboard/README.md) ·
[Azure deployment and operations](docs/AZURE.md) ·
[Evolution diary](docs/agentic-evolution-diary.md)
