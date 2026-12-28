"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { snapshot } = require("./standard_admission.cjs");
const { runHint, standardEvidence } = require("./standard_evidence.cjs");

function fixture() {
  const head = "b".repeat(40);
  const issue = { number: 7, state: "open", labels: [{ name: "factory:ready" }], title: "title", body: "body" };
  const hint = { repository: "jplane/aw-test", aw_workflow_id: "factory-coding-worker",
    run_id: "12", run_attempt: "2" };
  const pr = { number: 19, state: "open", user: { id: 42 }, body: `<!-- gh-aw-execution: ${JSON.stringify(hint)} -->`,
    changed_files: 1, base: { ref: "main", sha: "c".repeat(40), repo: { full_name: "jplane/aw-test" } },
    head: { ref: "factory/issue-7", repo: { full_name: "jplane/aw-test" }, sha: head } };
  const run = { id: 12, run_attempt: 2, path: ".github/workflows/factory-coding-worker.lock.yml",
    event: "issues", head_branch: "main", head_sha: "a".repeat(40),
    repository: { full_name: "jplane/aw-test", id: 77 },
    status: "completed", conclusion: "success", created_at: "2026-12-28T00:00:01Z" };
  const admission = { version: 2, issue: 7, run: 12, attempt: 2, snapshot: snapshot(issue), workflow_sha: run.head_sha };
  const publication = { version: 1, issue: 7, pull_request: 19, run: 12, attempt: 2, head, author_id: 42 };
  const comparison = { status: "identical", base_commit: { sha: head }, merge_base_commit: { sha: head },
    total_commits: 0, commits: [] };
  const state = { pr, issue, run, admission, publication, comparison,
    files: [{ filename: "src/app/frontend/src/projects/Projects.tsx", status: "modified" }], events: [] };
  const listFiles = Symbol("files"), listEvents = Symbol("events");
  const github = {
    rest: {
      pulls: { async get() { return { data: structuredClone(state.pr) }; }, listFiles },
      issues: { async get() { return { data: structuredClone(state.issue) }; }, listEvents },
      actions: { async getWorkflowRun() { return { data: state.run }; } },
      repos: { async compareCommits() { return { data: state.comparison }; } },
    },
    async paginate(method) { return method === listFiles ? state.files : state.events; },
  };
  const loadReceipt = async ({ kind }) => state[kind];
  return { state, args: { github, pullRequest: 19, activatedAt: "2026-12-28T00:00:00Z", botUserId: 42, loadReceipt } };
}

test("uses untrusted run hints only to retrieve and validate live evidence", async () => {
  const { args } = fixture();
  assert.deepEqual(await standardEvidence(args), { issue: 7, pullRequest: 19,
    head: "b".repeat(40), base: "c".repeat(40), run: 12 });
  assert.throws(() => runHint("no marker"));
  const marker = '<!-- gh-aw-execution: {"repository":"jplane/aw-test","aw_workflow_id":"factory-coding-worker","run_id":"12","run_attempt":"2"} -->';
  assert.throws(() => runHint(`${marker}\n${marker}`));
});

test("rejects revocation, tampered receipts and elevated changes", async () => {
  for (const mutate of [
    (s) => { s.events.push({ event: "unlabeled", label: { name: "factory:ready" }, created_at: s.run.created_at }); },
    (s) => { s.events.push({ event: "closed", created_at: "2026-12-28T00:00:02Z" }); },
    (s) => { s.publication.pull_request = 20; },
    (s) => { s.files.push({ filename: "src/app/frontend/src/App.tsx", status: "modified" }); s.pr.changed_files++; },
    (s) => { s.pr.changed_files = 2; },
    (s) => { s.issue.body = "changed"; },
  ]) {
    const f = fixture();
    mutate(f.state);
    await assert.rejects(standardEvidence(f.args));
  }
});

test("rejects a head change during evidence collection", async () => {
  const f = fixture();
  let reads = 0;
  f.args.github.rest.pulls.get = async () => {
    const pr = structuredClone(f.state.pr);
    if (++reads === 2) pr.head.sha = "d".repeat(40);
    return { data: pr };
  };
  await assert.rejects(standardEvidence(f.args), /changed during evaluation/);
});
