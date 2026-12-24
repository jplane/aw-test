"use strict";

const assert = require("node:assert/strict");
const { it } = require("node:test");
const { classifyUxScope, hasCompleteFileList } = require("./ux_screenshot_scope.cjs");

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
