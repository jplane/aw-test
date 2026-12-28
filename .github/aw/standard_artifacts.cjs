"use strict";

const path = require("node:path");
const { spawnSync } = require("node:child_process");

const MAX_ARCHIVE = 1024 * 1024;
const MEMBERS = { admission: "admission.json", publication: "publication.json" };

async function workerReceipt({ github, run, kind }) {
  const member = MEMBERS[kind];
  if (!member || !Number.isSafeInteger(run?.id) || run.id < 1 ||
      !Number.isSafeInteger(run.run_attempt) || run.run_attempt < 1 ||
      !Number.isSafeInteger(run.repository?.id) || run.repository.id < 1 ||
      typeof run.head_sha !== "string" || !/^[a-f0-9]{40}$/.test(run.head_sha)) {
    throw new Error("Invalid receipt request.");
  }
  const items = await github.paginate(github.rest.actions.listWorkflowRunArtifacts, {
    owner: "jplane", repo: "aw-test", run_id: run.id, per_page: 100,
  });
  const name = `factory-${kind}-${run.run_attempt}`;
  const matches = items.filter((artifact) => artifact.name === name && artifact.expired === false);
  if (matches.length !== 1) throw new Error("Missing or ambiguous worker receipt.");
  const artifact = matches[0];
  if (!Number.isSafeInteger(artifact.id) || artifact.id < 1 ||
      !Number.isSafeInteger(artifact.size_in_bytes) || artifact.size_in_bytes < 1 ||
      artifact.size_in_bytes > MAX_ARCHIVE || artifact.workflow_run?.id !== run.id ||
      artifact.workflow_run.repository_id !== run.repository.id ||
      artifact.workflow_run.head_repository_id !== run.repository.id ||
      artifact.workflow_run.head_sha !== run.head_sha ||
      artifact.workflow_run.head_branch !== "main") {
    throw new Error("Worker receipt provenance does not match the run.");
  }
  const { data } = await github.rest.actions.downloadArtifact({
    owner: "jplane", repo: "aw-test", artifact_id: artifact.id, archive_format: "zip",
  });
  const bytes = Buffer.from(data);
  if (!bytes.length || bytes.length > MAX_ARCHIVE) throw new Error("Invalid worker receipt archive.");
  const parsed = spawnSync("python3", [path.join(__dirname, "decode_factory_receipt.py"), member], {
    input: bytes, timeout: 5000, maxBuffer: 128 * 1024,
  });
  if (parsed.error || parsed.status !== 0) throw new Error("Cannot decode worker receipt.");
  return JSON.parse(parsed.stdout.toString("utf8"));
}

module.exports = { workerReceipt };
