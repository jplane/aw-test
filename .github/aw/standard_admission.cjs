"use strict";

const { createHash } = require("node:crypto");

const SHA = /^[a-f0-9]{40}$/;
const DIGEST = /^[a-f0-9]{64}$/;
const REPO = "jplane/aw-test";

function positive(value) {
  return Number.isSafeInteger(value) && value > 0;
}

function snapshot(issue) {
  if (typeof issue?.title !== "string" ||
      !(typeof issue.body === "string" || issue.body === null)) return null;
  return createHash("sha256").update(JSON.stringify([issue.title, issue.body]), "utf8").digest("hex");
}

function timestamp(value) {
  if (typeof value !== "string" || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,3})?Z$/.test(value)) {
    return NaN;
  }
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) && new Date(parsed).toISOString().slice(0, 19) === value.slice(0, 19)
    ? parsed : NaN;
}

function repo(name) {
  return typeof name === "string" && name.toLowerCase() === REPO;
}

// Receipts must first be fetched from unique artifacts of the verified run and attempt.
function admittedWorker({ run, admission, publication, issue, pr, comparison, activatedAt, botUserId }) {
  const activated = timestamp(activatedAt);
  const created = timestamp(run?.created_at);
  if (!Number.isFinite(activated) || !Number.isFinite(created) || created <= activated ||
      !positive(botUserId) || !positive(run?.id) || !positive(run?.run_attempt) ||
      run.path !== ".github/workflows/factory-coding-worker.lock.yml" ||
      run.event !== "issues" || run.head_branch !== "main" ||
      run.status !== "completed" || run.conclusion !== "success" ||
      !repo(run.repository?.full_name) || typeof run.head_sha !== "string" || !SHA.test(run.head_sha)) {
    return false;
  }
  if (admission?.version !== 2 || publication?.version !== 1 ||
      admission.run !== run.id || publication.run !== run.id ||
      admission.attempt !== run.run_attempt || publication.attempt !== run.run_attempt ||
      admission.workflow_sha !== run.head_sha ||
      !positive(admission.issue) || publication.issue !== admission.issue ||
      !positive(publication.pull_request) || publication.author_id !== botUserId ||
      typeof admission.snapshot !== "string" || !DIGEST.test(admission.snapshot) ||
      typeof publication.head !== "string" || !SHA.test(publication.head)) return false;
  if (issue?.number !== admission.issue || issue.state !== "open" ||
      !Array.isArray(issue.labels) || !issue.labels.some((label) => label?.name === "factory:ready") ||
      snapshot(issue) !== admission.snapshot) return false;
  if (pr?.number !== publication.pull_request || pr.state !== "open" ||
      pr.user?.id !== botUserId || pr.base?.ref !== "main" ||
      pr.head?.ref !== `factory/issue-${issue.number}` ||
      !repo(pr.base?.repo?.full_name) || !repo(pr.head?.repo?.full_name) ||
      typeof pr.head?.sha !== "string" || !SHA.test(pr.head.sha)) return false;
  if (comparison?.base_commit?.sha !== publication.head ||
      comparison?.merge_base_commit?.sha !== publication.head ||
      comparison.status !== "identical" || comparison.total_commits !== 0 ||
      !Array.isArray(comparison.commits) || comparison.commits.length !== 0) return false;
  return pr.head.sha === publication.head;
}

module.exports = { admittedWorker, snapshot };
