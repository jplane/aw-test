"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const { publishStandardGate } = require("./standard_gate.cjs");

function fixture() {
  const head = "a".repeat(40), base = "b".repeat(40);
  const state = {
    pr: { number: 19, state: "open", draft: false,
      base: { ref: "main", sha: base, repo: { full_name: "jplane/aw-test" } },
      head: { sha: head, ref: "factory/issue-7", repo: { full_name: "jplane/aw-test" } },
      user: { id: 42 }, changed_files: 1 },
    bot: { id: 42, type: "Bot", login: "factory-bot[bot]" },
    files: [{ filename: "src/app/frontend/src/projects/Projects.tsx", status: "modified" }],
    admitted: { head, base, issue: 7, run: 12 }, review: true,
    decision: { state: "accepted" }, created: [], updated: [], warnings: [],
    admissions: 0, reviews: 0,
  };
  const listFiles = Symbol("files");
  const github = {
    rest: {
      users: { async getByUsername() { return { data: state.bot }; } },
      pulls: { listFiles, async get() { return { data: state.pr }; } },
      checks: {
        async create(input) { state.created.push(input); return { data: { id: 1 } }; },
        async update(input) { state.updated.push(input); },
      },
    },
    async paginate(method) {
      assert.equal(method, listFiles);
      return state.files;
    },
  };
  const args = {
    github, context: { repo: { owner: "jplane", repo: "aw-test" }, ref: "refs/heads/main", runId: 55 },
    core: { warning(message) { state.warnings.push(message); } },
    pullRequest: 19, appSlug: "factory-bot", activatedAt: "2026-12-28T00:00:00Z",
    async readAdmission() { state.admissions++; return { ...state.admitted }; },
    async readReview() { state.reviews++; return state.review; },
    async readOwnerReview() { return state.decision; },
  };
  return { state, args, head, base };
}

test("requires revalidated admission and Copilot approval before candidate success", async () => {
  const f = fixture();
  await publishStandardGate(f.args);
  assert.equal(f.state.created[0].head_sha, f.head);
  assert.equal(f.state.created[0].status, "in_progress");
  assert.equal(f.state.updated[0].conclusion, "success");
  assert.equal(f.state.admissions, 2);
  assert.equal(f.state.reviews, 2);
  const pending = fixture();
  pending.state.review = false;
  await publishStandardGate(pending.args);
  assert.equal(pending.state.updated[0].conclusion, "failure");
});

test("does not pass through non-App PRs and retains owner review for elevated App PRs", async () => {
  const ordinary = fixture();
  ordinary.state.pr.user.id = 88;
  await publishStandardGate(ordinary.args);
  assert.equal(ordinary.state.updated[0].conclusion, "failure");
  assert.equal(ordinary.state.admissions, 0);
  const elevated = fixture();
  elevated.state.files[0].filename = "src/app/frontend/src/api.ts";
  elevated.state.decision.state = "approval_required";
  await publishStandardGate(elevated.args);
  assert.equal(elevated.state.updated[0].conclusion, "failure");
  elevated.state.decision.state = "accepted";
  await publishStandardGate(elevated.args);
  assert.equal(elevated.state.updated[1].conclusion, "success");
  assert.equal(elevated.state.admissions, 0);
});

test("fails closed on incomplete evidence, drafts and races", async () => {
  for (const change of [
    (f) => { f.state.pr.changed_files = 2; },
    (f) => { f.state.pr.draft = true; },
    (f) => { f.state.pr.head.ref = "other-branch"; },
    (f) => { f.state.pr.head.repo.full_name = "someone/aw-test"; },
    (f) => { f.state.admitted.head = "c".repeat(40); },
    (f) => { f.args.readAdmission = async () => { throw new Error("unavailable"); }; },
    (f) => { f.args.readReview = async () => { f.state.pr.base.sha = "c".repeat(40); return true; }; },
  ]) {
    const f = fixture();
    change(f);
    await publishStandardGate(f.args);
    assert.equal(f.state.updated[0].conclusion, "failure");
  }
});

test("refuses an unverified App identity or untrusted workflow context", async () => {
  const badBot = fixture();
  badBot.state.bot.type = "User";
  await assert.rejects(publishStandardGate(badBot.args), /App identity/);
  assert.equal(badBot.state.created.length, 0);
  const untrusted = fixture();
  untrusted.args.context.ref = "refs/heads/feature";
  await assert.rejects(publishStandardGate(untrusted.args), /invocation/);
  assert.equal(untrusted.state.created.length, 0);
});

test("the prototype workflow cannot run on its declared triggers", () => {
  const workflow = fs.readFileSync(path.join(__dirname, "../workflows/factory-standard-gate.yml"), "utf8");
  assert.match(workflow, /if: github\.event_name == 'disabled_factory_standard_gate'/);
  assert.doesNotMatch(workflow, /^\s+disabled_factory_standard_gate:/m);
});
