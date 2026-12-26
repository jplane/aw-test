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
  await stages[6].click();
  assert.match(elements["issue-flows"].textContent, /finding evidence could not be loaded/);
  assert.match(elements["issue-flows"].textContent, /run status alone does not confirm collection/i);
  assert.match(elements["issue-flows"].textContent, /Collection execution could not be determined/);
  assert.match(elements["issue-flows"].textContent, /Repeated failure.*Last recorded evidence: not recorded/);
});

test("Learn distinguishes executed, stale, and failed collection from source completeness", async () => {
  const { elements, stages, setFetch } = await setup(fixture());
  let collection = { state: "executed", completed_at: new Date().toISOString() };
  setFetch(async () => ({ ok: true, json: async () => ({
    checked_at: new Date().toISOString(), incomplete: false, issues: [], runs: [],
    collection,
  }) }));
  await stages[6].click();
  assert.match(elements["issue-flows"].textContent, /Collection executed/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /stale or unknown/);
  collection = { state: "executed", completed_at: "2020-01-01T00:00:00Z" };
  await stages[6].click();
  assert.match(elements["issue-flows"].textContent, /Collection executed.*older than 12 hours/);
  collection = { state: "failed" };
  await stages[6].click();
  assert.match(elements["issue-flows"].textContent, /Collection failed/);
});

test("Learn shows active reruns beyond the newest completed run", async () => {
  const { elements, stages, setFetch } = await setup(fixture());
  setFetch(async () => ({ ok: true, json: async () => ({
    checked_at: new Date().toISOString(), issues: [], incomplete: false,
    runs: [
      { id: 26, status: "completed", conclusion: "success" },
      { id: 25, run_attempt: 2, status: "in_progress" },
      { id: 24, run_attempt: 1, status: "waiting" },
      { id: 23, run_attempt: null, status: "queued" },
    ],
    worker_job: { run_id: 26, attempt: 1, jobs: [{ name: "completed run", status: "completed" }] },
    worker_jobs: { runs: [
      { run_id: 25, attempt: 2, jobs: [{ name: "collect", status: "in_progress" }] },
      { run_id: 24, attempt: 1, error: "Job read budget exhausted." },
      { run_id: 23, attempt: null, error: "Run attempt was not provided." },
    ] },
    collection: { state: "executed", completed_at: new Date().toISOString() },
  }) }));
  await stages[6].click();
  const links = [...elements["issue-flows"].querySelectorAll("a")].map((node) => node.href);
  assert.ok(links.some((href) => href.endsWith("/actions/runs/25")));
  assert.ok(links.some((href) => href.endsWith("/actions/runs/24")));
  assert.match(elements["issue-flows"].textContent, /collect: in progress/);
  assert.match(elements["issue-flows"].textContent, /Job read budget exhausted/);
  assert.match(elements["issue-flows"].textContent, /Run attempt was not provided/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /completed run/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /No active learner runs/);
  assert.match(elements["issue-flows"].textContent, /Collection executed/);
});

test("switching from Learn to Build cancels pending data and permits a fresh request", async () => {
  const { elements, stages, setFetch } = await setup(fixture());
  let finish;
  setFetch(() => new Promise((resolve) => { finish = resolve; }));
  const pending = stages[6].click();
  assert.equal(stages[6].getAttribute("aria-pressed"), "true");
  stages[2].click();
  assert.equal(stages[6].getAttribute("aria-pressed"), "false");
  assert.equal(stages[2].getAttribute("aria-pressed"), "true");
  finish({ ok: true, json: async () => ({ issues: [{ title: "stale" }] }) });
  await pending;
  setFetch(async () => ({ ok: true, json: async () => ({
    checked_at: new Date().toISOString(), issues: [], runs: [],
  }) }));
  await stages[6].click();
  assert.match(elements["issue-flows"].textContent, /No Learn findings/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /stale/);
});
