"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { fixture, setup } = require("./ui_test_helpers.cjs");

test("renders actual statuses and safely displays issue text", async () => {
  const { elements, stages } = await setup();
  assert.match(elements.workflows.textContent, /disabled manually/);
  assert.match(elements.attention.textContent, /waiting/);
  assert.match(elements.running.textContent, /waiting/);
  assert.match(elements.attention.textContent, /1 failed/);
  assert.match(elements.attention.textContent, /<unsafe>/);
  assert.match(elements.notice.textContent, /without a token/);
  stages[2].click();
  assert.match(elements["stage-detail"].textContent, /activation variable: unknown/);
  const firstWorkflow = elements.workflows.children[0];
  const button = firstWorkflow.children[0];
  button.click();
  assert.equal(firstWorkflow.children[1].hidden, false);
  assert.match(firstWorkflow.children[1].textContent, /25 4/);
});

test("shows incomplete and stale results rather than healthy status", async () => {
  const snapshot = fixture();
  snapshot.runs = { data: null, error: "HTTP 403" };
  const { elements, setFetch } = await setup(snapshot);
  assert.match(elements.notice.textContent, /Incomplete data: runs/);
  assert.match(elements.attention.textContent, /may be missing/);
  setFetch(async () => { throw new Error("offline"); });
  await elements.refresh.click();
  assert.match(elements.notice.textContent, /Displayed data is stale/);
});

test("refresh preserves expanded workflows and the focused workflow control", async () => {
  const { document, elements, intervals } = await setup();
  const first = elements.workflows.children[0];
  first.children[0].click();
  first.children[0].focus();
  elements.interval.value = "10";
  elements.interval.events.change();
  await intervals[0].fn();

  const updated = elements.workflows.children[0];
  assert.equal(updated.children[1].hidden, false);
  assert.equal(updated.children[0].attributes["aria-expanded"], "true");
  assert.equal(document.activeElement, updated.children[0]);

  const workflowLink = updated.children[1].children.at(-1).children[0];
  workflowLink.focus();
  await intervals[0].fn();
  const refreshed = elements.workflows.children[0];
  assert.equal(document.activeElement, refreshed.children[1].children.at(-1).children[0]);
  assert.equal(refreshed.children[1].hidden, false);
});

test("refresh does not steal focus and falls back when a focused run link changes", async () => {
  const snapshot = fixture();
  const { document, elements, setFetch } = await setup(snapshot);
  const card = elements.workflows.children[0];
  card.children[0].click();
  const runLink = card.children[1].children.at(-1).children[2];
  runLink.focus();
  const next = fixture();
  next.runs.data.workflow_runs[0].id = 12;
  setFetch(async () => ({ ok: true, json: async () => next }));
  await elements.refresh.click();
  assert.equal(document.activeElement, elements.workflows.children[0].children[0]);

  elements.refresh.focus();
  await elements.refresh.click();
  assert.equal(document.activeElement, elements.refresh);
});
