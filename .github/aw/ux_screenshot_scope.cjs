"use strict";

const uiPrefixes = [
  "src/app/frontend/",
  "src/factory/dashboard/",
  "src/app/backend/app/projects/",
];

function isUiPath(path) {
  return typeof path === "string" && uiPrefixes.some((prefix) => path.startsWith(prefix));
}

function classifyUxScope(files, labels = []) {
  const paths = files.flatMap((file) => [file.filename, file.previous_filename])
    .filter((path) => typeof path === "string");
  const matchedPaths = [...new Set(paths.filter(isUiPath))].sort();
  const override = labels.some((label) => {
    const name = typeof label === "string" ? label : label?.name;
    return typeof name === "string" && name.toLowerCase() === "factory:ux";
  });
  return {
    relevant: override || matchedPaths.length > 0,
    reason: override ? "factory_ux_override"
      : matchedPaths.length > 0 ? "ui_paths_changed" : "no_ui_changes",
    matchedPaths,
  };
}

function hasCompleteFileList(reportedCount, files) {
  return Number.isSafeInteger(reportedCount)
    && reportedCount >= 0
    && reportedCount < 3000
    && Array.isArray(files)
    && files.length === reportedCount;
}

function isEligiblePullRequest(pr, repository) {
  return pr?.state === "open"
    && pr.base?.ref === "main"
    && pr.head.repo?.full_name === repository;
}

module.exports = { classifyUxScope, hasCompleteFileList, isEligiblePullRequest };
