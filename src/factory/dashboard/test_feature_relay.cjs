"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { fixture, setup } = require("./ui_test_helpers.cjs");

test("compact indicator reflects relay states and explains them", async () => {
  for (const [state, label] of [["up", "Up"], ["down", "Down"], ["error", "Error"], ["unknown", "Unknown"]]) {
    const snapshot = fixture();
    snapshot.relay = { enabled: true, state, reason: "Test explanation" };
    const { elements } = await setup(snapshot);
    assert.equal(elements["relay-state"].textContent, `Relay: ${label}`);
    assert.equal(elements["relay-state"].getAttribute("title"), "Test explanation");
    assert.equal(elements["relay-state"].getAttribute("aria-label"), `Relay: ${label}. Test explanation`);
    assert.equal(elements["relay-section"], undefined);
  }
});

test("unconfigured relay does not appear healthy", async () => {
  const { elements } = await setup();
  assert.equal(elements["relay-state"].textContent, "Relay: Unknown");
});

test("failed refresh stays unknown through pagination until a new snapshot succeeds", async () => {
  for (const pageSucceeds of [true, false]) {
    const snapshot = fixture();
    snapshot.runs.truncated = true;
    snapshot.relay = { enabled: true, state: "up", reason: "Relay is healthy." };
    const { elements, stages, setFetch } = await setup(snapshot);
    stages[0].click();
    assert.equal(elements["relay-state"].textContent, "Relay: Up");
    setFetch(async () => ({ ok: false, status: 503 }));
    await elements.refresh.click();
    assert.equal(elements["relay-state"].textContent, "Relay: Unknown");

    setFetch(async () => pageSucceeds
      ? { ok: true, json: async () => ({ data: { workflow_runs: [] }, page: 2, truncated: false }) }
      : { ok: false, status: 503 });
    const more = [...elements["issue-flows"].querySelectorAll("button")]
      .find((button) => button.className === "load-more");
    assert.ok(more);
    await more.click();
    assert.equal(elements["relay-state"].textContent, "Relay: Unknown");
    assert.match(elements["relay-state"].getAttribute("title"), /refresh failed/);

    const next = fixture();
    next.relay = { enabled: true, state: "up", reason: "Relay is healthy." };
    setFetch(async () => ({ ok: true, json: async () => next }));
    await elements.refresh.click();
    assert.equal(elements["relay-state"].textContent, "Relay: Up");
  }
});

test("Observe refresh updates relay status and invalidates it on failure", async () => {
  const snapshot = fixture();
  snapshot.relay = { enabled: true, state: "up", reason: "Relay is healthy." };
  const { elements, stages, setFetch } = await setup(snapshot);
  setFetch(async () => ({
    ok: true,
    json: async () => ({
      enabled: false, window: "15m",
      relay: { enabled: true, state: "down", reason: "Relay is unreachable." },
    }),
  }));
  await stages[6].click();
  assert.equal(elements["relay-state"].textContent, "Relay: Down");
  setFetch(async () => ({ ok: false }));
  await elements.refresh.click();
  assert.equal(elements["relay-state"].textContent, "Relay: Unknown");
  stages[0].click();
  assert.equal(elements["relay-state"].textContent, "Relay: Unknown");
});
