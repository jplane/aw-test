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
