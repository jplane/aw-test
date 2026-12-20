"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { fixture, setup } = require("./ui_test_helpers.cjs");

const result = (data, extra = {}) => ({ data, truncated: false, ...extra });

test("refresh restores the focused resource, or falls back to the section heading", async () => {
  const snapshot = fixture();
  const { document, elements, setFetch } = await setup(snapshot);
  const links = () => elements["issue-flows"].querySelectorAll("a");
  links().find((node) => node.href.endsWith("/actions/runs/11")).focus();
  await elements.refresh.click();
  assert.equal(document.activeElement, links().find((node) => node.href.endsWith("/actions/runs/11")));

  const next = fixture();
  next.runs.data.workflow_runs = [];
  setFetch(async () => ({ ok: true, json: async () => next }));
  await elements.refresh.click();
  assert.equal(document.activeElement, elements["issue-flows-title"]);
});

test("unavailable issues retain available runs and PR check evidence", async () => {
  const snapshot = fixture();
  snapshot.issues = result(null, { error: "HTTP 403" });
  const { elements } = await setup(snapshot);
  assert.match(elements["issue-flows"].textContent, /Issue flows unknown/);
  assert.match(elements["issue-flows"].textContent, /Association unknown/);
  assert.match(elements["issue-flows"].textContent, /Factory Coding Worker - Issue #46/);
  assert.match(elements["issue-flows"].textContent, /PR #7 Test PR.*1 failed/);
  assert.equal(elements["issue-flows-count"].textContent, "Unknown");
});

test("a ninth issue retains its related runs and PRs", async () => {
  const snapshot = fixture();
  snapshot.issues.data = Array.from({ length: 9 }, (_, i) =>
    ({ number: i + 1, title: `Issue ${i + 1}`, labels: [], pull_request: false }));
  snapshot.runs.data.workflow_runs[0].display_title = "Factory Coding Worker - Issue #9";
  snapshot.pulls.data[0].issue_numbers = [9];
  snapshot.pulls.data[0].head_branch = "factory/issue-9";
  const { elements } = await setup(snapshot);
  const flows = elements["issue-flows"];
  assert.match(flows.children[8].textContent, /#9 Issue 9.*Issue #9.*PR #7/);
  assert.doesNotMatch(flows.textContent, /Unassociated activity/);
});

test("missing and truncated checks cannot imply a PR is awaiting review", async () => {
  for (const checks of [undefined, result(null, { error: "HTTP 403" }), result({ check_runs: [] }, { truncated: true })]) {
    const snapshot = fixture();
    snapshot.runs.data.workflow_runs = [];
    snapshot.pulls.data[0].draft = false;
    snapshot.checks = checks ? { 7: checks } : {};
    const { elements } = await setup(snapshot);
    assert.match(elements["issue-flows"].textContent, /Checks unknown or incomplete/);
    assert.doesNotMatch(elements["issue-flows"].textContent, /Awaiting review/);
  }
});

test("unassociated activity retains relevant non-worker runs and PR checks", async () => {
  const snapshot = fixture();
  snapshot.issues.data = [];
  snapshot.runs.data.workflow_runs = [
    { id: 21, name: "Researcher", status: "in_progress" },
    { id: 22, name: "CI", status: "completed", conclusion: "failure" },
    { id: 23, name: "CI success", status: "completed", conclusion: "success" },
  ];
  snapshot.checks["7"].data.check_runs[0].name = "backend";
  const { elements } = await setup(snapshot);
  const text = elements["issue-flows"].textContent;
  assert.match(text, /Unassociated activity/);
  assert.match(text, /Researcher/);
  assert.match(text, /CI.*failure/);
  assert.doesNotMatch(text, /CI success/);
  assert.match(text, /PR #7 Test PR.*1 failed \/ 0 pending checks: backend/);
});
