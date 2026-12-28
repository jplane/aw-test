"use strict";

const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const test = require("node:test");
const { workerReceipt } = require("./standard_artifacts.cjs");

const run = { id: 12, run_attempt: 2, head_sha: "a".repeat(40), repository: { id: 77 } };
const zip = spawnSync("python3", ["-c", `import io,sys,zipfile
b=io.BytesIO()
with zipfile.ZipFile(b,"w") as z: z.writestr("admission.json",'{"issue":7}')
sys.stdout.buffer.write(b.getvalue())`]).stdout;

function fixture() {
  const artifact = { id: 100, name: "factory-admission-2", expired: false, size_in_bytes: zip.length,
    workflow_run: { id: 12, repository_id: 77, head_repository_id: 77, head_branch: "main", head_sha: run.head_sha } };
  const github = {
    rest: { actions: { listWorkflowRunArtifacts: Symbol("list"), async downloadArtifact() { return { data: zip }; } } },
    async paginate() { return [artifact]; },
  };
  return { github, artifact };
}

test("reads only a unique run-bound artifact and expected member", async () => {
  const f = fixture();
  assert.deepEqual(await workerReceipt({ github: f.github, run, kind: "admission" }), { issue: 7 });
  f.artifact.workflow_run.id = 13;
  await assert.rejects(workerReceipt({ github: f.github, run, kind: "admission" }), /provenance/);
});

test("rejects ambiguous, expired, oversized and malformed artifacts", async () => {
  const f = fixture();
  f.github.paginate = async () => [f.artifact, f.artifact];
  await assert.rejects(workerReceipt({ github: f.github, run, kind: "admission" }), /ambiguous/);
  f.github.paginate = async () => [f.artifact];
  f.artifact.expired = true;
  await assert.rejects(workerReceipt({ github: f.github, run, kind: "admission" }), /Missing/);
  f.artifact.expired = false;
  f.artifact.size_in_bytes = 1024 * 1024 + 1;
  await assert.rejects(workerReceipt({ github: f.github, run, kind: "admission" }), /provenance/);
  f.artifact.size_in_bytes = zip.length;
  f.github.rest.actions.downloadArtifact = async () => ({ data: Buffer.from("not a zip") });
  await assert.rejects(workerReceipt({ github: f.github, run, kind: "admission" }), /decode/);
});
