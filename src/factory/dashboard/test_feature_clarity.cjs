"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { fixture, setup } = require("./ui_test_helpers.cjs");

test("attention shows observed zero and identifies bounded sources", async () => {
  const snapshot = fixture();
  snapshot.checks[7].data.check_runs = [{ status: "completed", conclusion: "success" }];
  snapshot.runs.truncated = true;
  const { elements } = await setup(snapshot);
  assert.equal(elements["attention-count"].textContent, "· 0 observed");
  assert.match(elements["attention-summary"].textContent, /runs: first page loaded/);
});

test("stage runs omit completed runs and provide no older-run button", async () => {
  const snapshot = fixture();
  snapshot.runs.data.workflow_runs.push({
    id: 33, workflow_id: 2, status: "completed", conclusion: "failure", name: "Finished",
  });
  snapshot.runs.truncated = true;
  const { elements } = await setup(snapshot);
  assert.doesNotMatch(elements["issue-flows"].textContent, /Finished/);
  assert.match(elements["attention-summary"].textContent, /Finished/);
  assert.equal([...elements["issue-flows"].querySelectorAll("button")]
    .some((button) => button.className === "load-more"), false);
});

test("deployment count shows observed value and recording coverage", async () => {
  const snapshot = fixture();
  snapshot.deployment_history = {
    count: 2, components: {
      app: { count: 2, started_at: 1700000000 },
      dashboard: { count: 0, started_at: 1700000001 },
      relay: { error: "Recording has not started." },
    },
  };
  const { elements } = await setup(snapshot);
  assert.equal(elements["metric-deploys"].textContent, "2 deployments observed");
  assert.match(elements["metric-deploys-detail"].textContent, /relay/);
  assert.match(elements["metric-deploys-detail"].textContent, /Recorded since/);
});

test("deployment counts require at least one successful history read", async () => {
  const snapshot = fixture();
  snapshot.deployment_history = { count: 0, components: {
    app: { error: "Read failed." }, dashboard: { error: "Read failed." }, relay: { error: "Read failed." },
  } };
  const { elements } = await setup(snapshot);
  assert.equal(elements["metric-deploys"].textContent, "Load failed");
  assert.match(elements["metric-deploys-detail"].textContent, /app: Read failed/);
  snapshot.deployment_history.components.app = { count: 0, started_at: 1700000000 };
  await elements.refresh.click();
  assert.equal(elements["metric-deploys"].textContent, "0 deployments observed");
  assert.match(elements["metric-deploys-detail"].textContent, /dashboard: Read failed/);
});

test("overlapping phases retain their start, end and duration evidence", async () => {
  const snapshot = fixture();
  snapshot.runs.data.workflow_runs[0].run_attempt = 1;
  snapshot.worker_jobs = { runs: [{ run_id: 11, attempt: 1, jobs: [
    { id: 1, name: "First", status: "completed", conclusion: "success",
      started_at: "2026-01-01T10:00:00Z", completed_at: "2026-01-01T10:02:00Z" },
    { id: 2, name: "Second", status: "completed", conclusion: "success",
      started_at: "2026-01-01T10:01:00Z", completed_at: "2026-01-01T10:03:00Z" },
  ] }] };
  const { elements } = await setup(snapshot);
  const phases = [...elements["issue-flows"].querySelectorAll("ol")[0].querySelectorAll("li")];
  assert.equal(phases.length, 2);
  assert.ok(phases[0].textContent.includes(`Started ${new Date("2026-01-01T10:00:00Z").toLocaleString()}`));
  assert.ok(phases[1].textContent.includes(`Started ${new Date("2026-01-01T10:01:00Z").toLocaleString()}`));
  assert.match(phases[0].textContent, /Duration 2m/);
  assert.match(phases[1].textContent, /Duration 2m/);
});

test("missing and invalid phase timing does not invent a duration", async () => {
  const snapshot = fixture();
  snapshot.runs.data.workflow_runs[0].run_attempt = 1;
  snapshot.worker_jobs = { runs: [{ run_id: 11, attempt: 1, jobs: [
    { id: 1, name: "Missing end", status: "completed", conclusion: "success",
      started_at: "2026-01-01T10:00:00Z" },
    { id: 2, name: "End before start", status: "completed", conclusion: "success",
      started_at: "2026-01-01T10:01:00Z", completed_at: "2026-01-01T10:00:00Z" },
  ] }] };
  const { elements } = await setup(snapshot);
  const phases = [...elements["issue-flows"].querySelectorAll("li")];
  assert.match(phases[0].textContent, /End time not provided.*Duration not available/);
  assert.match(phases[1].textContent, /Finished .*Duration not available/);
});

test("short phases have distinct readable targets despite a long phase", async () => {
  const snapshot = fixture();
  snapshot.runs.data.workflow_runs[0].run_attempt = 1;
  snapshot.worker_jobs = { runs: [{ run_id: 11, attempt: 1, jobs: [
    { id: 1, name: "Long", status: "completed", conclusion: "success",
      started_at: "2026-01-01T10:00:00Z", completed_at: "2026-01-01T10:10:00Z" },
    { id: 2, name: "First", status: "completed", conclusion: "success",
      started_at: "2026-01-01T10:00:00Z", completed_at: "2026-01-01T10:00:01Z" },
    { id: 3, name: "Second", status: "completed", conclusion: "success",
      started_at: "2026-01-01T10:00:01Z", completed_at: "2026-01-01T10:00:02Z" },
  ] }] };
  const { elements } = await setup(snapshot);
  const track = elements["issue-flows"].querySelectorAll("ol")[0];
  const phases = [...track.querySelectorAll("li")];
  assert.equal(phases.length, 3);
  assert.match(phases[1].textContent, /First: success.*Duration 1s/);
  assert.match(phases[2].textContent, /Second: success.*Duration 1s/);
  assert.equal(phases[1].style.left, undefined);
  assert.equal(phases[2].style.left, undefined);
});

test("run rows identify queued and waiting work without time or attempt metadata", async () => {
  const snapshot = fixture();
  snapshot.runs.data.workflow_runs = [
    { id: 11, workflow_id: 2, name: "Queued work", status: "queued" },
    { id: 12, workflow_id: 2, name: "Waiting work", status: "waiting" },
  ];
  const { elements } = await setup(snapshot);
  const rows = [...elements["issue-flows"].querySelectorAll("article")];
  assert.match(rows[0].textContent, /Queued workqueued/);
  assert.match(rows[1].textContent, /Waiting workwaiting/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /elapsed|attempt/i);
});

test("initial snapshot failure clears metric loading states and recovery restores values", async () => {
  const snapshot = fixture();
  const { elements, setFetch } = await setup(snapshot, {
    initialFetch: async () => ({ ok: false, status: 503 }),
  });
  for (const id of ["ai", "deploys", "cycle", "ready", "active"]) {
    assert.equal(elements[`metric-${id}`].textContent, "Load failed");
    assert.match(elements[`metric-${id}-detail`].textContent, /snapshot could not be loaded/i);
  }
  assert.equal(elements["map-build"].textContent, "Load failed");
  setFetch(async (url) => ({ ok: true, json: async () =>
    url.startsWith("/api/observe") ? { enabled: false } : snapshot }));
  await elements.refresh.click();
  const previous = elements["metric-active"].textContent;
  assert.equal(previous, "1 run");
  setFetch(async () => ({ ok: false, status: 503 }));
  await elements.refresh.click();
  assert.equal(elements["metric-active"].textContent, previous);
  assert.match(elements.notice.textContent, /stale/i);
});

test("factory health distinguishes zero measurements, empty samples and source errors", async () => {
  const { elements, setFetch } = await setup();
  setFetch(async (url) => {
    if (url === "/api/observe?source=factory") return { ok: true, json: async () => ({
      window: "15m", services: {
        dashboard: { available: true, data: { request_rate: 0, error_rate: 0, p95_ms: null } },
        relay: { available: true, data: { request_rate: null, error_rate: null, p95_ms: null } },
      },
    }) };
    if (url === "/api/snapshot") return { ok: true, json: async () => fixture() };
    return { ok: false };
  });
  await elements.refresh.click();
  await new Promise(setImmediate);
  assert.match(elements["factory-health"].textContent, /0\.00Operations\/s/);
  assert.match(elements["factory-health"].textContent, /No metric samples/);
});
