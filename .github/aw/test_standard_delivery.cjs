"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { deliveryEvidence } = require("./standard_delivery.cjs");

const sha = "a".repeat(40);
const digest = "sha256:" + "b".repeat(64);
const images = Object.fromEntries(
  ["app-backend", "app-frontend", "factory-dashboard", "factory-relay"]
    .map((name) => [name, `ghcr.io/jplane/aw-test-${name}@${digest}`]),
);
const release = {
  schema: 1, source_sha: sha, manifest_digest: digest, images,
  publication_run_id: 7, publication_run_attempt: 1,
};
const pr = {
  number: 19, state: "closed", merged: true, base: { ref: "main", repo: { full_name: "jplane/aw-test" } },
  merge_commit_sha: sha, merged_at: "2026-01-01T00:00:00Z",
};
const run = {
  id: 7, run_attempt: 1, path: ".github/workflows/publish-images.yml",
  event: "push", head_branch: "main", head_sha: sha, status: "completed", conclusion: "success",
  repository: { full_name: "jplane/aw-test" }, head_repository: { full_name: "jplane/aw-test" },
  created_at: "2026-01-01T00:01:00Z",
};

function fixture(options = {}) {
  let prReads = 0;
  let receiptReads = 0;
  const recordedAt = Date.parse(pr.merged_at) / 1000 + 60;
  const stamp = String(recordedAt * 1000).padStart(16, "0");
  const inventories = Object.fromEntries(["app", "dashboard", "relay"].map((component) => [
    component, { complete: true, records: [{
      PartitionKey: component, RowKey: `unchanged:${stamp}:12345678-1234-1234-1234-123456789abc`,
      schema: 2, verified_at: recordedAt, receipt: JSON.stringify({
        source_sha: sha, manifest_digest: digest, publication_run_id: 7,
        publication_run_attempt: 1, serving_sha: "c".repeat(40),
      }),
    }] },
  ]));
  return {
    pullRequest: 19,
    github: {
      paginate: async () => options.runs ?? [run],
      rest: {
        pulls: { get: async () => ({ data: ++prReads === 1 ? pr : (options.latest ?? pr) }) },
        actions: { listWorkflowRuns: () => {}, getWorkflowRun: async () => ({ data: run }) },
      },
    },
    loadPublication: async () => release,
    outcomes: async () => options.outcomes ?? {
      app: { status: "finished", run: 20 },
      dashboard: { status: "finished", run: 20 },
      relay: { status: "finished", run: 20 },
    },
    read: async (time) => {
      receiptReads++;
      assert.equal(time, Date.parse(pr.merged_at) / 1000);
      return inventories;
    },
    get receiptReads() { return receiptReads; },
  };
}

test("correlates a merged PR to its publication and component receipts", async () => {
  const input = fixture();
  assert.deepEqual(await deliveryEvidence(input), {
    publication: "published", run: 7, attempt: 1,
    outcomes: {
      app: { status: "finished", run: 20 },
      dashboard: { status: "finished", run: 20 },
      relay: { status: "finished", run: 20 },
    },
    delivery: { status: "unchanged", components: { app: "unchanged", dashboard: "unchanged", relay: "unchanged" } },
  });
  assert.equal(input.receiptReads, 1);
});

test("reports a correlated deployment failure before reading Azure", async () => {
  const input = fixture({ outcomes: {
    app: { status: "failed", run: 20 }, dashboard: { status: "waiting" }, relay: { status: "waiting" },
  } });
  assert.equal((await deliveryEvidence(input)).delivery.status, "failed");
  assert.equal(input.receiptReads, 0);
});

test("does not read Azure before publication succeeds", async () => {
  const input = fixture({ runs: [{ ...run, conclusion: "failure" }] });
  assert.deepEqual(await deliveryEvidence(input), { publication: "failed" });
  assert.equal(input.receiptReads, 0);
});

test("rejects a merged PR race", async () => {
  const input = fixture({ latest: { ...pr, merge_commit_sha: "d".repeat(40) } });
  await assert.rejects(deliveryEvidence(input), /changed/);
});
