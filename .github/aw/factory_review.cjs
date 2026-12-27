"use strict";

const { execFileSync } = require("node:child_process");

const sensitive = [
  /^(?:src\/factory\/dashboard|factory-dashboard)\/(?:server\.py|index\.html|ui_test_helpers\.cjs)$/,
  /^(?:src\/app\/)?frontend\/index\.html$/,
  /^(?:src\/app\/)?frontend\/src\/(?:App\.tsx|api\.ts)$/,
  /^(?:src\/app\/)?backend\/app\/(?!projects\/__init__\.py$)/,
  /^(?:src\/app\/)?backend\/migrations\//,
  /^(?:src\/app\/)?(?:frontend\/package(?:-lock)?\.json|backend\/(?:pyproject\.toml|uv\.lock))$/,
];

function classifyWorkerScope(files) {
  return files.some((file) =>
    [file.filename, file.previous_filename].filter(Boolean)
      .some((path) => sensitive.some((pattern) => pattern.test(path)))
  ) ? "elevated" : "standard";
}

function ownerApproved(reviews, head, author, owner = "jplane") {
  const decisive = reviews.filter((review) =>
    review.user?.login?.toLowerCase() === owner.toLowerCase()
    && ["APPROVED", "CHANGES_REQUESTED", "DISMISSED"].includes(review.state)
  );
  const timestamps = new Set();
  for (const review of decisive) {
    const timestamp = typeof review.submitted_at === "string"
      && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?(?:Z|[+-]\d{2}:\d{2})$/.test(review.submitted_at)
      ? Date.parse(review.submitted_at) : NaN;
    if (!Number.isFinite(timestamp) || timestamps.has(timestamp)) return false;
    timestamps.add(timestamp);
  }
  const [review] = decisive.sort((a, b) => Date.parse(b.submitted_at) - Date.parse(a.submitted_at));
  return owner.toLowerCase() !== author.toLowerCase()
    && review?.user?.type === "User"
    && review.state === "APPROVED" && review.commit_id === head;
}

function validationSettings(path, content) {
  if (path === "src/app/frontend/package.json" || path === "frontend/package.json") {
    return JSON.stringify(Object.entries(JSON.parse(content).scripts || {}).sort());
  }
  return execFileSync("python3", ["-c",
    "import json, sys, tomllib; print(json.dumps(tomllib.loads(sys.stdin.read()).get('tool', {}), sort_keys=True))",
  ], { input: content, encoding: "utf8" }).trim();
}

async function preserveValidation({ github, context, pr, files }) {
  const paths = ["src/app/frontend/package.json", "src/app/backend/pyproject.toml",
    "frontend/package.json", "backend/pyproject.toml"].filter((path) =>
    files.some((file) => [file.filename, file.previous_filename].includes(path)));
  if (!paths.length) return;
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
      if (data.type !== "file" || data.encoding !== "base64" || typeof data.content !== "string") {
        throw new Error(`Cannot verify protected validation settings in ${path}.`);
      }
      return validationSettings(path, Buffer.from(data.content, "base64").toString("utf8"));
    }
    if (await read(mergeBase) !== await read(pr.head.sha)) {
      throw new Error(`Worker may change dependencies, not protected validation settings in ${path}.`);
    }
  }
}

async function checkReview({ github, context, core, expectedHead }) {
  const decision = { state: "accepted", messages: [] };
  const pull_number = context.payload.pull_request.number;
  const { data: pr } = await github.rest.pulls.get({ ...context.repo, pull_number });
  if (expectedHead && pr.head.sha !== expectedHead) {
    throw new Error("PR head changed before review evaluation; rerun the check.");
  }
  if (!/^factory\/issue-[1-9][0-9]*$/.test(pr.head.ref)) {
    core.info("Not a factory worker PR; normal branch review rules apply.");
    return decision;
  }
  const files = await github.paginate(github.rest.pulls.listFiles, {
    ...context.repo, pull_number, per_page: 100,
  });
  if (files.length !== pr.changed_files || files.length >= 3000) {
    throw new Error("Cannot classify an incomplete changed-file list.");
  }
  await preserveValidation({ github, context, pr, files });
  const scope = classifyWorkerScope(files);
  core.info(`Factory implementation scope: ${scope}; evaluated head ${pr.head.sha}.`);
  await core.summary.addHeading(`Factory implementation scope: ${scope}`)
    .addRaw(`Evaluated head: ${pr.head.sha}\n\n`)
    .addRaw(scope === "elevated"
      ? "Elevated worker scope requires a fresh approval from @jplane and risk-specific CI.\n"
      : "Standard worker scope follows normal required CI and human review.\n")
    .write();
  if (scope === "elevated") {
    const reviews = await github.paginate(github.rest.pulls.listReviews, {
      ...context.repo, pull_number, per_page: 100,
    });
    if (!ownerApproved(reviews, pr.head.sha, pr.user.login)) {
      decision.state = "approval_required";
      decision.messages.push("Elevated worker scope requires @jplane's independent approval on the current PR head.");
    }
  }
  const { data: latest } = await github.rest.pulls.get({ ...context.repo, pull_number });
  if (latest.head.sha !== pr.head.sha) {
    decision.state = "head_changed";
    decision.messages.push("PR head changed during review evaluation; rerun the check.");
  }
  return decision;
}

async function reviewTarget({ github, context }) {
  if (context.eventName === "workflow_dispatch") {
    if (context.ref !== "refs/heads/main") {
      throw new Error("Review refresh must execute from main.");
    }
    const value = context.payload.inputs?.pull_request_number;
    if (!["string", "number"].includes(typeof value)
      || !/^[1-9][0-9]*$/.test(String(value))
      || !Number.isSafeInteger(Number(value))) {
      throw new Error("Review refresh requires a positive safe-integer PR number.");
    }
    return Number(value);
  }
  if (context.eventName === "pull_request_target") {
    return context.payload.pull_request.number;
  }
  const run = context.payload.workflow_run;
  if (context.eventName !== "workflow_run" || run?.event !== "pull_request_review") {
    throw new Error("Expected a PR event or review-notification workflow completion.");
  }
  const numbers = new Set((run.pull_requests || []).map((pr) => pr.number));
  if (!numbers.size) {
    if (run.head_repository?.full_name !== `${context.repo.owner}/${context.repo.repo}`) {
      throw new Error("Review notification lacks a same-repository PR association.");
    }
    const prs = await github.paginate(github.rest.pulls.list, {
      ...context.repo, state: "open", head: `${context.repo.owner}:${run.head_branch}`,
      base: "main", per_page: 100,
    });
    for (const pr of prs) numbers.add(pr.number);
  }
  if (numbers.size !== 1 || !Number.isSafeInteger([...numbers][0]) || [...numbers][0] < 1) {
    throw new Error("Review notification must identify exactly one PR.");
  }
  return [...numbers][0];
}

async function publishReview({ github, context, core }) {
  const pull_number = await reviewTarget({ github, context });
  const { data: pr } = await github.rest.pulls.get({ ...context.repo, pull_number });
  if (pr.state !== "open" || pr.base.ref !== "main") {
    core.info("PR is not open against main; no review check is needed.");
    return;
  }
  const head = pr.head.sha;
  const { data: check } = await github.rest.checks.create({
    ...context.repo, name: "factory-review", head_sha: head, status: "in_progress",
    details_url: `https://github.com/${context.repo.owner}/${context.repo.repo}/actions/runs/${context.runId}`,
  });
  let decision;
  try {
    decision = await checkReview({
      github, context: { ...context, repo: context.repo,
        payload: { ...context.payload, pull_request: { number: pull_number } } },
      core, expectedHead: head,
    });
  } catch (error) {
    decision = { state: "evaluation_error",
      messages: [error instanceof Error ? error.message : String(error)] };
  }
  const titles = {
    accepted: "Factory review satisfied",
    approval_required: "Awaiting current-head owner approval",
    head_changed: "PR head changed; rerun review",
    evaluation_error: "Factory review evaluation failed",
  };
  await github.rest.checks.update({
    ...context.repo, check_run_id: check.id, status: "completed",
    conclusion: decision.state === "accepted" ? "success" : "failure",
    output: { title: titles[decision.state],
      summary: `Evaluated PR head: ${head}\n\n${decision.messages.join("\n") || "Applicable factory review requirements passed."}` },
  });
  if (decision.state === "approval_required") {
    core.warning(decision.messages.join("\n"));
  } else if (decision.state !== "accepted") {
    core.setFailed(decision.messages.join("\n"));
  }
}

module.exports = { classifyWorkerScope, ownerApproved, validationSettings, checkReview, reviewTarget, publishReview };
