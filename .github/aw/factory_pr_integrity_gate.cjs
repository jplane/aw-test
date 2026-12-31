"use strict";

const { execFileSync } = require("node:child_process");

const manifests = [
  "src/app/frontend/package.json", "src/app/backend/pyproject.toml",
  "frontend/package.json", "backend/pyproject.toml",
];

function validationSettings(path, content) {
  if (path.endsWith("package.json")) {
    return JSON.stringify(Object.entries(JSON.parse(content).scripts || {}).sort());
  }
  return execFileSync("python3", ["-c",
    "import json, sys, tomllib; print(json.dumps(tomllib.loads(sys.stdin.read()).get('tool', {}), sort_keys=True))",
  ], { input: content, encoding: "utf8" }).trim();
}

function closingNumbers(text, { owner, repo }) {
  const qualified = `${owner}/${repo}`.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const local = new RegExp(
    `\\b(?:clos(?:e|es|ed)|fix(?:es|ed)?|resolv(?:e|es|ed))\\s*:?\\s+(?:${qualified})?#([1-9][0-9]*)\\b|` +
    `\\b(?:clos(?:e|es|ed)|fix(?:es|ed)?|resolv(?:e|es|ed))\\s*:?\\s+https://github\\.com/${qualified}/issues/([1-9][0-9]*)\\b`,
    "gi",
  );
  return [...String(text || "").matchAll(local)].map((match) => Number(match[1] || match[2]));
}

async function commitMessages(client, repo, pull_number, pr) {
  const incomplete = "Incomplete PR commit messages.";
  if (!Number.isSafeInteger(pr.commits) || pr.commits < 0) throw new Error(incomplete);
  if (pr.commits <= 250) {
    const commits = await client.paginate(client.rest.pulls.listCommits, {
      ...repo, pull_number, per_page: 100,
    });
    if (commits.length !== pr.commits ||
        commits.some((commit) => typeof commit.commit?.message !== "string")) {
      throw new Error(incomplete);
    }
    return commits.map((commit) => commit.commit.message);
  }

  const messages = new Map();
  let cursor = null;
  do {
    const result = await client.graphql(`query($owner:String!,$repo:String!,$number:Int!,$cursor:String) {
      repository(owner:$owner,name:$repo) { pullRequest(number:$number) {
        headRefOid
        commits(first:100,after:$cursor) {
          totalCount pageInfo { hasNextPage endCursor }
          nodes { commit { oid message } }
        }
      } }
    }`, { ...repo, number: pull_number, cursor });
    const pull = result.repository?.pullRequest;
    const page = pull?.commits;
    if (pull?.headRefOid !== pr.head.sha || page?.totalCount !== pr.commits ||
        !Array.isArray(page.nodes) || !page.nodes.length ||
        typeof page.pageInfo?.hasNextPage !== "boolean") {
      throw new Error(incomplete);
    }
    for (const node of page.nodes) {
      const { oid, message } = node?.commit || {};
      if (typeof oid !== "string" || !/^[a-f0-9]{40}$/.test(oid) ||
          typeof message !== "string" || messages.has(oid)) {
        throw new Error(incomplete);
      }
      messages.set(oid, message);
    }
    const { hasNextPage, endCursor } = page.pageInfo;
    if (messages.size > pr.commits || (hasNextPage && (messages.size === pr.commits ||
        typeof endCursor !== "string" || !endCursor || cursor === endCursor))) {
      throw new Error(incomplete);
    }
    cursor = hasNextPage ? endCursor : null;
  } while (cursor);
  if (messages.size !== pr.commits || !messages.has(pr.head.sha)) throw new Error(incomplete);
  return [...messages.values()];
}

async function checkSecurityLinks({ client, context, pr, pull_number }) {
  const refs = await client.graphql(`query($owner:String!,$repo:String!,$number:Int!) {
    repository(owner:$owner,name:$repo) { pullRequest(number:$number) {
      closingIssuesReferences(first:100) {
        pageInfo { hasNextPage }
        nodes { number repository { nameWithOwner } labels(first:100) {
          pageInfo { hasNextPage } nodes { name }
        } }
      }
    } }
  }`, { ...context.repo, number: pull_number });
  const links = refs.repository.pullRequest.closingIssuesReferences;
  if (links.pageInfo.hasNextPage) throw new Error("Incomplete PR closing links.");
  const own = `${context.repo.owner}/${context.repo.repo}`.toLowerCase();
  const checked = new Set();
  for (const issue of links.nodes) {
    if (issue.repository.nameWithOwner.toLowerCase() !== own) continue;
    if (issue.labels.pageInfo.hasNextPage) throw new Error("Incomplete closing issue labels.");
    if (issue.labels.nodes.some((label) => label.name === "security")) {
      throw new Error("Security issues must not close on merge.");
    }
    checked.add(issue.number);
  }
  const messages = await commitMessages(client, context.repo, pull_number, pr);
  const numbers = new Set([pr.title, pr.body, ...messages]
    .flatMap((text) => closingNumbers(text, context.repo)));
  if (numbers.size > 100) throw new Error("Too many PR closing references.");
  for (const issue_number of numbers) {
    if (checked.has(issue_number)) continue;
    try {
      const { data } = await client.rest.issues.get({ ...context.repo, issue_number });
      if (data.labels.some((label) => (label.name || label) === "security")) {
        throw new Error("Security issues must not close on merge.");
      }
    } catch (error) {
      if (error.status !== 404) throw error;
    }
  }
}

async function checkValidation({ github, context, expectedHead, securityGithub = github }) {
  const pull_number = context.payload.pull_request.number;
  const { data: pr } = await github.rest.pulls.get({ ...context.repo, pull_number });
  if (pr.head.sha !== expectedHead) throw new Error("PR head changed before validation.");
  await checkSecurityLinks({ client: securityGithub, context, pr, pull_number });
  if (/^factory\/issue-[1-9][0-9]*$/.test(pr.head.ref)) {
    const files = await github.paginate(github.rest.pulls.listFiles, {
      ...context.repo, pull_number, per_page: 100,
    });
    if (files.length !== pr.changed_files || files.length >= 3000 ||
        files.some((file) => typeof file.filename !== "string" ||
          (file.status === "renamed" && typeof file.previous_filename !== "string"))) {
      throw new Error("Cannot validate an incomplete changed-file list.");
    }
    const paths = manifests.filter((path) =>
      files.some((file) => [file.filename, file.previous_filename].includes(path)));
    if (paths.length) {
      const { data: comparison } = await github.rest.repos.compareCommits({
        ...context.repo, base: pr.base.sha, head: pr.head.sha,
      });
      const mergeBase = comparison.merge_base_commit?.sha;
      if (typeof mergeBase !== "string" || !/^[a-f0-9]{40}$/.test(mergeBase)) {
        throw new Error("Cannot determine the merge base for validation settings.");
      }
      for (const path of paths) {
        async function read(ref) {
          const { data } = await github.rest.repos.getContent({ ...context.repo, path, ref });
          if (data.type !== "file" || data.encoding !== "base64" ||
              typeof data.content !== "string") {
            throw new Error(`Cannot verify protected validation settings in ${path}.`);
          }
          return validationSettings(path, Buffer.from(data.content, "base64").toString("utf8"));
        }
        if (await read(mergeBase) !== await read(pr.head.sha)) {
          throw new Error(`Worker may change dependencies, not protected validation settings in ${path}.`);
        }
      }
    }
  }
  const { data: latest } = await github.rest.pulls.get({ ...context.repo, pull_number });
  if (latest.head.sha !== pr.head.sha || latest.base.sha !== pr.base.sha ||
      latest.head.ref !== pr.head.ref || latest.body !== pr.body || latest.title !== pr.title ||
      latest.state !== "open" || latest.base.ref !== "main") {
    throw new Error("PR changed during validation; rerun the check.");
  }
}

async function publishValidation({ github, context, core, securityGithub }) {
  let pull_number;
  if (context.eventName === "pull_request_target") {
    pull_number = context.payload.pull_request.number;
  } else if (context.eventName === "workflow_dispatch" && context.ref === "refs/heads/main") {
    const value = context.payload.inputs?.pull_request_number;
    if (!["string", "number"].includes(typeof value) ||
        !/^[1-9][0-9]*$/.test(String(value)) || !Number.isSafeInteger(Number(value))) {
      throw new Error("Validation refresh requires a positive safe-integer PR number.");
    }
    pull_number = Number(value);
  } else {
    throw new Error("Expected a PR event or a manual validation refresh on main.");
  }
  const { data: pr } = await github.rest.pulls.get({ ...context.repo, pull_number });
  if (pr.state !== "open" || pr.base.ref !== "main") return;
  const head = pr.head.sha;
  const { data: check } = await github.rest.checks.create({
    ...context.repo, name: "factory-pr-integrity-gate", head_sha: head, status: "in_progress",
    details_url: `https://github.com/${context.repo.owner}/${context.repo.repo}/actions/runs/${context.runId}`,
  });
  let error;
  try {
    await checkValidation({
      github, context: { ...context, repo: context.repo,
        payload: { pull_request: { number: pull_number } } },
      expectedHead: head, securityGithub,
    });
  } catch (caught) {
    error = caught instanceof Error ? caught.message : String(caught);
  }
  await github.rest.checks.update({
    ...context.repo, check_run_id: check.id, status: "completed",
    conclusion: error ? "failure" : "success",
    output: {
      title: error ? "Factory PR integrity failed" : "Factory PR integrity passed",
      summary: `Evaluated PR head: ${head}\n\n${error || "Protected validation settings are unchanged."}`,
    },
  });
  if (error) core.setFailed(error);
}

module.exports = { validationSettings, checkValidation, publishValidation };
