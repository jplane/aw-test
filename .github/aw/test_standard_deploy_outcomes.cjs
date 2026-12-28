"use strict";

const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const test = require("node:test");
const { deployOutcomes } = require("./standard_deploy_outcomes.cjs");

const sha = "a".repeat(40);
const digest = "sha256:" + "b".repeat(64);
const release = { source_sha: sha, manifest_digest: digest, publication_run_id: 7, publication_run_attempt: 2 };
const mergedAt = "2026-01-01T00:00:00Z";
const run = {
  id: 19, run_attempt: 1, path: ".github/workflows/deploy-azure.yml", event: "workflow_run",
  head_branch: "main", head_sha: sha, status: "completed", created_at: "2026-01-01T00:05:00Z",
  repository: { id: 77, full_name: "jplane/aw-test" },
  head_repository: { id: 77, full_name: "jplane/aw-test" },
};
const receipt = {
  schema: 1, component: "app", source_sha: sha, manifest_digest: digest,
  publication_run_id: 7, publication_run_attempt: 2, workflow_run_id: 19, workflow_attempt: 1,
  event: "workflow_run", rollback: false, job_status: "success", deploy_outcome: "success",
};

function fixture(value = receipt) {
  const zip = spawnSync("python3", ["-c", `import io,sys,zipfile
b=io.BytesIO()
with zipfile.ZipFile(b,"w") as z: z.writestr("deployment-outcome.json",sys.argv[1])
sys.stdout.buffer.write(b.getvalue())`, JSON.stringify(value)]).stdout;
  const artifact = { id: 100, name: "deployment-outcome-app-1", expired: false, size_in_bytes: zip.length,
    workflow_run: { id: 19, repository_id: 77, head_repository_id: 77, head_branch: "main", head_sha: sha } };
  const listRuns = Symbol("runs");
  const listArtifacts = Symbol("artifacts");
  const github = {
    rest: { actions: {
      listWorkflowRuns: listRuns, listWorkflowRunArtifacts: listArtifacts,
      getWorkflowRun: async () => ({ data: run }),
      downloadArtifact: async () => ({ data: zip }),
    } },
    paginate: async (method) => method === listRuns ? [run] : [artifact],
  };
  return { github, release, mergedAt, artifact };
}

test("reads the exact automatic deployment outcome from a trusted run artifact", async () => {
  const f = fixture();
  assert.deepEqual(await deployOutcomes(f), {
    app: { status: "finished", run: 19 }, dashboard: { status: "waiting" }, relay: { status: "waiting" },
  });
  f.artifact.workflow_run.repository_id = 78;
  await assert.rejects(deployOutcomes(f), /provenance/);
});

test("distinguishes failed and skipped deployments without claiming deployment", async () => {
  for (const [changes, status] of [
    [{ job_status: "failure", deploy_outcome: "failure" }, "failed"],
    [{ job_status: "success", deploy_outcome: "skipped" }, "not_started"],
    [{ job_status: "cancelled", deploy_outcome: "cancelled" }, "blocked"],
  ]) {
    const result = await deployOutcomes(fixture({ ...receipt, ...changes }));
    assert.equal(result.app.status, status);
  }
});

test("does not attribute another publication or untrusted artifact", async () => {
  const other = fixture({ ...receipt, publication_run_attempt: 1 });
  assert.equal((await deployOutcomes(other)).app.status, "waiting");
  const forged = fixture({ ...receipt, workflow_run_id: 20 });
  await assert.rejects(deployOutcomes(forged), /Invalid deployment outcome/);
  const raced = fixture();
  raced.github.rest.actions.getWorkflowRun = async () => ({ data: { ...run, run_attempt: 2 } });
  await assert.rejects(deployOutcomes(raced), /changed/);
});
