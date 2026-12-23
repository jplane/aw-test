"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { fixture, setup } = require("./ui_test_helpers.cjs");
const traceId = "1234567890abcdef1234567890abcdef";
const tick = () => new Promise(setImmediate);
const response = (data) => ({ ok: true, json: async () => data });

function telemetry() {
  const source = (data) => ({
    available: true, checked_at: "2026-12-22T00:00:00Z", truncated: false, data,
  });
  return {
    enabled: true, service: "enterprise-api", environment: "development",
    window: "15m", checked_at: "2026-12-22T00:00:00Z",
    sources: {
      metrics: source({ request_rate: 2, error_rate: 0.1, p50_ms: 10, p95_ms: null }),
      traces: source([{
        trace_id: traceId, operation: "GET /projects/{id}", status: "error",
        duration_ms: 2, started_at: "2026-12-22T00:00:00Z", http_status: 503,
      }]),
      logs: source([{
        trace_id: traceId, message: "<script>literal text</script>", severity: "ERROR",
        timestamp: "2026-12-22T00:00:00Z",
      }]),
    },
  };
}

test("Observe independently loads runtime evidence rather than PR lists", async () => {
  const snapshot = fixture();
  for (const key of ["workflows", "runs", "issues", "pulls"]) snapshot[key] = { data: null, error: "offline" };
  const { elements, stages, setFetch } = await setup(snapshot);
  const calls = [];
  setFetch(async (url) => { calls.push(url); return response(telemetry()); });
  await stages[6].click();
  assert.deepEqual(calls, ["/api/observe?window=15m"]);
  const text = elements["issue-flows"].textContent;
  assert.match(text, /Request rate: 2.00 requests\/s/);
  assert.match(text, /5xx error rate: 10.00 %/);
  assert.match(text, /p95 latency: No data/);
  assert.match(text, /GET \/projects\/\{id\}/);
  assert.match(text, /<script>literal text<\/script>/);
  assert.equal(elements["issue-flows"].querySelectorAll("script").length, 0);
  assert.doesNotMatch(text, /PR #7/);
  assert.equal(elements["map-observe"].textContent, "Connected");
});

test("Observe is usable before the first GitHub snapshot succeeds", async () => {
  const { elements, stages, setFetch } = await setup(null);
  setFetch(async () => response({ enabled: false, window: "15m", sources: {} }));
  await stages[6].click();
  assert.match(elements["issue-flows"].textContent, /not configured.*observability Compose profile/);
  assert.equal(elements["map-observe"].textContent, "Not configured");
});

test("leaving Observe without a GitHub snapshot hides loaded and pending telemetry", async () => {
  for (const complete of [false, true]) {
    const { elements, stages, setFetch } = await setup(null);
    let finish;
    setFetch(() => new Promise((resolve) => { finish = resolve; }));
    const pending = stages[6].click();
    if (complete) {
      finish(response(telemetry()));
      await pending;
    }
    stages[0].click();
    assert.equal(elements["factory-delivery"].hidden, true);
    assert.equal(elements["issue-flows"].textContent, "");
    assert.equal(elements["issue-flows"].querySelectorAll("select").length, 0);
    assert.equal(stages[0].classes.has("selected"), true);
    assert.equal(stages[6].classes.has("selected"), false);
    if (!complete) {
      finish(response(telemetry()));
      await pending;
      assert.equal(elements["factory-delivery"].hidden, true);
      assert.equal(elements["issue-flows"].textContent, "");
    }
    setFetch(async () => response(fixture()));
    await elements.refresh.click();
    assert.equal(elements["factory-delivery"].hidden, false);
    assert.match(elements["issue-flows-title"].textContent, /Open issues/);
    assert.doesNotMatch(elements["issue-flows"].textContent, /HTTP metrics/);
  }
});

test("loading and empty source states do not imply healthy runtime status", async () => {
  const { elements, stages, setFetch } = await setup();
  let resolve;
  setFetch(() => new Promise((done) => { resolve = done; }));
  const pending = stages[6].click();
  assert.match(elements["issue-flows"].textContent, /Loading backend telemetry/);
  const data = telemetry();
  data.sources.traces.data = [];
  data.sources.logs.data = [];
  data.sources.metrics.data = {};
  resolve(response(data));
  await pending;
  assert.match(elements["issue-flows"].textContent, /No data in this window/);
  assert.match(elements["issue-flows"].textContent, /Request rate: No data/);
});

test("partial and failed refreshes preserve last-good evidence with stale labels", async () => {
  const { elements, stages, setFetch } = await setup();
  setFetch(async () => response(telemetry()));
  await stages[6].click();
  const partial = telemetry();
  partial.sources.logs = { available: false, error: "unavailable_or_invalid" };
  partial.sources.traces.truncated = true;
  setFetch(async () => response(partial));
  await elements.refresh.click();
  assert.match(elements["issue-flows"].textContent, /Stale data.*Latest read failed/);
  assert.match(elements["issue-flows"].textContent, /literal text/);
  assert.match(elements["issue-flows"].textContent, /Showing up to 50 entries/);
  assert.equal(elements["map-observe"].textContent, "Partial / unavailable");
  setFetch(async () => { throw new Error("offline"); });
  await elements.refresh.click();
  assert.match(elements["issue-flows"].textContent, /Displayed data is stale/);
  assert.match(elements["issue-flows"].textContent, /literal text/);
  assert.equal(elements["map-observe"].textContent, "Unavailable / stale");
});

test("window changes discard superseded responses and don't reuse another window's data", async () => {
  const { elements, stages, setFetch } = await setup();
  let resolveOld;
  setFetch(() => new Promise((done) => { resolveOld = done; }));
  const old = stages[6].click();
  const select = elements["issue-flows"].querySelectorAll("select")[0];
  select.value = "5m";
  const calls = [];
  const next = telemetry();
  next.window = "5m";
  next.sources.logs.data[0].message = "new window";
  setFetch(async (url) => { calls.push(url); return response(next); });
  await select.events.change();
  resolveOld(response(telemetry()));
  await old;
  assert.deepEqual(calls, ["/api/observe?window=5m"]);
  assert.match(elements["issue-flows"].textContent, /new window/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /literal text/);
});

test("a server-side service change cannot relabel cached logs as another service", async () => {
  const { elements, stages, setFetch } = await setup();
  setFetch(async () => response(telemetry()));
  await stages[6].click();
  const changed = telemetry();
  changed.service = "another-api";
  changed.sources.logs = { available: false, error: "unavailable_or_invalid" };
  setFetch(async () => response(changed));
  await elements.refresh.click();
  assert.doesNotMatch(elements["issue-flows"].textContent, /literal text/);
});

test("trace selection filters correlated logs and can be cleared", async () => {
  const { elements, stages, setFetch } = await setup();
  const calls = [];
  setFetch(async (url) => { calls.push(url); return response(telemetry()); });
  await stages[6].click();
  const button = [...elements["issue-flows"].querySelectorAll("button")]
    .find((item) => item.getAttribute("aria-label") === `Show logs for trace ${traceId}`);
  await button.click();
  assert.equal(calls.at(-1), `/api/observe?window=15m&trace_id=${traceId}`);
  const clear = [...elements["issue-flows"].querySelectorAll("button")]
    .find((item) => item.getAttribute("aria-label") === "Clear trace filter");
  await clear.click();
  assert.equal(calls.at(-1), "/api/observe?window=15m");
});

test("late Observe replies cannot replace another stage's detail", async () => {
  const { elements, stages, setFetch } = await setup();
  let finish;
  setFetch(() => new Promise((resolve) => { finish = resolve; }));
  const pending = stages[6].click();
  stages[0].click();
  finish(response(telemetry()));
  await pending;
  assert.match(elements["issue-flows-title"].textContent, /Open issues/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /HTTP metrics/);
});

test("selected auto-refresh fetches Observe only and suppresses duplicate reads", async () => {
  const { elements, stages, intervals, setFetch } = await setup();
  setFetch(async () => response(telemetry()));
  await stages[6].click();
  const calls = [];
  let finish;
  setFetch((url) => {
    calls.push(url);
    return new Promise((resolve) => { finish = resolve; });
  });
  elements.interval.value = "30";
  elements.interval.events.change();
  const pending = intervals[0].fn();
  await elements.refresh.click();
  assert.deepEqual(calls, ["/api/observe?window=15m"]);
  finish(response(telemetry()));
  await pending;
  await tick();
});

test("Observe manual refresh stays independent of a pending GitHub snapshot", async () => {
  const { elements, stages, setFetch } = await setup();
  let finishSnapshot;
  let observeReads = 0;
  setFetch((url) => {
    if (url === "/api/snapshot") {
      return new Promise((resolve) => { finishSnapshot = resolve; });
    }
    observeReads++;
    return Promise.resolve(response(telemetry()));
  });
  const snapshot = elements.refresh.click();
  await stages[6].click();
  assert.equal(elements.refresh.disabled, false);
  assert.equal(elements.refresh.textContent, "Refresh now");
  await elements.refresh.click();
  assert.equal(observeReads, 2);

  let finishObserve;
  setFetch(() => new Promise((resolve) => { finishObserve = resolve; }));
  const observe = elements.refresh.click();
  stages[0].click();
  assert.equal(elements.refresh.disabled, true);
  assert.equal(elements.refresh.textContent, "Refreshing...");
  finishObserve(response(telemetry()));
  await observe;
  assert.equal(elements.refresh.disabled, true);
  finishSnapshot(response(fixture()));
  await snapshot;
  assert.equal(elements.refresh.disabled, false);
  assert.equal(elements.refresh.textContent, "Refresh now");
});

test("GitHub completion cannot enable refresh while Observe is still loading", async () => {
  for (const failed of [false, true]) {
    const { elements, stages, setFetch } = await setup();
    let finishSnapshot;
    let finishObserve;
    setFetch((url) => new Promise((resolve) => {
      if (url === "/api/snapshot") finishSnapshot = resolve;
      else finishObserve = resolve;
    }));
    const snapshot = elements.refresh.click();
    const observe = stages[6].click();
    assert.equal(elements.refresh.disabled, true);
    finishSnapshot(failed ? { ok: false, status: 503 } : response(fixture()));
    await snapshot;
    assert.equal(elements.refresh.disabled, true);
    assert.equal(elements.refresh.textContent, "Refreshing...");
    finishObserve(response(telemetry()));
    await observe;
    assert.equal(elements.refresh.disabled, false);
    assert.equal(elements.refresh.textContent, "Refresh now");
    setFetch(async () => { throw new Error("offline"); });
    await elements.refresh.click();
    assert.equal(elements.refresh.disabled, false);
  }
});

test("Observe and Deploy retain separate detail views when switching stages", async () => {
  const { elements, stages, setFetch } = await setup();
  setFetch(async () => response(telemetry()));
  await stages[6].click();
  stages[5].click();
  assert.equal(elements["issue-flows-title"].textContent, "Release and deployment");
  assert.doesNotMatch(elements["issue-flows"].textContent, /HTTP metrics/);
  await stages[6].click();
  assert.match(elements["issue-flows"].textContent, /HTTP metrics/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /Release manifest unavailable/);
});
