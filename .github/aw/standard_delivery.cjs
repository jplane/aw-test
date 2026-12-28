"use strict";

const path = require("node:path");
const { spawnSync } = require("node:child_process");
const { publicationEvidence } = require("./standard_publication.cjs");
const { classifyDeployment } = require("./standard_deployment.cjs");
const { deployOutcomes } = require("./standard_deploy_outcomes.cjs");

const REPO = { owner: "jplane", repo: "aw-test" };
const ROOT = path.join(__dirname, "../..");

function readInventories(mergedAt) {
  const result = spawnSync("uv", [
    "run", "--project", path.join(ROOT, "src/factory"), "--locked", "--no-sync",
    "python", path.join(__dirname, "standard_deployment_evidence.py"), String(mergedAt),
  ], { timeout: 60000, maxBuffer: 30 * 1024 * 1024 });
  if (result.error || result.status !== 0) throw new Error("Cannot read deployment receipts.");
  return JSON.parse(result.stdout.toString("utf8"));
}

function mergedTarget(pr, pullRequest) {
  return pr?.number === pullRequest && pr.state === "closed" && pr.merged === true &&
    pr.base?.ref === "main" && pr.base?.repo?.full_name === "jplane/aw-test" &&
    typeof pr.merge_commit_sha === "string" && /^[a-f0-9]{40}$/.test(pr.merge_commit_sha) &&
    typeof pr.merged_at === "string" && Number.isFinite(Date.parse(pr.merged_at));
}

// Admission must be verified before merge; this only reports its delivery.
async function deliveryEvidence({
  github, pullRequest, loadPublication, read = readInventories, outcomes = deployOutcomes,
}) {
  if (!Number.isSafeInteger(pullRequest) || pullRequest < 1) throw new Error("Invalid PR.");
  const { data: pr } = await github.rest.pulls.get({ ...REPO, pull_number: pullRequest });
  if (!mergedTarget(pr, pullRequest)) throw new Error("PR is not merged into main.");
  const publication = await publicationEvidence({
    github, mergeCommit: pr.merge_commit_sha,
    ...(loadPublication ? { load: loadPublication } : {}),
  });
  if (publication.status !== "published") return { publication: publication.status };
  const componentOutcomes = await outcomes({
    github, release: publication.release, mergedAt: pr.merged_at,
  });
  let delivery;
  if (Object.values(componentOutcomes).some((item) => item.status === "failed")) {
    delivery = { status: "failed" };
  } else if (Object.values(componentOutcomes)
    .some((item) => ["blocked", "not_started"].includes(item.status))) {
    delivery = { status: "blocked" };
  } else {
    const inventories = await read(Date.parse(pr.merged_at) / 1000);
    delivery = classifyDeployment({
      mergeCommit: pr.merge_commit_sha, release: publication.release, inventories,
    });
  }
  const { data: latest } = await github.rest.pulls.get({ ...REPO, pull_number: pullRequest });
  if (!mergedTarget(latest, pullRequest) || latest.merge_commit_sha !== pr.merge_commit_sha ||
      latest.merged_at !== pr.merged_at) {
    throw new Error("Merged PR changed during delivery evaluation.");
  }
  return {
    publication: "published", run: publication.run, attempt: publication.attempt,
    outcomes: componentOutcomes, delivery,
  };
}

module.exports = { deliveryEvidence };
