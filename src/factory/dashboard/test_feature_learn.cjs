"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { fixture, setup } = require("./ui_test_helpers.cjs");

test("Learn shows incomplete history and does not infer that collection ran", async () => {
  const { elements, stages, setFetch } = await setup(fixture());
  setFetch(async () => ({ ok: true, json: async () => ({
    checked_at: "2026-01-01T00:00:00Z", incomplete: true,
    issues: [{ number: 12, title: "Repeated failure", state: "open",
      labels: ["learn:factory"], last_evidence_at: null, evidence_complete: false }],
    runs: [{ id: 5, status: "completed", conclusion: "success", created_at: "2026-01-01T00:00:00Z" }],
  }) }));
  await stages[7].click();
  assert.match(elements["issue-flows"].textContent, /history or evidence is incomplete/);
  assert.match(elements["issue-flows"].textContent, /run status alone does not confirm collection/);
  assert.match(elements["issue-flows"].textContent, /Collection execution is unknown/);
  assert.match(elements["issue-flows"].textContent, /Repeated failure.*Last recorded evidence: unknown/);
});

test("Learn distinguishes executed, stale, and failed collection from source completeness", async () => {
  const { elements, stages, setFetch } = await setup(fixture());
  let collection = { state: "executed", completed_at: new Date().toISOString() };
  setFetch(async () => ({ ok: true, json: async () => ({
    checked_at: new Date().toISOString(), incomplete: false, issues: [], runs: [],
    collection,
  }) }));
  await stages[7].click();
  assert.match(elements["issue-flows"].textContent, /Collection executed.*source completeness unknown/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /stale or unknown/);
  collection = { state: "executed", completed_at: "2020-01-01T00:00:00Z" };
  await stages[7].click();
  assert.match(elements["issue-flows"].textContent, /Collection executed.*stale or unknown/);
  collection = { state: "failed" };
  await stages[7].click();
  assert.match(elements["issue-flows"].textContent, /Collection failed/);
});

test("switching from Learn to journeys cancels pending data and permits a fresh request", async () => {
  const { elements, stages, setFetch } = await setup(fixture());
  let finish;
  setFetch(() => new Promise((resolve) => { finish = resolve; }));
  const pending = stages[7].click();
  assert.equal(stages[7].getAttribute("aria-pressed"), "true");
  assert.equal(elements["journeys-view"].getAttribute("aria-pressed"), "false");
  assert.equal(elements["worker-timeline"].hidden, true);
  elements["journeys-view"].click();
  assert.equal(stages[7].getAttribute("aria-pressed"), "false");
  assert.equal(elements["journeys-view"].getAttribute("aria-pressed"), "true");
  finish({ ok: true, json: async () => ({ issues: [{ title: "stale" }] }) });
  await pending;
  setFetch(async () => ({ ok: true, json: async () => ({
    checked_at: new Date().toISOString(), issues: [], runs: [],
  }) }));
  await stages[7].click();
  assert.match(elements["issue-flows"].textContent, /No Learn findings/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /stale/);
});
