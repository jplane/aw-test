"use strict";

const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { it } = require("node:test");
const {
  classifyUxScope,
  hasCompleteFileList,
  isEligiblePullRequest,
} = require("./ux_screenshot_scope.cjs");

it("selects frontend, dashboard, and project API changes", () => {
  for (const filename of [
    "src/app/frontend/src/projects/Projects.tsx",
    "src/factory/dashboard/style.css",
    "src/app/backend/app/projects/routes.py",
  ]) {
    assert.equal(classifyUxScope([{ filename }]).relevant, true);
  }
});

it("uses the UX label as an override for changes outside UI paths", () => {
  assert.deepEqual(classifyUxScope(
    [{ filename: "src/app/backend/app/main.py" }],
    [{ name: "factory:ux" }],
  ), {
    relevant: true,
    reason: "factory_ux_override",
    matchedPaths: [],
  });
});

it("recognizes UI paths on either side of a rename", () => {
  assert.deepEqual(classifyUxScope([{
    filename: "docs/new-name.md",
    previous_filename: "src/factory/dashboard/old-name.css",
  }]), {
    relevant: true,
    reason: "ui_paths_changed",
    matchedPaths: ["src/factory/dashboard/old-name.css"],
  });
});

it("ignores non-UI changes without an override", () => {
  assert.deepEqual(classifyUxScope([
    { filename: "docs/DEVELOPMENT.md" },
    { filename: ".github/workflows/frontend-ci.yml" },
  ]), {
    relevant: false,
    reason: "no_ui_changes",
    matchedPaths: [],
  });
});

it("rejects incomplete or oversized changed-file inventories", () => {
  assert.equal(hasCompleteFileList(2, [{ filename: "a" }, { filename: "b" }]), true);
  assert.equal(hasCompleteFileList(2, [{ filename: "a" }]), false);
  assert.equal(hasCompleteFileList(3000, []), false);
  assert.equal(hasCompleteFileList(Number.NaN, []), false);
});

it("only publishes for open same-repository PRs targeting main", () => {
  const pr = {
    state: "open",
    base: { ref: "main" },
    head: { repo: { full_name: "jplane/aw-test" } },
  };
  assert.equal(isEligiblePullRequest(pr, "jplane/aw-test"), true);
  assert.equal(isEligiblePullRequest({ ...pr, state: "closed" }, "jplane/aw-test"), false);
  assert.equal(isEligiblePullRequest({ ...pr, base: { ref: "develop" } }, "jplane/aw-test"), false);
  assert.equal(isEligiblePullRequest({
    ...pr,
    head: { repo: { full_name: "someone/fork" } },
  }, "jplane/aw-test"), false);
});

it("accepts both paths for every rename in the largest complete inventory", () => {
  const files = Array.from({ length: 2999 }, (_, i) => ({
    filename: `src/app/frontend/new-${i}`,
    previous_filename: `src/app/frontend/old-${i}`,
  }));
  assert.equal(hasCompleteFileList(files.length, files), true);
  const matchedCount = classifyUxScope(files).matchedPaths.length;
  assert.equal(matchedCount, 5998);
  const output = fs.mkdtempSync(path.join(os.tmpdir(), "ux-scope-test-"));
  const script = path.resolve(__dirname, "../../src/app/frontend/scripts/capture-ux.mjs");
  const env = {
    ...process.env,
    UX_CAPTURE_OUTPUT: output,
    UX_RELEVANT: "false",
    UX_REASON: "no_ui_changes",
    UX_MATCHED_PATH_COUNT: String(matchedCount),
    GITHUB_REPOSITORY: "jplane/aw-test",
    GITHUB_RUN_ID: "1",
    PR_NUMBER: "1",
    PR_HEAD_SHA: "a".repeat(40),
    PR_BASE_SHA: "b".repeat(40),
    CAPTURE_MERGE_SHA: "c".repeat(40),
  };
  try {
    const accepted = spawnSync(process.execPath, [script], { env, encoding: "utf8" });
    assert.equal(accepted.status, 0, accepted.stderr);
    assert.equal(JSON.parse(fs.readFileSync(path.join(output, "manifest.json"))).matched_path_count, matchedCount);
    const rejected = spawnSync(process.execPath, [script], {
      env: { ...env, UX_MATCHED_PATH_COUNT: "5999" },
      encoding: "utf8",
    });

    assert.notEqual(rejected.status, 0);
    assert.match(rejected.stderr, /Missing or invalid UX_MATCHED_PATH_COUNT/);
  } finally {
    fs.rmSync(output, { recursive: true, force: true });
  }
});

it("reduces previews only as far as necessary for the attachment budget", async () => {
  const { selectPreview } = await import("../../src/app/frontend/scripts/ux-preview.mjs");
  const widths = [];
  const preview = await selectPreview(async (width) => {
    widths.push(width);
    return Buffer.alloc(width === 320 ? 16385 : 16384);
  });
  assert.deepEqual(widths, [320, 256]);
  assert.equal(preview.length, 16384);

  const fallbackWidths = [];
  const oversized = await selectPreview(async (width) => {
    fallbackWidths.push(width);
    return Buffer.alloc(16385);
  });
  assert.deepEqual(fallbackWidths, [320, 256, 192, 128]);
  assert.equal(oversized.length, 16385);
});
