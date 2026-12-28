"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { admittedWorker, snapshot } = require("./standard_admission.cjs");

function fixture() {
  const head = "b".repeat(40);
  const issue = { number: 7, state: "open", labels: [{ name: "factory:ready" }], title: "title", body: "body" };
  return {
    activatedAt: "2026-12-28T00:00:00Z", botUserId: 42, issue,
    run: { id: 12, run_attempt: 2, path: ".github/workflows/factory-coding-worker.lock.yml",
      event: "issues", head_branch: "main", head_sha: "a".repeat(40), repository: { full_name: "jplane/aw-test" },
      status: "completed", conclusion: "success", created_at: "2026-12-28T00:00:01Z" },
    admission: { version: 2, issue: 7, run: 12, attempt: 2,
      snapshot: snapshot(issue), workflow_sha: "a".repeat(40) },
    publication: { version: 1, issue: 7, pull_request: 19, run: 12, attempt: 2, head, author_id: 42 },
    pr: { number: 19, state: "open", user: { id: 42 },
      base: { ref: "main", repo: { full_name: "jplane/aw-test" } },
      head: { ref: "factory/issue-7", repo: { full_name: "jplane/aw-test" }, sha: head } },
    comparison: { status: "identical", base_commit: { sha: head }, merge_base_commit: { sha: head },
      total_commits: 0, commits: [] },
  };
}

test("accepts only the original published head with trusted matching evidence", () => {
  assert.equal(admittedWorker(fixture()), true);
  const f = fixture();
  f.pr.head.sha = "c".repeat(40);
  f.comparison.status = "ahead";
  f.comparison.total_commits = 1;
  f.comparison.commits = [{ sha: f.pr.head.sha }];
  assert.equal(admittedWorker(f), false);
});

test("rejects stale, mismatched and revoked provenance", () => {
  for (const mutate of [
    (f) => { f.activatedAt = "2026-12-28T00:00:02Z"; },
    (f) => { f.activatedAt = f.run.created_at; },
    (f) => { f.run.event = "workflow_dispatch"; },
    (f) => { f.run.conclusion = "failure"; },
    (f) => { f.run.head_sha = "c".repeat(40); },
    (f) => { f.admission.attempt = 1; },
    (f) => { f.publication.pull_request = 20; },
    (f) => { f.issue.body = "changed"; },
    (f) => { f.issue.state = "closed"; },
    (f) => { f.issue.labels = []; },
    (f) => { f.pr.user.id = 99; },
    (f) => { f.pr.head.repo.full_name = "someone/aw-test"; },
    (f) => { f.pr.head.ref = "factory/issue-8"; },
    (f) => { f.comparison.merge_base_commit.sha = "c".repeat(40); },
    (f) => { f.comparison.total_commits = 1; },
    (f) => { f.pr.head.sha = "c".repeat(40); },
  ]) {
    const f = fixture();
    mutate(f);
    assert.equal(admittedWorker(f), false);
  }
});
