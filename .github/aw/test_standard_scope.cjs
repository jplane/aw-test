"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const { workerPolicy, standardPath, standardFiles } = require("./standard_scope.cjs");

const lock = fs.readFileSync(path.join(__dirname, "../workflows/factory-coding-worker.lock.yml"), "utf8");
const policy = workerPolicy(lock);
const feature = "src/app/frontend/src/projects/Projects.tsx";
const modified = (filename) => ({ filename, status: "modified" });

test("positive standard scope is constrained by the compiled worker policy", () => {
  for (const filename of [
    feature, "src/app/frontend/src/projects/Projects.module.css",
    "src/app/frontend/src/shell/AppShell.test.tsx",
    "src/app/backend/app/projects/__init__.py",
    "src/app/backend/tests/projects/nested/test_projects.py",
    "src/factory/dashboard/features/workflows.py",
    "src/factory/dashboard/test_feature_ui.cjs", "README.md", "docs/DEVELOPMENT.md",
  ]) assert.equal(standardPath(filename, policy), true, filename);
  for (const filename of [
    ".github/workflows/backend-ci.yml", "src/app/frontend/src/App.tsx",
    "src/app/frontend/src/api.ts", "src/app/frontend/package.json",
    "src/app/backend/app/projects/validation.py", "src/app/backend/app/project_routes.py",
    "src/factory/dashboard/server.py", "src/factory/dashboard/test_security.cjs",
    "src/app/frontend/src/projects/package.json", "docs/factory/worker-scope.md",
    "src/app/frontend/src/projects/../App.tsx",
    "src/app/frontend/src/projects//Project.tsx", "src/app/frontend/src/projects/evil\n.tsx",
  ]) assert.equal(standardPath(filename, policy), false, filename);
  assert.equal(standardPath(feature, { ...policy, allowed_files: [] }), false);
  assert.equal(standardPath(feature, { ...policy, protected_files: [feature] }), false);
});

test("complete changed files and both sides of renames are required", () => {
  assert.equal(standardFiles([modified(feature)], 1, policy), true);
  assert.equal(standardFiles([{ status: "renamed", filename: feature,
    previous_filename: "src/app/frontend/src/projects/Old.tsx" }], 1, policy), true);
  for (const files of [
    [modified(feature), modified("src/app/backend/app/project_routes.py")],
    [{ status: "renamed", filename: feature, previous_filename: "src/app/frontend/src/App.tsx" }],
    [{ status: "renamed", filename: feature }],
    [{ status: "renamed", filename: feature, previous_filename: feature }],
    [{ ...modified(feature), previous_filename: "src/app/frontend/src/App.tsx" }],
    [{ filename: feature }], [modified(feature), modified(feature)],
  ]) assert.equal(standardFiles(files, files.length, policy), false);
  assert.equal(standardFiles([modified(feature)], 2, policy), false);
  assert.equal(standardFiles([], 0, policy), false);
  assert.equal(standardFiles([modified(feature)], 3000, policy), false);
});

test("missing and ambiguous compiled policy is rejected", () => {
  assert.throws(() => workerPolicy(""));
  const config = lock.split("\n").find((line) => line.trim().startsWith("GH_AW_SAFE_OUTPUTS_HANDLER_CONFIG:"));
  assert.throws(() => workerPolicy(`${config}\n${config}`));
  assert.throws(() => workerPolicy('GH_AW_SAFE_OUTPUTS_HANDLER_CONFIG: "invalid"'));
});
