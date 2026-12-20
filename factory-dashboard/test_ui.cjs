"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { fixture, setup } = require("./ui_test_helpers.cjs");

test("renders actual statuses", async () => {
  const { elements, stages } = await setup();
  assert.match(elements["issue-flows"].textContent, /#46 <unsafe>/);
  assert.match(elements["issue-flows"].textContent, /Worker running/);
  assert.match(elements["issue-flows"].textContent, /PR #7 Test PR/);
  assert.match(elements.notice.textContent, /without a token/);
  stages[2].click();
  assert.match(elements["stage-detail"].textContent, /activation variable: unknown/);
});

test("shows incomplete and stale results rather than healthy status", async () => {
  const snapshot = fixture();
  snapshot.runs = { data: null, error: "HTTP 403" };
  const { elements, setFetch } = await setup(snapshot);
  assert.match(elements.notice.textContent, /Incomplete data: runs/);
  assert.match(elements["issue-flows"].textContent, /Worker running|Awaiting worker|Checks failing|Draft PR opened/);
  setFetch(async () => { throw new Error("offline"); });
  await elements.refresh.click();
  assert.match(elements.notice.textContent, /Displayed data is stale/);
});

test("refresh preserves issue flow and unassociated activity", async () => {
  const snapshot = fixture();
  const { document, elements, setFetch } = await setup(snapshot);
  elements.refresh.focus();
  await elements.refresh.click();
  assert.equal(document.activeElement, elements.refresh);

  const next = fixture();
  next.runs.data.workflow_runs[0].display_title = "Factory Coding Worker - Issue #99";
  setFetch(async () => ({ ok: true, json: async () => next }));
  await elements.refresh.click();
  assert.match(elements["issue-flows"].textContent, /#46 <unsafe>/);
  assert.match(elements["issue-flows"].textContent, /Unassociated activity/);
});
