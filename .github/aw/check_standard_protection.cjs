"use strict";

const { spawnSync } = require("node:child_process");
const { auditProtection } = require("./standard_protection.cjs");

function api(endpoint, paginate = false) {
  const args = ["api", ...(paginate ? ["--paginate", "--slurp"] : []), endpoint];
  const result = spawnSync("gh", args, { encoding: "utf8", timeout: 30000, maxBuffer: 2 * 1024 * 1024 });
  if (result.error || result.status !== 0) throw new Error("Cannot read GitHub protection evidence.");
  const data = JSON.parse(result.stdout);
  if (!paginate) return data;
  if (!Array.isArray(data) || data.some((page) => !Array.isArray(page))) {
    throw new Error("Incomplete protection evidence.");
  }
  return data.flat();
}

async function main(args) {
  if (args.length !== 4 || args.some((value) => !/^[1-9][0-9]*$/.test(value) ||
      !Number.isSafeInteger(Number(value)))) {
    throw new Error("Provide App ID, ledger ruleset ID, worker ruleset ID and test issue number.");
  }
  const [appId, ledgerId, workerId, issue] = args.map(Number);
  const branches = [
    { branch: "factory/automation-ledger", rulesetId: ledgerId },
    { branch: `factory/issue-${issue}`, rulesetId: workerId },
  ];
  const github = {
    request: async (_route, { ruleset_id }) => ({
      data: api(`repos/jplane/aw-test/rulesets/${ruleset_id}`),
    }),
    paginate: async (_route, { branch }) =>
      api(`repos/jplane/aw-test/rules/branches/${encodeURIComponent(branch)}?per_page=100`, true),
    rest: { repos: {
      get: async () => ({ data: api("repos/jplane/aw-test") }),
      getRulesForBranch() {},
    } },
  };
  for (const { branch, rulesetId } of branches) {
    const ref = api(`repos/jplane/aw-test/git/ref/heads/${encodeURIComponent(branch)}`);
    if (ref.ref !== `refs/heads/${branch}` || !/^[a-f0-9]{40}$/.test(ref.object?.sha || "")) {
      throw new Error("Protected branch does not exist.");
    }
    await auditProtection({ github, rulesetId, appId, branch });
  }
  process.stdout.write("Exclusive App branch rules are active for both test branches.\n");
}

if (require.main === module) {
  main(process.argv.slice(2)).catch((error) => {
    process.stderr.write(`${error.message}\n`);
    process.exitCode = 1;
  });
}

module.exports = { main };
