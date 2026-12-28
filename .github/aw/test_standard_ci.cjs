"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { classifyCI, ciEvidence } = require("./standard_ci.cjs");

const head = "a".repeat(40);
const base = "b".repeat(40);
const names = ["backend", "dashboard", "factory-policy", "frontend"];
function checks() {
  return names.map((name, index) => ({
    name, id: index + 1, head_sha: head, app: { id: 15368 }, status: "completed",
    conclusion: "success", started_at: "2026-12-28T00:00:00Z",
  }));
}
const classify = (items) => classifyCI({ head, checks: items, complete: true });

test("classifies only complete required GitHub Actions results for the current head", () => {
  assert.deepEqual(classify(checks()), { status: "passed" });
  assert.equal(classify(checks().slice(1)).status, "waiting");
  const wrongApp = checks();
  wrongApp[0].app.id = 1;
  assert.equal(classify(wrongApp).status, "waiting");
  const stale = checks();
  stale[0].head_sha = "c".repeat(40);
  assert.equal(classify(stale).status, "waiting");
  assert.equal(classifyCI({ head, checks: checks(), complete: false }).status, "blocked");
  assert.equal(classify(new Array(1000).fill(null)).status, "blocked");
});

test("classifies failures for repair, but not pending or ambiguous results", () => {
  const items = checks();
  items[0].conclusion = "failure";
  const failed = classify(items);
  assert.equal(failed.status, "repair");
  assert.match(failed.fingerprint, /^[a-f0-9]{64}$/);
  assert.deepEqual(failed.checks, [{ name: "backend", id: 1 }]);
  assert.equal(classify(items).fingerprint, failed.fingerprint);
  items[1].status = "in_progress";
  assert.equal(classify(items).status, "waiting");
  items[1].status = "completed";
  items[1].conclusion = "cancelled";
  assert.equal(classify(items).status, "blocked");
});

test("uses a newer completed rerun, rejecting tied or duplicate histories", () => {
  const items = checks();
  items[0].conclusion = "failure";
  items.push({ ...items[0], id: 5, conclusion: "success", started_at: "2026-12-28T00:01:00Z" });
  assert.equal(classify(items).status, "passed");
  items[4].started_at = items[0].started_at;
  assert.equal(classify(items).status, "blocked");
  items[4].id = items[0].id;
  assert.equal(classify(items).status, "blocked");
});

test("rechecks the target revision after reading CI", async () => {
  const listForRef = Symbol("checks");
  let liveHead = head;
  const github = {
    rest: {
      checks: { listForRef },
      pulls: { async get() { return { data: { state: "open", head: { sha: liveHead }, base: { sha: base } } }; } },
    },
    async paginate(method, options) {
      assert.equal(method, listForRef);
      assert.equal(options.ref, head);
      return checks();
    },
  };
  assert.deepEqual(await ciEvidence({ github, pullRequest: 19, head, base }), { status: "passed" });
  liveHead = "c".repeat(40);
  await assert.rejects(ciEvidence({ github, pullRequest: 19, head, base }), /revision changed/);
});
