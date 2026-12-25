"use strict";

const $ = (id) => document.getElementById(id);
let current = null;
let snapshotFailure = null;
let selectedStage = null;
let timer = null;
let busy = false;
let loadingRunPage = false;
let workflowCards = new Map();
const expandedWorkflows = new Set();
const expandedJourneys = new Set();
const stagePageSize = 10;
const stagePages = new Map();
let paginationControls = new Map();
let observeData = null;
let observeWindow = "15m";
let observeTraceId = null;
let observeLoading = false;
let observeError = false;
let observeRequest = 0;
let observeQuery = null;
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
});
const publicationImages = Object.freeze([
  "app-frontend", "app-backend", "factory-dashboard", "factory-relay",
]);
const failureStates = Object.freeze(["failure", "timed_out", "action_required", "startup_failure"]);

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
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

// GitHub's workflow pages are addressed by file name, not by numeric workflow id.
function workflowPagePath(workflow) {
  const file = String(workflow.path || "").split("/").pop();
  return file ? `actions/workflows/${encodeURIComponent(file)}` : "actions";
}

function when(value) {
  if (!value) return "unknown time";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "unknown time" : date.toLocaleString();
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
  return run.status === "completed" ? (run.conclusion || "completed") : (run.status || "unknown");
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
  return run.status === "completed" && !run.conclusion ? "unknown" : stateText(run);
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
    `Latest observed successful publication: ${release.source_sha} · ${when(snapshot.release.run_started_at)}. Release manifest: ${release.manifest_digest}. Publication does not prove active deployment.`,
    "hint"));
  if (snapshot.release.truncated || snapshot.publication_runs?.truncated || snapshot.publication_runs?.error) {
    container.append(element("p", "Run history is incomplete; older reruns may be missing.", "hint"));
  }
  for (const name of publicationImages) {
    const item = element("div", undefined, "item");
    item.append(element("code", release.images[name]));
    container.append(item);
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
      state === "ready" ? "Ready revisions" : state === "not_ready" ? "Not ready" : "Unknown",
      state === "ready" ? "good" : "warn");
    if (valid) {
      for (const item of revisions) {
        container.append(element("p", `${item.application} · ${item.revision} · Source ${item.source_sha}`, "hint"));
        container.append(element("code", item.image));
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
  if (runs === null) {
    renderPagedItems(container, stage, "workflow runs", null, () => {},
      "", `Workflow runs unknown: ${source?.error || "GitHub data unavailable."}`);
    return;
  }
  const stageRuns = stage === "deploy"
    ? (publicationRuns(snapshot) || []).filter((run) => !excludedRunIds.has(run.id))
    : runs.filter((run) =>
      workflowIds.has(run.workflow_id) && !excludedRunIds.has(run.id) && !isSkippedRun(run));
  renderPagedItems(container, stage, "workflow runs", stageRuns, (run) => {
    addItem(container, run.display_title || run.name || "Workflow run",
      `${when(stage === "deploy" ? publicationTime(run) : run.created_at)}${run.run_attempt ? ` · attempt ${run.run_attempt}` : ""}`,
      stage === "deploy" ? publicationStatus(run) : stateText(run),
      statusKind(stage === "deploy" ? publicationStatus(run) : stateText(run)),
      run.html_url || `https://github.com/jplane/aw-test/actions/runs/${run.id}`);
  }, "No workflow runs found in the fetched page.", "");
  if (source.error && runs !== null) {
    container.append(element("div", source.error, "empty"));
  }
  if (source.truncated) {
    const more = element("button", "Load more runs", "load-more");
    more.type = "button";
    more.setAttribute("aria-label", "Load more workflow runs");
    more.addEventListener("click", () => loadMoreRuns(more, stage === "deploy" ? "publication_runs" : "runs"));
    container.append(more);
  }
}

async function loadMoreRuns(button, key = "runs") {
  if (busy || loadingRunPage || !current?.[key]?.truncated) return;
  loadingRunPage = true;
  button.disabled = true;
  button.textContent = "Loading…";
  try {
    const page = (current[key].page || 1) + 1;
    const endpoint = key === "publication_runs" ? "publication-runs" : "runs";
    const response = await fetch(`/api/${endpoint}?page=${page}`, { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const result = await response.json();
    if (result.error) throw new Error(result.error);
    const newRuns = result.data?.workflow_runs;
    const existingRuns = current[key].data?.workflow_runs;
    if (!Array.isArray(newRuns) || !Array.isArray(existingRuns)) {
      throw new Error("Invalid workflow run data");
    }
    const seen = new Set(existingRuns.map((run) => run.id));
    for (const run of newRuns) {
      if (seen.has(run.id)) continue;
      existingRuns.push(run);
      seen.add(run.id);
    }
    current[key].page = result.page || page;
    current[key].truncated = result.truncated === true;
    delete current[key].error;
  } catch (error) {
    current[key].error = `Could not load more runs (${error.message}).`;
  } finally {
    loadingRunPage = false;
    render(current);
  }
}

function addItem(parent, title, detail, status, kind, url) {
  const item = element("div", undefined, "item");
  const heading = element("div", undefined, "item-title");
  heading.append(url ? link(title, url) : element("span", title));
  if (status) heading.append(badge(status, kind));
  item.append(heading);
  if (detail) item.append(element("p", detail));
  parent.append(item);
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
    if (result.truncated) detail += " · check list incomplete";
    detail += " (check runs only)";
  } else {
    detail += " · checks unknown";
  }
  if (approvalRequired) detail += " · Owner approval required";
  detail += ` · ${prHeadText(pr)}`;
  addItem(parent, `PR #${pr.number} ${pr.title}`, detail, status, kind,
    `https://github.com/jplane/aw-test/pull/${pr.number}`);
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

function renderIssueFlows(snapshot) {
  const container = $("issue-flows");
  const focusTarget = stageFocusTarget(container);
  container.replaceChildren();
  const issues = data(snapshot.issues);
  const pulls = data(snapshot.pulls);
  const runs = data(snapshot.runs, "workflow_runs");
  const displayedRuns = runs ? runs.filter((run) => !isSkippedRun(run)) : null;
  const workflows = data(snapshot.workflows, "workflows");
  const workerIds = new Set((workflows || [])
    .filter((workflow) => workflow.path === ".github/workflows/factory-coding-worker.lock.yml")
    .map((workflow) => workflow.id));
  const isWorker = (run) => workerIds.has(run.workflow_id);
  if (issues === null) {
    container.append(element("div", "Issue flows unknown: open issue data could not be read.", "empty"));
  }

  const openIssues = (issues || []).filter((issue) => !issue.pull_request);
  let flowCount = 0;

  for (const issue of openIssues) {
    const number = issue.number;
    const relatedRuns = (displayedRuns || []).filter((run) => {
      const title = run.display_title || run.name || "";
      const branch = run.head_branch || "";
      return isWorker(run)
        && (issueNumber(title) === number || issueNumber(branch) === number);
    });
    const relatedPulls = (pulls || []).filter((pr) => {
      const issueNumbers = Array.isArray(pr.issue_numbers) ? pr.issue_numbers : [];
      return issueNumbers.includes(number)
        || issueNumber(pr.head_branch || "") === number;
    });

    let state = "Awaiting worker";
    let kind = "warn";
    if (relatedRuns.some((run) => ["queued", "in_progress", "requested", "pending", "waiting"].includes(run.status))) {
      state = "Worker running";
      kind = "warn";
    } else if (relatedPulls.length) {
      const failed = relatedPulls.flatMap((pr) => {
        const result = data(snapshot.checks[String(pr.number)], "check_runs");
        return result && Array.isArray(result) ? result.filter((check) =>
          failureStates.includes(check.conclusion)
          && !isApprovalRequiredGate(check)) : [];
      });
      const waiting = relatedPulls.flatMap((pr) => {
        const result = data(snapshot.checks[String(pr.number)], "check_runs");
        return result && Array.isArray(result) ? result.filter((check) =>
          ["waiting", "pending", "queued", "in_progress", "requested"].includes(check.status)) : [];
      });
      if (failed.length) {
        state = "Checks failing";
        kind = "bad";
      } else if (waiting.length) {
        state = "Checks running";
        kind = "warn";
      } else if (relatedPulls.some((pr) => {
        const result = snapshot.checks[String(pr.number)];
        return !Array.isArray(data(result, "check_runs")) || result.truncated;
      })) {
        state = "Checks unknown or incomplete";
        kind = "warn";
      } else if (relatedPulls.some((pr) => pr.draft)) {
        state = "Draft PR opened";
      } else if (relatedPulls.every((pr) => readyForHumanReview(pr, snapshot))) {
        state = "Awaiting review";
        kind = "warn";
      } else {
        state = "Needs verification";
        kind = "warn";
      }
    } else if (relatedRuns.length) {
      const latest = relatedRuns[0];
      state = latest.status === "completed"
        ? (latest.conclusion === "success" ? "Worker completed" : `Worker ended: ${latest.conclusion || "unknown"}`)
        : "Worker running";
      kind = failureStates.includes(latest.conclusion) ? "bad" : "warn";
    } else if (!workflows || !runs || !pulls) {
      state = "Delivery status unknown";
      kind = "warn";
    } else if (!(issue.labels || []).some((label) => label.name === "factory:ready")) {
      state = "Open issue";
      kind = "";
    }

    if (!workflows || !runs || !pulls || snapshot.workflows?.truncated
      || snapshot.runs?.truncated || snapshot.pulls?.truncated) {
      state += " · associations incomplete";
    }
    const card = element("article", undefined, "issue-flow");
    card.dataset.issueNumber = String(number);
    const head = element("div", undefined, "issue-flow-head");
    head.append(link(`#${number} ${issue.title}`, `https://github.com/jplane/aw-test/issues/${number}`), badge(state, kind));
    const journey = element("p",
      `Issue #${number} → ${relatedRuns.length} worker run(s) observed → ${relatedPulls.length} PR(s) observed → checks`, "journey-path");
    card.append(head, journey);
    const details = element("details", undefined, "journey-details");
    details.open = expandedJourneys.has(number);
    details.addEventListener("toggle", () => {
      if (details.open) expandedJourneys.add(number);
      else expandedJourneys.delete(number);
    });
    const summary = element("summary", "Worker, PR and check details");
    summary.setAttribute("aria-label", `Issue ${number} worker, PR and check details`);
    details.append(summary);
    const subitems = element("div", undefined, "issue-flow-subitems");
    for (const run of relatedRuns) {
      addItem(subitems, run.display_title || run.name || "Coding worker",
        `${stateText(run)} · ${when(run.created_at)}${run.run_attempt ? ` · attempt ${run.run_attempt}` : ""}`,
        stateText(run), statusKind(stateText(run)), `https://github.com/jplane/aw-test/actions/runs/${run.id}`);
    }
    for (const pr of relatedPulls) {
      addPull(subitems, pr, snapshot);
    }
    if (!relatedRuns.length && !relatedPulls.length) {
      subitems.append(element("div",
        (issue.labels || []).some((label) => label.name === "factory:ready")
          ? "No associated worker run or pull request observed."
          : "No factory delivery resources associated by run title, branch or PR reference.",
        "empty"));
    }
    details.append(subitems);
    card.append(details);
    container.append(card);
    flowCount++;
  }

  if (issues !== null && !flowCount) {
    container.append(element("div", "No open issues found in the fetched page.", "empty"));
  }
  $("issue-flows-count").textContent = issues === null ? "Unknown"
    : `${flowCount} shown${snapshot.issues?.truncated ? " · incomplete" : ""}`;
  restoreStageFocus(container, focusTarget);
}

function renderRunning(snapshot) {
  const container = $("running");
  container.replaceChildren();
  const runs = data(snapshot.runs, "workflow_runs");
  if (!runs) {
    container.append(element("div", `Run state unknown: ${snapshot.runs.error || "GitHub data unavailable."}`, "empty"));
    $("running-count").textContent = "Unknown";
    return;
  }
  const active = runs.filter((run) => ["queued", "in_progress", "requested", "pending", "waiting"].includes(run.status));
  for (const run of active) {
    addItem(container, run.name || "Workflow run", `Started or queued ${when(run.created_at)}`, run.status.replaceAll("_", " "),
      statusKind(run.status), `https://github.com/jplane/aw-test/actions/runs/${run.id}`);
  }
  if (!active.length) container.append(element("div", "No active runs found in the fetched page.", "empty"));
  $("running-count").textContent = `${active.length} shown`;
}

function prHeadText(pr) {
  const sha = pr.head_sha;
  return typeof sha === "string" && /^[a-fA-F0-9]{40}$/.test(sha)
    ? `PR head: ${sha.slice(0, 7)}`
    : "PR head: unknown";
}

function renderAttention(snapshot) {
  const container = $("attention");
  container.replaceChildren();
  let count = 0;
  let unknown = false;
  const pulls = data(snapshot.pulls);
  const issues = data(snapshot.issues);
  const runs = data(snapshot.runs, "workflow_runs");
  if (pulls === null || issues === null || runs === null) unknown = true;

  for (const pr of (pulls || [])) {
    const checks = data(snapshot.checks[String(pr.number)], "check_runs");
    const result = snapshot.checks[String(pr.number)];
    let detail = pr.draft ? "Draft PR · needs author or maintainer follow-up" : "Open PR · human merge decision";
    if (checks === null) {
      detail += " · checks unknown";
    } else {
      const failedChecks = checks.filter((check) => ["failure", "timed_out", "action_required"].includes(check.conclusion));
      const failedNames = failedChecks.map((check) => check.name).filter((name) => typeof name === "string" && name.trim());
      const waiting = checks.filter((check) => ["waiting", "pending", "queued", "in_progress", "requested"].includes(check.status)).length;
      detail += ` · ${failedChecks.length} failed / ${waiting} pending checks`;
      if (failedNames.length) detail += `: ${failedNames.join(", ")}`;
      if (result.truncated) detail += " · check list incomplete";
      detail += " (check runs only)";
    }
    detail += ` · ${prHeadText(pr)}`;
    addItem(container, `#${pr.number} ${pr.title}`, detail, pr.draft ? "Draft" : "Open PR", "warn",
      `https://github.com/jplane/aw-test/pull/${pr.number}`);
    count++;
  }
  for (const run of (runs || [])) {
    const state = stateText(run);
    if (!["action_required", "waiting", "failure", "timed_out"].includes(state)) continue;
    const detail = ["waiting", "action_required"].includes(state)
      ? "GitHub reports this run is waiting or needs action; open it to determine the reason."
      : "Recent run failed or timed out; inspect the run for the cause.";
    addItem(container, run.name || "Workflow run", `${detail} ${when(run.created_at)}`, state, statusKind(state),
      `https://github.com/jplane/aw-test/actions/runs/${run.id}`);
    count++;
  }
  const openIssues = (issues || []).filter((issue) => !issue.pull_request);
  for (const issue of openIssues.slice(0, 8)) {
    const ready = (issue.labels || []).some((label) => label.name === "factory:ready");
    addItem(container, `#${issue.number} ${issue.title}`, ready ? "Marked factory:ready · inspect worker progress" : "Open issue · a person can decide the next step",
      ready ? "Ready" : "Open issue", "", `https://github.com/jplane/aw-test/issues/${issue.number}`);
    count++;
  }
  if (openIssues.length > 8) {
    const more = element("p", `Showing 8 of ${openIssues.length} issues in the fetched page. `, "empty");
    more.append(githubLink("See all issues ↗", "issues"));
    container.append(more);
  }
  if (!count) container.append(element("div", unknown ? "Attention items are unknown because some GitHub data could not be read." : "No attention candidates found in the fetched data.", "empty"));
  if (unknown && count) container.append(element("div", "Some attention items may be missing because GitHub data could not be read.", "empty"));
  $("attention-count").textContent = unknown ? `${count}+ / incomplete` : `${count} shown`;
}

function renderWorkflows(snapshot) {
  const container = $("workflows");
  let focusedControl = null;
  for (const [id, card] of workflowCards) {
    for (const name of ["button", "workflowLink", "runLink"]) {
      if (card[name] && document.activeElement === card[name]) {
        focusedControl = { id, name, href: card[name].href };
      }
    }
  }
  workflowCards = new Map();
  container.replaceChildren();
  const workflows = data(snapshot.workflows, "workflows");
  const runs = data(snapshot.runs, "workflow_runs");
  const displayedRuns = runs ? runs.filter((run) => !isSkippedRun(run)) : null;
  if (!workflows) {
    container.append(element("div", snapshot.workflows.error || "Workflow state unknown.", "empty"));
    $("workflow-count").textContent = "Unknown";
    return;
  }
  $("workflow-count").textContent = `${workflows.length} shown`;
  const present = new Set(workflows.map((workflow) => workflow.id));
  for (const id of expandedWorkflows) {
    if (!present.has(id)) expandedWorkflows.delete(id);
  }
  for (const workflow of workflows) {
    const recent = (displayedRuns || []).find((run) => run.workflow_id === workflow.id);
    const state = workflow.state || "unknown";
    const item = element("div", undefined, "item");
    const button = element("button", undefined, "workflow-button");
    button.type = "button";
    const expanded = expandedWorkflows.has(workflow.id);
    button.setAttribute("aria-expanded", String(expanded));
    const heading = element("div", undefined, "item-title");
    heading.append(element("span", workflow.name || workflow.path), badge(state.replaceAll("_", " "), statusKind(state)));
    button.append(heading);
    const observed = runs === null ? "Latest run unknown" : stateText(recent);
    button.append(element("p", `Latest observed: ${observed}${recent ? ` · ${when(recent.created_at)}` : ""} · Select for details`));
    const detail = element("div", undefined, "workflow-detail");
    detail.hidden = !expanded;
    const trigger = workflow.trigger;
    detail.append(element("p", trigger && trigger.events.length ? `Checkout triggers: ${trigger.events.join(", ")}` : "Trigger details unavailable from the local checkout."));
    if (trigger && trigger.crons.length) detail.append(element("p", `Schedule: ${trigger.crons.join("; ")} (cron, UTC unless configured otherwise; actual runs may be delayed).`));
    detail.append(element("p", "Trigger information comes from the local checkout and may differ from GitHub’s default branch."));
    if (workflow.name === "Factory Coding Worker") {
      const value = data(snapshot.worker_switch);
      detail.append(element("p", value ? `Worker activation variable: ${value.enabled ? "enabled" : "not enabled"}` : "Worker activation variable: unknown (missing, invalid, or inaccessible)."));
    }
    const links = element("p");
    const workflowLink = githubLink("Workflow on GitHub ↗", workflowPagePath(workflow));
    links.append(workflowLink);
    let runLink = null;
    if (recent) {
      links.append(document.createTextNode(" · "));
      runLink = githubLink("Latest run ↗", `actions/runs/${recent.id}`);
      links.append(runLink);
    }
    detail.append(links);
    button.addEventListener("click", () => {
      detail.hidden = !detail.hidden;
      button.setAttribute("aria-expanded", String(!detail.hidden));
      if (detail.hidden) expandedWorkflows.delete(workflow.id);
      else expandedWorkflows.add(workflow.id);
    });
    item.append(button, detail);
    container.append(item);
    workflowCards.set(workflow.id, { button, workflowLink, runLink });
  }
  if (focusedControl) {
    const card = workflowCards.get(focusedControl.id);
    const control = card?.[focusedControl.name];
    if (control && (focusedControl.name === "button" || control.href === focusedControl.href)) control.focus();
    else card?.button.focus();
  }
}

function stageFocusTarget(container) {
  const active = document.activeElement;
  if (!container.contains(active)) return null;
  if (active.tagName === "A") {
    const journey = [...container.querySelectorAll("article")]
      .find((card) => card.dataset.issueNumber && card.contains(active));
    return { type: "link", href: active.href, journey: journey?.dataset.issueNumber };
  }
  if (active.tagName === "BUTTON") {
    const label = active.getAttribute("aria-label");
    if (label) return { type: "button", label };
  }
  if (active.tagName === "SELECT") return { type: "select", label: active.getAttribute("aria-label") };
  if (active.tagName === "SUMMARY") return { type: "summary", label: active.getAttribute("aria-label") };
  return { type: "fallback" };
}

function restoreStageFocus(container, target, fallback = $("issue-flows-title")) {
  if (!target) return;
  let replacement;
  if (target.type === "link") {
    const scope = target.journey
      ? [...container.querySelectorAll("article")].find((card) => card.dataset.issueNumber === target.journey)
      : container;
    if (scope) {
      replacement = [...scope.querySelectorAll("a")].find((item) => item.href === target.href);
      if (replacement && [...scope.querySelectorAll("details")]
        .some((details) => !details.open && details.contains(replacement))) replacement = null;
    }
  } else if (target.type === "button") {
    replacement = [...container.querySelectorAll("button")]
      .find((item) => item.getAttribute("aria-label") === target.label && !item.disabled);
  } else if (target.type === "select" || target.type === "summary") {
    replacement = [...container.querySelectorAll(target.type)]
      .find((item) => item.getAttribute("aria-label") === target.label);
  }
  (replacement || fallback).focus();
}

function renderStage(snapshot) {
  paginationControls = new Map();
  $("worker-timeline").hidden = selectedStage !== null;
  $("journeys-view").setAttribute("aria-pressed", String(selectedStage === null));
  if (selectedStage === "learn") {
    renderLearn();
    document.querySelectorAll(".stage").forEach((button) => {
      button.classList.toggle("selected", button.dataset.stage === selectedStage);
      button.setAttribute("aria-pressed", String(button.dataset.stage === selectedStage));
    });
    return;
  }
  if (selectedStage === "observe") {
    renderObserve();
    document.querySelectorAll(".stage").forEach((button) => {
      button.classList.toggle("selected", button.dataset.stage === selectedStage);
      button.setAttribute("aria-pressed", String(button.dataset.stage === selectedStage));
    });
    return;
  }
  if (!snapshot) return;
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
    ? runs.filter((run) => run.workflow_id === worker?.id
      && ["queued", "in_progress", "requested", "pending", "waiting"].includes(run.status))
    : null;
  const publishRuns = publicationRuns(snapshot);
  const verifyPulls = pulls === null ? null : pulls.filter((pr) => !readyForHumanReview(pr, snapshot));
  const reviewPulls = pulls === null ? null : pulls.filter((pr) => readyForHumanReview(pr, snapshot));
  const isDetailView = selectedStage !== null;
  $("factory-delivery-heading").classList.toggle("visually-hidden", isDetailView);
  $("issue-flows-title").classList.toggle("visually-hidden", isDetailView);
  $("issue-flows-hint").classList.toggle("visually-hidden", isDetailView);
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
    build: "Currently active Factory Coding Worker runs alongside its other recent runs.",
    verify: "Draft PRs and open PRs with failed, pending, missing, or incomplete check-run evidence, alongside mapped verification runs.",
    review: "Non-draft open PRs with available check-run evidence and no reported failures or pending checks, alongside factory review-gate runs. These still need human approval; this does not imply merge readiness.",
    deploy: "Traffic-selected Azure revisions and independent publication history. A successful image publication does not prove deployment.",
  };
  const container = $("issue-flows");
  const focusTarget = stageFocusTarget(container);
  if (selectedStage === null) {
    $("issue-flows-title").textContent = "Issue journeys";
    $("issue-flows-hint").textContent = "Associations are inferred from observed runs, branches and PR references; missing work may not be shown.";
    renderIssueFlows(snapshot);
    document.querySelectorAll(".stage").forEach((button) => {
      button.classList.toggle("selected", false);
      button.setAttribute("aria-pressed", "false");
    });
    return;
  }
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
      ? "Unknown" : `${countByStage[selectedStage]} shown`;
    container.replaceChildren();
    const columnTitles = {
      find: ["Open issues", "Discovery workflow runs"],
      build: ["Active Factory Coding Worker runs", "Other Factory Coding Worker runs"],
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
      const errorMessage = `Issue list unknown: ${snapshot.issues.error || "GitHub data unavailable."}`;
      if (selectedIssues === null) {
        $("issue-flows-count").textContent = "Unknown";
      }
      renderPagedItems(resourceList, selectedStage, "issues", selectedIssues, (issue) => {
        addItem(resourceList, `#${issue.number} ${issue.title}`,
          selectedStage === "triage" ? "Marked factory:ready" : "Open issue",
          selectedStage === "triage" ? "Ready" : "Open issue", "",
          `https://github.com/jplane/aw-test/issues/${issue.number}`);
      }, "No matching open issues found in the fetched page.", errorMessage);
    } else if (selectedStage === "build") {
      if (activeRuns === null) {
        $("issue-flows-count").textContent = "Unknown";
      }
      const errorMessage = runs === null
        ? `Run list unknown: ${snapshot.runs.error || "GitHub data unavailable."}`
        : `Workflow identity unknown: ${snapshot.workflows.error || "GitHub data unavailable."}`;
      renderPagedItems(resourceList, selectedStage, "active worker runs", activeRuns, (run) => {
        const item = element("div", undefined, "item");
        const heading = element("div", undefined, "item-title");
        heading.append(link(run.display_title || run.name || "Factory Coding Worker",
          run.html_url || `https://github.com/jplane/aw-test/actions/runs/${run.id}`));
        heading.append(badge(stateText(run), statusKind(stateText(run))));
        item.append(heading);
        item.append(element("p",
          `${stateText(run)} · Started or queued ${when(run.created_at)}`));
        const projected = snapshot.worker_jobs?.runs?.find((entry) =>
          entry.run_id === run.id && (entry.attempt ?? null) === (run.run_attempt ?? null));
        if (projected?.jobs?.length) {
          const phases = element("div", undefined, "timeline-phases");
          for (const job of projected.jobs) {
            const state = job.status === "completed" ? (job.conclusion || "completed") : (job.status || "unknown");
            const phase = element("span", job.name || "Unnamed phase",
              `stage-phase ${statusKind(job.conclusion || job.status)}`);
            phase.title = state.replaceAll("_", " ");
            phases.append(phase);
          }
          item.append(phases);
        } else if (projected?.error) {
          item.append(element("p", `Phase data unavailable: ${projected.error}`, "hint"));
        } else if (!projected?.truncated) {
          item.append(element("p", "Phase data unavailable or omitted by the run limit.", "hint"));
        }
        if (projected?.truncated) {
          item.append(element("p", "Phase data incomplete; job list was truncated.", "hint"));
        }
        const usage = snapshot.ai_usage?.runs?.find((entry) => entry.run_id === run.id);
        if (usage) {
          const aic = usage.aic != null ? `${Number(usage.aic).toFixed(1)} AIC` : "AIC unknown";
          const tokensAvailable = usage.input_tokens != null && usage.output_tokens != null;
          const tokens = tokensAvailable
            ? formatTokenCount((usage.input_tokens || 0) + (usage.output_tokens || 0))
            : "tokens unknown";
          item.append(element("p", `${aic} · ${tokens}${tokensAvailable ? " tokens" : ""}`));
        } else {
          item.append(element("p", "Run usage unknown", "hint"));
        }
        resourceList.append(item);
      }, "No active Factory Coding Worker runs found in the fetched page.", errorMessage);
    } else if (selectedStage === "deploy") {
      renderAzureDeployments(resourceList, snapshot);
      resourceList.append(element("h3", "Publication history"));
      if (publishRuns === null) {
        $("issue-flows-count").textContent = "Unknown";
        resourceList.append(element("div", "Publication history is unknown or the workflow has not been observed.", "empty"));
      } else {
        const latest = publishRuns[0];
        if (latest) {
          const sha = typeof latest.head_sha === "string" && /^[a-f0-9]{40}$/i.test(latest.head_sha)
            ? ` · ${latest.head_sha}` : "";
          const url = Number.isSafeInteger(latest.id) && latest.id > 0
            ? `https://github.com/jplane/aw-test/actions/runs/${latest.id}` : null;
          addItem(resourceList, "Latest observed run", `${when(publicationTime(latest))}${sha}`,
            publicationStatus(latest), statusKind(publicationStatus(latest)), url);
        } else {
          resourceList.append(element("div", "No publication runs in loaded history.", "stage-detail"));
        }
        appendStageRuns(resourceList, snapshot, selectedStage);
      }
      renderPublicationImages(workflowList, snapshot);
    } else {
      const selectedPulls = selectedStage === "verify" ? verifyPulls : reviewPulls;
      const errorMessage = `Pull request list unknown: ${snapshot.pulls.error || "GitHub data unavailable."}`;
      if (selectedPulls === null) {
        $("issue-flows-count").textContent = "Unknown";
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
  const incomplete = ["workflows", "issues", "runs", "pulls"].some((key) =>
    !snapshot[key] || snapshot[key].data == null || snapshot[key].error || snapshot[key].truncated)
    || snapshot.checks_limit_reached
    || !data(snapshot.workflows, "workflows")?.some((workflow) =>
      workflow.path === ".github/workflows/factory-coding-worker.lock.yml")
    || (pulls || []).some((pr) => !Array.isArray(data(checks[String(pr.number)], "check_runs"))
      || !data(checks[String(pr.number)], "check_runs").length
      || checks[String(pr.number)]?.truncated || checks[String(pr.number)]?.error);
  return { failures, failedChecks, waiting, incomplete };
}

function renderSignals(snapshot, activeWorkerRuns, reviewPulls) {
  const { failures, failedChecks, waiting, incomplete } = observedSignals(snapshot);
  const count = failures.length + failedChecks.length;
  const openRuns = new Map();
  for (const run of [...failures, ...waiting]) {
    if (run?.id != null) openRuns.set(String(run.id), run);
  }
  const attentionCount = openRuns.size + failedChecks.length;
  $("attention-count").textContent = incomplete
    ? "· Unknown"
    : attentionCount
      ? `· ${attentionCount} open`
      : "· 0 open";
  $("summary-workers").textContent = activeWorkerRuns === null ? "Unknown" : `${activeWorkerRuns.length} active shown`;
  $("summary-review").textContent = reviewPulls === null ? "Unknown" : `${reviewPulls.length} shown`;
  $("summary-attention").textContent = `${count} failures${incomplete ? " · incomplete" : " observed"}`;
  $("summary-freshness").textContent = `Checked ${when(snapshot.generated_at)}`;
  const panel = $("attention-summary");
  const focusTarget = stageFocusTarget(panel);
  panel.replaceChildren();
  if (snapshotFailure) {
    $("summary-freshness").textContent = `Stale · ${when(snapshot.generated_at)}`;
    $("summary-attention").textContent = "Unknown · refresh failed";
    panel.append(element("p", "Attention status is unknown because the latest refresh failed.", "attention-copy"));
    restoreStageFocus(panel, focusTarget, $("attention-title"));
    return;
  }
  if (count || waiting.length) {
    panel.append(element("p",
      `${failures.length} failed run(s), ${failedChecks.length} failed check(s), ${waiting.length} waiting run(s) in loaded data.`,
      "attention-copy"));
    for (const run of [...new Set([...failures, ...waiting])].slice(0, 5)) {
      if (Number.isSafeInteger(run.id) && run.id > 0) panel.append(
        githubLink(`${run.name || "Workflow run"}: ${stateText(run)} ↗`, `actions/runs/${run.id}`));
    }
    for (const { pr, check } of failedChecks.slice(0, 5)) {
      panel.append(githubLink(`PR #${pr.number}: ${check.name || "check"} ↗`, `pull/${pr.number}`));
    }
    if (failures.length > 5 || failedChecks.length > 5 || waiting.length > 5) {
      panel.append(element("p", "Additional observed items are not listed here.", "hint"));
    }
  } else {
    panel.append(element("p", incomplete
      ? "Attention status is incomplete; some data could not be checked."
      : "No failures or waiting runs found in the loaded data.", "attention-copy"));
  }
  if (incomplete && (count || waiting.length)) panel.append(element("p", "Some sources or pages are incomplete; additional items may be missing.", "hint"));
  restoreStageFocus(panel, focusTarget, $("attention-title"));
}

function renderWorkerTimeline(snapshot) {
  const container = $("worker-timeline-content");
  const focusTarget = stageFocusTarget(container);
  container.replaceChildren();
  const result = snapshot.worker_jobs;
  if (!result || result.error) {
    container.append(element("p", result?.error || "Worker job data is unavailable.", "empty"));
    restoreStageFocus(container, focusTarget, $("worker-timeline-title"));
    return;
  }
  if (!result.runs?.length) container.append(element("p", "No active worker jobs observed in the loaded runs.", "empty"));
  for (const run of result.runs || []) {
    const row = element("div", undefined, "timeline-row");
    const heading = element("div", undefined, "timeline-heading");
    const observedRun = (data(snapshot.runs, "workflow_runs") || []).find((item) => item.id === run.run_id);
    if (Number.isSafeInteger(run.run_id) && run.run_id > 0) {
      heading.append(githubLink(`${observedRun?.display_title || `Worker run ${run.run_id}`} ↗`, `actions/runs/${run.run_id}`));
    } else heading.append(element("strong", "Worker run unavailable"));
    const usage = snapshot.ai_usage?.runs?.find((item) => item.run_id === run.run_id);
    let costText = "";
    if (usage) {
      const aic = usage.aic != null ? `${Number(usage.aic).toFixed(1)} AIC` : "AIC unknown";
      const bothTokens = usage.input_tokens != null && usage.output_tokens != null;
      const tokens = bothTokens
        ? `${formatTokenCount(usage.input_tokens + usage.output_tokens)} tokens`
        : "tokens unknown";
      costText = ` · ${aic} · ${tokens}`;
    } else if (snapshot.ai_usage?.available) {
      costText = " · usage unknown";
    }
    heading.append(element("span", `Attempt ${run.attempt || "unknown"}${costText}`, "hint"));
    row.append(heading);
    if (run.error) row.append(element("p", `Job data unavailable: ${run.error}`, "empty"));
    else if (!run.jobs?.length) row.append(element("p", "No jobs observed yet.", "empty"));
    else {
      const phases = element("div", undefined, "timeline-phases");
      const observedAt = Date.parse(run.checked_at);
      const intervals = run.jobs.map((job) => {
        const start = Date.parse(job.started_at);
        const ongoing = job.status === "in_progress" && !job.completed_at;
        const end = ongoing ? observedAt : Date.parse(job.completed_at);
        return Number.isFinite(start) && Number.isFinite(end) && end >= start
          ? { start, end, ongoing } : null;
      });
      const known = intervals.filter(Boolean);
      const origin = known.length ? Math.min(...known.map((interval) => interval.start)) : 0;
      const finish = known.length ? Math.max(...known.map((interval) => interval.end)) : 0;
      const span = finish - origin;
      for (const [index, job] of run.jobs.entries()) {
        const phase = element("div", undefined, `timeline-phase ${statusKind(job.conclusion || job.status)}`);
        const state = job.status === "completed" ? (job.conclusion || "unknown") : (job.status || "unknown");
        phase.append(element("strong", job.name || "Unnamed job"),
          element("span", state.replaceAll("_", " ")),
          element("small", `Start: ${when(job.started_at)} · ${intervals[index]?.ongoing
            ? `Running when checked: ${when(run.checked_at)}` : `End: ${when(job.completed_at)}`}`));
        if (intervals[index] && span > 0) {
          const track = element("div", undefined, "timeline-track");
          const bar = element("div", undefined, "timeline-bar");
          track.setAttribute("aria-hidden", "true");
          bar.style.marginLeft = `${100 * (intervals[index].start - origin) / span}%`;
          bar.style.width = `${100 * (intervals[index].end - intervals[index].start) / span}%`;
          track.append(bar);
          phase.append(track);
        }
        phases.append(phase);
      }
      row.append(phases);
      row.append(element("p", "Bars share a time scale within each run; active jobs extend to their job-data check time.", "timeline-note"));
    }
    if (run.truncated) row.append(element("p", "Job list incomplete; more jobs were not loaded.", "hint"));
    container.append(row);
  }
  if (result.omitted) container.append(element("p", `${result.omitted} active worker run(s) omitted by the five-run limit.`, "hint"));
  const worker = data(snapshot.workflows, "workflows")?.find((workflow) =>
    workflow.path === ".github/workflows/factory-coding-worker.lock.yml");
  const activeRuns = worker ? (data(snapshot.runs, "workflow_runs") || []).filter((run) =>
    run.workflow_id === worker.id
    && ["queued", "in_progress", "requested", "pending", "waiting"].includes(run.status)) : [];
  const missingJobs = activeRuns.filter((run) => !(result.runs || []).some((entry) =>
    entry.run_id === run.id && (entry.attempt ?? null) === (run.run_attempt ?? null)));
  if (missingJobs.length) container.append(element("p",
    `Job coverage is unknown for ${missingJobs.length} loaded active worker run(s); this may include runs omitted by the five-run limit.`, "hint"));
  if (snapshot.runs?.truncated || snapshot.runs?.error) container.append(element("p", "Run history is incomplete; additional active workers may be missing.", "hint"));
  restoreStageFocus(container, focusTarget, $("worker-timeline-title"));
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
    ? runs.filter((run) => run.workflow_id === worker?.id
      && ["queued", "in_progress", "requested", "pending", "waiting"].includes(run.status))
    : null;
  $("map-find").textContent = openIssues ? `${openIssues.length} open shown` : "Unknown";
  $("map-triage").textContent = readyIssues ? `${readyIssues.length} ready shown` : "Unknown";
  $("map-build").textContent = activeWorkerRuns ? `${activeWorkerRuns.length} active shown` : "Unknown";
  $("map-verify").textContent = pulls
    ? `${pulls.filter((pr) => !readyForHumanReview(pr, snapshot)).length} need verification` : "Unknown";
  $("map-review").textContent = pulls
    ? `${pulls.filter((pr) => readyForHumanReview(pr, snapshot)).length} ready for review` : "Unknown";
  const publishRuns = publicationRuns(snapshot);
  $("map-deploy").textContent = publishRuns === null ? "Unknown"
    : publishRuns.length ? publicationStatus(publishRuns[0])
      : snapshot.publication_runs?.truncated ? "Not in loaded history" : "No runs observed";
  const metrics = snapshot.factory_metrics || {};
  $("metric-ready").textContent = metrics.ready == null ? "Unknown" : `${metrics.ready} ready`;
  $("metric-ready-detail").textContent = metrics.ready == null
    ? "Source unavailable" : `${metrics.ready === 1 ? "Issue" : "Issues"} in fetched page`;
  $("metric-active").textContent = metrics.active_runs == null ? "Unknown" : `${metrics.active_runs} runs`;
  $("metric-active-detail").textContent = metrics.active_runs == null
    ? "Source unavailable" : "Mapped active workflows";
  $("metric-deploys").textContent = metrics.deploys_24h == null ? "Unknown" : `${metrics.deploys_24h} publication${metrics.deploys_24h === 1 ? "" : "s"}`;
  $("metric-deploys-detail").textContent = metrics.deploys_24h == null
    ? "Publication history unavailable" : "Successful main runs";
  $("metric-cycle").textContent = metrics.cycle_median_minutes == null
    ? "Unknown" : `${metrics.cycle_median_minutes}m`;
  $("metric-cycle-detail").textContent = metrics.cycle_source === "unavailable"
    ? "Issue/merge evidence unavailable" : "Issue → merged PR";
  const usage = snapshot.ai_usage || {};
  $("metric-ai").textContent = usage.available && usage.aic != null
    ? `${usage.incomplete ? "Partial " : ""}${Number(usage.aic).toFixed(1)} AIC`
    : "Unknown";
  if (usage.available) {
    const tokensAvailable = usage.input_tokens != null && usage.output_tokens != null;
    const tokens = tokensAvailable
      ? usage.input_tokens + usage.output_tokens
      : null;
    const cache = usage.cache_read_tokens;
    const cacheShare = tokens != null && tokens > 0 && cache != null
      ? Math.round(100 * cache / tokens) : null;
    const tokenText = tokensAvailable ? formatTokenCount(tokens) : "Unknown";
    $("metric-ai-detail").textContent = `${tokenText} tokens${cacheShare == null ? "" : ` · ${cacheShare}% cache read`}${usage.incomplete ? " · Partial" : ""}`;
  } else {
    $("metric-ai-detail").textContent = usage.error || "Usage artifacts unavailable";
  }
  renderSignals(snapshot, activeWorkerRuns, pulls === null ? null : pulls.filter((pr) => readyForHumanReview(pr, snapshot)));
  renderWorkerTimeline(snapshot);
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
  $("provenance").textContent = `GitHub checked ${when(snapshot.generated_at)} · Triggers: local checkout ${snapshot.checkout_revision || "unknown"} (may differ from main) · Recent runs: ${runs === null ? "unknown" : `${runs.length} loaded`}`;
}

function renderRefreshButton() {
  const loading = selectedStage === "observe" ? observeLoading
    : selectedStage === "learn" ? learnLoading : busy;
  $("refresh").disabled = loading;
  $("refresh").textContent = loading ? "Refreshing..." : "Refresh now";
}

async function refresh() {
  if (selectedStage === "observe") return loadObserve();
  if (selectedStage === "learn") return loadLearn();
  if (busy || loadingRunPage) return;
  busy = true;
  renderRefreshButton();
  try {
    const response = await fetch("/api/snapshot", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const snapshot = await response.json();
    snapshotFailure = null;
    render(snapshot);
  } catch (error) {
    if (current) current.relay = {
      enabled: true, state: "unknown", reason: "Dashboard refresh failed; relay status may be stale.",
    };
    $("relay-state").textContent = "Relay: Unknown";
    $("relay-state").setAttribute("title", "Dashboard refresh failed; relay status may be stale.");
    $("relay-state").setAttribute("aria-label", "Relay: Unknown. Dashboard refresh failed; status may be stale.");
    $("relay-state").setAttribute("data-state", "unknown");
    $("notice").hidden = false;
    $("notice").classList.add("warning");
    snapshotFailure = `Refresh failed (${error.message}). ${current ? `Displayed data is stale; last loaded ${when(current.generated_at)}.` : "No data is available."}`;
    $("notice").textContent = snapshotFailure;
    $("summary-freshness").textContent = current ? `Stale · ${when(current.generated_at)}` : "Unavailable";
    $("summary-attention").textContent = "Unknown · refresh failed";
    $("attention-count").textContent = "· Unknown";
    const panel = $("attention-summary");
    const focusTarget = stageFocusTarget(panel);
    panel.replaceChildren(element("p",
      "Attention status is unknown because the latest refresh failed.", "attention-copy"));
    restoreStageFocus(panel, focusTarget, $("attention-title"));
  } finally {
    busy = false;
    renderRefreshButton();
  }
}

function renderLearn() {
  $("factory-delivery").hidden = false;
  $("factory-delivery-heading").classList.add("visually-hidden");
  $("issue-flows-hint").classList.add("visually-hidden");
  $("issue-flows-title").textContent = "Learn findings";
  $("issue-flows-count").textContent = Array.isArray(learnData?.issues)
    ? `${learnData.issues.length} shown` : "Unknown";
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
  if (learnData.incomplete) container.append(element("p", "Finding history or evidence is incomplete; results are bounded.", "hint"));
  const runs = learnData.runs;
  if (!Array.isArray(runs)) container.append(element("p", "Learner run history unavailable.", "hint"));
  else if (!runs.length) container.append(element("p", "No learner run observed.", "hint"));
  else {
    const run = runs[0];
    addItem(container, "Latest learner run", `Started ${when(run.created_at)} · run status alone does not confirm collection`,
      stateText(run), statusKind(stateText(run)),
      Number.isSafeInteger(run.id) && run.id > 0 ? `https://github.com/jplane/aw-test/actions/runs/${run.id}` : null);
  }
  const collection = learnData.collection;
  const collectedAt = Date.parse(collection?.completed_at);
  const collectionStale = !Number.isFinite(collectedAt) || Date.now() - collectedAt > 12 * 60 * 60 * 1000;
  const collectionText = collection?.state === "executed"
    ? `Collection executed ${when(collection.completed_at)}${collectionStale ? " · stale or unknown" : ""}; source completeness unknown.`
    : collection?.state === "not_executed" ? "Collection did not execute."
      : collection?.state === "failed" ? "Collection failed."
        : collection?.state === "in_progress" ? "Collection is in progress."
          : "Collection execution is unknown.";
  container.append(element("p", collectionText, "hint"));
  renderPagedItems(container, "learn", "findings", Array.isArray(learnData.issues) ? learnData.issues : null, (issue) => {
    const labels = Array.isArray(issue.labels) ? issue.labels.join(", ") : "";
    const evidence = issue.last_evidence_at ? when(issue.last_evidence_at) : "unknown";
    addItem(container, `#${issue.number} ${issue.title}`, `${labels || "Disposition unknown"} · Last recorded evidence: ${evidence}${issue.evidence_complete ? "" : " (incomplete)"}`,
      issue.state || "unknown", "", `https://github.com/jplane/aw-test/issues/${issue.number}`);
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

function observeButton(text, label, action) {
  const button = element("button", text, "load-more");
  button.type = "button";
  button.setAttribute("aria-label", label);
  button.addEventListener("click", action);
  return button;
}

function renderObserve() {
  const container = $("issue-flows");
  const focusTarget = stageFocusTarget(container);
  $("factory-delivery").hidden = false;
  $("factory-delivery-heading").classList.add("visually-hidden");
  $("issue-flows-hint").classList.add("visually-hidden");
  $("issue-flows-title").textContent = "Observe backend telemetry";
  $("issue-flows-count").textContent = observeLoading ? "Loading" : "Runtime telemetry";
  container.replaceChildren();
  const controls = element("div", undefined, "observe-controls");
  const label = element("label", "Window ");
  const select = element("select");
  select.setAttribute("aria-label", "Telemetry time window");
  for (const [value, text] of [["5m", "5 minutes"], ["15m", "15 minutes"], ["1h", "1 hour"]]) {
    const option = element("option", text);
    option.value = value;
    select.append(option);
  }
  select.value = observeWindow;
  select.addEventListener("change", () => {
    observeWindow = select.value;
    return loadObserve();
  });
  label.append(select);
  controls.append(label);
  if (observeTraceId) {
    controls.append(element("span", `Trace ${observeTraceId}`, "observe-id"),
      observeButton("All traces", "Clear trace filter", () => {
        observeTraceId = null;
        return loadObserve();
      }));
  }
  container.append(controls);
  if (observeLoading) {
    container.append(element("p", "Loading backend telemetry...", "empty"));
  }
  if (observeError) {
    container.append(element("p", observeData
      ? `Telemetry refresh failed. Displayed data is stale; last loaded ${when(observeData.checked_at)}.`
      : "Telemetry unavailable. Check the dashboard and local stores.", "notice warning"));
    $("map-observe").textContent = "Unavailable / stale";
  }
  if (!observeData) {
    if (!observeLoading && !observeError) container.append(element("p", "Select Refresh now to load telemetry.", "empty"));
    restoreStageFocus(container, focusTarget);
    return;
  }
  if (!observeData.enabled) {
    $("map-observe").textContent = "Not configured";
    container.append(element("p",
      "Observe is not configured. Use the hosted Azure dashboard for application telemetry; cloud integrations are disabled in local preview. See docs/AZURE.md.",
      "empty"));
    restoreStageFocus(container, focusTarget);
    return;
  }
  const sources = observeData.sources || {};
  const failed = !sources.metrics?.available || Boolean(sources.metrics?.stale);
  if (!observeError) $("map-observe").textContent = failed ? "Partial / unavailable" : "Connected";
  container.append(element("p",
    `${observeData.service} · ${observeData.environment} · Checked ${when(observeData.checked_at)}. Runtime evidence only; not a deployment or merge approval.`,
    "hint"));
  const columns = element("div", undefined, "observe-signals");
  const section = element("div", undefined, "stage-column");
  section.append(element("h3", "Application health", "stage-column-title"));
  const source = sources.metrics;
  if (!source?.available) {
    section.append(element("p", source?.error === "not_configured"
      ? "Source not configured." : "Metrics unavailable or invalid.", "empty"));
  }
  if (source?.stale) {
    section.append(element("p", `Stale data from ${when(source.checked_at)}. Latest read failed.`, "notice warning"));
  }
  if (source?.data) {
    for (const [key, title, scale, unit] of [
      ["request_rate", "Request rate", 1, "requests/s"],
      ["error_rate", "5xx error rate", 100, "%"],
      ["p50_ms", "p50 latency", 1, "ms"],
      ["p95_ms", "p95 latency", 1, "ms"],
    ]) {
      const value = source.data[key];
      section.append(element("p", `${title}: ${typeof value === "number" && Number.isFinite(value)
        ? `${(value * scale).toFixed(2)} ${unit}` : "No data"}`, "observe-metric"));
    }
  }
  columns.append(section);
  const links = current?.azure_links?.available ? current.azure_links.links : null;
  if (links) {
    const deepLinks = element("div", undefined, "stage-column");
    deepLinks.append(element("h3", "Azure analysis", "stage-column-title"));
    deepLinks.append(link("Open Azure Monitor / App Insights", links.application_insights));
    deepLinks.append(link("Open Log Analytics", links.log_analytics));
    deepLinks.append(link("Open Container Apps", links.container_apps));
    columns.append(deepLinks);
  }
  container.append(columns);
  restoreStageFocus(container, focusTarget);
}

async function loadObserve() {
  const query = `window=${observeWindow}${observeTraceId ? `&trace_id=${observeTraceId}` : ""}`;
  if (observeLoading && observeQuery === query) return;
  if (observeQuery !== query) observeData = null;
  observeQuery = query;
  const request = ++observeRequest;
  observeLoading = true;
  renderRefreshButton();
  observeError = false;
  renderObserve();
  try {
    const response = await fetch(`/api/observe?${query}`, { cache: "no-store" });
    if (!response.ok) throw new Error("Telemetry read failed");
    const next = await response.json();
    if (request !== observeRequest || selectedStage !== "observe") return;
    if (typeof next.enabled !== "boolean" || next.window !== observeWindow
      || (next.enabled && (!next.sources || ["metrics", "traces", "logs"]
        .some((name) => typeof next.sources[name]?.available !== "boolean")))) {
      throw new Error("Invalid telemetry response");
    }
    if (next.relay) {
      if (current) current.relay = next.relay;
      renderRelay(next.relay);
    }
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
    if (request !== observeRequest || selectedStage !== "observe") return;
    observeError = true;
    const relay = {
      enabled: true, state: "unknown", reason: "Dashboard refresh failed; relay status may be stale.",
    };
    if (current) current.relay = relay;
    renderRelay(relay);
  } finally {
    if (request === observeRequest && selectedStage === "observe") {
      observeLoading = false;
      renderRefreshButton();
      renderObserve();
    }
  }
}

function renderRelay(relay) {
  const states = { up: "Up", down: "Down", error: "Error", unknown: "Unknown" };
  const label = relay?.enabled && states[relay.state] ? states[relay.state] : "Unknown";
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
$("journeys-view").addEventListener("click", () => {
  selectedStage = null;
  learnRequest++;
  learnLoading = false;
  observeRequest++;
  observeLoading = false;
  renderRefreshButton();
  if (current) renderStage(current);
  else {
    $("journeys-view").setAttribute("aria-pressed", "true");
    $("worker-timeline").hidden = false;
    $("factory-delivery").hidden = true;
    $("issue-flows").replaceChildren();
    document.querySelectorAll(".stage").forEach((stage) => {
      stage.classList.toggle("selected", false);
      stage.setAttribute("aria-pressed", "false");
    });
  }
});
document.querySelectorAll(".stage").forEach((button) => button.addEventListener("click", () => {
  selectedStage = button.dataset.stage;
  if (selectedStage !== "learn") {
    learnRequest++;
    learnLoading = false;
  }
  if (selectedStage !== "observe") {
    observeRequest++;
    observeLoading = false;
  }
  renderRefreshButton();
  if (selectedStage === "observe") {
    renderStage(current);
    return loadObserve();
  }
  if (selectedStage === "learn") {
    renderStage(current);
    return loadLearn();
  }
  if (current) renderStage(current);
  else {
    $("journeys-view").setAttribute("aria-pressed", "false");
    $("worker-timeline").hidden = true;
    $("factory-delivery").hidden = true;
    $("issue-flows").replaceChildren();
    document.querySelectorAll(".stage").forEach((stage) => {
      stage.classList.toggle("selected", stage.dataset.stage === selectedStage);
      stage.setAttribute("aria-pressed", String(stage.dataset.stage === selectedStage));
    });
  }
}));
refresh();
