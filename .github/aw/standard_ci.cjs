"use strict";

const { createHash } = require("node:crypto");

const SHA = /^[a-f0-9]{40}$/;
const REQUIRED = ["backend", "dashboard", "factory-policy", "frontend"];
const ACTIONS_APP_ID = 15368;

function classifyCI({ head, checks, complete }) {
  if (typeof head !== "string" || !SHA.test(head) ||
      complete !== true || !Array.isArray(checks) || checks.length >= 1000) {
    return { status: "blocked", reason: "Incomplete CI evidence." };
  }
  const selected = [];
  for (const name of REQUIRED) {
    const matches = checks.filter((check) =>
      check?.name === name && check.app?.id === ACTIONS_APP_ID && check.head_sha === head);
    if (!matches.length) return { status: "waiting", reason: `Missing ${name}.` };
    const ids = new Set();
    for (const check of matches) {
      if (!Number.isSafeInteger(check.id) || check.id < 1 || ids.has(check.id)) {
        return { status: "blocked", reason: `Invalid ${name} inventory.` };
      }
      ids.add(check.id);
      if (["queued", "in_progress", "waiting", "pending", "requested"].includes(check.status)) {
        return { status: "waiting", reason: `${name} is pending.` };
      }
      if (check.status !== "completed" || typeof check.started_at !== "string" ||
          !Number.isFinite(Date.parse(check.started_at))) {
        return { status: "blocked", reason: `Invalid ${name} state.` };
      }
    }
    matches.sort((a, b) => Date.parse(b.started_at) - Date.parse(a.started_at));
    if (matches.length > 1 && Date.parse(matches[0].started_at) === Date.parse(matches[1].started_at)) {
      return { status: "blocked", reason: `Ambiguous ${name} history.` };
    }
    selected.push(matches[0]);
  }
  if (selected.some((check) => !["success", "failure"].includes(check.conclusion))) {
    return { status: "blocked", reason: "A required check did not complete normally." };
  }
  const failures = selected.filter((check) => check.conclusion === "failure");
  if (!failures.length) return { status: "passed" };
  const fingerprint = createHash("sha256").update(JSON.stringify([
    head, failures.map(({ name, id }) => [name, id]),
  ])).digest("hex");
  return { status: "repair", fingerprint, checks: failures.map(({ name, id }) => ({ name, id })) };
}

async function ciEvidence({ github, pullRequest, head, base }) {
  if (!Number.isSafeInteger(pullRequest) || pullRequest < 1 ||
      typeof head !== "string" || !SHA.test(head) ||
      typeof base !== "string" || !SHA.test(base)) {
    throw new Error("Invalid CI target.");
  }
  const repo = { owner: "jplane", repo: "aw-test" };
  const checks = await github.paginate(github.rest.checks.listForRef, {
    ...repo, ref: head, filter: "all", per_page: 100,
  });
  const { data: latest } = await github.rest.pulls.get({ ...repo, pull_number: pullRequest });
  if (latest.state !== "open" || latest.head?.sha !== head || latest.base?.sha !== base) {
    throw new Error("PR revision changed during CI evaluation.");
  }
  return classifyCI({ head, checks, complete: true });
}

module.exports = { classifyCI, ciEvidence };
