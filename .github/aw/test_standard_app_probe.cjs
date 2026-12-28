"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { createAppProbe } = require("./standard_app_probe.cjs");

function fixture() {
  const base = "a".repeat(40), head = "b".repeat(40);
  const f = {
    appSlug: "aw-test-factory-automation", installationId: "123", runAttempt: "1",
    context: { eventName: "workflow_dispatch", ref: "refs/heads/main", runId: 99,
      sha: base, repo: { owner: "jplane", repo: "aw-test" } },
    app: { id: 6427084, slug: "aw-test-factory-automation", owner: { login: "jplane" },
      permissions: { contents: "write", issues: "write", metadata: "read", pull_requests: "write" },
      events: [] },
    bot: { id: 374531183, login: "aw-test-factory-automation[bot]", type: "Bot" },
    main: base, existing: false, writes: [], commit: { sha: head,
      commit: { verification: { verified: true, reason: "valid" } }, author: { id: 374531183, type: "Bot" },
      parents: [{ sha: base }] },
    pr: { number: 123, state: "open", draft: true, user: { id: 374531183 },
      head: { sha: head, ref: "factory/app-probe-99-1", repo: { full_name: "jplane/aw-test" } },
      base: { ref: "main", repo: { full_name: "jplane/aw-test" } } },
  };
  f.github = {
    async request(route) {
      if (route === "GET /apps/{app_slug}") return { data: f.app };
      if (route === "GET /installation/repositories") {
        return { data: { total_count: 1, repositories: [{ full_name: "jplane/aw-test" }] } };
      }
      throw new Error("Unexpected request.");
    },
    async graphql(_query, { input }) {
      f.writes.push({ operation: "commit", input });
      return { createCommitOnBranch: { commit: { oid: head } } };
    },
    rest: {
      users: { async getByUsername() { return { data: f.bot }; } },
      repos: {
        async getBranch() { return { data: { commit: { sha: f.main } } }; },
        async getContent() { if (f.existing) return { data: {} }; throw { status: 404 }; },
        async getCommit() { return { data: f.commit }; },
      },
      git: { async createRef(input) {
        f.writes.push({ operation: "ref", input });
        return { data: { ref: input.ref, object: { sha: input.sha } } };
      } },
      pulls: { async create(input) { f.writes.push({ operation: "pr", input }); return { data: f.pr }; } },
    },
  };
  return f;
}

test("publishes only a signed, expected-head draft probe for the verified App", async () => {
  const f = fixture();
  assert.deepEqual(await createAppProbe(f), {
    branch: "factory/app-probe-99-1", head: "b".repeat(40), pullRequest: 123,
  });
  assert.deepEqual(f.writes.map((entry) => entry.operation), ["ref", "commit", "pr"]);
  const commit = f.writes[1].input;
  assert.equal(commit.expectedHeadOid, f.context.sha);
  assert.equal(commit.branch.branchName, "factory/app-probe-99-1");
  assert.equal(commit.fileChanges.additions[0].path, "docs/factory/.app-probe-99-1.md");
  assert.equal(Buffer.from(commit.fileChanges.additions[0].contents, "base64").toString(),
    "Temporary App event probe for run 99-1. Do not merge.\n");
  assert.equal(f.writes[2].input.head, "factory/app-probe-99-1");
  assert.equal(f.writes[2].input.base, "main");
  assert.equal(f.writes[2].input.draft, true);
  assert.match(f.writes[2].input.title, /^DO NOT MERGE/);
});

test("rejects unsafe invocation or a pre-existing probe before any write", async () => {
  for (const mutate of [
    (f) => { f.context.ref = "refs/heads/other"; },
    (f) => { f.bot.id++; },
    (f) => { f.runAttempt = "1/other"; },
    (f) => { f.main = "c".repeat(40); },
    (f) => { f.existing = true; },
    (f) => { f.github.rest.repos.getContent = async () => { throw { status: 403 }; }; },
  ]) {
    const f = fixture();
    mutate(f);
    await assert.rejects(createAppProbe(f));
    assert.deepEqual(f.writes, []);
  }
});

test("does not create a PR when commit verification fails", async () => {
  for (const mutate of [
    (f) => { f.commit.commit.verification.verified = false; },
    (f) => { f.commit.commit.verification.reason = "unknown_key"; },
    (f) => { f.commit.author.id++; },
    (f) => { f.commit.parents[0].sha = "c".repeat(40); },
  ]) {
    const f = fixture();
    mutate(f);
    await assert.rejects(createAppProbe(f), /commit identity, signature, or parent/);
    assert.deepEqual(f.writes.map((entry) => entry.operation), ["ref", "commit"]);
  }
});

test("rejects a PR that is not the expected App-authored draft", async () => {
  const f = fixture();
  f.pr.draft = false;
  await assert.rejects(createAppProbe(f), /PR identity/);
});
