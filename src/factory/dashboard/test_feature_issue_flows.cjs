"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { fixture, setup } = require("./ui_test_helpers.cjs");

const result = (data, extra = {}) => ({ data, truncated: false, ...extra });

test("Build is the initial stage and Find exposes contextual issue details", async () => {
  const snapshot = fixture();
  snapshot.runs.data.workflow_runs[0].name = "Factory Coding Worker - Issue #46";
  snapshot.runs.data.workflow_runs[0].status = "completed";
  snapshot.runs.data.workflow_runs[0].conclusion = "failure";
  snapshot.runs.data.workflow_runs.push({
    id: 12, workflow_id: 1, name: "Factory Coding Worker - Issue #46",
    display_title: "Factory Coding Worker - Issue #46", status: "in_progress",
  });
  const { elements, stages } = await setup(snapshot);
  assert.equal(elements["factory-delivery"].hidden, false);
  assert.equal(stages[2].getAttribute("aria-pressed"), "true");
  assert.match(elements["issue-flows"].textContent, /No active Factory Coding Worker runs/);
  assert.match(elements["attention-summary"].textContent, /Factory Coding Worker - Issue #46/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /in_progress/);
  stages[0].click();
  assert.match(elements["issue-flows"].textContent, /#46 <unsafe>.*Issue #46 context/);
  assert.equal(stages[2].getAttribute("aria-pressed"), "false");
});

test("unidentified worker runs are omitted when workflow data is unavailable", async () => {
  const snapshot = fixture();
  snapshot.workflows = result(null, { error: "HTTP 403" });
  snapshot.runs.data.workflow_runs[0].name = "Factory Coding Worker - Issue #46";
  const { elements, stages } = await setup(snapshot);
  stages[2].click();
  assert.match(elements["issue-flows"].textContent, /Workflow identity could not be loaded/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /Factory Coding Worker - Issue #46/);
});

test("Triage and Build omit redundant issue context while Find retains it", async () => {
  const { elements, stages } = await setup();
  stages[1].click();
  assert.match(elements["issue-flows"].textContent, /#46 <unsafe>/);
  assert.equal(elements["issue-flows"].querySelectorAll("details").length, 0);
  stages[2].click();
  assert.match(elements["issue-flows"].textContent, /Factory Coding Worker - Issue #46/);
  assert.equal(elements["issue-flows"].querySelectorAll("details").length, 0);
  stages[0].click();
  assert.match(elements["issue-flows"].textContent, /Issue #46 context/);
});

test("draft PRs appear in Review without being marked ready for approval", async () => {
  const snapshot = fixture();
  snapshot.checks = {};
  const { elements, stages } = await setup(snapshot);
  stages[4].click();
  assert.match(elements["issue-flows"].textContent, /PR #7 Test PRDraft/);
  assert.match(elements["issue-flows"].textContent, /checks could not be loaded/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /PR #7 Test PRReady for approval/);
  assert.equal(elements["map-review"].textContent, "1 PR shown");
  stages[3].click();
  assert.match(elements["issue-flows"].textContent, /PR #7 Test PRDraft/);
});

test("selected detail remains visible across refresh", async () => {
  const snapshot = fixture();
  const { elements, stages, setFetch } = await setup(snapshot);
  assert.equal(elements["factory-delivery"].hidden, false);
  stages[0].click();
  assert.equal(elements["factory-delivery"].hidden, false);

  const next = fixture();
  next.issues.data[0].title = "Updated issue";
  setFetch(async () => ({ ok: true, json: async () => next }));
  await elements.refresh.click();
  assert.match(elements["issue-flows"].textContent, /Updated issue/);
});

test("unavailable issue data is shown in Find; PR data remains in Verify", async () => {
  const snapshot = fixture();
  snapshot.issues = result(null, { error: "HTTP 403" });
  const { elements, stages } = await setup(snapshot);
  stages[0].click();
  assert.match(elements["issue-flows"].textContent, /Issue list could not be loaded/);
  stages[3].click();
  assert.match(elements["issue-flows"].textContent, /PR #7 Test PR.*1 failed/);
});

test("missing and truncated checks cannot imply a PR is awaiting review", async () => {
  for (const checks of [undefined, result(null, { error: "HTTP 403" }), result({ check_runs: [] }, { truncated: true })]) {
    const snapshot = fixture();
    snapshot.runs.data.workflow_runs = [];
    snapshot.pulls.data[0].draft = false;
    snapshot.checks = checks ? { 7: checks } : {};
    const { elements, stages } = await setup(snapshot);
    stages[3].click();
    assert.match(elements["issue-flows"].textContent, /PR #7 Test PR/);
    stages[4].click();
    assert.doesNotMatch(elements["issue-flows"].textContent, /PR #7 Test PR/);
  }
});

test("empty or unsuccessful check sets stay in Verify", async () => {
  const checkSets = [
    [],
    [{ status: "completed", conclusion: "cancelled" }],
    [{ status: "completed", conclusion: "stale" }],
    [{ status: "completed", conclusion: "startup_failure" }],
  ];
  for (const check_runs of checkSets) {
    const snapshot = fixture();
    snapshot.pulls.data[0].draft = false;
    snapshot.checks = { 7: result({ check_runs }) };
    const { elements, stages } = await setup(snapshot);
    stages[4].click();
    assert.doesNotMatch(elements["issue-flows"].textContent, /PR #7 Test PR/);
    stages[3].click();
    assert.match(elements["issue-flows"].textContent, /PR #7 Test PR/);
  }
});

test("owner-approval requirement is reviewable; a failed review gate is not", async () => {
  const snapshot = fixture();
  snapshot.pulls.data[0].draft = false;
  snapshot.checks = { 7: result({ check_runs: [
    { name: "CI", status: "completed", conclusion: "success" },
    {
      name: "factory-review",
      status: "completed",
      conclusion: "failure",
      review_outcome: "approval_required",
    },
  ] }) };
  const { elements, stages } = await setup(snapshot);
  stages[4].click();
  assert.match(elements["issue-flows"].textContent, /PR #7 Test PR/);
  assert.match(elements["issue-flows"].textContent, /Owner approval required/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /1 failed/);

  snapshot.checks[7].data.check_runs[1].review_outcome = "evaluation_error";
  stages[3].click();
  assert.match(elements["issue-flows"].textContent, /PR #7 Test PR/);
  stages[4].click();
  assert.doesNotMatch(elements["issue-flows"].textContent, /PR #7 Test PR/);
});

test("workflow runs are mapped to stages; skipped and unmapped runs stay hidden", async () => {
  const snapshot = fixture();
  snapshot.issues.data = [];
  snapshot.workflows.data.workflows.push({
    id: 4, name: "Factory Review Gate",
    path: ".github/workflows/factory-review-gate.yml", state: "active",
  }, {
    id: 99, name: "Unmapped workflow",
    path: ".github/workflows/unmapped.yml", state: "active",
  });
  snapshot.runs.data.workflow_runs = [
    { id: 21, workflow_id: 1, name: "Researcher", status: "in_progress" },
    { id: 22, workflow_id: 2, name: "Worker failure", status: "completed", conclusion: "failure" },
    { id: 23, workflow_id: 3, name: "Dashboard CI failure", status: "completed", conclusion: "failure" },
    { id: 24, workflow_id: 3, name: "Dashboard CI success", status: "completed", conclusion: "success" },
    { id: 25, workflow_id: 4, name: "Review gate failure", status: "completed", conclusion: "failure" },
    { id: 26, workflow_id: 99, name: "Unmapped failure", status: "completed", conclusion: "failure" },
    { id: 27, workflow_id: 3, name: "Skipped review", status: "completed", conclusion: "skipped" },
  ];
  snapshot.checks["7"].data.check_runs[0].name = "backend";
  const { elements, stages } = await setup(snapshot);
  assert.doesNotMatch(elements["issue-flows"].textContent,
    /Unassociated activity|Skipped review|Unmapped failure/);

  stages[0].click();
  assert.match(elements["issue-flows"].textContent, /Researcher/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /Worker failure|Dashboard CI failure/);

  stages[1].click();
  assert.doesNotMatch(elements["issue-flows"].textContent, /Workflow runs|Researcher|Worker failure/);

  stages[2].click();
  assert.doesNotMatch(elements["issue-flows"].textContent, /Worker failure/);
  assert.match(elements["attention-summary"].textContent, /Worker failure/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /Researcher|Review assistant failure/);

  stages[3].click();
  assert.doesNotMatch(elements["issue-flows"].textContent, /Dashboard CI failure|Dashboard CI success/);
  assert.match(elements["issue-flows"].textContent, /PR #7 Test PR.*1 failed \/ 0 pending checks: backend/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /Skipped review|Unmapped failure|Worker failure/);

  stages[4].click();
  assert.doesNotMatch(elements["issue-flows"].textContent, /Review gate failure/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /Skipped review|Unmapped failure|Dashboard CI failure/);
});
