"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { reviewTier, ownerApproved, validationSettings, checkReview } = require("./factory_review.cjs");

test("routine feature changes are Tier 1; mixed and renamed sensitive changes are Tier 2", () => {
  assert.equal(reviewTier([{ filename: "frontend/src/components/Widget.tsx" },
    { filename: "factory-dashboard/README.md" }]), 1);
  for (const filename of ["factory-dashboard/server.py", "backend/app/main.py",
    "backend/app/reports/routes.py", "backend/app/project_model.py",
    "backend/migrations/versions/0002.py", "frontend/package-lock.json", "backend/uv.lock"]) {
    assert.equal(reviewTier([{ filename: "factory-dashboard/app.js" }, { filename }]), 2);
    assert.equal(reviewTier([{ filename: "docs/old.md", previous_filename: filename }]), 2);
  }
});

const approval = { id: 1, state: "APPROVED", commit_id: "head",
  user: { login: "jplane", type: "User" } };

test("sensitive review requires independent designated human approval on the current head", () => {
  assert.equal(ownerApproved([approval], "head", "github-actions[bot]"), true);
  assert.equal(ownerApproved([approval], "new-head", "github-actions[bot]"), false);
  assert.equal(ownerApproved([approval], "head", "jplane"), false);
  assert.equal(ownerApproved([{ ...approval, user: { login: "other", type: "User" } }],
    "head", "github-actions[bot]"), false);
  assert.equal(ownerApproved([{ ...approval, user: { login: "jplane", type: "Bot" } }],
    "head", "github-actions[bot]"), false);
  for (const state of ["DISMISSED", "CHANGES_REQUESTED"]) {
    assert.equal(ownerApproved([approval, { ...approval, id: 2, state }],
      "head", "github-actions[bot]"), false);
  }
  assert.equal(ownerApproved([approval, { ...approval, id: 2, state: "COMMENTED" }],
    "head", "github-actions[bot]"), true);
});

function fixture(files, reviews = [], nextHead = "head") {
  let calls = 0;
  const failures = [];
  const pr = { head: { ref: "factory/issue-67", sha: "head" },
    changed_files: files.length, user: { login: "github-actions[bot]" } };
  const summary = {
    addHeading() { return this; }, addRaw() { return this; }, async write() {},
  };
  const listFiles = Symbol("files"), listReviews = Symbol("reviews");
  return {
    failures, pr,
    context: { repo: { owner: "jplane", repo: "aw-test" },
      payload: { pull_request: { number: 67 } } },
    core: { info() {}, summary, setFailed(message) { failures.push(message); } },
    github: {
      rest: { pulls: { listFiles, listReviews, async get() {
        calls += 1;
        return { data: calls === 1 ? pr : { ...pr, head: { ...pr.head, sha: nextHead } } };
      } } },
      async paginate(method) { return method === listFiles ? files : reviews; },
    },
  };
}

test("gate fails sensitive work without fresh approval and detects head races", async () => {
  const missing = fixture([{ filename: "factory-dashboard/server.py" }]);
  await checkReview(missing);
  assert.match(missing.failures[0], /approval/);
  const approved = fixture([{ filename: "factory-dashboard/server.py" }], [approval]);
  await checkReview(approved);
  assert.deepEqual(approved.failures, []);
  const raced = fixture([{ filename: "factory-dashboard/server.py" }], [approval], "new");
  await checkReview(raced);
  assert.match(raced.failures[0], /head changed/);
});

test("gate rejects incomplete file evidence instead of defaulting to routine", async () => {
  const incomplete = fixture([{ filename: "factory-dashboard/app.js" }]);
  incomplete.pr.changed_files = 2;
  await assert.rejects(checkReview(incomplete), /incomplete/);
});

test("dependency proposals cannot modify validation commands or Python tool settings", async () => {
  const base = '[project]\ndependencies = ["old"]\n[tool.coverage.report]\nfail_under = 80\n';
  const deps = base.replace('"old"', '"new"');
  assert.equal(validationSettings("backend/pyproject.toml", base),
    validationSettings("backend/pyproject.toml", deps));
  assert.notEqual(validationSettings("backend/pyproject.toml", base),
    validationSettings("backend/pyproject.toml", base.replace("80", "0")));
  const unchanged = fixture([{ filename: "frontend/package.json" }], [approval]);
  unchanged.pr.base = { sha: "base" };
  unchanged.github.rest.repos = { async getContent({ ref }) {
    return { data: { type: "file", encoding: "base64", content: Buffer.from(JSON.stringify({
      scripts: { test: "vitest" }, dependencies: { example: ref },
    })).toString("base64") } };
  } };
  await checkReview(unchanged);
  assert.deepEqual(unchanged.failures, []);
  unchanged.github.rest.repos.getContent = async ({ ref }) => ({
    data: { type: "file", encoding: "base64",
      content: Buffer.from(JSON.stringify({ scripts: { test: ref === "base" ? "vitest" : "true" } }))
        .toString("base64") },
  });
  await assert.rejects(checkReview(unchanged), /protected validation settings/);
});
