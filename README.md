# Enterprise Projects: a sample project management app

Sign in with Microsoft Entra ID to create, view, edit, and delete your own
projects. The React frontend calls a FastAPI API backed by PostgreSQL. The app
uses a single Entra tenant, but users cannot see one another's projects.
For isolated development, an explicit local mode disables authentication and
uses one fixed development identity.

[Development guide](docs/DEVELOPMENT.md) · [Azure deployment and operations](docs/AZURE.md)
· [Software factory roadmap](docs/factory/ROADMAP.md)
· [Factory dashboard](src/factory/dashboard/README.md)

The Azure POC is deployed and accepted, including application/database behavior,
hosted Observe and genuine signed review transport through the existing webhook.
Local app/PostgreSQL development and a loopback dashboard preview remain
supported; local telemetry stores, SQLite relay and tunnels are retired.
Automatic rollout and periodic smoke remain disabled until this cleanup reaches
reviewed `main`, its affected cloud components are deployed and smoke passes.

## The agentic software factory today

Adapted from [Addy Osmani's software factory loop](https://addyosmani.com/assets/images/software-factories/agentic-software-factory.svg).
This repo is at **Stage 4: review-only rollout**. A GH-AW worker can propose
bounded changes from approved issues, and Copilot reviews pull requests to
`main`; maintainers still decide whether and when to merge.
Dashed arrows show the production feedback loop that isn't in place yet.

```mermaid
flowchart TD
    Intent["Intent · manual<br/>Maintainers set goals and scope"]
    Signals["Signals · manual and agent-assisted<br/>People report bugs and requests;<br/>GH-AW research is manually dispatched"]
    Queue["Queue · manual triage<br/>GitHub Issues, including researcher findings;<br/>maintainers prioritize and select work"]
    Harness["Build harness · manual and agent-assisted<br/>People initiate changes and open PRs;<br/>a GH-AW worker opens draft PRs for factory:ready issues;<br/>no fix-up workflow"]
    Checks["Automated checks · required<br/>Backend and frontend CI: lint, tests, coverage,<br/>migration checks, type checks, and build;<br/>no dedicated security scan workflow"]
    Review["Review and merge · human merge decision<br/>Active Copilot review ruleset requests reviews for drafts and new pushes;<br/>GH-AW comment-only reviewer retired;<br/>CI required; zero required approvals; no auto-merge"]
    Deploy["Deploy · Azure POC accepted<br/>CI-gated GHCR release with immutable receipts;<br/>independent component rollout and recovery;<br/>automation activation follows reviewed cleanup"]
    Monitor["Monitor · Azure Observe<br/>Native application metrics, traces and correlated logs;<br/>signed review webhook cut over;<br/>Learn implementation pending reviewed activation"]

    Intent --> Queue
    Signals --> Queue
    Queue --> Harness --> Checks --> Review
    Review -->|Revise| Harness
    Review --> Deploy
    Deploy --> Monitor
    Monitor -.-> Signals
```
