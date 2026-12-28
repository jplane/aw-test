"use strict";

const path = require("node:path");
const { spawnSync } = require("node:child_process");

const REPO = { owner: "jplane", repo: "aw-test" };
const SHA = /^[a-f0-9]{40}$/;

function validRun(run, sha) {
  return Number.isSafeInteger(run?.id) && run.id > 0 &&
    Number.isSafeInteger(run.run_attempt) && run.run_attempt > 0 &&
    run.path === ".github/workflows/publish-images.yml" && run.event === "push" &&
    run.head_branch === "main" && run.head_sha === sha &&
    run.repository?.full_name === "jplane/aw-test" &&
    run.head_repository?.full_name === "jplane/aw-test" &&
    typeof run.created_at === "string" && Number.isFinite(Date.parse(run.created_at));
}

function loadPublication(run, attempt) {
  const result = spawnSync("python3", [path.join(__dirname, "standard_publication.py"),
    String(run), String(attempt)], { timeout: 120000, maxBuffer: 128 * 1024 });
  if (result.error || result.status !== 0) throw new Error("Cannot verify the immutable publication.");
  return JSON.parse(result.stdout.toString("utf8"));
}

async function publicationEvidence({ github, mergeCommit, load = loadPublication }) {
  if (typeof mergeCommit !== "string" || !SHA.test(mergeCommit)) {
    throw new Error("Invalid merge commit.");
  }
  const runs = await github.paginate(github.rest.actions.listWorkflowRuns, {
    ...REPO, workflow_id: "publish-images.yml", branch: "main", event: "push",
    head_sha: mergeCommit, per_page: 100,
  });
  if (!Array.isArray(runs) || runs.length >= 1000 ||
      runs.some((run) => !validRun(run, mergeCommit)) ||
      new Set(runs.map((run) => run.id)).size !== runs.length) {
    throw new Error("Incomplete or invalid publication runs.");
  }
  if (!runs.length) return { status: "waiting", reason: "Publication has not started." };
  runs.sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
  if (runs.length > 1 && Date.parse(runs[0].created_at) === Date.parse(runs[1].created_at)) {
    throw new Error("Ambiguous publication order.");
  }
  const run = runs[0];
  if (["queued", "in_progress", "waiting", "pending", "requested"].includes(run.status)) {
    return { status: "waiting", reason: "Publication is in progress." };
  }
  if (run.status !== "completed") throw new Error("Invalid publication status.");
  if (run.conclusion === "failure") return { status: "failed", run: run.id };
  if (run.conclusion !== "success") return { status: "blocked", run: run.id };
  const release = await load(run.id, run.run_attempt);
  if (release?.source_sha !== mergeCommit || release.publication_run_id !== run.id ||
      release.publication_run_attempt !== run.run_attempt) {
    throw new Error("Publication receipt does not match the run.");
  }
  const { data: latest } = await github.rest.actions.getWorkflowRun({ ...REPO, run_id: run.id });
  if (!validRun(latest, mergeCommit) || latest.run_attempt !== run.run_attempt ||
      latest.status !== "completed" || latest.conclusion !== "success") {
    throw new Error("Publication changed during verification.");
  }
  return { status: "published", run: run.id, attempt: run.run_attempt, release };
}

module.exports = { publicationEvidence };
