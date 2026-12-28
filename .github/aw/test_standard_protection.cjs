"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { exclusiveProtection, auditProtection } = require("./standard_protection.cjs");

function fixture(branch = "factory/automation-ledger") {
  const include = branch === "factory/automation-ledger" ?
    "refs/heads/factory/automation-ledger" : "refs/heads/factory/issue-*";
  const rules = [{ type: "creation" }, {
    type: "update", parameters: { update_allows_fetch_and_merge: false },
  }, { type: "deletion" }];
  return {
    branch, rulesetId: 7, appId: 42,
    repository: { full_name: "jplane/aw-test", fork: false },
    ruleset: {
      id: 7, target: "branch", source_type: "Repository", source: "jplane/aw-test", enforcement: "active",
      bypass_actors: [{ actor_type: "Integration", actor_id: 42, bypass_mode: "always" }],
      conditions: { ref_name: { include: [include], exclude: [] } }, rules,
    },
    effective: rules.map((rule) => ({
      ...structuredClone(rule), ruleset_id: 7, ruleset_source_type: "Repository", ruleset_source: "jplane/aw-test",
    })),
  };
}

test("requires active App-only creation, update and deletion rules for each boundary", () => {
  assert.equal(exclusiveProtection(fixture()), true);
  assert.equal(exclusiveProtection(fixture("factory/issue-123")), true);
  assert.equal(exclusiveProtection(fixture("factory/issue-x")), false);
  const omitted = fixture();
  delete omitted.ruleset.rules[1].parameters;
  delete omitted.effective[1].parameters;
  assert.equal(exclusiveProtection(omitted), true);
});

test("rejects broader bypass, refs, incomplete metadata and permissive updates", () => {
  for (const mutate of [
    (x) => { delete x.ruleset.bypass_actors; },
    (x) => { x.ruleset.bypass_actors.push({ actor_type: "RepositoryRole", actor_id: 5, bypass_mode: "always" }); },
    (x) => { x.ruleset.bypass_actors[0].bypass_mode = "pull_request"; },
    (x) => { x.ruleset.bypass_actors[0].actor_id = 43; },
    (x) => { x.ruleset.conditions.ref_name.include = ["refs/heads/factory/*"]; },
    (x) => { x.ruleset.conditions.ref_name.exclude = ["refs/heads/factory/automation-ledger"]; },
    (x) => { x.ruleset.enforcement = "evaluate"; },
    (x) => { x.repository.fork = true; },
    (x) => { x.repository.parent = { full_name: "other/repo" }; },
    (x) => { x.ruleset.rules[1].parameters.update_allows_fetch_and_merge = true; },
    (x) => { x.effective[1].parameters.unexpected = true; },
    (x) => { x.effective.pop(); },
    (x) => { x.effective[0].ruleset_id = 8; },
  ]) {
    const input = fixture();
    mutate(input);
    assert.equal(exclusiveProtection(input), false);
  }
});

test("audits API evidence and fails closed if it is absent", async () => {
  const data = fixture();
  const github = {
    request: async () => ({ data: data.ruleset }),
    paginate: async () => data.effective,
    rest: { repos: {
      get: async () => ({ data: data.repository }),
      getRulesForBranch() {},
    } },
  };
  assert.equal(await auditProtection({ github, rulesetId: 7, appId: 42, branch: data.branch }), true);
  delete data.ruleset.bypass_actors;
  await assert.rejects(auditProtection({ github, rulesetId: 7, appId: 42, branch: data.branch }));
  await assert.rejects(auditProtection({ github, rulesetId: 7, appId: 42, branch: "main" }), /Invalid/);
});
