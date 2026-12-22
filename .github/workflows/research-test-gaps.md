---
description: Find one actionable, currently untested behavior in the default-branch application code.
intent: Help maintainers identify important application behavior that lacks a meaningful regression test.
on:
  schedule: daily on weekdays
  skip-if-match: 'is:issue is:open author:github-actions[bot] in:title "[factory:test-gap] "'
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
    title-prefix: "[factory:test-gap] "
    labels: [enhancement]
    deduplicate-by-title: true
---

# Test-gap Researcher

Inspect the repository's trusted default-branch application code and tests.
Focus on backend behavior in `src/app/backend/app/` and `src/app/backend/tests/`, and frontend
behavior in `src/app/frontend/src/` and its tests. Read only the files needed to verify
a specific candidate. For each file, call `get_file_contents` with
`owner: jplane`, `repo: aw-test`, `ref: main`, and its repository-relative
`path`; do not fetch PR refs or use another read path.

Find at most one important behavior that is not meaningfully exercised by an
existing test. A test gap is not by itself a product bug: explain the
consequence the missing regression test would protect against. Do not claim a
coverage percentage or that a test fails; this workflow does not run the test
suites.

Before creating an issue, call `search_issues` with `per_page: 10` for matching
open issues and issues closed in the last 90 days, scoped with
`repo:jplane/aw-test` and the candidate's behavior. Use `issue_read` with
`owner: jplane`, `repo: aw-test`, and `issue_number` to verify likely matches.
Create one issue only for a novel, concrete finding. Include exact file paths
and symbols for the behavior and its tests, why it matters, and the smallest
focused test that would cover it. Use the configured issue safe output.

If a required source or test file cannot be read, use `report_incomplete` with
the path and reason. If no important gap is supported by the evidence, or the
finding is already tracked, use `noop` with a brief reason. Never edit files,
open pull requests, approve changes, or merge.
