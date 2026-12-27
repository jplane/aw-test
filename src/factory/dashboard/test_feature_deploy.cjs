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
  assert.equal(elements["issue-flows-count"].textContent, "2 publications loaded");
  const [runs, images] = elements["issue-flows"].children[0].children;
  assert.match(runs.textContent, /Latest observed publicationfailure/);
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
    components: {
      app: { state: "ready", revisions: ["backend", "frontend"].map((name) => ({
        application: `aw-test-dev-${name}`, revision: `aw-test-dev-${name}--previous`,
        source_sha: sha, image: `ghcr.io/jplane/aw-test-app-${name}@sha256:${digest}`,
      })) },
      relay: { state: "ready", revisions: [{
        application: "aw-test-dev-relay", revision: "aw-test-dev-relay--previous",
        source_sha: sha, image: `ghcr.io/jplane/aw-test-factory-relay@sha256:${digest}`,
      }] },
    },
  };
  const { elements, stages } = await setup(snapshot);
  stages[5].click();
  const [runs] = elements["issue-flows"].children[0].children;
  assert.match(runs.textContent, /Azure relayReady revisions/);
  assert.match(runs.textContent, /aw-test-dev-relay--previous/);
  assert.match(runs.textContent, /Latest observed publicationfailure/);
  const cards = [...runs.querySelectorAll("article")];
  const app = cards.find((card) => card.textContent.startsWith("Azure app"));
  const relay = cards.find((card) => card.textContent.startsWith("Azure relay"));
  assert.match(app.textContent, /aw-test-dev-backend--previous/);
  assert.match(app.textContent, /aw-test-dev-frontend--previous/);
  assert.doesNotMatch(app.textContent, /aw-test-dev-relay--previous/);
  assert.match(relay.textContent, /aw-test-dev-relay--previous/);
});

test("publication order uses the latest attempt start for reruns", async () => {
  const snapshot = publicationSnapshot();
  const success = snapshot.publication_runs.data.workflow_runs.find((run) => run.id === 80);
  success.run_started_at = "2026-01-04T10:00:00Z";
  success.run_attempt = 2;
  const { elements, stages } = await setup(snapshot);
  stages[5].click();
  assert.match(elements["issue-flows"].textContent, /Latest observed publicationsuccess/);
  assert.match([...elements["issue-flows"].querySelectorAll("a")].map((link) => link.href).join(" "), /actions\/runs\/80/);
});

test("incomplete loaded history is labelled even when a success was observed", async () => {
  const snapshot = publicationSnapshot();
  snapshot.publication_runs.truncated = true;
  const { elements, stages } = await setup(snapshot);
  stages[5].click();
  assert.match(elements["issue-flows"].textContent, /Only the first page of publication runs was loaded/);
});

test("completed run without a conclusion is unknown, not successful", async () => {
  const snapshot = publicationSnapshot();
  snapshot.publication_runs.data.workflow_runs.find((run) => run.id === 81).conclusion = null;
  const { elements, stages } = await setup(snapshot);
  assert.equal(elements["map-deploy"].textContent, "result not provided");
  stages[5].click();
  assert.match(elements["issue-flows"].textContent, /Latest observed publicationresult not provided/);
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
  assert.equal(elements["map-deploy"].textContent, "Run load failed");
  assert.match(elements["issue-flows"].textContent, /history could not be loaded/);
  assert.match(elements.notice.textContent, /runs/);
});

test("truncated publication history does not invent a release or load older pages", async () => {
  const snapshot = publicationSnapshot();
  snapshot.publication_runs.data.workflow_runs = snapshot.publication_runs.data.workflow_runs.filter((run) => run.id === 81);
  snapshot.publication_runs.truncated = true;
  snapshot.release = { data: null, error: "Release manifest unavailable." };
  const { elements, stages } = await setup(snapshot);
  stages[5].click();
  assert.match(elements["issue-flows"].textContent, /Release manifest unavailable/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /ghcr\.io/);
  assert.equal([...elements["issue-flows"].querySelectorAll("button")]
    .some((button) => button.className === "load-more"), false);
});

test("deployment metric uses deployment history instead of publication runs", async () => {
  const snapshot = publicationSnapshot();
  snapshot.deployment_history = { count: 0, components: {
    app: { count: 0, started_at: 1700000000 }, dashboard: { count: 0, started_at: 1700000000 },
    relay: { count: 0, started_at: 1700000000 },
  } };
  const { elements } = await setup(snapshot);
  assert.equal(elements["metric-deploys"].textContent, "0 deployments");
  assert.match(elements["metric-deploys-detail"].textContent, /excludes rollbacks/);
});

test("active Azure deploy runs remain visible when publication history fails", async () => {
  const snapshot = publicationSnapshot();
  snapshot.workflows.data.workflows.push({ id: 9, path: ".github/workflows/deploy-azure.yml" });
  snapshot.runs.data.workflow_runs.push({
    id: 90, workflow_id: 9, run_attempt: 1, name: "Deploy Azure",
    status: "in_progress", head_branch: "main",
  });
  snapshot.runs.truncated = true;
  snapshot.publication_runs = { data: null, error: "HTTP 403" };
  snapshot.worker_jobs = { runs: [{ run_id: 90, attempt: 1, jobs: [{
    id: 1, name: "Deploy relay", status: "in_progress", started_at: "2026-01-01T10:00:00Z",
  }] }] };
  const { elements, stages } = await setup(snapshot);
  stages[5].click();
  assert.match(elements["issue-flows"].textContent, /Deploy Azure/);
  assert.match(elements["issue-flows"].textContent, /Deploy relay: in progress/);
  assert.match(elements["issue-flows"].textContent, /Publication runs could not be loaded: HTTP 403/);
  assert.match(elements["issue-flows"].textContent, /Recent workflow runs: first page loaded/);
});

test("deploy reports a failed recent-runs source independently of publication history", async () => {
  const snapshot = publicationSnapshot();
  snapshot.runs = { data: null, error: "HTTP 503" };
  const { elements, stages } = await setup(snapshot);
  stages[5].click();
  assert.match(elements["issue-flows"].textContent, /Recent workflow runs could not be loaded: HTTP 503/);
});
