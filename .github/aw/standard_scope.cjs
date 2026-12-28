"use strict";

const path = require("node:path");

function workerPolicy(lock) {
  const key = "GH_AW_SAFE_OUTPUTS_HANDLER_CONFIG:";
  const lines = lock.split("\n").map((line) => line.trim())
    .filter((line) => line.startsWith(key));
  if (lines.length !== 1) throw new Error("Missing or ambiguous worker publication policy.");
  const policy = JSON.parse(JSON.parse(lines[0].slice(key.length).trim())).create_pull_request;
  for (const field of ["allowed_files", "protected_files", "protected_files_path_exclude"]) {
    if (!Array.isArray(policy?.[field]) ||
        policy[field].some((item) => typeof item !== "string" || !item)) {
      throw new Error(`Invalid worker policy: ${field}.`);
    }
  }
  return policy;
}

function matches(pattern, value) {
  let regex = "^";
  for (let i = 0; i < pattern.length; i++) {
    const ch = pattern[i];
    if (ch === "*") {
      if (pattern[i + 1] === "*") {
        regex += ".*";
        i++;
      } else {
        regex += "[^/]*";
      }
    } else {
      regex += ch.replace(/[\\^$.*+?()[\]{}|]/g, "\\$&");
    }
  }
  return new RegExp(`${regex}$`).test(value);
}

function standardPath(filename, policy) {
  if (typeof filename !== "string" || !filename ||
      /[\\\x00-\x1f\x7f]/.test(filename) ||
      filename.split("/").some((part) => !part || part === "." || part === "..")) {
    return false;
  }
  const standard = [
    /^src\/app\/frontend\/src\/(?:projects|shell|components)\/.+\.(?:tsx?|css)$/,
    /^src\/app\/frontend\/src\/style\.css$/,
    /^src\/app\/backend\/app\/projects\/__init__\.py$/,
    /^src\/app\/backend\/tests\/projects\/(?:.+\/)?test_[^/]+\.py$/,
    /^src\/app\/backend\/tests\/test_feature_[^/]+\.py$/,
    /^src\/factory\/dashboard\/(?:app\.js|style\.css|README\.md)$/,
    /^src\/factory\/dashboard\/features\/.+\.py$/,
    /^src\/factory\/dashboard\/test_feature_[^/]+\.(?:py|cjs)$/,
    /^(?:README\.md|docs\/DEVELOPMENT\.md)$/,
  ].some((pattern) => pattern.test(filename));
  if (!standard) return false;
  const protectedFile = policy.protected_files.includes(filename) ||
    policy.protected_files.includes(path.posix.basename(filename));
  const exception = policy.protected_files_path_exclude.some((pattern) => matches(pattern, filename));
  return (!protectedFile || exception) && policy.allowed_files.some((pattern) => matches(pattern, filename));
}

function standardFiles(files, changedFiles, policy) {
  if (!Array.isArray(files) || !Number.isSafeInteger(changedFiles) ||
      changedFiles < 1 || changedFiles >= 3000 || files.length !== changedFiles) return false;
  const seen = new Set();
  for (const file of files) {
    if (!file || !["added", "modified", "removed", "renamed"].includes(file.status) ||
        !standardPath(file.filename, policy) || seen.has(file.filename)) return false;
    seen.add(file.filename);
    if (file.status === "renamed") {
      if (!standardPath(file.previous_filename, policy) || file.previous_filename === file.filename) return false;
    } else if (file.previous_filename != null) {
      return false;
    }
  }
  return true;
}

module.exports = { workerPolicy, standardPath, standardFiles };
