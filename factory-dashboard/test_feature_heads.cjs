"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { fixture, setup } = require("./ui_test_helpers.cjs");

const ok = (data) => ({ data, checked_at: "2026-01-01T00:00:00Z", truncated: false });
const SHA = "abcdef1234567890abcdef1234567890abcdef12";

async function prDetail(pull) {
  const snapshot = fixture();
  snapshot.pulls = ok([{ ...snapshot.pulls.data[0], ...pull }]);
  const { elements, stages } = await setup(snapshot);
  stages[3].click();
  return elements["issue-flows"].children[0].children[0].children[1].children[1].textContent;
}

test("PR entries show the seven-character head prefix", async () => {
  const detail = await prDetail({ head_sha: SHA });
  assert.match(detail, /PR head: abcdef1$/);
});

test("a refreshed snapshot with a different head updates the displayed prefix", async () => {
  const snapshot = fixture();
  snapshot.pulls = ok([{ ...snapshot.pulls.data[0], head_sha: SHA }]);
  const { elements, stages, setFetch } = await setup(snapshot);
  stages[3].click();
  const detail = () => elements["issue-flows"].children[0].children[0].children[1].children[1].textContent;
  assert.match(detail(), /PR head: abcdef1$/);

  const refreshed = { ...snapshot,
    pulls: ok([{ ...snapshot.pulls.data[0], head_sha: "1234567" + "0".repeat(33) }]) };
  setFetch(async () => ({ ok: true, json: async () => refreshed }));
  await elements.refresh.click();
  assert.match(detail(), /PR head: 1234567$/);
});

test("missing, null, non-string, malformed and short heads show unknown", async () => {
  const values = [undefined, null, 1234567, "abcdef1", "g".repeat(40), SHA + "0"];
  for (const head_sha of values) {
    const detail = await prDetail(head_sha === undefined ? {} : { head_sha });
    assert.match(detail, /PR head: unknown$/);
    assert.doesNotMatch(detail, /undefined|null|NaN/);
  }
});

test("head text is appended without removing draft status or check details", async () => {
  const snapshot = fixture();
  snapshot.pulls = ok([{ ...snapshot.pulls.data[0], head_sha: SHA }]);
  snapshot.checks = { 7: ok({ check_runs: [{ name: "backend", status: "completed", conclusion: "failure" }] }) };
  const { elements, stages } = await setup(snapshot);
  stages[3].click();
  const detail = elements["issue-flows"].children[0].children[0].children[1].children[1].textContent;
  assert.match(detail, /^Draft pull request · 1 failed \/ 0 pending checks: backend \(check runs only\) · PR head: abcdef1$/);
});
