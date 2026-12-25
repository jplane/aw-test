"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { fixture, setup } = require("./ui_test_helpers.cjs");
const response = (data) => ({ ok: true, json: async () => data });
const tick = () => new Promise(setImmediate);

function telemetry() {
  return {
    enabled: true, service: "enterprise-api", environment: "development", window: "15m",
    checked_at: "2026-12-22T00:00:00Z",
    sources: {
      metrics: { available: true, checked_at: "2026-12-22T00:00:00Z",
        data: { request_rate: 2, error_rate: 0.1, p95_ms: 118 } },
      traces: { available: true, data: [{ operation: "private trace" }] },
      logs: { available: true, data: [{ message: "private log" }] },
    },
  };
}

test("health loads independently of the selected stage without rendering logs or traces", async () => {
  const snapshot = fixture();
  const { elements, stages, setFetch } = await setup(snapshot);
  const requests = [];
  setFetch(async (url) => {
    requests.push(url);
    return response(url.startsWith("/api/observe") ? telemetry() : snapshot);
  });
  stages[0].click();
  await elements.refresh.click();
  await tick();
  assert.ok(requests.includes("/api/observe?window=15m&source=metrics"));
  assert.equal(elements["health-rate"].textContent, "2.00");
  assert.equal(elements["health-errors"].textContent, "10.00%");
  assert.equal(elements["health-p95"].textContent, "118.00ms");
  assert.match(elements["health-links"].textContent, /Azure Monitor.*Log Analytics/);
  assert.doesNotMatch(elements["issue-flows"].textContent + elements["health-status"].textContent, /private trace|private log/);
  assert.equal(stages[0].getAttribute("aria-pressed"), "true");
});

test("unconfigured and empty health do not imply healthy status", async () => {
  const snapshot = fixture();
  const { elements, setFetch } = await setup(snapshot);
  assert.match(elements["health-status"].textContent, /Not configured/);
  setFetch(async (url) => response(url.startsWith("/api/observe")
    ? { enabled: false, window: "15m", sources: {} } : snapshot));
  await elements.refresh.click();
  await tick();
  assert.match(elements["health-status"].textContent, /Not configured/);
  const empty = telemetry();
  empty.sources.metrics.data = {};
  setFetch(async (url) => response(url.startsWith("/api/observe") ? empty : snapshot));
  await elements.refresh.click();
  await tick();
  assert.match(elements["health-status"].textContent, /No metric data/);
  assert.equal(elements["health-rate"].textContent, "—");
});

test("health preserves last-good metrics as stale and avoids cross-service reuse", async () => {
  const snapshot = fixture();
  const { elements, setFetch } = await setup(snapshot);
  let next = telemetry();
  setFetch(async (url) => response(url.startsWith("/api/observe") ? next : snapshot));
  await elements.refresh.click();
  await tick();
  next = telemetry();
  next.sources.metrics = { available: false, error: "unavailable" };
  await elements.refresh.click();
  await tick();
  assert.match(elements["health-status"].textContent, /Stale/);
  assert.equal(elements["health-rate"].textContent, "2.00");
  next = telemetry();
  next.service = "other-api";
  next.sources.metrics = { available: false, error: "unavailable" };
  await elements.refresh.click();
  await tick();
  assert.match(elements["health-status"].textContent, /unavailable/i);
  assert.equal(elements["health-rate"].textContent, "—");
});

test("a pending health refresh cannot replace another stage's detail", async () => {
  const snapshot = fixture();
  const { elements, stages, setFetch } = await setup(snapshot);
  let finish;
  setFetch((url) => url.startsWith("/api/observe")
    ? new Promise((resolve) => { finish = resolve; })
    : Promise.resolve(response(snapshot)));
  await elements.refresh.click();
  stages[1].click();
  finish(response(telemetry()));
  await tick();
  assert.match(elements["issue-flows-title"].textContent, /Factory:ready/);
  assert.equal(elements["health-rate"].textContent, "2.00");
});

test("health links retain focus after refresh", async () => {
  const snapshot = fixture();
  const { elements, document } = await setup(snapshot);
  const original = elements["health-links"].querySelectorAll("a")[0];
  original.focus();
  await elements.refresh.click();
  await tick();
  assert.notEqual(document.activeElement, original);
  assert.equal(document.activeElement.href, original.href);
});
