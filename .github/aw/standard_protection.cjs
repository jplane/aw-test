"use strict";

const REPO = { owner: "jplane", repo: "aw-test" };
const RULES = ["creation", "update", "deletion"];

function exclusiveProtection({ repository, ruleset, effective, rulesetId, appId, branch }) {
  const expected = branch === "factory/automation-ledger" ?
    "refs/heads/factory/automation-ledger" :
    /^factory\/issue-[1-9][0-9]*$/.test(branch || "") ? "refs/heads/factory/issue-*" : null;
  if (!expected || !Number.isSafeInteger(rulesetId) || rulesetId < 1 ||
      !Number.isSafeInteger(appId) || appId < 1 ||
      repository?.full_name !== "jplane/aw-test" || repository.fork !== false ||
      repository.parent != null || !ruleset ||
      ruleset.id !== rulesetId || ruleset.target !== "branch" ||
      ruleset.source_type !== "Repository" || ruleset.source !== "jplane/aw-test" ||
      ruleset.enforcement !== "active" ||
      !Array.isArray(ruleset.bypass_actors) || ruleset.bypass_actors.length !== 1 ||
      ruleset.bypass_actors[0].actor_type !== "Integration" ||
      ruleset.bypass_actors[0].actor_id !== appId ||
      ruleset.bypass_actors[0].bypass_mode !== "always" ||
      !Array.isArray(ruleset.conditions?.ref_name?.include) ||
      ruleset.conditions.ref_name.include.length !== 1 ||
      ruleset.conditions.ref_name.include[0] !== expected ||
      !Array.isArray(ruleset.conditions.ref_name.exclude) ||
      ruleset.conditions.ref_name.exclude.length !== 0 ||
      !Array.isArray(ruleset.rules) || !Array.isArray(effective) || effective.length >= 1000) {
    return false;
  }
  for (const type of RULES) {
    const declared = ruleset.rules.filter((rule) => rule?.type === type);
    const applied = effective.filter((rule) => rule?.type === type &&
      rule.ruleset_id === rulesetId && rule.ruleset_source_type === "Repository" &&
      rule.ruleset_source === "jplane/aw-test");
    if (declared.length !== 1 || applied.length !== 1) return false;
    if (type === "update") {
      for (const rule of [declared[0], applied[0]]) {
        const parameters = rule.parameters;
        if (parameters != null && (typeof parameters !== "object" || Array.isArray(parameters) ||
            Object.keys(parameters).some((key) => key !== "update_allows_fetch_and_merge") ||
            (parameters.update_allows_fetch_and_merge !== undefined &&
             parameters.update_allows_fetch_and_merge !== false))) return false;
      }
    }
  }
  return true;
}

// The caller must use an administrator identity that can read bypass actors.
async function auditProtection({ github, rulesetId, appId, branch }) {
  if (!Number.isSafeInteger(rulesetId) || rulesetId < 1 ||
      !Number.isSafeInteger(appId) || appId < 1 ||
      !(branch === "factory/automation-ledger" ||
        (typeof branch === "string" && /^factory\/issue-[1-9][0-9]*$/.test(branch)))) {
    throw new Error("Invalid branch protection target.");
  }
  const { data: repository } = await github.rest.repos.get(REPO);
  const { data: ruleset } = await github.request("GET /repos/{owner}/{repo}/rulesets/{ruleset_id}", {
    ...REPO, ruleset_id: rulesetId,
  });
  const effective = await github.paginate(github.rest.repos.getRulesForBranch, {
    ...REPO, branch, per_page: 100,
  });
  if (!exclusiveProtection({ repository, ruleset, effective, rulesetId, appId, branch })) {
    throw new Error("Exclusive App protection is absent or cannot be verified.");
  }
  return true;
}

module.exports = { exclusiveProtection, auditProtection };
