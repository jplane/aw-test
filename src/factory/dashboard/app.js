"use strict";

const $ = (id) => document.getElementById(id);
let current = null;
let snapshotFailure = null;
let selectedStage = "build";
let timer = null;
let busy = false;
let phaseGeneration = 0;
let phaseScheduled = false;
let phaseLoading = null;
let visiblePhases = new Set();
const phaseResults = new Map();
const phaseQueue = new Map();
const phaseRetries = new Map();
const expandedJourneys = new Set();
const stagePageSize = 10;
const stagePages = new Map();
let paginationControls = new Map();
const phaseLayouts = new WeakMap();
const phaseResizeObserver = typeof ResizeObserver === "function"
  ? new ResizeObserver((entries) => {
    for (const entry of entries) phaseLayouts.get(entry.target)?.(entry.contentRect.width);
  }) : null;
let observeData = null;
let observeWindow = "15m";
let observeLoading = false;
let observeError = false;
let observeRequest = 0;
let observeQuery = null;
let factoryHealth = null;
let factoryRequest = 0;
let learnData = null;
let learnLoading = false;
let learnError = false;
let learnRequest = 0;
function initialTheme() {
  try {
    const saved = localStorage.getItem("factory-theme");
    return saved === "dark" ? "dark" : "light";
  } catch {
    return "light";
  }
}
function applyTheme(theme) {
  if (document.documentElement?.setAttribute) {
    document.documentElement.setAttribute("data-theme", theme);
  }
  const button = $("theme-toggle");
  if (!button) return;
  const dark = theme === "dark";
  button.textContent = `Theme: ${dark ? "Dark" : "Light"}`;
  button.setAttribute("aria-pressed", String(dark));
  button.setAttribute("aria-label", `Switch to ${dark ? "light" : "dark"} theme`);
}
// Allowlist: runs from workflows without a stage entry are intentionally hidden.
const workflowStages = Object.freeze({
  ".github/workflows/research-issue.lock.yml": "find",
  ".github/workflows/factory-coding-worker.lock.yml": "build",
  ".github/workflows/backend-ci.yml": "verify",
  ".github/workflows/frontend-ci.yml": "verify",
  ".github/workflows/dashboard-ci.yml": "verify",
  ".github/workflows/factory-review-gate.yml": "review",
  ".github/workflows/publish-images.yml": "deploy",
  ".github/workflows/deploy-azure.yml": "deploy",
});
const conventionalWorkflows = new Set([
  ".github/workflows/backend-ci.yml",
  ".github/workflows/frontend-ci.yml",
  ".github/workflows/dashboard-ci.yml",
  ".github/workflows/factory-review-gate.yml",
  ".github/workflows/publish-images.yml",
  ".github/workflows/deploy-azure.yml",
]);
const publicationImages = Object.freeze([
  "app-frontend", "app-backend", "factory-dashboard", "factory-relay",
]);
const failureStates = Object.freeze(["failure", "timed_out", "action_required", "startup_failure"]);
const activeStates = Object.freeze(["queued", "in_progress", "requested", "pending", "waiting", "action_required"]);
const isActiveRun = (run) => activeStates.includes(run.status);

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function renderFactoryHealth() {
  const container = $("factory-health");
  container.replaceChildren();
  for (const name of ["dashboard", "relay"]) {
    const source = factoryHealth?.services?.[name];
    const section = element("div", undefined, "factory-health-service");
    section.append(element("strong", name === "dashboard" ? "Dashboard" : "Relay"));
    if (!source?.available) {
      section.append(element("p", source?.error || "Factory metrics could not be loaded.", "health-status"));
    } else {
      const values = source.data || {};
      const formatted = [
        ["Operations/s", values.request_rate, 1, ""],
        ["Failures", values.error_rate, 100, "%"],
        ["P95", values.p95_ms, 1, "ms"],
      ];
      if (!formatted.some(([, value]) => Number.isFinite(value))) {
        section.append(element("p", "No metric samples in the last 15 minutes.", "health-status"));
      } else {
        const grid = element("div", undefined, "health-grid");
        for (const [label, value, scale, suffix] of formatted) {
          const item = element("div");
          item.append(element("strong", Number.isFinite(value) ? `${(value * scale).toFixed(2)}${suffix}` : "No samples"));
          item.append(element("span", label));
          grid.append(item);
        }
        section.append(grid);
      }
    }
    container.append(section);
  }
}

async function loadFactoryHealth() {
  const request = ++factoryRequest;
  try {
    const response = await fetch("/api/observe?source=factory", { cache: "no-store" });
    if (!response.ok) throw new Error("Factory metrics read failed");
    const result = await response.json();
    if (!result.services || result.window !== "15m") throw new Error("Invalid factory metrics");
    if (request !== factoryRequest) return;
    factoryHealth = result;
  } catch {
    if (request !== factoryRequest) return;
    factoryHealth = null;
  }
  renderFactoryHealth();
}

function link(text, url) {
  const node = element("a", text);
  node.href = url;
  node.target = "_blank";
  node.rel = "noopener noreferrer";
  return node;
}

function githubLink(text, path) {
  return link(text, `https://github.com/jplane/aw-test/${path}`);
}

function when(value) {
  if (!value) return "time not provided";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "time not provided" : date.toLocaleString();
}

function formatTokenCount(value) {
  if (!Number.isFinite(value) || value <= 0) return "0";
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(value >= 10_000_000 ? 0 : 1)}M`;
  if (value >= 1_000) return `${(value / 1_000).toFixed(value >= 100_000 ? 0 : 1)}K`;
  return `${Math.round(value)}`;
}

function badge(text, kind = "") {
  return element("span", text, `badge ${kind}`.trim());
}

function statusKind(status) {
  if (["success", "active", "completed"].includes(status)) return "good";
  if (failureStates.includes(status)) return "bad";
  if (["waiting", "pending", "queued", "in_progress", "requested"].includes(status)) return "warn";
  return "";
}

function stateText(run) {
  if (!run) return "No recent run observed";
  return run.status === "completed" ? (run.conclusion || "result not provided") : (run.status || "status not provided");
}

function isSkippedRun(run) {
  return run.conclusion === "skipped";
}

function publicationRuns(snapshot) {
  const runs = data(snapshot.publication_runs, "workflow_runs");
  if (!runs) return null;
  return runs.filter((run) => run.head_branch === "main")
    .sort((a, b) => (Date.parse(b.run_started_at || b.created_at) || 0)
      - (Date.parse(a.run_started_at || a.created_at) || 0));
}

function publicationTime(run) {
  return run.run_started_at || run.created_at;
}

function publicationStatus(run) {
  return run.status === "completed" && !run.conclusion ? "result not provided" : stateText(run);
}

function renderPublicationImages(container, snapshot) {
  const release = data(snapshot.release);
  if (!release || typeof release.source_sha !== "string"
    || !/^[a-f0-9]{40}$/.test(release.source_sha)
    || !/^sha256:[a-f0-9]{64}$/.test(release.manifest_digest || "")
    || !release.images || !publicationImages.every((name) =>
      new RegExp(`^ghcr\\.io/jplane/aw-test-${name}@sha256:[a-f0-9]{64}$`).test(release.images[name] || ""))) {
    container.append(element("div", snapshot.release?.error || "Release manifest unavailable.", "empty"));
    return;
  }
  container.append(element("p",
    `Latest observed successful publication: ${when(snapshot.release.run_started_at)}. Publication does not prove active deployment.`,
    "hint"));
  if (snapshot.release.truncated || snapshot.publication_runs?.truncated || snapshot.publication_runs?.error) {
    container.append(element("p", "Only the first page of publication runs was loaded.", "hint"));
  }
  for (const name of publicationImages) {
    addItem(container, name, "Published image", "Published", "good");
  }
}

function renderAzureDeployments(container, snapshot) {
  container.append(element("h3", "Active Azure revisions"));
  const azure = snapshot.azure_links;
  if (azure?.available && azure.links) {
    const links = azure.links;
    if (links?.container_apps) container.append(link("Open Azure Container Apps", links.container_apps));
  }
  const observed = snapshot.deployments;
  if (!observed?.enabled) {
    container.append(element("p", "Azure deployment observation is not configured.", "hint"));
    return;
  }
  for (const component of ["app", "dashboard", "relay"]) {
    const value = observed.components?.[component];
    const revisions = value?.revisions;
    const valid = Array.isArray(revisions) && revisions.length === (component === "app" ? 2 : 1)
      && revisions.every((item) => typeof item.application === "string"
        && /^aw-test-[a-z0-9-]+$/.test(item.application)
        && typeof item.revision === "string" && item.revision.startsWith(`${item.application}--`)
        && /^[a-f0-9]{40}$/.test(item.source_sha || "")
        && /^ghcr\.io\/jplane\/aw-test-(app-backend|app-frontend|factory-dashboard|factory-relay)@sha256:[a-f0-9]{64}$/.test(item.image || ""));
    const state = valid && ["ready", "not_ready"].includes(value?.state) ? value.state : "unknown";
    addItem(container, `Azure ${component}`, `Checked ${when(observed.checked_at)}`,
      state === "ready" ? "Ready revisions" : state === "not_ready" ? "Not ready" : "Revision read failed",
      state === "ready" ? "good" : "warn");
    if (valid) {
      for (const item of revisions) {
        container.append(element("p", `${item.application} · ${item.revision}`, "hint"));
      }
    }
  }
}

function renderPagedItems(container, stage, column, items, renderItem, emptyMessage, errorMessage) {
  if (items === null) {
    container.append(element("div", errorMessage, "empty"));
    return;
  }
  if (!items.length) {
    container.append(element("div", emptyMessage, "empty"));
    return;
  }
  const pageKey = `${stage}:${column}`;
  const pageCount = Math.ceil(items.length / stagePageSize);
  const page = Math.min(stagePages.get(pageKey) || 0, pageCount - 1);
  stagePages.set(pageKey, page);
  items.slice(page * stagePageSize, (page + 1) * stagePageSize).forEach(renderItem);
  if (pageCount < 2) return;

  const pager = element("div", undefined, "pagination");
  pager.setAttribute("role", "navigation");
  pager.setAttribute("aria-label", `${column} pages`);
  const previous = element("button", "Previous");
  previous.type = "button";
  previous.disabled = page === 0;
  previous.setAttribute("aria-label", `Previous page of ${column}`);
  const pageStatus = element("span",
    `Showing ${page * stagePageSize + 1}-${Math.min((page + 1) * stagePageSize, items.length)} of ${items.length}`);
  pageStatus.setAttribute("aria-live", "polite");
  const next = element("button", "Next");
  next.type = "button";
  next.disabled = page === pageCount - 1;
  next.setAttribute("aria-label", `Next page of ${column}`);
  const previousKey = `${pageKey}:previous`;
  const nextKey = `${pageKey}:next`;
  paginationControls.set(previousKey, previous);
  paginationControls.set(nextKey, next);
  previous.addEventListener("click", () => {
    if (previous.disabled) return;
    stagePages.set(pageKey, page - 1);
    renderStage(current);
    paginationControls.get(previousKey)?.focus();
  });
  next.addEventListener("click", () => {
    if (next.disabled) return;
    stagePages.set(pageKey, page + 1);
    renderStage(current);
    paginationControls.get(nextKey)?.focus();
  });
  pager.append(previous, pageStatus, next);
  container.append(pager);
}

function appendStageRuns(container, snapshot, stage, excludedRunIds = new Set()) {
  const workflows = data(snapshot.workflows, "workflows");
  if (!Object.values(workflowStages).includes(stage)) return;
  if (workflows === null) {
    renderPagedItems(container, stage, "workflow runs", null, () => {},
      "", `Workflow mapping unavailable: ${snapshot.workflows.error || "GitHub data unavailable."}`);
    return;
  }
  const workflowIds = new Set(workflows
    .filter((workflow) => workflowStages[workflow.path] === stage
      && Number.isSafeInteger(workflow.id))
    .map((workflow) => workflow.id));
  if (!workflowIds.size) {
    renderPagedItems(container, stage, "workflow runs", [], () => {},
      "No mapped workflows available for this stage.", "");
    return;
  }
  const source = stage === "deploy" ? snapshot.publication_runs : snapshot.runs;
  const runs = data(source, "workflow_runs");
  if (runs === null && stage !== "deploy") {
    renderPagedItems(container, stage, "workflow runs", null, () => {},
      "", `Workflow runs could not be loaded: ${source?.error || "GitHub data unavailable."}`);
    return;
  }
  const stageRuns = (stage === "deploy"
    ? [...(publicationRuns(snapshot) || []), ...(data(snapshot.runs, "workflow_runs") || [])
      .filter((run) => workflowIds.has(run.workflow_id) && !(runs || []).some((publication) => publication.id === run.id))]
    : runs.filter((run) => workflowIds.has(run.workflow_id)))
    .filter((run) => !excludedRunIds.has(run.id) && !isSkippedRun(run))
    .filter(isActiveRun);
  renderPagedItems(container, stage, "workflow runs", stageRuns, (run) => {
    addRunRow(container, run, snapshot);
  }, "No active workflow runs found in the fetched page.", "");
  const sources = stage === "deploy"
    ? [["Publication runs", snapshot.publication_runs], ["Recent workflow runs", snapshot.runs]]
    : [["Workflow runs", source]];
  for (const [label, result] of sources) {
    if (data(result, "workflow_runs") === null || result?.error) {
      container.append(element("div", `${label} could not be loaded: ${result?.error || "GitHub data unavailable."}`, "empty"));
    }
    if (result?.truncated) container.append(element("p", `${label}: first page loaded; more are available.`, "hint"));
  }
}

function addItem(parent, title, detail, status, kind, url) {
  const item = element("article", undefined, "item");
  const heading = element("div", undefined, "item-title");
  heading.append(url ? link(title, url) : element("span", title));
  if (status) heading.append(badge(status, kind));
  item.append(heading);
  if (detail) item.append(element("p", detail));
  parent.append(item);
  return item;
}

function data(result, key) {
  if (!result || result.data === null || result.data === undefined) return null;
  return key ? result.data[key] : result.data;
}

function issueNumber(value) {
  if (typeof value !== "string") return null;
  const match = value.match(/^(?:Factory Coding Worker - Issue #|factory\/issue-)([1-9]\d*)$/);
  return match && Number.isSafeInteger(Number(match[1])) ? Number(match[1]) : null;
}

function addPull(parent, pr, snapshot, status = pr.draft ? "Draft" : "Open PR",
  kind = pr.draft ? "warn" : "") {
  const result = snapshot.checks[String(pr.number)];
  const checks = data(result, "check_runs");
  const approvalRequired = Array.isArray(checks) && checks.some(isApprovalRequiredGate);
  let detail = pr.draft ? "Draft pull request" : "Open pull request";
  if (Array.isArray(checks)) {
    const failed = checks.filter((check) =>
      failureStates.includes(check.conclusion)
      && !isApprovalRequiredGate(check));
    const names = failed.map((check) => check.name).filter((name) => typeof name === "string" && name.trim());
    const waiting = checks.filter((check) => ["waiting", "pending", "queued", "in_progress", "requested"].includes(check.status)).length;
    detail += ` · ${failed.length} failed / ${waiting} pending checks`;
    if (names.length) detail += `: ${names.join(", ")}`;
    if (result.truncated) detail += " · first page of checks";
    detail += " (check runs only)";
  } else {
    detail += " · checks could not be loaded";
  }
  if (approvalRequired) detail += " · Owner approval required";
  const item = addItem(parent, `PR #${pr.number} ${pr.title}`, detail, status, kind,
    `https://github.com/jplane/aw-test/pull/${pr.number}`);
  if (Number.isSafeInteger(pr.number) && pr.number > 0) item.dataset.focusKey = `pr:${pr.number}`;
  const issueNumbers = new Set(Array.isArray(pr.issue_numbers) ? pr.issue_numbers : []);
  const branchIssue = issueNumber(pr.head_branch || "");
  if (branchIssue) issueNumbers.add(branchIssue);
  for (const number of issueNumbers) appendIssueContext(item, number, snapshot);
}

function appendIssueContext(parent, number, snapshot) {
  if (!Number.isSafeInteger(number) || number <= 0) return;
  parent.dataset.issueNumber = String(number);
  const details = element("details", undefined, "issue-details");
  details.dataset.issueNumber = String(number);
  const expansionKey = parent.dataset.focusKey ? `${parent.dataset.focusKey}:issue:${number}` : null;
  details.open = expansionKey !== null && expandedJourneys.has(expansionKey);
  details.addEventListener("toggle", () => {
    if (!expansionKey) return;
    if (details.open) expandedJourneys.add(expansionKey);
    else expandedJourneys.delete(expansionKey);
  });
  const summary = element("summary", `Issue #${number} context`);
  summary.setAttribute("aria-label", `Issue ${number} context`);
  details.append(summary);
  const context = element("div", undefined, "issue-context");
  const issues = data(snapshot.issues);
  const pulls = data(snapshot.pulls);
  const runs = data(snapshot.runs, "workflow_runs");
  const workflows = data(snapshot.workflows, "workflows");
  const issue = issues?.find((item) => item.number === number && !item.pull_request);
  context.append(githubLink(issue ? `#${number} ${issue.title} ↗` : `Issue #${number} on GitHub ↗`, `issues/${number}`));
  context.append(element("p", "Associations are inferred from observed titles, branches and PR references.", "hint"));
  const workerIds = new Set((workflows || [])
    .filter((workflow) => workflow.path === ".github/workflows/factory-coding-worker.lock.yml")
    .map((workflow) => workflow.id));
  const relatedRuns = (runs || []).filter((run) => workerIds.has(run.workflow_id)
    && (issueNumber(run.display_title || run.name || "") === number
      || issueNumber(run.head_branch || "") === number));
  const relatedPulls = (pulls || []).filter((pr) =>
    (Array.isArray(pr.issue_numbers) && pr.issue_numbers.includes(number))
      || issueNumber(pr.head_branch || "") === number);
  for (const run of relatedRuns) {
    const url = Number.isSafeInteger(run.id) && run.id > 0
      ? `https://github.com/jplane/aw-test/actions/runs/${run.id}` : null;
    addItem(context, run.display_title || run.name || "Worker run", when(run.created_at),
      stateText(run), statusKind(stateText(run)), url);
  }
  for (const pr of relatedPulls) {
    const checks = data(snapshot.checks?.[String(pr.number)], "check_runs");
    const checkResult = snapshot.checks?.[String(pr.number)];
    const failed = Array.isArray(checks) ? checks.filter((check) =>
      failureStates.includes(check.conclusion) && !isApprovalRequiredGate(check)).length : null;
    const pending = Array.isArray(checks) ? checks.filter((check) =>
      ["waiting", "pending", "queued", "in_progress", "requested"].includes(check.status)).length : null;
    let detail = failed === null ? "Checks could not be loaded"
      : !checks.length ? "No check runs observed"
        : `${failed} failed / ${pending} pending checks`;
    if (checkResult?.truncated) detail += " · first page of checks";
    if (checkResult?.error) detail += ` · ${checkResult.error}`;
    addItem(context, `PR #${pr.number} ${pr.title}`, detail,
      pr.draft ? "Draft" : "Open", pr.draft ? "warn" : "",
      `https://github.com/jplane/aw-test/pull/${pr.number}`);
  }
  if (!relatedRuns.length && !relatedPulls.length) {
    context.append(element("p", "No associated runs or PRs observed.", "hint"));
  }
  if (["issues", "workflows", "runs", "pulls"].some((key) =>
    !snapshot[key] || snapshot[key].data == null || snapshot[key].error || snapshot[key].truncated)) {
    context.append(element("p", "Associations use loaded issues, runs and pull requests; a source failed or has more pages.", "hint"));
  }
  details.append(context);
  parent.append(details);
}

function queuePhases(run) {
  if (!Number.isSafeInteger(run.id) || run.id <= 0 ||
      !Number.isSafeInteger(run.run_attempt) || run.run_attempt <= 0) return null;
  const key = `${run.id}:${run.run_attempt}`;
  visiblePhases.add(key);
  const previous = phaseResults.get(key);
  if ((!previous || previous.revalidate) && !phaseQueue.has(key)) {
    if (previous) phaseResults.set(key, { ...previous, revalidate: false, refreshing: true });
    phaseQueue.set(key, run);
    if (!phaseScheduled && !phaseLoading) {
      phaseScheduled = true;
      Promise.resolve().then(loadPhaseBatch);
    }
  }
  return phaseResults.get(key) || { loading: true };
}

function prunePhaseQueue() {
  for (const key of phaseQueue.keys()) {
    if (visiblePhases.has(key)) continue;
    phaseQueue.delete(key);
    const previous = phaseResults.get(key);
    if (previous?.refreshing) phaseResults.set(key, { ...previous, refreshing: false, revalidate: true });
  }
}

async function loadPhaseBatch() {
  phaseScheduled = false;
  prunePhaseQueue();
  if (phaseLoading || !phaseQueue.size) return;
  const request = { generation: phaseGeneration, controller: new AbortController() };
  phaseLoading = request;
  const batch = [...phaseQueue.entries()].slice(0, 5);
  for (const [key] of batch) {
    phaseQueue.delete(key);
    if (!phaseResults.has(key)) phaseResults.set(key, { loading: true });
  }
  try {
    const query = batch.map(([key]) => `run=${encodeURIComponent(key)}`).join("&");
    const response = await fetch(`/api/run-phases?${query}`, { cache: "no-store", signal: request.controller.signal });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const result = await response.json();
    if (!Array.isArray(result.runs)) throw new Error("Invalid phase data");
    if (request.generation === phaseGeneration) {
      for (const [key, run] of batch) {
        const [id, attempt] = key.split(":").map(Number);
        const entry = result.runs.find((item) => item.run_id === id && item.attempt === attempt);
        if (entry?.error === "Job read budget exhausted." && (phaseRetries.get(key) || 0) < 2) {
          phaseRetries.set(key, (phaseRetries.get(key) || 0) + 1);
          const previous = phaseResults.get(key);
          if (Array.isArray(previous?.jobs)) {
            phaseResults.set(key, { ...previous, refreshing: visiblePhases.has(key), revalidate: !visiblePhases.has(key) });
          } else {
            phaseResults.delete(key);
          }
          if (visiblePhases.has(key)) phaseQueue.set(key, run);
        } else {
          const result = entry || { error: "Run phases unavailable." };
          const previous = phaseResults.get(key);
          phaseResults.set(key, result.error && Array.isArray(previous?.jobs)
            ? { ...previous, refreshing: false, revalidate: false, error: result.error }
            : result);
        }
      }
    }
  } catch (error) {
    if (request.generation === phaseGeneration) {
      for (const [key] of batch) {
        const previous = phaseResults.get(key);
        const detail = `Could not load phases (${error.message}).`;
        phaseResults.set(key, Array.isArray(previous?.jobs)
          ? { ...previous, refreshing: false, revalidate: false, error: detail }
          : { error: detail });
      }
    }
  } finally {
    if (phaseLoading === request) {
      phaseLoading = null;
      if (request.generation === phaseGeneration && current && selectedStage !== "learn") renderStage(current);
      if (phaseQueue.size && !phaseScheduled) {
        phaseScheduled = true;
        Promise.resolve().then(loadPhaseBatch);
      }
    }
  }
}

function addRunRow(parent, run, snapshot, location = "run", phaseProjection = null) {
  const row = element("article", undefined, "item run-row");
  if (Number.isSafeInteger(run.id) && run.id > 0) {
    row.dataset.focusKey = `${location}:${run.id}:${run.run_attempt ?? "unknown"}`;
  }
  const main = element("div", undefined, "run-main");
  const heading = element("div", undefined, "item-title");
  const title = run.display_title || run.name || "Workflow run";
  heading.append(Number.isSafeInteger(run.id) && run.id > 0
    ? githubLink(title, `actions/runs/${run.id}`) : element("span", title));
  const status = stateText(run).replaceAll("_", " ");
  heading.append(badge(status, statusKind(stateText(run))));
  main.append(heading);
  const phases = element("div", undefined, "timeline-phases");
  const projected = phaseProjection || snapshot.worker_jobs?.runs?.find((entry) =>
    entry.run_id === run.id && (entry.attempt ?? null) === (run.run_attempt ?? null));
  const phaseData = projected || (selectedStage !== "learn" ? queuePhases(run) : null);
  const jobs = (phaseData?.jobs || []).map((job, index) => ({ job, index }));
  const jobIdCounts = new Map();
  for (const { job } of jobs) {
    if (Number.isSafeInteger(job.id) && job.id > 0) jobIdCounts.set(job.id, (jobIdCounts.get(job.id) || 0) + 1);
  }
  jobs.sort((a, b) => {
    const first = Date.parse(a.job.started_at);
    const second = Date.parse(b.job.started_at);
    return (Number.isFinite(first) ? first : Infinity) - (Number.isFinite(second) ? second : Infinity) || a.index - b.index;
  });
  const track = element("ol", undefined, "phase-track");
  const untimedTrack = element("ul", undefined, "phase-untimed");
  track.setAttribute("aria-label", "Workflow phases by time; overlapping phases appear on separate rows");
  const phaseDetail = element("p", "", "phase-detail");
  let focusedPhase = null;
  let hoveredPhase = null;
  const updatePhaseDetail = () => {
    phaseDetail.textContent = focusedPhase?.label || hoveredPhase?.label || "";
  };
  const intervals = jobs.map(({ job }) => {
    const start = Date.parse(job.started_at);
    const end = job.status === "in_progress" ? Date.now() : Date.parse(job.completed_at);
    return Number.isFinite(start) && Number.isFinite(end) && end > start ? { start, end } : null;
  });
  const timed = intervals.filter(Boolean);
  const startTime = timed.length ? Math.min(...timed.map((item) => item.start)) : 0;
  const endTime = timed.length ? Math.max(...timed.map((item) => item.end)) : 1;
  const timedPhases = [];
  let hasUntimed = false;
  let phaseIndex = 0;
  for (const { job } of jobs) {
    const state = job.status === "completed" ? (job.conclusion || "result not provided") : (job.status || "status not provided");
    const kind = job.status === "in_progress" ? "running" : statusKind(job.conclusion || job.status);
    const label = `${job.name || "Unnamed phase"}: ${state.replaceAll("_", " ")}`;
    const phase = element("li", undefined, `stage-phase ${kind}`);
    const text = element("span", label);
    if (jobIdCounts.get(job.id) === 1) phase.dataset.phaseKey = String(job.id);
    phase.setAttribute("tabindex", "0");
    phase.setAttribute("aria-label", label);
    text.setAttribute("aria-label", label);
    phase.title = label;
    phase.addEventListener("focus", () => { focusedPhase = { phase, label }; updatePhaseDetail(); });
    phase.addEventListener("blur", () => { if (focusedPhase?.phase === phase) focusedPhase = null; updatePhaseDetail(); });
    phase.addEventListener("mouseenter", () => { hoveredPhase = { phase, label }; updatePhaseDetail(); });
    phase.addEventListener("mouseleave", () => { if (hoveredPhase?.phase === phase) hoveredPhase = null; updatePhaseDetail(); });
    const interval = intervals[phaseIndex++];
    if (interval) {
      const duration = endTime - startTime;
      phase.style.left = `${100 * (interval.start - startTime) / duration}%`;
      phase.style.width = `calc(${100 * (interval.end - interval.start) / duration}% - 3px)`;
      timedPhases.push({ phase, interval });
    } else {
      hasUntimed = true;
      phase.className += " untimed";
      phase.title = `${label} · duration not provided`;
    }
    phase.append(text);
    if (interval) track.append(phase);
    else untimedTrack.append(phase);
  }
  if (timed.length) {
    const layout = (width) => {
      const lanes = [];
      const duration = endTime - startTime;
      for (const { phase, interval } of timedPhases) {
        const start = 100 * (interval.start - startTime) / duration;
        const span = 100 * (interval.end - interval.start) / duration;
        const minimum = Math.min(10, width);
        const size = Math.max(minimum, width * span / 100 - 3);
        const left = width > 0 ? Math.min(width * start / 100, Math.max(0, width - size)) : 0;
        let lane = width > 0 ? lanes.findIndex((end) => end <= left) : -1;
        if (lane < 0) lane = lanes.length;
        lanes[lane] = left + size;
        phase.style.left = `${width > 0 ? 100 * left / width : start}%`;
        phase.style.top = `${lane * 28}px`;
      }
      track.style.height = `${lanes.length * 28}px`;
    };
    layout(0);
    phaseLayouts.set(track, layout);
    phaseResizeObserver?.observe(track);
    phases.append(track);
  }
  if (hasUntimed) phases.append(untimedTrack, element("p", "Duration not provided for some phases.", "hint"));
  if (jobs.length) phases.append(phaseDetail);
  if (phaseData?.loading) phases.append(element("p", "Loading phases…", "hint"));
  else if (phaseData?.refreshing || phaseData?.revalidate) phases.append(element("p", "Refreshing phases; previous data shown.", "hint"));
  else if (phaseData?.error) phases.append(element("p", `Phase data unavailable: ${phaseData.error}${phaseData.stale ? " Previous data shown." : ""}`, "hint"));
  else if (!phaseData?.jobs?.length && !phaseData?.truncated) phases.append(element("p", "Phase data unavailable.", "hint"));
  if (phaseData?.truncated) phases.append(element("p", "First 100 phases loaded; more are available.", "hint"));
  const usage = snapshot.ai_usage?.runs?.find((entry) =>
    entry.run_id === run.id && entry.attempt != null && entry.attempt === run.run_attempt);
  const cost = element("div", undefined, "run-usage");
  const workflow = data(snapshot.workflows, "workflows")?.find((item) => item.id === run.workflow_id);
  if (workflow && conventionalWorkflows.has(workflow.path)) {
    cost.append(element("strong", "Non-GH-AW workflow"));
    cost.append(element("p", "AI usage not tracked"));
  } else {
    cost.append(element("strong", usage?.aic != null ? `${Number(usage.aic).toFixed(1)} AIC` : "AIC not reported"));
    const tokens = usage?.input_tokens != null && usage?.output_tokens != null
      ? `${formatTokenCount(usage.input_tokens + usage.output_tokens)} reported input + output tokens` : "Tokens not reported";
    cost.append(element("p", `${tokens}${usage?.incomplete ? " · reported artifacts only" : ""}`));
  }
  row.append(main, cost, phases);
  const number = issueNumber(run.display_title || run.name || "") || issueNumber(run.head_branch || "");
  if (number) appendIssueContext(row, number, snapshot);
  parent.append(row);
}

function isApprovalRequiredGate(check) {
  return check.name === "factory-review"
    && check.conclusion === "failure"
    && check.review_outcome === "approval_required";
}

function readyForHumanReview(pr, snapshot) {
  if (pr.draft !== false) return false;
  const result = snapshot.checks?.[String(pr.number)];
  const checks = data(result, "check_runs");
  if (!Array.isArray(checks) || !checks.length || result.truncated) return false;
  return checks.every((check) =>
    check.status === "completed"
    && (check.conclusion === "success" || isApprovalRequiredGate(check)));
}

function stageFocusTarget(container) {
  const active = document.activeElement;
  if (!container.contains(active)) return null;
  const card = [...container.querySelectorAll("article")]
    .find((item) => item.dataset.focusKey && item.contains(active));
  const details = [...container.querySelectorAll("details")]
    .find((item) => item.dataset.issueNumber && item.contains(active));
  if (details && !card) return { type: "fallback" };
  const scope = { card: card?.dataset.focusKey, issue: details?.dataset.issueNumber };
  if (active.tagName === "A") {
    return { type: "link", href: active.href, ...scope };
  }
  if (active.tagName === "BUTTON") {
    const label = active.getAttribute("aria-label");
    if (label) return { type: "button", label };
  }
  if (active.tagName === "SELECT") return { type: "select", label: active.getAttribute("aria-label") };
  if (active.tagName === "SUMMARY") return { type: "summary", label: active.getAttribute("aria-label"), ...scope };
  if (active.tagName === "LI" && active.dataset.phaseKey !== undefined) {
    return { type: "phase", key: active.dataset.phaseKey, ...scope };
  }
  return { type: "fallback" };
}

function restoreStageFocus(container, target, fallback = $("issue-flows-title")) {
  if (!target) return;
  let replacement;
  let scope = target.card
    ? [...container.querySelectorAll("article")].find((item) => item.dataset.focusKey === target.card)
    : container;
  if (scope && target.issue) {
    scope = [...scope.querySelectorAll("details")]
      .find((item) => item.dataset.issueNumber === target.issue);
    if (scope && target.type === "link" && !scope.open) scope = null;
  }
  if (target.type === "link") {
    if (scope) {
      replacement = [...scope.querySelectorAll("a")].find((item) => item.href === target.href);
      if (replacement && [...scope.querySelectorAll("details")]
        .some((details) => !details.open && details.contains(replacement))) replacement = null;
    }
  } else if (target.type === "button") {
    replacement = [...container.querySelectorAll("button")]
      .find((item) => item.getAttribute("aria-label") === target.label && !item.disabled);
  } else if (target.type === "select" || target.type === "summary") {
    replacement = [...(scope?.querySelectorAll(target.type) || [])]
      .find((item) => item.getAttribute("aria-label") === target.label);
  } else if (target.type === "phase") {
    replacement = [...(scope?.querySelectorAll("li") || [])]
      .find((item) => item.dataset.phaseKey === target.key);
  }
  (replacement || fallback).focus();
}

function renderStage(snapshot) {
  phaseResizeObserver?.disconnect();
  paginationControls = new Map();
  visiblePhases = new Set();
  if (selectedStage === "learn") {
    prunePhaseQueue();
    renderLearn();
    document.querySelectorAll(".stage").forEach((button) => {
      button.classList.toggle("selected", button.dataset.stage === selectedStage);
      button.setAttribute("aria-pressed", String(button.dataset.stage === selectedStage));
    });
    return;
  }
  if (!snapshot) {
    prunePhaseQueue();
    return;
  }
  $("factory-delivery").hidden = false;
  const workflows = data(snapshot.workflows, "workflows");
  const issues = data(snapshot.issues);
  const pulls = data(snapshot.pulls);
  const runs = data(snapshot.runs, "workflow_runs");
  const openIssues = issues === null ? null : issues.filter((issue) => !issue.pull_request);
  const readyIssues = openIssues === null ? null : openIssues.filter((issue) =>
    (issue.labels || []).some((label) => label.name === "factory:ready"));
  const worker = workflows?.find((item) =>
    item.path === ".github/workflows/factory-coding-worker.lock.yml");
  const activeRuns = worker && runs
    ? runs.filter((run) => run.workflow_id === worker?.id && isActiveRun(run))
    : null;
  const publishRuns = publicationRuns(snapshot);
  const verifyPulls = pulls === null ? null : pulls.filter((pr) => !readyForHumanReview(pr, snapshot));
  const reviewPulls = pulls === null ? null : pulls.filter((pr) => readyForHumanReview(pr, snapshot));
  $("factory-delivery-heading").classList.remove("visually-hidden");
  $("issue-flows-title").classList.remove("visually-hidden");
  $("issue-flows-hint").classList.remove("visually-hidden");
  const stageNames = {
    find: "Open issues",
    triage: "Factory:ready issues",
    build: "Active Factory Coding Worker runs",
    verify: "Pull requests awaiting verification",
    review: "Open PRs ready for human approval",
    deploy: "Release and deployment",
  };
  const stageHints = {
    find: "All open issues in the fetched page, alongside runs from mapped discovery workflows.",
    triage: "Open issues labeled factory:ready in the fetched page.",
    build: "Currently active or waiting Factory Coding Worker runs.",
    verify: "Draft PRs and open PRs with failed, pending, missing, or incomplete check-run evidence, alongside mapped verification runs.",
    review: "Non-draft open PRs with available check-run evidence and no reported failures or pending checks, alongside factory review-gate runs. These still need human approval; this does not imply merge readiness.",
    deploy: "Traffic-selected Azure revisions and independent publication history. A successful image publication does not prove deployment.",
  };
  const container = $("issue-flows");
  const focusTarget = stageFocusTarget(container);
  let resourceList = container;
  let workflowList = null;
  if (selectedStage) {
    const countByStage = {
      find: openIssues?.length,
      triage: readyIssues?.length,
      build: activeRuns?.length,
      verify: verifyPulls?.length,
      review: reviewPulls?.length,
      deploy: publishRuns?.length,
    };
    $("issue-flows-title").textContent = stageNames[selectedStage];
    $("issue-flows-hint").textContent = stageHints[selectedStage];
    $("issue-flows-count").textContent = countByStage[selectedStage] === undefined
      ? "Load failed" : selectedStage === "deploy"
        ? `${countByStage.deploy} ${countByStage.deploy === 1 ? "publication" : "publications"} loaded`
        : `${countByStage[selectedStage]} shown`;
    container.replaceChildren();
    const columnTitles = {
      find: ["Open issues", "Discovery workflow runs"],
      verify: ["PRs awaiting verification", "Verification workflow runs"],
      review: ["PRs ready for approval", "Review gate runs"],
      deploy: ["Publication runs", "Images from the latest observed successful publication"],
    }[selectedStage];
    if (columnTitles) {
      const columns = element("div", undefined, "columns stage-columns");
      resourceList = element("div", undefined, "stage-column");
      workflowList = element("div", undefined, "stage-column");
      resourceList.append(element("h3", columnTitles[0], "stage-column-title"));
      workflowList.append(element("h3", columnTitles[1], "stage-column-title"));
      columns.append(resourceList, workflowList);
      container.append(columns);
    }
    if (selectedStage === "find" || selectedStage === "triage") {
      const selectedIssues = selectedStage === "find" ? openIssues : readyIssues;
      const errorMessage = `Issue list could not be loaded: ${snapshot.issues.error || "GitHub data unavailable."}`;
      if (selectedIssues === null) {
        $("issue-flows-count").textContent = "Load failed";
      }
      renderPagedItems(resourceList, selectedStage, "issues", selectedIssues, (issue) => {
        const row = addItem(resourceList, `#${issue.number} ${issue.title}`,
          selectedStage === "triage" ? "Marked factory:ready" : "Open issue",
          selectedStage === "triage" ? "Ready" : "Open issue", "",
          `https://github.com/jplane/aw-test/issues/${issue.number}`);
        if (Number.isSafeInteger(issue.number) && issue.number > 0) row.dataset.focusKey = `issue:${issue.number}`;
        appendIssueContext(row, issue.number, snapshot);
      }, "No matching open issues found in the fetched page.", errorMessage);
    } else if (selectedStage === "build") {
      if (activeRuns === null) {
        $("issue-flows-count").textContent = "Load failed";
      }
      const errorMessage = runs === null
        ? `Run list could not be loaded: ${snapshot.runs.error || "GitHub data unavailable."}`
        : `Workflow identity could not be loaded: ${snapshot.workflows.error || "GitHub data unavailable."}`;
      renderPagedItems(resourceList, selectedStage, "active worker runs", activeRuns, (run) => {
        addRunRow(resourceList, run, snapshot);
      }, "No active Factory Coding Worker runs found in the fetched page.", errorMessage);
    } else if (selectedStage === "deploy") {
      renderAzureDeployments(resourceList, snapshot);
      resourceList.append(element("h3", "Publication history"));
      if (publishRuns === null) {
        $("issue-flows-count").textContent = "Load failed";
        resourceList.append(element("div", "Publication history could not be loaded or the workflow was not found.", "empty"));
      } else {
        const latest = publishRuns[0];
        if (latest) {
          addItem(resourceList, "Latest observed publication", when(publicationTime(latest)), publicationStatus(latest), "",
            Number.isSafeInteger(latest.id) && latest.id > 0 ? `https://github.com/jplane/aw-test/actions/runs/${latest.id}` : null);
        } else {
          resourceList.append(element("div", "No publication runs in loaded history.", "stage-detail"));
        }
      }
      appendStageRuns(resourceList, snapshot, selectedStage);
      renderPublicationImages(workflowList, snapshot);
    } else {
      const selectedPulls = selectedStage === "verify" ? verifyPulls : reviewPulls;
      const errorMessage = `Pull request list could not be loaded: ${snapshot.pulls.error || "GitHub data unavailable."}`;
      if (selectedPulls === null) {
        $("issue-flows-count").textContent = "Load failed";
      }
      renderPagedItems(resourceList, selectedStage, "pull requests", selectedPulls, (pr) => {
        addPull(resourceList, pr, snapshot,
          selectedStage === "review" ? "Ready for approval" : pr.draft ? "Draft" : "Needs verification",
          selectedStage === "review" ? "good" : "warn");
      }, "No matching open pull requests found in the fetched page.", errorMessage);
    }
    if (workflowList && selectedStage !== "deploy" && selectedStage !== "build") {
      appendStageRuns(workflowList, snapshot, selectedStage);
    } else if (workflowList && selectedStage === "build") {
      appendStageRuns(workflowList, snapshot, selectedStage,
        new Set((activeRuns || []).map((run) => run.id)));
    }
  }
  document.querySelectorAll(".stage").forEach((button) => {
    button.classList.toggle("selected", button.dataset.stage === selectedStage);
    button.setAttribute("aria-pressed", String(button.dataset.stage === selectedStage));
  });
  prunePhaseQueue();
  restoreStageFocus(container, focusTarget);
}

function observedSignals(snapshot) {
  const runs = data(snapshot.runs, "workflow_runs");
  const workflows = data(snapshot.workflows, "workflows");
  const mappedIds = new Set((workflows || [])
    .filter((workflow) => Object.hasOwn(workflowStages, workflow.path) && Number.isSafeInteger(workflow.id))
    .map((workflow) => workflow.id));
  const mappedRuns = (runs || []).filter((run) => mappedIds.has(run.workflow_id) && !isSkippedRun(run));
  const pulls = data(snapshot.pulls);
  const checks = snapshot.checks || {};
  const failures = mappedRuns.filter((run) => failureStates.includes(stateText(run)));
  const failedChecks = (pulls || []).flatMap((pr) => {
    const items = data(checks[String(pr.number)], "check_runs");
    return Array.isArray(items) ? items.filter((check) =>
      failureStates.includes(check.conclusion)
      && !isApprovalRequiredGate(check)).map((check) => ({ pr, check })) : [];
  });
  const waiting = mappedRuns.filter((run) => ["waiting", "action_required"].includes(stateText(run)));
  const notices = [];
  for (const key of ["workflows", "issues", "runs", "pulls"]) {
    const source = snapshot[key];
    if (!source || source.data == null || source.error) notices.push(`${key}: ${source?.error || "could not be loaded"}.`);
    if (source?.truncated) notices.push(`${key}: first page loaded; more are available.`);
  }
  if (snapshot.checks_limit_reached) notices.push("PR checks: only the first 20 pull requests were checked.");
  if (workflows && !workflows.some((workflow) =>
    workflow.path === ".github/workflows/factory-coding-worker.lock.yml")) notices.push("Factory worker workflow was not found.");
  for (const pr of pulls || []) {
    const result = checks[String(pr.number)];
    const items = data(result, "check_runs");
    if (!Array.isArray(items) || result?.error) notices.push(`PR #${pr.number} checks: ${result?.error || "could not be loaded"}.`);
    else if (!items.length) notices.push(`PR #${pr.number}: no checks returned.`);
    if (result?.truncated) notices.push(`PR #${pr.number} checks: first page loaded; more are available.`);
  }
  return { failures, failedChecks, waiting, notices };
}

function renderSignals(snapshot) {
  const { failures, failedChecks, waiting, notices } = observedSignals(snapshot);
  const approvals = (data(snapshot.pulls) || []).filter((pr) =>
    (data(snapshot.checks?.[String(pr.number)], "check_runs") || []).some(isApprovalRequiredGate));
  const findings = (data(snapshot.issues) || []).filter((issue) => {
    const labels = (issue.labels || []).map((label) => label.name);
    return !issue.pull_request && labels.includes("learn")
      && !labels.some((label) => ["learn:accepted", "learn:rejected", "learn:expected", "learn:duplicate", "learn:fixed"].includes(label));
  });
  const count = failures.length + failedChecks.length;
  const openRuns = new Map();
  for (const run of [...failures, ...waiting]) {
    if (run?.id != null) openRuns.set(String(run.id), run);
  }
  const attentionCount = openRuns.size + failedChecks.length + approvals.length + findings.length;
  $("attention-count").textContent = `· ${attentionCount} observed`;
  const panel = $("attention-summary");
  const focusTarget = stageFocusTarget(panel);
  panel.replaceChildren();
  const attentionLink = (kind, title, detail, path) => {
    const item = githubLink("", path);
    item.className = "attention-item";
    const marker = element("span", kind, `attention-marker ${kind.toLowerCase()}`);
    marker.setAttribute("aria-hidden", "true");
    const copy = element("span", undefined, "attention-item-copy");
    copy.append(element("strong", title), element("small", detail));
    item.append(marker, copy);
    panel.append(item);
  };
  if (snapshotFailure) {
    panel.append(element("p", "Refresh failed; showing the previous results.", "attention-copy"));
    restoreStageFocus(panel, focusTarget, $("attention-title"));
    return;
  }
  if (count || waiting.length || approvals.length || findings.length) {
    panel.append(element("p",
      `${failures.length} failed run(s), ${failedChecks.length} failed check(s), ${waiting.length} waiting run(s) in loaded data.`,
      "attention-copy"));
    for (const pr of approvals.slice(0, 5)) {
      attentionLink("HUM", `Approval required · PR #${pr.number}`, pr.title || "Human review", `pull/${pr.number}`);
    }
    for (const run of [...new Set([...failures, ...waiting])].slice(0, 5)) {
      if (Number.isSafeInteger(run.id) && run.id > 0) {
        attentionLink("FIX", run.name || "Workflow run",
          `${stateText(run).replaceAll("_", " ")} · ${when(run.created_at)}`, `actions/runs/${run.id}`);
      }
    }
    for (const { pr, check } of failedChecks.slice(0, 5)) {
      attentionLink("FIX", `PR #${pr.number}: ${check.name || "check"}`, "Check failed", `pull/${pr.number}`);
    }
    for (const issue of findings.slice(0, 5)) {
      if (Number.isSafeInteger(issue.number) && issue.number > 0) {
        attentionLink("REV", `Review finding · #${issue.number}`, issue.title || "Learning decision", `issues/${issue.number}`);
      }
    }
    if (failures.length > 5 || failedChecks.length > 5 || waiting.length > 5 || findings.length > 5 || approvals.length > 5) {
      panel.append(element("p", "Additional observed items are not listed here.", "hint"));
    }
  } else {
    panel.append(element("p", "No failures or waiting runs found in the loaded data.", "attention-copy"));
  }
  for (const message of notices) panel.append(element("p", message, "hint"));
  restoreStageFocus(panel, focusTarget, $("attention-title"));
}

function render(snapshot) {
  current = snapshot;
  const workflows = data(snapshot.workflows, "workflows");
  const issues = data(snapshot.issues);
  const pulls = data(snapshot.pulls);
  const runs = data(snapshot.runs, "workflow_runs");
  const openIssues = issues?.filter((issue) => !issue.pull_request);
  const readyIssues = openIssues?.filter((issue) =>
    (issue.labels || []).some((label) => label.name === "factory:ready"));
  const worker = workflows?.find((item) =>
    item.path === ".github/workflows/factory-coding-worker.lock.yml");
  const activeWorkerRuns = worker && runs
    ? runs.filter((run) => run.workflow_id === worker?.id && isActiveRun(run))
    : null;
  $("map-find").textContent = openIssues ? `${openIssues.length} open shown` : "Issue load failed";
  $("map-triage").textContent = readyIssues ? `${readyIssues.length} ready shown` : "Issue load failed";
  $("map-build").textContent = activeWorkerRuns ? `${activeWorkerRuns.length} active shown` : "Run load failed";
  $("map-verify").textContent = pulls
    ? `${pulls.filter((pr) => !readyForHumanReview(pr, snapshot)).length} need verification` : "PR load failed";
  $("map-review").textContent = pulls
    ? `${pulls.filter((pr) => readyForHumanReview(pr, snapshot)).length} ready for review` : "PR load failed";
  const publishRuns = publicationRuns(snapshot);
  $("map-deploy").textContent = publishRuns === null ? "Run load failed"
    : publishRuns.length ? publicationStatus(publishRuns[0])
      : snapshot.publication_runs?.truncated ? "Not in loaded history" : "No runs observed";
  const metrics = snapshot.factory_metrics || {};
  $("metric-ready").textContent = metrics.ready == null ? "Load failed" : `${metrics.ready} ready`;
  $("metric-ready-detail").textContent = metrics.ready == null
    ? "Issue source could not be loaded" : `${metrics.ready === 1 ? "Issue" : "Issues"} in fetched page${snapshot.issues?.truncated ? " · more available" : ""}`;
  const activeRuns = runs?.filter((run) =>
    isActiveRun(run)).length;
  $("metric-active").textContent = activeRuns == null ? "Load failed" : `${activeRuns} ${activeRuns === 1 ? "run" : "runs"}`;
  $("metric-active-detail").textContent = activeRuns == null
    ? "Workflow runs could not be loaded" : `Active workflows in loaded pages${snapshot.runs?.truncated ? " · more available" : ""}`;
  const history = snapshot.deployment_history;
  const historySources = history?.components || {};
  const hasHistory = (source) => Number.isSafeInteger(source?.count) && source.count >= 0 && !source.error;
  const historyErrors = ["app", "dashboard", "relay"]
    .filter((name) => !hasHistory(historySources[name]))
    .map((name) => `${name}: ${historySources[name]?.error || "Deployment history unavailable."}`);
  const starts = Object.values(historySources).map((source) => source.started_at).filter(Number.isFinite);
  const limited = Object.entries(historySources).filter(([, source]) => source.limit_reached).map(([name]) => name);
  const observedHistory = ["app", "dashboard", "relay"]
    .some((name) => hasHistory(historySources[name]));
  $("metric-deploys").textContent = !history ? "Not configured"
    : !observedHistory ? "Load failed" : `${history.count} deployments${historyErrors.length ? " observed" : ""}`;
  $("metric-deploys-detail").textContent = !history ? "Deployment event history is not configured"
    : `${historyErrors.length ? `${historyErrors.join(" ")} ` : ""}${limited.length ? `First 1000 events: ${limited.join(", ")}. ` : ""}${starts.length ? `Recorded since ${when(new Date(Math.max(...starts) * 1000).toISOString())}; excludes rollbacks.` : "No deployment history could be read."}`;
  $("metric-cycle").textContent = metrics.cycle_median_minutes == null
    ? "Not calculated" : `${metrics.cycle_median_minutes}m`;
  $("metric-cycle-detail").textContent = metrics.cycle_source === "unavailable"
    ? "Issue/merge evidence unavailable" : "Issue → merged PR";
  const usage = snapshot.ai_usage || {};
  $("metric-ai").textContent = usage.available && usage.aic != null
    ? `${Number(usage.aic).toFixed(1)} AIC`
    : "Not available";
  if (usage.available) {
    const tokensAvailable = usage.input_tokens != null && usage.output_tokens != null;
    const tokens = tokensAvailable
      ? usage.input_tokens + usage.output_tokens
      : null;
    const tokenText = tokensAvailable ? formatTokenCount(tokens) : "Not available";
    $("metric-ai-detail").textContent = `${tokenText} reported input + output tokens${usage.incomplete ? " · reported artifacts only" : ""}`;
  } else {
    $("metric-ai-detail").textContent = usage.error || "Usage artifacts unavailable";
  }
  renderSignals(snapshot);
  document.querySelectorAll(".stage").forEach((button) => {
    const values = { find: openIssues?.length, triage: readyIssues?.length,
      build: activeWorkerRuns?.length, verify: pulls?.filter((pr) => !readyForHumanReview(pr, snapshot)).length,
      review: pulls?.filter((pr) => readyForHumanReview(pr, snapshot)).length };
    if (button.dataset.stage in values) {
      const value = values[button.dataset.stage];
      button.setAttribute("data-activity", value == null ? "unknown" : value ? "active" : "idle");
    }
  });
  renderStage(snapshot);
  renderRelay(snapshot.relay);
  renderHealth();

  const failedSources = ["workflows", "runs", "issues", "pulls"]
    .filter((key) => snapshot[key].error);
  if (snapshot.publication_runs?.error && workflows?.some((workflow) =>
    workflow.path === ".github/workflows/publish-images.yml")) {
    failedSources.push("publication runs");
  }
  if (Object.values(snapshot.checks || {}).some((result) => result.error)) {
    failedSources.push("PR checks");
  }
  const notice = $("notice");
  notice.hidden = !snapshotFailure && failedSources.length === 0;
  notice.classList.toggle("warning", Boolean(snapshotFailure) || failedSources.length > 0);
  notice.textContent = snapshotFailure || (failedSources.length
    ? `GitHub fetch failed: ${failedSources.join(", ")}.`
    : "");
  $("provenance").textContent = `GitHub checked ${when(snapshot.generated_at)} · Recent runs: ${runs === null ? "load failed" : `${runs.length} loaded`}`;
}

function renderRefreshButton() {
  const loading = busy || (selectedStage === "learn" && learnLoading);
  $("refresh").disabled = loading;
  $("refresh").textContent = loading ? "Refreshing..." : "Refresh now";
}

async function refresh() {
  if (busy) return;
  loadObserve();
  loadFactoryHealth();
  if (selectedStage === "learn") loadLearn();
  busy = true;
  renderRefreshButton();
  try {
    const response = await fetch("/api/snapshot", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const snapshot = await response.json();
    phaseGeneration++;
    if (phaseLoading) phaseLoading.controller.abort();
    phaseLoading = null;
    for (const [key, result] of phaseResults) {
      if (Array.isArray(result.jobs)) {
        phaseResults.set(key, { ...result, error: undefined, stale: true, revalidate: true, refreshing: false });
      } else {
        phaseResults.delete(key);
      }
    }
    phaseQueue.clear();
    phaseRetries.clear();
    snapshotFailure = null;
    render(snapshot);
  } catch (error) {
    if (current) current.relay = {
      enabled: true, state: "unknown", reason: "Dashboard refresh failed; relay status may be stale.",
    };
    $("relay-state").textContent = "Relay: Read failed";
    $("relay-state").setAttribute("title", "Dashboard refresh failed; relay status may be stale.");
    $("relay-state").setAttribute("aria-label", "Relay: Read failed. Dashboard refresh failed; status may be stale.");
    $("relay-state").setAttribute("data-state", "unknown");
    $("notice").hidden = false;
    $("notice").classList.add("warning");
    snapshotFailure = `Refresh failed (${error.message}). ${current ? `Displayed data is stale; last loaded ${when(current.generated_at)}.` : "No data is available."}`;
    $("notice").textContent = snapshotFailure;
    if (!current) {
      for (const id of ["ai", "deploys", "cycle", "ready", "active"]) {
        $(`metric-${id}`).textContent = "Load failed";
        $(`metric-${id}-detail`).textContent = "Dashboard snapshot could not be loaded.";
      }
      for (const stage of ["find", "triage", "build", "verify", "review", "deploy"]) {
        $(`map-${stage}`).textContent = "Load failed";
      }
    }
    if (!current && selectedStage !== "learn") {
      $("issue-flows-count").textContent = "Load failed";
      $("issue-flows").replaceChildren(element("p", "Factory activity is unavailable.", "empty"));
    }
    if (!current) $("attention-count").textContent = "Load failed";
    const panel = $("attention-summary");
    const focusTarget = stageFocusTarget(panel);
    panel.replaceChildren(element("p",
      current ? "Refresh failed; showing previous attention count." : "Attention sources could not be loaded.", "attention-copy"));
    restoreStageFocus(panel, focusTarget, $("attention-title"));
  } finally {
    busy = false;
    renderRefreshButton();
  }
}

function renderLearn() {
  phaseResizeObserver?.disconnect();
  $("factory-delivery").hidden = false;
  $("factory-delivery-heading").classList.remove("visually-hidden");
  $("issue-flows-hint").textContent = "";
  $("issue-flows-title").textContent = "Learn findings";
  $("issue-flows-count").textContent = Array.isArray(learnData?.issues)
    ? `${learnData.issues.length} shown` : "Load failed";
  $("map-learn").textContent = learnError ? "Load failed"
    : Array.isArray(learnData?.issues) ? `${learnData.issues.length} findings`
      : learnLoading ? "Loading" : "Load failed";
  const container = $("issue-flows");
  const focusTarget = stageFocusTarget(container);
  container.replaceChildren();
  if (learnError) container.append(element("p", "Learn data unavailable; displayed data may be stale.", "hint"));
  if (!learnData) {
    container.append(element("p", learnLoading ? "Loading Learn data." : "Learn data unavailable.", "empty"));
    restoreStageFocus(container, focusTarget);
    return;
  }
  const checked = Date.parse(learnData.checked_at);
  const stale = !Number.isFinite(checked) || Date.now() - checked > 12 * 60 * 60 * 1000;
  container.append(element("p", `GitHub checked ${when(learnData.checked_at)}${stale ? " · stale" : ""}. Findings are read-only.`, "hint"));
  if (learnData.incomplete) container.append(element("p", "Some finding evidence could not be loaded or exceeds the 20-issue read limit.", "hint"));
  const runs = learnData.runs;
  if (!Array.isArray(runs)) container.append(element("p", "Learner run history unavailable.", "hint"));
  else if (!runs.length) container.append(element("p", "No learner run observed.", "hint"));
  else {
    const activeRuns = runs.filter(isActiveRun);
    for (const run of activeRuns) {
      const phases = learnData.worker_jobs?.runs?.find((entry) =>
        entry.run_id === run.id && entry.attempt === run.run_attempt && (entry.attempt != null || entry.error))
        || learnData.worker_job;
      const matchingPhases = phases?.run_id === run.id && phases.attempt === run.run_attempt
        && (phases.attempt != null || phases.error) ? phases : null;
      addRunRow(container, { ...run, display_title: "Active learner run" }, current || {}, "run", matchingPhases);
    }
    if (!activeRuns.length) {
      container.append(element("p", "No active learner runs in loaded history.", "hint"));
    }
    container.append(element("p", "Run status alone does not confirm collection.", "hint"));
  }
  const collection = learnData.collection;
  const collectedAt = Date.parse(collection?.completed_at);
  const collectionStale = !Number.isFinite(collectedAt) || Date.now() - collectedAt > 12 * 60 * 60 * 1000;
  const collectionText = collection?.state === "executed"
    ? `Collection executed ${when(collection.completed_at)}${collectionStale ? " · older than 12 hours" : ""}.`
    : collection?.state === "not_executed" ? "Collection did not execute."
      : collection?.state === "failed" ? "Collection failed."
        : collection?.state === "in_progress" ? "Collection is in progress."
          : "Collection execution could not be determined.";
  container.append(element("p", collectionText, "hint"));
  renderPagedItems(container, "learn", "findings", Array.isArray(learnData.issues) ? learnData.issues : null, (issue) => {
    const labels = Array.isArray(issue.labels) ? issue.labels.join(", ") : "";
    const evidence = issue.last_evidence_at ? when(issue.last_evidence_at) : "not recorded";
    addItem(container, `#${issue.number} ${issue.title}`, `${labels || "No disposition label"} · Last recorded evidence: ${evidence}${issue.evidence_complete ? "" : " (evidence read limited)"}`,
      issue.state || "State not provided", "", `https://github.com/jplane/aw-test/issues/${issue.number}`);
  }, "No Learn findings in the loaded history.", "Learn finding history unavailable.");
  restoreStageFocus(container, focusTarget);
}

async function loadLearn() {
  if (learnLoading) return;
  const request = ++learnRequest;
  learnLoading = true;
  learnError = false;
  renderRefreshButton();
  renderLearn();
  try {
    const response = await fetch("/api/learn", { cache: "no-store" });
    if (!response.ok) throw new Error("Learn data unavailable");
    const value = await response.json();
    if (request === learnRequest && selectedStage === "learn") learnData = value;
  } catch {
    if (request === learnRequest && selectedStage === "learn") learnError = true;
  } finally {
    if (request === learnRequest && selectedStage === "learn") {
      learnLoading = false;
      renderRefreshButton();
      renderLearn();
    }
  }
}

function setIntervalChoice() {
  clearInterval(timer);
  const seconds = Number($("interval").value);
  if (seconds) timer = setInterval(refresh, seconds * 1000);
}

function renderHealth() {
  const source = observeData?.sources?.metrics;
  const hasMetrics = ["request_rate", "error_rate", "p95_ms"].some((key) =>
    typeof source?.data?.[key] === "number" && Number.isFinite(source.data[key]));
  const status = observeError ? (source?.data ? `Stale · last checked ${when(source.checked_at)}` : "Telemetry unavailable")
    : observeLoading ? "Refreshing · 15 minute window"
      : !observeData ? "Telemetry unavailable"
        : !observeData.enabled ? "Not configured"
          : source?.stale ? `Stale · last checked ${when(source.checked_at)}`
            : !source?.available ? "Metrics unavailable"
              : !hasMetrics ? "No metric data · 15 minute window"
                : `15 minute window · checked ${when(source.checked_at || observeData.checked_at)}`;
  $("health-status").textContent = status;
  for (const [id, key, scale, suffix] of [
    ["health-rate", "request_rate", 1, ""],
    ["health-errors", "error_rate", 100, "%"],
    ["health-p95", "p95_ms", 1, "ms"],
  ]) {
    const value = source?.data?.[key];
    $(id).textContent = typeof value === "number" && Number.isFinite(value)
      ? `${(value * scale).toFixed(2)}${suffix}` : "—";
  }
  const links = current?.azure_links?.available ? current.azure_links.links : null;
  const container = $("health-links");
  const focusTarget = stageFocusTarget(container);
  container.replaceChildren();
  if (links?.application_insights) container.append(link("Azure Monitor ↗", links.application_insights));
  if (links?.log_analytics) container.append(link("Log Analytics ↗", links.log_analytics));
  restoreStageFocus(container, focusTarget, $("health-title"));
}

async function loadObserve() {
  const query = `window=${observeWindow}&source=metrics`;
  if (observeLoading && observeQuery === query) return;
  if (observeQuery !== query) observeData = null;
  observeQuery = query;
  const request = ++observeRequest;
  observeLoading = true;
  observeError = false;
  renderHealth();
  try {
    const response = await fetch(`/api/observe?${query}`, { cache: "no-store" });
    if (!response.ok) throw new Error("Telemetry read failed");
    const next = await response.json();
    if (request !== observeRequest) return;
    if (typeof next.enabled !== "boolean" || next.window !== observeWindow
      || (next.enabled && typeof next.sources?.metrics?.available !== "boolean")) {
      throw new Error("Invalid telemetry response");
    }
    if (next.sources) next.sources = next.sources.metrics ? { metrics: next.sources.metrics } : {};
    const sameSelection = observeData?.service === next.service
      && observeData?.environment === next.environment
      && observeData?.trace_id === next.trace_id;
    for (const [name, source] of Object.entries(next.sources || {})) {
      const previous = observeData?.sources?.[name];
      if (sameSelection && !source.available && previous?.data) {
        source.data = previous.data;
        source.checked_at = previous.checked_at;
        source.stale = true;
      }
    }
    observeData = next;
  } catch {
    if (request !== observeRequest) return;
    observeError = true;
  } finally {
    if (request === observeRequest) {
      observeLoading = false;
      renderHealth();
    }
  }
}

function renderRelay(relay) {
  const states = { up: "Up", down: "Down", error: "Error", stale: "Stale", unknown: "Read failed" };
  const label = relay?.enabled && states[relay.state] ? states[relay.state] : "Not configured";
  const reason = relay?.reason || "Relay status is not configured.";
  $("relay-state").textContent = `Relay: ${label}`;
  $("relay-state").setAttribute("title", reason);
  $("relay-state").setAttribute("aria-label", `Relay: ${label}. ${reason}`);
  $("relay-state").setAttribute("data-state", label.toLowerCase());
}

$("refresh").addEventListener("click", refresh);
$("interval").addEventListener("change", setIntervalChoice);
$("theme-toggle").addEventListener("click", () => {
  const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
  applyTheme(next);
  try { localStorage.setItem("factory-theme", next); } catch {}
});
applyTheme(initialTheme());
document.querySelectorAll(".stage").forEach((button) => button.addEventListener("click", () => {
  selectedStage = button.dataset.stage;
  if (selectedStage !== "learn") {
    learnRequest++;
    learnLoading = false;
  }
  renderRefreshButton();
  if (selectedStage === "learn") {
    renderStage(current);
    return loadLearn();
  }
  if (current) renderStage(current);
  else {
    const names = { find: "Find", triage: "Triage", build: "Build", verify: "Verify", review: "Review", deploy: "Deploy" };
    $("issue-flows-title").textContent = names[selectedStage] || "Factory activity";
    $("issue-flows-count").textContent = snapshotFailure ? "Load failed" : "Loading";
    $("issue-flows-hint").textContent = "";
    $("issue-flows").replaceChildren(element("p", snapshotFailure ? "Factory activity is unavailable." : "Loading factory activity…", "empty"));
    document.querySelectorAll(".stage").forEach((stage) => {
      stage.classList.toggle("selected", stage.dataset.stage === selectedStage);
      stage.setAttribute("aria-pressed", String(stage.dataset.stage === selectedStage));
    });
  }
}));
refresh();
