"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const { requestProbeReview, requestMaintainerProbeReview } = require("./standard_app_review_probe.cjs");

function fixture() {
  const head = "a".repeat(40);
  const f = {
    appSlug: "aw-test-factory-automation", installationId: "123", pullRequest: "144", expectedHead: head,
    context: { eventName: "workflow_dispatch", ref: "refs/heads/main", actor: "jplane",
      repo: { owner: "jplane", repo: "aw-test" } },
    actorId: "3279259", triggeringActor: "jplane",
    app: { id: 6427084, slug: "aw-test-factory-automation", owner: { login: "jplane" },
      permissions: { contents: "write", issues: "write", metadata: "read", pull_requests: "write" },
      events: [] },
    bot: { id: 374531183, login: "aw-test-factory-automation[bot]", type: "Bot" },
    user: { id: 3279259, login: "jplane", type: "User" },
    pr: { number: 144, state: "open", draft: true, user: { id: 374531183 },
      head: { sha: head, ref: "factory/app-probe-99-1", repo: { full_name: "jplane/aw-test" } },
      base: { ref: "main", repo: { full_name: "jplane/aw-test" } } },
    result: { status: 201, data: { node_id: "request-id", state: "PENDING" } },
    requests: [], reads: 0,
  };
  f.github = {
    async request(route, args) {
      if (route === "GET /apps/{app_slug}") return { data: f.app };
      if (route === "GET /installation/repositories") {
        return { data: { total_count: 1, repositories: [{ full_name: "jplane/aw-test" }] } };
      }
      if (route === "POST /repos/{owner}/{repo}/pulls/{pull_number}/copilot-code-review") {
        f.requests.push(args);
        if (f.error) throw f.error;
        return f.result;
      }
      throw new Error("Unexpected request.");
    },
    rest: {
      users: { async getByUsername() { return { data: f.bot }; },
        async getAuthenticated() { return { data: f.user }; } },
      pulls: { async get() {
        f.reads++;
        if (f.changeAfterRequest && f.reads > 1) f.pr.head.sha = "b".repeat(40);
        return { data: f.pr };
      } },
    },
  };
  return f;
}

test("requests a review only for the selected App-authored draft probe", async () => {
  const f = fixture();
  assert.deepEqual(await requestProbeReview(f), { status: "requested", pullRequest: 144, head: f.expectedHead });
  assert.equal(f.reads, 2);
  assert.deepEqual(f.requests, [{ owner: "jplane", repo: "aw-test", pull_number: 144,
    headers: { "X-GitHub-Api-Version": "2026-03-10" } }]);
});

test("requires the designated maintainer and trusted dispatch for user-token requests", async () => {
  const valid = fixture();
  assert.deepEqual(await requestMaintainerProbeReview(valid),
    { status: "requested", pullRequest: 144, head: valid.expectedHead });
  for (const mutate of [
    (f) => { f.user.id++; },
    (f) => { f.user.type = "Bot"; },
    (f) => { f.context.ref = "refs/heads/other"; },
    (f) => { f.context.eventName = "pull_request"; },
    (f) => { f.context.actor = "other"; },
    (f) => { f.actorId = "1"; },
    (f) => { f.triggeringActor = "other"; },
    (f) => { f.pr.head.ref = "factory/issue-144"; },
  ]) {
    const f = fixture();
    mutate(f);
    await assert.rejects(requestMaintainerProbeReview(f));
    assert.deepEqual(f.requests, []);
  }
});

test("isolates the requester secret and checks dispatcher and rerunner before the job", () => {
  const workflow = fs.readFileSync(path.join(__dirname, "../workflows/factory-app-review-probe.yml"), "utf8");
  const job = workflow.split("\n  maintainer-probe:\n")[1];
  assert.ok(job);
  const condition = job.match(/^    if: >-\n((?:      .+\n)+)/m);
  assert.ok(condition);
  assert.equal(condition[1].trim().replace(/\s+/g, " "),
    "github.repository == 'jplane/aw-test' && github.ref == 'refs/heads/main' && " +
    "inputs.requester == 'maintainer' && github.actor_id == '3279259' && " +
    "github.actor == 'jplane' && github.triggering_actor == 'jplane'");
  assert.match(job, /environment: factory-copilot-review-requester/);
  assert.doesNotMatch(workflow.split("\n  maintainer-probe:\n")[0], /FACTORY_COPILOT_REVIEW_TOKEN/);
  assert.doesNotMatch(workflow, /^concurrency:/m);
  assert.match(workflow.split("\n  maintainer-probe:\n")[0], /group: factory-app-review-probe-app/);
  assert.match(job, /group: factory-app-review-probe-maintainer/);
});

test("rejects other PRs and malformed targets before requesting review", async () => {
  for (const mutate of [
    (f) => { f.context.ref = "refs/heads/other"; },
    (f) => { f.pullRequest = "144/other"; },
    (f) => { f.pr.user.id++; },
    (f) => { f.pr.draft = false; },
    (f) => { f.pr.head.ref = "factory/issue-144"; },
    (f) => { f.pr.head.sha = "b".repeat(40); },
    (f) => { f.pr.base.repo.full_name = "jplane/other"; },
  ]) {
    const f = fixture();
    mutate(f);
    await assert.rejects(requestProbeReview(f));
    assert.deepEqual(f.requests, []);
  }
});

test("distinguishes an existing request from uncertain failures", async () => {
  const pending = fixture();
  pending.error = { status: 409, response: { data: { failure_reason: "REQUEST_CONFLICT" } } };
  assert.deepEqual(await requestProbeReview(pending),
    { status: "already_pending", pullRequest: 144, head: pending.expectedHead });
  const uncertain = fixture();
  uncertain.error = { status: 503 };
  await assert.rejects(requestProbeReview(uncertain));
  assert.equal(uncertain.requests.length, 1);
  const changed = fixture();
  changed.changeAfterRequest = true;
  await assert.rejects(requestProbeReview(changed), /selected App-authored draft/);
  assert.equal(changed.requests.length, 1);
});
