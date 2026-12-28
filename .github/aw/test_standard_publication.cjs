"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { publicationEvidence } = require("./standard_publication.cjs");

const sha = "a".repeat(40);
const run = {
  id: 7, run_attempt: 2, path: ".github/workflows/publish-images.yml",
  event: "push", head_branch: "main", head_sha: sha, status: "completed", conclusion: "success",
  repository: { full_name: "jplane/aw-test" }, head_repository: { full_name: "jplane/aw-test" },
  created_at: "2026-01-01T00:00:00Z",
};
const release = { source_sha: sha, publication_run_id: 7, publication_run_attempt: 2 };

function fixture(runs = [run], latest = run, loaded = release) {
  let calls = 0;
  return {
    github: {
      paginate: async (_method, options) => {
        assert.equal(options.head_sha, sha);
        assert.equal(options.event, "push");
        return structuredClone(runs);
      },
      rest: { actions: {
        listWorkflowRuns: () => {},
        getWorkflowRun: async () => ({ data: structuredClone(latest) }),
      } },
    },
    mergeCommit: sha,
    load: async () => { calls++; return structuredClone(loaded); },
    get calls() { return calls; },
  };
}

test("verifies a successful exact-commit publication and rechecks the run", async () => {
  const input = fixture();
  assert.deepEqual(await publicationEvidence(input), {
    status: "published", run: 7, attempt: 2, release,
  });
  assert.equal(input.calls, 1);
});

test("distinguishes missing, pending, failed and canceled publication", async () => {
  for (const [runs, expected] of [
    [[], "waiting"], [[{ ...run, status: "in_progress", conclusion: null }], "waiting"],
    [[{ ...run, conclusion: "failure" }], "failed"], [[{ ...run, conclusion: "cancelled" }], "blocked"],
  ]) {
    const input = fixture(runs);
    assert.equal((await publicationEvidence(input)).status, expected);
    assert.equal(input.calls, 0);
  }
});

test("rejects forged, incomplete or ambiguous workflow histories", async () => {
  for (const runs of [
    [{ ...run, head_sha: "b".repeat(40) }],
    [{ ...run, event: "workflow_dispatch" }],
    [{ ...run, head_repository: { full_name: "other/repo" } }],
    [run, { ...run }],
    [run, { ...run, id: 8 }],
  ]) await assert.rejects(publicationEvidence(fixture(runs)));
});

test("rejects mismatched receipts and publication rerun races", async () => {
  await assert.rejects(publicationEvidence(fixture([run], run, { ...release, publication_run_attempt: 1 })));
  await assert.rejects(publicationEvidence(fixture([run], { ...run, run_attempt: 3 })));
});
