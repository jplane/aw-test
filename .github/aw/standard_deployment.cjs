"use strict";

const SHA = /^[a-f0-9]{40}$/;
const DIGEST = /^sha256:[a-f0-9]{64}$/;
const COMPONENTS = {
  app: { backend: "app-backend", frontend: "app-frontend" },
  dashboard: { dashboard: "factory-dashboard" },
  relay: { relay: "factory-relay" },
};

function positive(value) {
  return Number.isSafeInteger(value) && value > 0;
}

// The caller must independently verify the publication and read the complete
// receipt inventory directly from the trusted Azure component tables.
function classifyDeployment({ mergeCommit, release, inventories }) {
  if (typeof mergeCommit !== "string" || !SHA.test(mergeCommit) || !release ||
      release.schema !== 1 || release.source_sha !== mergeCommit ||
      !DIGEST.test(release.manifest_digest || "") ||
      !positive(release.publication_run_id) || !positive(release.publication_run_attempt) ||
      !release.images || typeof release.images !== "object" ||
      Object.keys(release.images).sort().join(",") !==
        ["app-backend", "app-frontend", "factory-dashboard", "factory-relay"].join(",") ||
      !inventories || typeof inventories !== "object") {
    return { status: "blocked", reason: "Invalid publication evidence." };
  }
  for (const name of Object.values(COMPONENTS).flatMap(Object.values)) {
    if (!new RegExp(`^ghcr\\.io/jplane/aw-test-${name}@sha256:[a-f0-9]{64}$`)
      .test(release.images[name])) {
      return { status: "blocked", reason: "Invalid publication image." };
    }
  }
  const components = {};
  for (const [component, names] of Object.entries(COMPONENTS)) {
    const inventory = inventories[component];
    if (inventory?.complete !== true || !Array.isArray(inventory.records) ||
        inventory.records.length >= 1000) {
      return { status: "blocked", reason: `Incomplete ${component} receipts.` };
    }
    const matches = [];
    const seen = new Set();
    for (const row of inventory.records) {
      const key = typeof row?.RowKey === "string" &&
        /^(event|unchanged):([0-9]{16}):[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
          .exec(row.RowKey);
      if (row?.PartitionKey !== component || typeof row.RowKey !== "string" ||
          !key ||
          seen.has(row.RowKey) || row.schema !== 2 ||
          typeof row.verified_at !== "number" || !Number.isFinite(row.verified_at) ||
          row.verified_at <= 0 || Math.floor(row.verified_at * 1000) !== Number(key[2]) ||
          typeof row.receipt !== "string" ||
          Buffer.byteLength(row.receipt, "utf8") > 8192) {
        return { status: "blocked", reason: `Invalid ${component} receipt inventory.` };
      }
      seen.add(row.RowKey);
      let receipt;
      try {
        receipt = JSON.parse(row.receipt);
      } catch {
        return { status: "blocked", reason: `Invalid ${component} receipt.` };
      }
      if (!receipt || typeof receipt !== "object" || Array.isArray(receipt)) {
        return { status: "blocked", reason: `Invalid ${component} receipt.` };
      }
      if (receipt.source_sha !== mergeCommit ||
          receipt.publication_run_id !== release.publication_run_id ||
          receipt.publication_run_attempt !== release.publication_run_attempt) continue;
      if (receipt.manifest_digest !== release.manifest_digest) {
        return { status: "blocked", reason: `Mismatched ${component} publication.` };
      }
      const unchanged = row.RowKey.startsWith("unchanged:");
      if (unchanged) {
        if (!SHA.test(receipt.serving_sha || "")) {
          return { status: "blocked", reason: `Invalid unchanged ${component} receipt.` };
        }
      } else {
        const revisions = receipt.revisions;
        if (!revisions || typeof revisions !== "object" || Array.isArray(revisions) ||
            Object.keys(revisions).sort().join(",") !== Object.keys(names).sort().join(",") ||
            Object.entries(names).some(([name, image]) =>
              typeof revisions[name]?.name !== "string" ||
              !/^[a-z0-9-]{1,128}$/.test(revisions[name].name) ||
              revisions[name].image !== release.images[image])) {
          return { status: "blocked", reason: `Invalid deployed ${component} revisions.` };
        }
      }
      matches.push({ at: row.verified_at, status: unchanged ? "unchanged" : "deployed" });
    }
    matches.sort((a, b) => b.at - a.at);
    if (matches.length > 1 && matches[0].at === matches[1].at &&
        matches[0].status !== matches[1].status) {
      return { status: "blocked", reason: `Ambiguous ${component} receipts.` };
    }
    components[component] = matches[0]?.status || "waiting";
  }
  return {
    status: Object.values(components).includes("waiting") ? "waiting" :
      Object.values(components).includes("deployed") ? "deployed" : "unchanged",
    components,
  };
}

module.exports = { classifyDeployment };
