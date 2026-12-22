"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { fixture, setup } = require("./ui_test_helpers.cjs");

const ok = (data) => ({ data, checked_at: "2026-01-01T00:00:00Z", truncated: false });

function snapshotWithChecks(checkRuns, extra = {}) {
  const snapshot = fixture();
  snapshot.checks = { 7: { ...ok({ check_runs: checkRuns }), ...extra } };
  return snapshot;
}

async function prDetail(snapshot) {
  const { elements, stages } = await setup(snapshot);
  stages[3].click();
  const item = elements["issue-flows"].children[0].children[0].children[1];
  return { title: item.children[0].textContent, detail: item.children[1].textContent };
}

test("failed check names are listed beside the failed and pending counts", async () => {
  const snapshot = snapshotWithChecks([
    { name: "backend", status: "completed", conclusion: "failure" },
    { name: "frontend", status: "completed", conclusion: "timed_out" },
    { name: "policy", status: "completed", conclusion: "action_required" },
    { name: "dashboard", status: "completed", conclusion: "success" },
    { name: "docs", status: "completed", conclusion: "skipped" },
    { name: "cleanup", status: "completed", conclusion: "cancelled" },
    { name: "lint", status: "in_progress", conclusion: null },
  ]);
  const { detail } = await prDetail(snapshot);
  assert.match(detail, /3 failed \/ 1 pending checks: backend, frontend, policy/);
  assert.doesNotMatch(detail, /dashboard|docs|cleanup|lint/);
});

test("missing and blank failed check names do not produce undefined or blank entries", async () => {
  const snapshot = snapshotWithChecks([
    { status: "completed", conclusion: "failure" },
    { name: "", status: "completed", conclusion: "failure" },
    { name: "   ", status: "completed", conclusion: "failure" },
    { name: "tests", status: "completed", conclusion: "failure" },
  ]);
  const { detail } = await prDetail(snapshot);
  assert.match(detail, /4 failed \/ 0 pending checks: tests \(check runs only\) · PR head: unknown$/);
  assert.doesNotMatch(detail, /undefined|: ,|, ,/);
});

test("failed checks without usable names keep the counts and omit the name list", async () => {
  const snapshot = snapshotWithChecks([{ status: "completed", conclusion: "failure" }]);
  const { detail } = await prDetail(snapshot);
  assert.match(detail, /1 failed \/ 0 pending checks \(check runs only\) · PR head: unknown$/);
});

test("truncated and unknown check evidence is not presented as complete", async () => {
  const truncated = snapshotWithChecks([{ name: "backend", status: "completed", conclusion: "failure" }], { truncated: true });
  assert.match((await prDetail(truncated)).detail, /backend.*check list incomplete/);

  const unknown = fixture();
  unknown.checks = { 7: { data: null, checked_at: "2026-01-01T00:00:00Z", error: "unavailable" } };
  const { detail } = await prDetail(unknown);
  assert.match(detail, /checks unknown/);
  assert.doesNotMatch(detail, /failed/);
});

test("check names render as literal text, not markup", async () => {
  const name = "<img src=x onerror=alert(1)>";
  const snapshot = snapshotWithChecks([{ name, status: "completed", conclusion: "failure" }]);
  const { elements, stages } = await setup(snapshot);
  stages[3].click();
  const detailNode = elements["issue-flows"].children[0].children[0].children[1].children[1];
  assert.equal(detailNode.children.length, 0);
  assert.match(detailNode.textContent, new RegExp(`: ${name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")} \\(check runs only\\) · PR head: unknown$`));
});
