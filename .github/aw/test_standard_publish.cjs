"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const { workerPolicy } = require("./standard_scope.cjs");
const { validateChanges, publishStandardPatch } = require("./standard_publish.cjs");

const policy = workerPolicy(fs.readFileSync(
  path.join(__dirname, "../workflows/factory-coding-worker.lock.yml"), "utf8"));
const filename = "src/app/frontend/src/projects/Projects.tsx";
const head = "a".repeat(40);
const fingerprint = "d".repeat(64);
const patch = { additions: [{ path: filename, contents: "dGVzdA==" }], deletions: [] };

function gitTree(entries = [{ path: filename, type: "blob", mode: "100644" }], truncated = false) {
  return { git: {
    async getCommit() { return { data: { tree: { sha: "c".repeat(40) } } }; },
    async getTree() { return { data: { truncated, tree: entries } }; },
  } };
}

test("publishes only the trusted issue branch and evaluated head", async () => {
  let checks = 0;
  const github = { rest: gitTree(), async graphql(_query, { input }) {
    assert.equal(checks, 2);
    assert.deepEqual(input.branch, {
      repositoryNameWithOwner: "jplane/aw-test", branchName: "factory/issue-12",
    });
    assert.equal(input.expectedHeadOid, head);
    assert.deepEqual(input.message, { headline: "Address factory feedback", body: `Factory-Repair: ${fingerprint}` });
    assert.deepEqual(input.fileChanges, patch);
    return { createCommitOnBranch: { commit: { oid: "b".repeat(40) } } };
  } };
  assert.equal(await publishStandardPatch({ github, issueNumber: 12, expectedHead: head, fingerprint,
    changes: patch, policy, assertEligible: async () => { checks++; } }), "b".repeat(40));
});

test("invalid patches and eligibility failures cannot reach GitHub", async () => {
  const github = { async graphql() { assert.fail("unexpected write"); } };
  for (const changes of [
    { additions: [{ path: "src/app/frontend/src/App.tsx", contents: "" }], deletions: [] },
    { additions: [{ path: filename, contents: "!!!!" }], deletions: [] },
    { additions: [{ path: filename, contents: "YR==" }], deletions: [] },
    { additions: [patch.additions[0]], deletions: [{ path: filename }] },
    { additions: [], deletions: [] },
  ]) await assert.rejects(publishStandardPatch({ github, issueNumber: 12, expectedHead: head, fingerprint,
    changes, policy, assertEligible: async () => {} }));
  await assert.rejects(publishStandardPatch({ github, issueNumber: 12, expectedHead: head, fingerprint,
    changes: patch, policy, assertEligible: async () => { throw new Error("revoked"); } }), /revoked/);
  await assert.rejects(publishStandardPatch({ github, issueNumber: 0, expectedHead: head, fingerprint,
    changes: patch, policy, assertEligible: async () => {} }), /target/);
  await assert.rejects(publishStandardPatch({ github, issueNumber: 12, expectedHead: head,
    fingerprint: "invalid", changes: patch, policy, assertEligible: async () => {} }), /fingerprint/);
});

test("concurrent branch updates and missing publication receipts fail", async () => {
  const args = { issueNumber: 12, expectedHead: head, fingerprint, changes: patch, policy, assertEligible: async () => {} };
  await assert.rejects(publishStandardPatch({ ...args, github: {
    rest: gitTree(),
    async graphql() { throw new Error("expected head changed"); },
  } }), /expected head changed/);
  await assert.rejects(publishStandardPatch({ ...args, github: {
    rest: gitTree(),
    async graphql() { return {}; },
  } }), /did not confirm/);
});

test("refuses incomplete trees and files with unsupported modes", async () => {
  const args = { issueNumber: 12, expectedHead: head, fingerprint, changes: patch, policy, assertEligible: async () => {} };
  for (const rest of [
    gitTree([], true),
    gitTree([{ path: filename, type: "blob", mode: "120000" }]),
    gitTree([{ path: filename, type: "blob", mode: "100755" }]),
    gitTree([{ path: "src/app/frontend/src/projects", type: "blob", mode: "120000" }]),
  ]) await assert.rejects(publishStandardPatch({ ...args, github: {
    rest, async graphql() { assert.fail("unexpected write"); },
  } }));
});

test("patch limits apply to decoded bytes and total operations", () => {
  const contents = Buffer.alloc(4 * 1024 * 1024 + 1).toString("base64");
  assert.throws(() => validateChanges({ additions: [{ path: filename, contents }], deletions: [] }, policy), /size limit/);
  const additions = Array.from({ length: 101 }, (_, i) => ({
    path: `src/app/frontend/src/projects/Item${i}.tsx`, contents: "",
  }));
  assert.throws(() => validateChanges({ additions, deletions: [] }, policy), /file count/);
});
