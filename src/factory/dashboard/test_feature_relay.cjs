"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { fixture, setup } = require("./ui_test_helpers.cjs");

test("compact indicator reflects relay states and explains them", async () => {
  for (const [state, label] of [["up", "Up"], ["down", "Down"], ["error", "Error"], ["stale", "Stale"], ["unknown", "Read failed"]]) {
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
  assert.equal(elements["relay-state"].textContent, "Relay: Not configured");
});

test("failed refresh reports relay read failure until a new snapshot succeeds", async () => {
    const snapshot = fixture();
    snapshot.runs.truncated = true;
    snapshot.relay = { enabled: true, state: "up", reason: "Relay is healthy." };
    const { elements, stages, setFetch } = await setup(snapshot);
    stages[0].click();
    assert.equal(elements["relay-state"].textContent, "Relay: Up");
    setFetch(async () => ({ ok: false, status: 503 }));
    await elements.refresh.click();
    assert.equal(elements["relay-state"].textContent, "Relay: Read failed");
    assert.match(elements["relay-state"].getAttribute("title"), /refresh failed/);

    const next = fixture();
    next.relay = { enabled: true, state: "up", reason: "Relay is healthy." };
    setFetch(async () => ({ ok: true, json: async () => next }));
    await elements.refresh.click();
    assert.equal(elements["relay-state"].textContent, "Relay: Up");
});

test("health refresh failure does not overwrite the snapshot relay state", async () => {
  const snapshot = fixture();
  snapshot.relay = { enabled: true, state: "up", reason: "Relay is healthy." };
  const { elements, setFetch } = await setup(snapshot);
  setFetch(async (url) => url.startsWith("/api/observe")
    ? { ok: false } : { ok: true, json: async () => snapshot });
  await elements.refresh.click();
  assert.equal(elements["relay-state"].textContent, "Relay: Up");
  setFetch(async () => ({ ok: false }));
  await elements.refresh.click();
  assert.equal(elements["relay-state"].textContent, "Relay: Read failed");
});
