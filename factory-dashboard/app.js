"use strict";

const $ = (id) => document.getElementById(id);
let current = null;
let selectedStage = null;
let timer = null;
let busy = false;
let workflowCards = new Map();
const expandedWorkflows = new Set();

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

function badge(text, kind = "") {
  return element("span", text, `badge ${kind}`.trim());
}

function statusKind(status) {
  if (["success", "active", "completed"].includes(status)) return "good";
  if (["failure", "timed_out", "action_required"].includes(status)) return "bad";
  if (["waiting", "pending", "queued", "in_progress", "requested"].includes(status)) return "warn";
  return "";
}

function stateText(run) {
  if (!run) return "No recent run observed";
  return run.status === "completed" ? (run.conclusion || "completed") : (run.status || "unknown");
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

function addPull(parent, pr, snapshot) {
  const result = snapshot.checks[String(pr.number)];
  const checks = data(result, "check_runs");
  let detail = pr.draft ? "Draft pull request" : "Open pull request";
  if (Array.isArray(checks)) {
    const failed = checks.filter((check) => ["failure", "timed_out", "action_required"].includes(check.conclusion));
    const names = failed.map((check) => check.name).filter((name) => typeof name === "string" && name.trim());
    const waiting = checks.filter((check) => ["waiting", "pending", "queued", "in_progress", "requested"].includes(check.status)).length;
    detail += ` · ${failed.length} failed / ${waiting} pending checks`;
    if (names.length) detail += `: ${names.join(", ")}`;
    if (result.truncated) detail += " · check list incomplete";
    detail += " (check runs only)";
  } else {
    detail += " · checks unknown";
  }
  detail += ` · ${prHeadText(pr)}`;
  addItem(parent, `PR #${pr.number} ${pr.title}`, detail, pr.draft ? "Draft" : "Open PR",
    pr.draft ? "warn" : "", `https://github.com/jplane/aw-test/pull/${pr.number}`);
}

function renderIssueFlows(snapshot) {
  const container = $("issue-flows");
  const active = document.activeElement;
  const focusedHref = container.contains(active) && active.tagName === "A" ? active.href : null;
  container.replaceChildren();
  const issues = data(snapshot.issues);
  const pulls = data(snapshot.pulls);
  const runs = data(snapshot.runs, "workflow_runs");
  const workflows = data(snapshot.workflows, "workflows");
  const workerIds = new Set((workflows || [])
    .filter((workflow) => workflow.path === ".github/workflows/factory-coding-worker.lock.yml")
    .map((workflow) => workflow.id));
  const isWorker = (run) => workerIds.has(run.workflow_id);
  if (issues === null) {
    container.append(element("div", "Issue flows unknown: open issue data could not be read.", "empty"));
  }

  const openIssues = (issues || []).filter((issue) => !issue.pull_request);
  const usedRuns = new Set();
  const usedPulls = new Set();
  let flowCount = 0;

  for (const issue of openIssues) {
    const number = issue.number;
    const relatedRuns = (runs || []).filter((run) => {
      const title = run.display_title || run.name || "";
      const branch = run.head_branch || "";
      const match = isWorker(run)
        && (issueNumber(title) === number || issueNumber(branch) === number);
      if (match) usedRuns.add(run.id);
      return match;
    });
    const relatedPulls = (pulls || []).filter((pr) => {
      const issueNumbers = Array.isArray(pr.issue_numbers) ? pr.issue_numbers : [];
      const match = issueNumbers.includes(number)
        || issueNumber(pr.head_branch || "") === number;
      if (match) usedPulls.add(pr.number);
      return match;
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
          ["failure", "timed_out", "action_required"].includes(check.conclusion)) : [];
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
      } else {
        state = "Awaiting review";
        kind = "warn";
      }
    } else if (relatedRuns.length) {
      const latest = relatedRuns[0];
      state = latest.status === "completed"
        ? (latest.conclusion === "success" ? "Worker completed" : "Worker failed")
        : "Worker running";
      kind = latest.conclusion === "failure" ? "bad" : "warn";
    } else if (!(issue.labels || []).some((label) => label.name === "factory:ready")) {
      state = "Open issue";
      kind = "";
    }

    const card = element("article", undefined, "issue-flow");
    const head = element("div", undefined, "issue-flow-head");
    head.append(link(`#${number} ${issue.title}`, `https://github.com/jplane/aw-test/issues/${number}`), badge(state, kind));
    card.append(head);
    const subitems = element("div", undefined, "issue-flow-subitems");
    for (const run of relatedRuns) {
      addItem(subitems, run.display_title || run.name || "Coding worker",
        `${stateText(run)} · ${when(run.created_at)}${run.run_attempt ? ` · attempt ${run.run_attempt}` : ""}`,
        stateText(run), statusKind(stateText(run)), run.html_url || `https://github.com/jplane/aw-test/actions/runs/${run.id}`);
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
    card.append(subitems);
    container.append(card);
    flowCount++;
  }

  const unassociatedRuns = (runs || []).filter((run) =>
    !usedRuns.has(run.id) && (isWorker(run)
      || ["queued", "in_progress", "requested", "pending", "waiting", "action_required", "failure", "timed_out"].includes(stateText(run))));
  const unassociatedPulls = (pulls || []).filter((pr) =>
    !usedPulls.has(pr.number));
  if (unassociatedRuns.length || unassociatedPulls.length) {
    const card = element("article", undefined, "issue-flow");
    const head = element("div", undefined, "issue-flow-head");
    head.append(element("h3", issues === null ? "Association unknown" : "Unassociated activity"), badge("Unassigned", "warn"));
    card.append(head);
    const subitems = element("div", undefined, "issue-flow-subitems");
    for (const run of unassociatedRuns) {
      addItem(subitems, run.display_title || run.name || "Coding worker",
        `${issues === null ? "Issue data unavailable" : "Not tied to a displayed issue"} · ${when(run.created_at)}`,
        stateText(run), statusKind(stateText(run)),
        run.html_url || `https://github.com/jplane/aw-test/actions/runs/${run.id}`);
    }
    for (const pr of unassociatedPulls) {
      addPull(subitems, pr, snapshot);
    }
    card.append(subitems);
    container.append(card);
  }

  if (issues !== null && !flowCount && !unassociatedRuns.length && !unassociatedPulls.length) {
    container.append(element("div", "No open issue or unassociated factory activity found.", "empty"));
  }
  $("issue-flows-count").textContent = issues === null ? "Unknown"
    : `${flowCount} issues${unassociatedRuns.length || unassociatedPulls.length ? " + unassociated" : ""}`;
  if (focusedHref) {
    const replacement = [...container.querySelectorAll("a")].find((item) => item.href === focusedHref);
    (replacement || $("issue-flows-title")).focus();
  }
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
    const recent = (runs || []).find((run) => run.workflow_id === workflow.id);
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

function renderStage(snapshot) {
  const detail = $("stage-detail");
  detail.replaceChildren();
  const workflows = data(snapshot.workflows, "workflows");
  const issues = data(snapshot.issues);
  const pulls = data(snapshot.pulls);
  const names = (pattern) => workflows ? workflows.filter((item) => pattern.test(item.name)).map((item) => `${item.name}: ${item.state}`).join("; ") || "No matching workflow observed" : "Workflow state unknown";
  const stageText = {
    research: `${names(/Researcher/)}. Scheduled triggers are configuration, not a guarantee of execution.`,
    issues: issues ? `${issues.filter((issue) => !issue.pull_request).length} open issues in the fetched page. People decide priorities and whether to apply factory:ready.` : "Issue state unknown.",
    worker: `${names(/Factory Coding Worker/)}. Worker activation variable: ${data(snapshot.worker_switch) ? (data(snapshot.worker_switch).enabled ? "enabled" : "not enabled") : "unknown"}.`,
    review: `${pulls ? pulls.length : "Unknown number of"} open PRs in the fetched page. CI and review evidence belongs to each PR's current head; a human decides how to proceed.`,
    merge: "Merge decisions are manual. This diagram does not confirm branch protection or approval requirements.",
  };
  detail.textContent = stageText[selectedStage] || "Select a stage for details. Arrows describe the intended flow, not proof that each step ran.";
  document.querySelectorAll(".stage").forEach((button) => button.classList.toggle("selected", button.dataset.stage === selectedStage));
}

function render(snapshot) {
  current = snapshot;
  const workflows = data(snapshot.workflows, "workflows");
  const issues = data(snapshot.issues);
  const pulls = data(snapshot.pulls);
  const researchers = workflows?.filter((item) => /Researcher/.test(item.name));
  $("map-research").textContent = researchers ? `${researchers.filter((item) => item.state === "active").length} / ${researchers.length} enabled` : "Unknown";
  $("map-issues").textContent = issues ? `${issues.filter((issue) => !issue.pull_request).length} open shown` : "Unknown";
  const worker = workflows?.find((item) => item.name === "Factory Coding Worker");
  $("map-worker").textContent = worker ? `Workflow ${worker.state.replaceAll("_", " ")}` : "Unknown";
  $("map-review").textContent = pulls ? `${pulls.length} open PRs shown` : "Unknown";
  renderIssueFlows(snapshot);
  renderStage(snapshot);
  renderRelay(snapshot.relay);

  const incomplete = ["workflows", "runs", "issues", "pulls"].filter((key) => snapshot[key].error || snapshot[key].truncated);
  if (snapshot.checks_limit_reached) incomplete.push("PR checks");
  const notice = $("notice");
  notice.classList.toggle("warning", incomplete.length > 0 || !snapshot.authenticated);
  notice.textContent = incomplete.length
    ? `Incomplete data: ${incomplete.join(", ")}. Results may be missing or limited to the first page.`
    : snapshot.authenticated
      ? "Read-only GitHub data loaded. A successful run does not necessarily mean work was produced."
      : "Public data loaded without a token. Protected settings are unknown; frequent refresh may hit GitHub's rate limit.";
  $("provenance").textContent = `GitHub checked ${when(snapshot.generated_at)} · Triggers: local checkout ${snapshot.checkout_revision || "unknown"} (may differ from main) · Recent runs: first 100 only`;
}

async function refresh() {
  if (busy) return;
  busy = true;
  $("refresh").disabled = true;
  $("refresh").textContent = "Refreshing...";
  try {
    const response = await fetch("/api/snapshot", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    render(await response.json());
  } catch (error) {
    $("notice").classList.add("warning");
    $("notice").textContent = `Refresh failed (${error.message}). ${current ? `Displayed data is stale; last loaded ${when(current.generated_at)}.` : "No data is available."}`;
  } finally {
    busy = false;
    $("refresh").disabled = false;
    $("refresh").textContent = "Refresh now";
  }
}

function setIntervalChoice() {
  clearInterval(timer);
  const seconds = Number($("interval").value);
  if (seconds) timer = setInterval(refresh, seconds * 1000);
}

function renderRelay(relay) {
  const section = $("relay-section");
  section.hidden = !relay?.enabled;
  if (section.hidden) return;
  const container = $("relay-events");
  container.replaceChildren();
  const states = ["queued", "dispatching", "retrying", "failed", "accepted"];
  if (relay.error || typeof relay.running !== "boolean" || !Array.isArray(relay.events)
    || !states.every((state) => Number.isSafeInteger(relay.counts?.[state])
      && relay.counts[state] >= 0)) {
    $("relay-state").textContent = "Unknown";
    $("relay-summary").textContent = "Relay status unavailable. Check the local service; GitHub remains authoritative.";
    return;
  }
  $("relay-state").textContent = relay.running ? "Running" : "Stopped";
  $("relay-summary").textContent = states
    .map((state) => `${relay.counts[state]} ${state === "accepted" ? "accepted requests" : state}`)
    .join(" · ");
  const labels = { queued: "Queued", dispatching: "Dispatching", retrying: "Retrying",
    failed: "Failed", accepted: "Requested" };
  for (const event of relay.events) {
    if (!Number.isSafeInteger(event.pull_number) || event.pull_number < 1
      || !states.includes(event.status)) {
      container.append(element("p", "Invalid relay delivery metadata.", "empty"));
      continue;
    }
    const error = /^github_[1-5][0-9]{2}$/.test(event.error_code || "")
      ? ` · GitHub HTTP ${event.error_code.slice(7)}`
      : ["network_error", "invalid_response"].includes(event.error_code)
        ? ` · ${event.error_code.replaceAll("_", " ")}` : "";
    const url = Number.isSafeInteger(event.run_id) && event.run_id > 0
      ? `https://github.com/jplane/aw-test/actions/runs/${event.run_id}`
      : `https://github.com/jplane/aw-test/pull/${event.pull_number}`;
    addItem(container, `PR #${event.pull_number}`,
      `${event.status === "accepted" ? "Refresh accepted by GitHub" : "Refresh delivery"}${error}`,
      labels[event.status], event.status === "failed" ? "bad" : event.status === "accepted" ? "good" : "warn", url);
  }
  if (!relay.events.length) container.append(element("p", "No review deliveries recorded.", "empty"));
}

$("refresh").addEventListener("click", refresh);
$("interval").addEventListener("change", setIntervalChoice);
document.querySelectorAll(".stage").forEach((button) => button.addEventListener("click", () => {
  selectedStage = button.dataset.stage;
  if (current) renderStage(current);
}));
refresh();
