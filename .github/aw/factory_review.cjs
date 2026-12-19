"use strict";

const { execFileSync } = require("node:child_process");

const sensitive = [
  /^factory-dashboard\/server\.py$/,
  /^factory-dashboard\/index\.html$/,
  /^factory-dashboard\/ui_test_helpers\.cjs$/,
  /^frontend\/index\.html$/,
  /^backend\/app\/(?!projects\/__init__\.py$)/,
  /^backend\/migrations\//,
  /^(frontend\/package(?:-lock)?\.json|backend\/(?:pyproject\.toml|uv\.lock))$/,
];

function reviewTier(files) {
  return files.some((file) =>
    [file.filename, file.previous_filename].filter(Boolean)
      .some((path) => sensitive.some((pattern) => pattern.test(path)))
  ) ? 2 : 1;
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
  if (path === "frontend/package.json") {
    return JSON.stringify(Object.entries(JSON.parse(content).scripts || {}).sort());
  }
  return execFileSync("python3", ["-c",
    "import json, sys, tomllib; print(json.dumps(tomllib.loads(sys.stdin.read()).get('tool', {}), sort_keys=True))",
  ], { input: content, encoding: "utf8" }).trim();
}

async function preserveValidation({ github, context, pr, files }) {
  for (const path of ["frontend/package.json", "backend/pyproject.toml"]) {
    if (!files.some((file) => [file.filename, file.previous_filename].includes(path))) continue;
    async function read(ref) {
      const { data } = await github.rest.repos.getContent({ ...context.repo, path, ref });
      if (data.type !== "file" || data.encoding !== "base64" || typeof data.content !== "string") {
        throw new Error(`Cannot verify protected validation settings in ${path}.`);
      }
      return validationSettings(path, Buffer.from(data.content, "base64").toString("utf8"));
    }
    if (await read(pr.base.sha) !== await read(pr.head.sha)) {
      throw new Error(`Worker may change dependencies, not protected validation settings in ${path}.`);
    }
  }
}

async function checkReview({ github, context, core }) {
  const pull_number = context.payload.pull_request.number;
  const { data: pr } = await github.rest.pulls.get({ ...context.repo, pull_number });
  if (!/^factory\/issue-[1-9][0-9]*$/.test(pr.head.ref)) {
    core.info("Not a factory worker PR; normal branch review rules apply.");
    return;
  }
  const files = await github.paginate(github.rest.pulls.listFiles, {
    ...context.repo, pull_number, per_page: 100,
  });
  if (files.length !== pr.changed_files || files.length >= 3000) {
    throw new Error("Cannot classify an incomplete changed-file list.");
  }
  await preserveValidation({ github, context, pr, files });
  const tier = reviewTier(files);
  core.info(`Factory implementation Tier ${tier}; evaluated head ${pr.head.sha}.`);
  await core.summary.addHeading(`Factory implementation Tier ${tier}`)
    .addRaw(`Evaluated head: ${pr.head.sha}\n\n`)
    .addRaw(tier === 2
      ? "Sensitive implementation requires a fresh approval from @jplane and risk-specific CI.\n"
      : "Routine implementation follows normal required CI and human review.\n")
    .write();
  if (tier === 2) {
    const reviews = await github.paginate(github.rest.pulls.listReviews, {
      ...context.repo, pull_number, per_page: 100,
    });
    if (!ownerApproved(reviews, pr.head.sha, pr.user.login)) {
      core.setFailed("Tier 2 requires @jplane's independent approval on the current PR head.");
    }
  }
  const { data: latest } = await github.rest.pulls.get({ ...context.repo, pull_number });
  if (latest.head.sha !== pr.head.sha) {
    core.setFailed("PR head changed during review evaluation; rerun the check.");
  }
}

module.exports = { reviewTier, ownerApproved, validationSettings, checkReview };
