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

async function checkValidation({ github, context, expectedHead }) {
  const pull_number = context.payload.pull_request.number;
  const { data: pr } = await github.rest.pulls.get({ ...context.repo, pull_number });
  if (pr.head.sha !== expectedHead) throw new Error("PR head changed before validation.");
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
      latest.head.ref !== pr.head.ref || latest.state !== "open" || latest.base.ref !== "main") {
    throw new Error("PR changed during validation; rerun the check.");
  }
}

async function publishValidation({ github, context, core }) {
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
      expectedHead: head,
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
