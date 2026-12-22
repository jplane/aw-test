"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { fixture, setup } = require("./ui_test_helpers.cjs");

test("relay visualization is opt-in and does not replace GitHub review evidence", async () => {
  const { elements } = await setup();
  assert.equal(elements["relay-section"].hidden, true);
});

test("failed and retrying deliveries remain visible; accepted means requested not approved", async () => {
  const snapshot = fixture();
  snapshot.relay = {
    enabled: true, running: true,
    counts: { queued: 0, dispatching: 0, retrying: 1, failed: 1, accepted: 1 },
    events: [
      { pull_number: 77, status: "failed", error_code: "github_403" },
      { pull_number: 78, status: "retrying", error_code: "network_error" },
      { pull_number: 79, status: "accepted", run_id: 123 },
    ],
  };
  const { elements } = await setup(snapshot);
  assert.equal(elements["relay-section"].hidden, false);
  assert.match(elements["relay-summary"].textContent, /1 retrying.*1 failed.*1 accepted requests/);
  assert.match(elements["relay-events"].textContent, /GitHub HTTP 403/);
  assert.match(elements["relay-events"].textContent, /Requested/);
  assert.doesNotMatch(elements["relay-events"].textContent, /approved|checks passed/i);
  assert.equal(elements["relay-events"].children[2].children[0].children[0].href,
    "https://github.com/jplane/aw-test/actions/runs/123");
});

test("unavailable or invalid relay state is unknown, not a healthy zero-count view", async () => {
  for (const relay of [{ enabled: true, error: "offline" }, { enabled: true, running: true, events: [], counts: {} }]) {
    const snapshot = fixture();
    snapshot.relay = relay;
    const { elements } = await setup(snapshot);
    assert.equal(elements["relay-state"].textContent, "Unknown");
    assert.doesNotMatch(elements["relay-summary"].textContent, /0 failed|accepted requests/);
  }
});
