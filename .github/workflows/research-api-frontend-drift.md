---
description: Detect one concrete mismatch between the backend project API and its frontend integration.
intent: Help maintainers catch backend/frontend API contract mismatches before they cause incorrect behavior.
on:
  schedule: daily on weekdays
  skip-if-match: 'is:issue is:open author:github-actions[bot] in:title "[factory:api-contract] "'
permissions:
  contents: read
  issues: read
  copilot-requests: none
engine: copilot
model: router/economy
strict: true
timeout-minutes: 12
tools:
  bash: false
  cli-proxy: false
  edit: false
  github:
    allowed-repos: [jplane/aw-test]
    min-integrity: approved
    toolsets: [repos, issues]
    allowed: [get_file_contents, search_issues, issue_read]
network:
  allowed: []
safe-outputs:
  create-issue:
    max: 1
    title-prefix: "[factory:api-contract] "
    labels: [enhancement]
    deduplicate-by-title: true
---

# API/Frontend Contract Researcher

Compare the trusted default-branch backend project API with the frontend's API
calls, types, and handling. Start with `src/app/backend/app/projects/__init__.py`,
`src/app/backend/app/project_routes.py`, `src/app/frontend/src/api.ts`,
`src/app/frontend/src/projects/Projects.tsx`, and the corresponding tests;
read additional files only when needed to confirm a candidate. For each file,
call `get_file_contents` with `owner: jplane`, `repo: aw-test`, `ref: main`, and
its repository-relative `path`; do not fetch PR refs or use another read path.

Find at most one concrete mismatch that can cause incorrect behavior. Verify
the backend and frontend sides directly; do not infer a mismatch from naming or
style differences. Before creating an issue, call `search_issues` with `per_page: 10` for matching
open issues and issues closed in the last 90 days, scoped with
`repo:jplane/aw-test` and the candidate's behavior. Use `issue_read` with
`owner: jplane`, `repo: aw-test`, and `issue_number` to verify likely matches.

For a novel, verified finding, use the configured issue safe output and include
the exact paths and symbols on both sides, the observable impact, and a
focused test that would catch it. If a required file cannot be read, use
`report_incomplete` with the path and reason. If no mismatch is supported by
the evidence, or the finding is already tracked, use `noop` with a brief
reason. Never edit files, open pull requests, approve changes, or merge.
