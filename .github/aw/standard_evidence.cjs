"use strict";

const fs = require("node:fs");
const path = require("node:path");
const { admittedWorker, snapshot } = require("./standard_admission.cjs");
const { workerReceipt } = require("./standard_artifacts.cjs");
const { standardFiles, workerPolicy } = require("./standard_scope.cjs");

function runHint(body) {
  if (typeof body !== "string" || body.length > 65536) throw new Error("Missing worker provenance hint.");
  const markers = [...body.matchAll(/<!--\s*gh-aw-execution:\s*(\{[^\r\n]*\})\s*-->/g)];
  if (markers.length !== 1) throw new Error("Missing or ambiguous worker provenance hint.");
  const hint = JSON.parse(markers[0][1]);
  if (hint.repository !== "jplane/aw-test" || hint.aw_workflow_id !== "factory-coding-worker" ||
      typeof hint.run_id !== "string" || !/^[1-9]\d*$/.test(hint.run_id) ||
      typeof hint.run_attempt !== "string" || !/^[1-9]\d*$/.test(hint.run_attempt) ||
      !Number.isSafeInteger(Number(hint.run_id)) || !Number.isSafeInteger(Number(hint.run_attempt))) {
    throw new Error("Invalid worker provenance hint.");
  }
  return { runId: Number(hint.run_id), attempt: Number(hint.run_attempt) };
}

async function standardEvidence({ github, pullRequest, activatedAt, botUserId, loadReceipt = workerReceipt }) {
  if (!Number.isSafeInteger(pullRequest) || pullRequest < 1) throw new Error("Invalid PR number.");
  const repo = { owner: "jplane", repo: "aw-test" };
  const { data: pr } = await github.rest.pulls.get({ ...repo, pull_number: pullRequest });
  if (pr.number !== pullRequest) throw new Error("PR lookup returned a different target.");
  const hint = runHint(pr.body);
  const { data: run } = await github.rest.actions.getWorkflowRun({ ...repo, run_id: hint.runId });
  if (run.id !== hint.runId || run.run_attempt !== hint.attempt ||
      run.status !== "completed" || run.conclusion !== "success") {
    throw new Error("Worker run is not complete and successful.");
  }
  const admission = await loadReceipt({ github, run, kind: "admission" });
  const publication = await loadReceipt({ github, run, kind: "publication" });
  if (!Number.isSafeInteger(admission.issue) || admission.issue < 1 ||
      typeof publication?.head !== "string" || !/^[a-f0-9]{40}$/.test(publication.head) ||
      typeof pr.head?.sha !== "string" || !/^[a-f0-9]{40}$/.test(pr.head.sha)) {
    throw new Error("Invalid admitted issue or publication head.");
  }
  const { data: issue } = await github.rest.issues.get({ ...repo, issue_number: admission.issue });
  const files = await github.paginate(github.rest.pulls.listFiles, { ...repo, pull_number: pullRequest, per_page: 100 });
  const events = await github.paginate(github.rest.issues.listEvents, { ...repo, issue_number: admission.issue, per_page: 100 });
  const runTime = Date.parse(run.created_at);
  if (!Number.isFinite(runTime) || events.some((event) => {
    const relevant = ["closed", "reopened"].includes(event.event) ||
      (event.event === "unlabeled" && event.label?.name === "factory:ready");
    if (!relevant) return false;
    const time = Date.parse(event.created_at);
    return !Number.isFinite(time) || time >= runTime;
  })) throw new Error("Issue admission was revoked or cannot be verified.");
  const { data: comparison } = await github.rest.repos.compareCommits({
    ...repo, base: publication.head, head: pr.head.sha, per_page: 100,
  });
  const policy = workerPolicy(fs.readFileSync(path.join(__dirname, "../workflows/factory-coding-worker.lock.yml"), "utf8"));
  if (!admittedWorker({ run, admission, publication, issue, pr, comparison, activatedAt, botUserId }) ||
      !standardFiles(files, pr.changed_files, policy)) throw new Error("PR is not an admitted standard-scope worker proposal.");
  const { data: latest } = await github.rest.pulls.get({ ...repo, pull_number: pullRequest });
  const { data: latestIssue } = await github.rest.issues.get({ ...repo, issue_number: admission.issue });
  if (latest.state !== "open" || latest.head.sha !== pr.head.sha || latest.base.sha !== pr.base.sha ||
      latestIssue.state !== "open" || snapshot(latestIssue) !== admission.snapshot ||
      !latestIssue.labels?.some((label) => label.name === "factory:ready")) {
    throw new Error("Worker evidence changed during evaluation.");
  }
  return { issue: admission.issue, pullRequest, head: pr.head.sha, base: pr.base.sha, run: run.id };
}

module.exports = { runHint, standardEvidence };
