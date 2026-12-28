"use strict";

const path = require("node:path");
const { spawnSync } = require("node:child_process");

const REPO = { owner: "jplane", repo: "aw-test" };
const COMPONENTS = ["app", "dashboard", "relay"];
const MAX_ARCHIVE = 1024 * 1024;
const SHA = /^[a-f0-9]{40}$/;
const DIGEST = /^sha256:[a-f0-9]{64}$/;

async function loadOutcome({ github, run, artifact }) {
  if (!Number.isSafeInteger(artifact?.id) || artifact.id < 1 ||
      artifact.expired !== false || !Number.isSafeInteger(artifact.size_in_bytes) ||
      artifact.size_in_bytes < 1 || artifact.size_in_bytes > MAX_ARCHIVE ||
      artifact.workflow_run?.id !== run.id ||
      artifact.workflow_run.repository_id !== run.repository.id ||
      artifact.workflow_run.head_repository_id !== run.repository.id ||
      artifact.workflow_run.head_sha !== run.head_sha || artifact.workflow_run.head_branch !== "main") {
    throw new Error("Invalid deployment outcome provenance.");
  }
  const { data } = await github.rest.actions.downloadArtifact({
    ...REPO, artifact_id: artifact.id, archive_format: "zip",
  });
  const bytes = Buffer.from(data);
  if (!bytes.length || bytes.length > MAX_ARCHIVE) throw new Error("Invalid deployment outcome archive.");
  const decoded = spawnSync("python3", [
    path.join(__dirname, "decode_factory_receipt.py"), "deployment-outcome.json",
  ], { input: bytes, timeout: 5000, maxBuffer: 128 * 1024 });
  if (decoded.error || decoded.status !== 0) throw new Error("Cannot decode deployment outcome.");
  return JSON.parse(decoded.stdout.toString("utf8"));
}

async function deployOutcomes({ github, release, mergedAt, load = loadOutcome }) {
  const merged = Date.parse(mergedAt);
  if (!release || typeof release.source_sha !== "string" || !SHA.test(release.source_sha) ||
      typeof release.manifest_digest !== "string" || !DIGEST.test(release.manifest_digest) ||
      !Number.isSafeInteger(release.publication_run_id) || release.publication_run_id < 1 ||
      !Number.isSafeInteger(release.publication_run_attempt) || release.publication_run_attempt < 1 ||
      typeof mergedAt !== "string" || !Number.isFinite(merged)) {
    throw new Error("Invalid deployment outcome target.");
  }
  const day = new Date(merged).toISOString().slice(0, 10);
  const runs = await github.paginate(github.rest.actions.listWorkflowRuns, {
    ...REPO, workflow_id: "deploy-azure.yml", branch: "main", event: "workflow_run",
    created: `>=${day}`, per_page: 100,
  });
  if (!Array.isArray(runs) || runs.length >= 1000 ||
      new Set(runs.map((run) => run?.id)).size !== runs.length) {
    throw new Error("Incomplete deployment runs.");
  }
  const matches = Object.fromEntries(COMPONENTS.map((component) => [component, []]));
  for (const run of runs) {
    const time = Date.parse(run?.created_at);
    if (!Number.isSafeInteger(run?.id) || run.id < 1 ||
        !Number.isSafeInteger(run.run_attempt) || run.run_attempt < 1 ||
        run.path !== ".github/workflows/deploy-azure.yml" || run.event !== "workflow_run" ||
        run.head_branch !== "main" || typeof run.head_sha !== "string" || !SHA.test(run.head_sha) ||
        run.repository?.full_name !== "jplane/aw-test" || !Number.isSafeInteger(run.repository?.id) ||
        run.repository.id < 1 || run.head_repository?.id !== run.repository.id ||
        run.head_repository?.full_name !== "jplane/aw-test" || !Number.isFinite(time) ||
        !["queued", "in_progress", "waiting", "pending", "requested", "completed"].includes(run.status)) {
      throw new Error("Invalid deployment run.");
    }
    if (time < merged || run.status !== "completed") continue;
    const artifacts = await github.paginate(github.rest.actions.listWorkflowRunArtifacts, {
      ...REPO, run_id: run.id, per_page: 100,
    });
    if (!Array.isArray(artifacts) || artifacts.length >= 1000) throw new Error("Incomplete deployment artifacts.");
    for (const component of COMPONENTS) {
      const name = `deployment-outcome-${component}-${run.run_attempt}`;
      const candidates = artifacts.filter((item) => item?.name === name && item.expired === false);
      if (candidates.length > 1) throw new Error("Ambiguous deployment outcome.");
      if (!candidates.length) continue;
      const receipt = await load({ github, run, artifact: candidates[0] });
      if (receipt?.schema !== 1 || receipt.component !== component ||
          receipt.workflow_run_id !== run.id || receipt.workflow_attempt !== run.run_attempt ||
          receipt.event !== "workflow_run" || receipt.rollback !== false ||
          !["success", "failure", "cancelled"].includes(receipt.job_status) ||
          !["success", "failure", "cancelled", "skipped", ""].includes(receipt.deploy_outcome)) {
        throw new Error("Invalid deployment outcome.");
      }
      if (receipt.source_sha !== release.source_sha ||
          receipt.manifest_digest !== release.manifest_digest ||
          receipt.publication_run_id !== release.publication_run_id ||
          receipt.publication_run_attempt !== release.publication_run_attempt) continue;
      const status = receipt.job_status === "failure" || receipt.deploy_outcome === "failure" ? "failed" :
        receipt.job_status === "cancelled" || receipt.deploy_outcome === "cancelled" ? "blocked" :
          receipt.deploy_outcome === "success" ? "finished" : "not_started";
      matches[component].push({ status, run: run.id, at: time });
    }
    const { data: latest } = await github.rest.actions.getWorkflowRun({ ...REPO, run_id: run.id });
    if (latest.id !== run.id || latest.run_attempt !== run.run_attempt || latest.status !== run.status) {
      throw new Error("Deployment run changed during evaluation.");
    }
  }
  return Object.fromEntries(COMPONENTS.map((component) => {
    const entries = matches[component].sort((a, b) => b.at - a.at);
    if (entries.length > 1 && entries[0].at === entries[1].at) {
      throw new Error("Ambiguous deployment outcome order.");
    }
    return [component, entries[0] ? { status: entries[0].status, run: entries[0].run } : { status: "waiting" }];
  }));
}

module.exports = { deployOutcomes };
