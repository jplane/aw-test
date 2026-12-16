# Enterprise Projects: a sample project management app

Sign in with Microsoft Entra ID to create, view, edit, and delete your own
projects. The React frontend calls a FastAPI API backed by PostgreSQL. The app
uses a single Entra tenant, but users cannot see one another's projects.

[Development guide](docs/DEVELOPMENT.md) · [Software factory roadmap](docs/factory/ROADMAP.md)

## The agentic software factory today

Adapted from [Addy Osmani's software factory loop](https://addyosmani.com/assets/images/software-factories/agentic-software-factory.svg).
This repo is at **Stage 2: observe and report**. Agents can surface work and
comment on changes; maintainers still decide what to build and merge.
Dashed arrows show the production feedback loop that isn't in place yet.

```mermaid
flowchart TD
    Intent["Intent · manual<br/>Maintainers set goals and scope"]
    Signals["Signals · manual and agent-assisted<br/>People report bugs and requests;<br/>weekday GH-AW researchers look for test gaps and API/frontend drift"]
    Queue["Queue · manual triage<br/>GitHub Issues, including researcher findings;<br/>maintainers prioritize and select work"]
    Harness["Build harness · manual and agent-assisted<br/>People initiate changes and open PRs;<br/>a GH-AW worker is defined to open draft PRs for factory:ready issues;<br/>no fix-up workflow"]
    Checks["Automated checks · required<br/>Backend and frontend CI: lint, tests, coverage,<br/>migration checks, type checks, and build;<br/>no dedicated security scan workflow"]
    Review["Review and merge · human decision<br/>GH-AW comments when a same-repo draft is marked ready;<br/>no required approval or automated merge"]
    Deploy["Deploy · not implemented<br/>Changes merge to main; no production rollout"]
    Monitor["Monitor · not implemented<br/>No production telemetry or incident routing"]

    Intent --> Queue
    Signals --> Queue
    Queue --> Harness --> Checks --> Review
    Review -->|Revise| Harness
    Review -.-> Deploy
    Deploy -.-> Monitor
    Monitor -.-> Signals
```
