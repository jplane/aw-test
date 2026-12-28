"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { checkAutomationApp } = require("./standard_app_preflight.cjs");

function fixture() {
  const f = {
    context: { eventName: "workflow_dispatch", ref: "refs/heads/main", repo: { owner: "jplane", repo: "aw-test" } },
    appSlug: "test-factory", installationId: "123",
    app: { id: 6427084, slug: "test-factory", owner: { login: "jplane" },
      permissions: { contents: "write", issues: "write", metadata: "read", pull_requests: "write" },
      events: [] },
    repositories: { total_count: 1, repositories: [{ full_name: "jplane/aw-test" }] },
    bot: { id: 456, login: "test-factory[bot]", type: "Bot" },
  };
  f.github = {
    async request(route) {
      if (route === "GET /apps/{app_slug}") return { data: f.app };
      if (route === "GET /installation/repositories") return { data: f.repositories };
      throw new Error("Unexpected request.");
    },
    rest: { users: { async getByUsername() { return { data: f.bot }; } } },
  };
  return f;
}

test("confirms the pinned App, repository-scoped token and bot identity", async () => {
  const f = fixture();
  assert.deepEqual(await checkAutomationApp(f), { appId: 6427084, appSlug: "test-factory", botUserId: 456 });
});

test("rejects untrusted invocation, wrong App or broadened permissions", async () => {
  for (const mutate of [
    (f) => { f.context.ref = "refs/heads/other"; },
    (f) => { f.context.eventName = "pull_request"; },
    (f) => { f.context.repo.repo = "other"; },
    (f) => { f.app.id++; },
    (f) => { f.app.owner.login = "other"; },
    (f) => { f.app.permissions.contents = "read"; },
    (f) => { f.app.permissions.administration = "write"; },
    (f) => { f.app.events.push("push"); },
    (f) => { f.installationId = "not-a-number"; },
    (f) => { f.repositories.total_count = 2; },
    (f) => { f.repositories.repositories[0].full_name = "jplane/other"; },
    (f) => { f.bot.id = 0; },
  ]) {
    const f = fixture();
    mutate(f);
    await assert.rejects(checkAutomationApp(f));
  }
});
