"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { classifyDeployment } = require("./standard_deployment.cjs");

const sha = "a".repeat(40);
const digest = "sha256:" + "b".repeat(64);
const images = Object.fromEntries(
  ["app-backend", "app-frontend", "factory-dashboard", "factory-relay"]
    .map((name) => [name, `ghcr.io/jplane/aw-test-${name}@${digest}`]),
);
const release = {
  schema: 1, source_sha: sha, manifest_digest: digest, images,
  publication_run_id: 7, publication_run_attempt: 2,
};
const mapping = {
  app: { backend: "app-backend", frontend: "app-frontend" },
  dashboard: { dashboard: "factory-dashboard" },
  relay: { relay: "factory-relay" },
};

function row(component, unchanged = false) {
  const receipt = {
    source_sha: sha, manifest_digest: digest, publication_run_id: 7, publication_run_attempt: 2,
    ...(unchanged ? { serving_sha: "c".repeat(40) } : {
      revisions: Object.fromEntries(Object.entries(mapping[component])
        .map(([name, image]) => [name, { name: `${name}--revision`, image: images[image] }])),
    }),
  };
  return {
    PartitionKey: component, RowKey: `${unchanged ? "unchanged" : "event"}:0000000000001000:12345678-1234-1234-1234-123456789abc`,
    schema: 2, verified_at: 1, receipt: JSON.stringify(receipt),
  };
}

function fixture() {
  return {
    mergeCommit: sha, release: structuredClone(release),
    inventories: Object.fromEntries(Object.keys(mapping)
      .map((name) => [name, { complete: true, records: [row(name)] }])),
  };
}

test("requires exact publication and verified component receipts", () => {
  const input = fixture();
  assert.deepEqual(classifyDeployment(input), {
    status: "deployed", components: { app: "deployed", dashboard: "deployed", relay: "deployed" },
  });
  input.inventories.app.records = [row("app", true)];
  assert.equal(classifyDeployment(input).components.app, "unchanged");
  input.inventories.dashboard.records = [row("dashboard", true)];
  input.inventories.relay.records = [row("relay", true)];
  assert.equal(classifyDeployment(input).status, "unchanged");
});

test("missing receipts are waiting, not successful deployments", () => {
  const input = fixture();
  input.inventories.app.records = [];
  assert.equal(classifyDeployment(input).status, "waiting");
  input.inventories.app.complete = false;
  assert.equal(classifyDeployment(input).status, "blocked");
});

test("rejects a wrong merge, manifest, component image or revision", () => {
  for (const mutate of [
    (x) => { x.mergeCommit = "f".repeat(40); },
    (x) => { x.release.images["app-backend"] = "untrusted"; },
    (x) => {
      const record = JSON.parse(x.inventories.app.records[0].receipt);
      record.manifest_digest = "sha256:" + "f".repeat(64);
      x.inventories.app.records[0].receipt = JSON.stringify(record);
    },
    (x) => {
      const record = JSON.parse(x.inventories.app.records[0].receipt);
      record.revisions.backend.image = images["app-frontend"];
      x.inventories.app.records[0].receipt = JSON.stringify(record);
    },
    (x) => { x.inventories.app.records[0].verified_at = 2; },
  ]) {
    const input = fixture();
    mutate(input);
    assert.equal(classifyDeployment(input).status, "blocked");
  }
});

test("does not attribute another publication attempt or malformed receipt", () => {
  const input = fixture();
  const record = JSON.parse(input.inventories.app.records[0].receipt);
  record.publication_run_attempt = 1;
  input.inventories.app.records[0].receipt = JSON.stringify(record);
  assert.equal(classifyDeployment(input).components.app, "waiting");
  input.inventories.app.records[0].receipt = "{";
  assert.equal(classifyDeployment(input).status, "blocked");
});
