"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { fixture, setup } = require("./ui_test_helpers.cjs");

const sha = "a".repeat(40);
const otherSha = "b".repeat(40);
const digest = "c".repeat(64);

function publicationSnapshot() {
  const snapshot = fixture();
  snapshot.workflows.data.workflows.push({
    id: 8, path: ".github/workflows/publish-images.yml", name: "Publish container images",
  });
  snapshot.publication_runs = { data: { workflow_runs: [
    {
      id: 80, workflow_id: 8, status: "completed", conclusion: "success",
      head_branch: "main", head_sha: sha, created_at: "2026-01-01T10:00:00Z",
      html_url: "https://github.com/jplane/aw-test/actions/runs/80",
    },
    {
      id: 81, workflow_id: 8, status: "completed", conclusion: "failure",
      head_branch: "main", head_sha: otherSha, created_at: "2026-01-02T10:00:00Z",
      html_url: "https://github.com/jplane/aw-test/actions/runs/81",
    },
    {
      id: 82, workflow_id: 8, status: "completed", conclusion: "success",
      head_branch: "feature", head_sha: otherSha, created_at: "2026-01-03T10:00:00Z",
    },
  ] }, truncated: false };
  snapshot.release = {
    data: {
      source_sha: sha,
      manifest_digest: `sha256:${"d".repeat(64)}`,
      images: Object.fromEntries(
        ["app-frontend", "app-backend", "factory-dashboard", "factory-relay"].map(
          (name) => [name, `ghcr.io/jplane/aw-test-${name}@sha256:${digest}`],
        ),
      ),
    },
    run_started_at: "2026-01-01T10:00:00Z",
  };
  return snapshot;
}

test("deploy separates latest failure from tags for the last observed successful main run", async () => {
  const { elements, stages } = await setup(publicationSnapshot());
  assert.equal(elements["map-deploy"].textContent, "failure");
  stages[5].click();
  const [runs, images] = elements["issue-flows"].children[0].children;
  assert.match(runs.textContent, /Latest observed runfailure/);
  assert.match(images.textContent, /Latest observed successful publication:/);
  for (const name of ["app-frontend", "app-backend", "factory-dashboard", "factory-relay"]) {
    assert.match(images.textContent, new RegExp(`${name}Published`));
  }
  assert.doesNotMatch(images.textContent, /sha256:/);
  assert.match(images.textContent, /Publication does not prove active deployment/);
  assert.match([...runs.querySelectorAll("a")].map((link) => link.href).join(" "), /actions\/runs\/81/);
});

test("active Azure revisions remain separate from a newer failed publication", async () => {
  const snapshot = publicationSnapshot();
  snapshot.deployments = {
    enabled: true, checked_at: "2026-01-03T10:00:00Z",
    components: { relay: { state: "ready", revisions: [{
      application: "aw-test-dev-relay", revision: "aw-test-dev-relay--previous",
      source_sha: sha, image: `ghcr.io/jplane/aw-test-factory-relay@sha256:${digest}`,
    }] } },
  };
  const { elements, stages } = await setup(snapshot);
  stages[5].click();
  const [runs] = elements["issue-flows"].children[0].children;
  assert.match(runs.textContent, /Azure relayReady revisions/);
  assert.match(runs.textContent, /aw-test-dev-relay--previous/);
  assert.match(runs.textContent, /Latest observed runfailure/);
  assert.match(runs.textContent, /Azure appUnknown/);
});

test("publication order uses the latest attempt start for reruns", async () => {
  const snapshot = publicationSnapshot();
  const success = snapshot.publication_runs.data.workflow_runs.find((run) => run.id === 80);
  success.run_started_at = "2026-01-04T10:00:00Z";
  success.run_attempt = 2;
  const { elements, stages } = await setup(snapshot);
  stages[5].click();
  assert.match(elements["issue-flows"].textContent, /Latest observed runsuccess/);
  assert.match([...elements["issue-flows"].querySelectorAll("a")].map((link) => link.href).join(" "), /actions\/runs\/80/);
});

test("incomplete loaded history is labelled even when a success was observed", async () => {
  const snapshot = publicationSnapshot();
  snapshot.publication_runs.truncated = true;
  const { elements, stages } = await setup(snapshot);
  stages[5].click();
  assert.match(elements["issue-flows"].textContent, /Run history is incomplete/);
});

test("completed run without a conclusion is unknown, not successful", async () => {
  const snapshot = publicationSnapshot();
  snapshot.publication_runs.data.workflow_runs.find((run) => run.id === 81).conclusion = null;
  const { elements, stages } = await setup(snapshot);
  assert.equal(elements["map-deploy"].textContent, "unknown");
  stages[5].click();
  assert.match(elements["issue-flows"].textContent, /Latest observed rununknown/);
});

test("unavailable or invalid release manifest never invents image digests", async () => {
  const snapshot = publicationSnapshot();
  snapshot.release.data.images["app-backend"] = "evil.example/invalid";
  const { elements, stages, setFetch } = await setup(snapshot);
  stages[5].click();
  assert.match(elements["issue-flows"].textContent, /Release manifest unavailable/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /ghcr\.io/);

  snapshot.publication_runs = { data: null, error: "HTTP 403" };
  snapshot.release = { data: null, error: "Release manifest unavailable or invalid." };
  setFetch(async () => ({ ok: true, json: async () => snapshot }));
  await elements.refresh.click();
  assert.equal(elements["map-deploy"].textContent, "Unknown");
  assert.match(elements["issue-flows"].textContent, /history is unknown/);
  assert.match(elements.notice.textContent, /runs/);
});

test("truncated publication history loads its own pages without inventing a release", async () => {
  const snapshot = publicationSnapshot();
  snapshot.publication_runs.data.workflow_runs = snapshot.publication_runs.data.workflow_runs.filter((run) => run.id === 81);
  snapshot.publication_runs.truncated = true;
  snapshot.release = { data: null, error: "Release manifest unavailable." };
  const { elements, stages, setFetch } = await setup(snapshot);
  stages[5].click();
  assert.match(elements["issue-flows"].textContent, /Release manifest unavailable/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /ghcr\.io/);
  setFetch(async (url) => {
    assert.equal(url, "/api/publication-runs?page=2");
    return ({
    ok: true,
    json: async () => ({
      data: { workflow_runs: [{
        id: 80, workflow_id: 8, status: "completed", conclusion: "success",
        head_branch: "main", head_sha: sha, created_at: "2026-01-01T10:00:00Z",
      }] },
      page: 2,
      truncated: false,
    }),
    });
  });
  const more = [...elements["issue-flows"].querySelectorAll("button")]
    .find((button) => button.className === "load-more");
  assert.ok(more);
  await more.click();
  assert.match(elements["issue-flows"].textContent, /Release manifest unavailable/);
});

test("publication metric reflects complete loaded pages rather than the initial snapshot", async () => {
  const snapshot = publicationSnapshot();
  snapshot.factory_metrics = { deploys_24h: 99 };
  snapshot.publication_runs.data.workflow_runs = [{
    id: 81, head_branch: "main", status: "completed", conclusion: "failure",
    created_at: new Date().toISOString(),
  }];
  snapshot.publication_runs.truncated = true;
  const { elements, stages, setFetch } = await setup(snapshot);
  assert.equal(elements["metric-deploys"].textContent, "Unknown");
  stages[5].click();
  setFetch(async () => ({
    ok: true, json: async () => ({
      data: { workflow_runs: [
        { id: 80, head_branch: "main", status: "completed", conclusion: "success",
          created_at: new Date().toISOString() },
        { id: 82, head_branch: "feature", status: "completed", conclusion: "success",
          created_at: new Date().toISOString() },
        { id: 83, head_branch: "main", status: "completed", conclusion: "success",
          created_at: new Date(Date.now() - 25 * 60 * 60 * 1000).toISOString() },
      ] }, page: 2, truncated: false,
    }),
  }));
  const more = [...elements["issue-flows"].querySelectorAll("button")]
    .find((button) => button.className === "load-more");
  await more.click();
  assert.equal(elements["metric-deploys"].textContent, "1 publication");
  assert.equal(elements["metric-deploys-detail"].textContent, "Successful main runs");
});
