"use strict";

const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const test = require("node:test");
const { checkValidation, publishValidation } = require("./factory_pr_integrity_gate.cjs");

const BASE = "a".repeat(40);
const HEAD = "b".repeat(40);
const MERGE_BASE = "c".repeat(40);
const manifest = "src/app/frontend/package.json";

test("integrity gate runs when a pull request is retargeted to main", () => {
  const workflow = readFileSync(join(__dirname, "../workflows/factory-pr-integrity-gate.yml"), "utf8");
  assert.match(workflow, /pull_request_target:\s*\n\s+branches:\s*\[main\]\s*\n\s+types:\s*\[[^\]]*\bedited\b/);
  assert.match(workflow, /^name: Factory PR Integrity Gate$/m);
  assert.match(workflow, /factory-pr-integrity-gate-\$\{\{/);
});

function fixture(files, options = {}) {
  const pr = {
    state: "open", changed_files: files.length,
    commits: options.messages?.length || 0, body: options.body,
    head: { ref: options.branch || "factory/issue-7", sha: HEAD },
    base: { ref: "main", sha: BASE },
  };
  const writes = [];
  let reads = 0;
  const context = {
    eventName: "pull_request_target", runId: 12, repo: { owner: "jplane", repo: "aw-test" },
    payload: { pull_request: { number: 7 } },
  };
  const github = {
    rest: {
      pulls: {
        listFiles: "files",
        listCommits: "commits",
        async get() {
          reads += 1;
          if (options.race && reads >= options.race) {
            return { data: { ...pr, head: { ...pr.head, sha: "d".repeat(40) } } };
          }
          return { data: pr };
        },
      },
      issues: {
        async get({ issue_number }) {
          return { data: { labels: issue_number === 9 ? [{ name: "security" }] : [] } };
        },
      },
      repos: {
        async compareCommits() {
          return { data: { merge_base_commit: options.missingBase ? {} : { sha: MERGE_BASE } } };
        },
        async getContent({ path, ref }) {
          if (options.missingContent) throw new Error("content unavailable");
          const changed = options.changed && ref === HEAD;
          const content = path.endsWith("package.json")
            ? JSON.stringify({ scripts: { test: changed ? "true" : "vitest" },
              dependencies: { library: ref } })
            : `[project]\ndependencies = ["${ref}"]\n[tool.coverage.report]\nfail_under = ${changed ? 0 : 80}\n`;
          return { data: { type: "file", encoding: "base64",
            content: Buffer.from(content).toString("base64") } };
        },
      },
      checks: {
        async create(args) { writes.push(args); return { data: { id: 1 } }; },
        async update(args) { writes.push(args); },
      },
    },
    async paginate(method) {
      return method === "files" ? files : (options.messages || []).map((message) => ({ commit: { message } }));
    },
    async graphql() {
      return { repository: { pullRequest: { closingIssuesReferences: {
        pageInfo: { hasNextPage: false },
        nodes: options.links || [],
      } } } };
    },
  };
  return { github, context, pr, writes, expectedHead: HEAD };
}

test("security issues cannot close through native links, PR bodies or commits", async () => {
  const native = { number: 9, repository: { nameWithOwner: "jplane/aw-test" },
    labels: { pageInfo: { hasNextPage: false }, nodes: [{ name: "security" }] } };
  for (const options of [
    { links: [native] },
    { body: "Closes #9" },
    { messages: ["Fixes jplane/aw-test#9"] },
    { messages: ["Resolves https://github.com/jplane/aw-test/issues/9"] },
  ]) {
    await assert.rejects(checkValidation(fixture([], options)), /must not close on merge/);
  }
  await checkValidation(fixture([], { body: "Related to #9\nCloses #8" }));
});

test("complete REST commit inventories are accepted at the 250-commit boundary", async () => {
  const input = fixture([], { messages: Array(250).fill("Update documentation") });
  await checkValidation(input);
  const incomplete = fixture([], { messages: Array(249).fill("Update documentation") });
  incomplete.pr.commits = 250;
  await assert.rejects(checkValidation(incomplete), /Incomplete PR commit messages/);
});

test("larger PRs validate every GraphQL commit page and reject incomplete inventories", async () => {
  const nodes = Array.from({ length: 251 }, (_, index) => ({
    commit: { oid: (index + 1).toString(16).padStart(40, "0"), message: "Update documentation" },
  }));
  nodes[250].commit.oid = HEAD;
  const input = fixture([], { branch: "human/change" });
  input.pr.commits = nodes.length;
  let lateMessage = "Update documentation";
  let incomplete = false;
  let duplicate = false;
  const cursors = [];
  const originalQuery = input.github.graphql;
  input.github.graphql = async (query, args) => {
    if (!query.includes("commits(first:100,after:$cursor)")) return originalQuery();
    const { cursor } = args;
    cursors.push(cursor);
    const start = cursor === null ? 0 : Number(cursor);
    const end = Math.min(start + 100, nodes.length);
    const commits = nodes.slice(start, end);
    if (end === nodes.length) {
      if (incomplete) commits.pop();
      else commits[commits.length - 1] = {
        commit: { oid: duplicate ? nodes[0].commit.oid : HEAD, message: lateMessage },
      };
    }
    return { repository: { pullRequest: { headRefOid: HEAD, commits: {
      totalCount: nodes.length, nodes: commits,
      pageInfo: { hasNextPage: end < nodes.length, endCursor: String(end) },
    } } } };
  };
  await checkValidation(input);
  assert.deepEqual(cursors, [null, "100", "200"]);
  lateMessage = "Fixes #9";
  await assert.rejects(checkValidation(input), /must not close on merge/);
  duplicate = true;
  await assert.rejects(checkValidation(input), /Incomplete PR commit messages/);
  incomplete = true;
  await assert.rejects(checkValidation(input), /Incomplete PR commit messages/);
});

test("dependency updates keep validation settings while changed settings fail", async () => {
  for (const path of [manifest, "src/app/backend/pyproject.toml",
    "frontend/package.json", "backend/pyproject.toml"]) {
    await checkValidation(fixture([{ filename: path }]));
    await assert.rejects(checkValidation(fixture([{ filename: path }], { changed: true })),
      /protected validation settings/);
  }
});

test("renames, incomplete inventories, missing evidence and head races fail closed", async () => {
  const renamed = fixture([{ filename: "renamed.json", previous_filename: manifest,
    status: "renamed" }], { missingContent: true });
  await assert.rejects(checkValidation(renamed), /content unavailable/);
  await assert.rejects(checkValidation(fixture([{ filename: "renamed.json", status: "renamed" }])),
    /incomplete changed-file list/);
  const incomplete = fixture([{ filename: manifest }]);
  incomplete.pr.changed_files = 2;
  await assert.rejects(checkValidation(incomplete), /incomplete changed-file list/);
  await assert.rejects(checkValidation(fixture([{ filename: manifest }], { missingBase: true })),
    /merge base/);
  await assert.rejects(checkValidation(fixture([{ filename: manifest }], { race: 2 })),
    /changed during validation/);
  const baseRace = fixture([{ filename: manifest }]);
  let reads = 0;
  baseRace.github.rest.pulls.get = async () => ({
    data: ++reads === 1 ? baseRace.pr : {
      ...baseRace.pr, base: { ...baseRace.pr.base, sha: "d".repeat(40) },
    },
  });
  await assert.rejects(checkValidation(baseRace), /changed during validation/);
});

test("non-worker PRs need no approval and the check is published for the head", async () => {
  const input = fixture([{ filename: manifest }], { branch: "human/change", changed: true });
  const failures = [];
  await publishValidation({ ...input, core: { setFailed(message) { failures.push(message); } } });
  assert.deepEqual(failures, []);
  assert.equal(input.writes[0].name, "factory-pr-integrity-gate");
  assert.equal(input.writes[0].head_sha, HEAD);
  assert.equal(input.writes[1].conclusion, "success");
  assert.equal(input.writes[1].output.title, "Factory PR integrity passed");
});

test("worker validation failures publish a failing independent check", async () => {
  const input = fixture([{ filename: manifest }], { changed: true });
  const failures = [];
  await publishValidation({ ...input, core: { setFailed(message) { failures.push(message); } } });
  assert.match(failures[0], /protected validation settings/);
  assert.equal(input.writes[1].conclusion, "failure");
  assert.equal(input.writes[1].output.title, "Factory PR integrity failed");
});

test("publishing preserves getter-backed GitHub context", async () => {
  const input = fixture([{ filename: manifest }]);
  const repo = input.context.repo;
  delete input.context.repo;
  Object.setPrototypeOf(input.context, { get repo() { return repo; } });
  input.github.rest.pulls.get = async (args) => {
    assert.equal(args.owner, repo.owner);
    assert.equal(args.repo, repo.repo);
    return { data: input.pr };
  };
  await publishValidation({ ...input, core: { setFailed(message) { assert.fail(message); } } });
  assert.equal(input.writes[1].conclusion, "success");
});

test("manual dispatch accepts only a PR number on trusted main", async () => {
  const input = fixture([]);
  input.context.eventName = "workflow_dispatch";
  input.context.ref = "refs/heads/main";
  input.context.payload = { inputs: { pull_request_number: "7" } };
  await publishValidation({ ...input, core: { setFailed() {} } });
  for (const value of ["0", "01", "1.5", " 7 ", null, {}]) {
    input.context.payload.inputs.pull_request_number = value;
    await assert.rejects(publishValidation({ ...input }), /positive safe-integer/);
  }
  input.context.ref = "refs/heads/other";
  await assert.rejects(publishValidation({ ...input }), /trusted|main/);
});
