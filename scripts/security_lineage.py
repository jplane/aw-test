"""Trusted security reconciliation. Only the final projection may reach the HUD."""

import json
import re
import subprocess
import time
import uuid
from contextlib import ExitStack, contextmanager
from urllib.parse import urlencode

from azure.core import MatchConditions
from azure.core.exceptions import AzureError, ResourceExistsError, ResourceNotFoundError
from lineage import DAY, REPO, linked_issues, positive, timestamp
from server import factory_issue, targets_main

TABLE = "factorysecurity"
SOURCES = {
    "codeql": "/code-scanning/alerts",
    "dependabot": "/dependabot/alerts",
}
MAIN = "refs/heads/main"
BOT_ID = 41898282
LIMIT = 500
ACTION_LIMIT = 5
MAINTAINER_ROLES = {"admin", "maintain"}
RELATED_PULL_LIMIT = 10
SECURITY_ERRORS = (
    AzureError,
    KeyError,
    TypeError,
    ValueError,
    OSError,
    subprocess.SubprocessError,
)
TEMPLATES = {
    "frontend-npm": (
        "Refresh the frontend dependency lockfile",
        "Update {package} to at least {version} in the frontend project. "
        "Keep the configured package feed and run frontend lint, typecheck, "
        "coverage and build.",
    ),
    "python": (
        "Refresh the Python dependency lockfile",
        "Update {package} to at least {version} in {project}. "
        "Keep the configured package feed and run that project's checks.",
    ),
    "maintainer-hardening": (
        "Apply a maintainer-reviewed application hardening change",
        "Maintainer-only. Use the private remediation specification. Add a "
        "focused regression test and run the affected component's checks.",
    ),
}


class SecurityLimit(ValueError):
    pass


class DeploymentBusy(ValueError):
    pass


class StaleSecurityWriter(ValueError):
    pass


def action_batch(decisions, action, cursor=""):
    batch = [entry for entry in decisions if entry[0] == action]
    if action == "recover":
        batch.sort(key=lambda entry: (entry[2]["key"] <= cursor, entry[2]["key"]))
    return batch[:ACTION_LIMIT]


def sha(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{40}", value)


def decode_group(row):
    group = json.loads(row["payload"])
    key = row["RowKey"]
    if not re.fullmatch("[0-9a-f]{32}", key):
        raise ValueError("Invalid security group key")
    if (
        not isinstance(group, dict)
        or not isinstance(group.get("pulls", {}), dict)
        or not isinstance(group.get("alerts"), list)
        or type(group.get("rule_generated", False)) is not bool
        or not isinstance(group.get("template"), str)
        or group["template"] not in TEMPLATES
        or not 1 <= len(group["alerts"]) <= 50
    ):
        raise ValueError("Invalid security group")
    alerts = set()
    for source, number in group["alerts"]:
        if source not in SOURCES or not positive(number):
            raise ValueError("Invalid alert mapping")
        alerts.add((source, number))
    if len(alerts) != len(group["alerts"]):
        raise ValueError("Duplicate alert mapping")
    if any(
        not re.fullmatch("[1-9][0-9]{0,9}", pr) or not sha(head)
        for pr, head in group.get("pulls", {}).items()
    ):
        raise ValueError("Invalid security PR binding")
    if "issue" in group and not positive(group["issue"]):
        raise ValueError("Invalid security issue binding")
    if group.get("publish") is True and group["template"] != "maintainer-hardening":
        if not re.fullmatch(
            r"(?:@[a-z0-9._-]{1,80}/)?[a-zA-Z0-9._-]{1,120}", group["package"]
        ):
            raise ValueError("Invalid approved package name")
        if not re.fullmatch(r"[0-9][a-zA-Z0-9.+!-]{0,39}", group["version"]):
            raise ValueError("Invalid approved package version")
        if group["template"] == "python" and group.get("project") not in (
            "src/app/backend",
            "src/factory",
        ):
            raise ValueError("Invalid approved project")
    return {**group, "key": key, "alerts": alerts}


def public_issue(group):
    title, body = TEMPLATES[group["template"]]
    if group["template"] != "maintainer-hardening":
        title = f"{title}: {group['package']}"
        body = body.format(
            package=f"`{group['package']}`",
            version=f"`{group['version']}`",
            project=f"`{group.get('project', 'src/app/frontend')}`",
        )
    return {
        "title": title,
        "body": f"{body}\n\nIn the pull request description, write `Related to` "
        "followed by this issue's number. Never use a closing keyword such as "
        "`Fixes`. Do not close on merge; wait for verification.\n\n"
        f"<!-- factory-remediation:{group['key']} -->",
        "labels": ["security"],
    }


def related_to(body, issue):
    return isinstance(body, str) and bool(
        re.search(rf"(?i)\brelated to #{issue}(?![0-9])", body)
    )


def is_security_issue(item):
    return (
        item.get("state") == "open"
        and "pull_request" not in item
        and any(label.get("name") == "security" for label in item["labels"])
    )


def alert_signature(source, item):
    if source == "dependabot":
        dependency = item.get("dependency") or {}
        package = dependency.get("package") or {}
        vulnerability = item.get("security_vulnerability") or {}
        patched = vulnerability.get("first_patched_version") or {}
        return (
            package.get("ecosystem"),
            dependency.get("manifest_path"),
            package.get("name"),
            patched.get("identifier"),
        )
    instance = item.get("most_recent_instance") or {}
    return (item.get("rule") or {}).get("id"), (instance.get("location") or {}).get(
        "path"
    )


def intake_rule(row):
    rule = json.loads(row["payload"])
    source, signature = rule["source"], rule["match"]
    if (
        source not in SOURCES
        or not re.fullmatch("[0-9a-f]{32}", row["RowKey"])
        or not isinstance(signature, list)
        or len(signature) != (2 if source == "codeql" else 4)
        or any(not isinstance(value, str) or not value for value in signature)
    ):
        raise ValueError("Invalid security intake rule")
    template = rule["template"]
    policy = {"template": template}
    if source == "dependabot":
        ecosystem, manifest, package, version = signature
        if (
            ecosystem == "npm"
            and manifest == "src/app/frontend/package-lock.json"
            and template == "frontend-npm"
        ):
            policy.update(package=package, version=version)
        elif (
            ecosystem == "pip"
            and manifest in ("src/app/backend/uv.lock", "src/factory/uv.lock")
            and template == "python"
        ):
            policy.update(
                package=package, version=version, project=manifest.rsplit("/", 1)[0]
            )
        else:
            raise ValueError("Unapproved dependency intake template")
    elif template != "maintainer-hardening":
        raise ValueError("Unapproved CodeQL intake template")
    return source, tuple(signature), policy


def matches_approval(group, rule, signatures):
    if rule is None:
        return False
    source, signature, policy = intake_rule(rule)
    return signatures == {(source, signature)} and all(
        group.get(key) == value for key, value in policy.items()
    )


class Security:
    def __init__(self, collector, dependency_reader):
        self.c = collector
        self.dependency_reader = dependency_reader
        self.table = collector.service.get_table_client(TABLE)
        self.deadline = time.monotonic() + 90
        self.signatures = {}
        self.related_pulls = {}
        self.private_pulls = {}
        self.maintainers = {}

    def reader(self, path):
        return (
            self.dependency_reader
            if path.startswith(SOURCES["dependabot"])
            else self.c.github
        )

    def get(self, path):
        result = self.reader(path).get(path, deadline=self.deadline)
        if result.get("data") is None:
            raise ValueError("Security source unavailable")
        return result["data"]

    def pages(self, path):
        sep = "&" if "?" in path else "?"
        # Some endpoints use cursor pagination. Only send GitHub-issued cursors.
        cursor = None
        for index in range(1, 11):
            url = f"{path}{sep}per_page=100"
            if index > 1:
                url = f"{path}{sep}{cursor or f'per_page=100&page={index}'}"
            result = self.reader(path).get(url, deadline=self.deadline)
            if not isinstance(result.get("data"), list):
                raise ValueError("Security source unavailable")
            yield from result["data"]
            if not result["truncated"]:
                return
            cursor = result.get("next_cursor")
            if "/dependabot/alerts" in path and not cursor:
                raise ValueError("Missing security pagination cursor")
        raise SecurityLimit("Security source exceeded read limit")

    def groups(self):
        ids, issues = set(), set()
        for index, row in enumerate(
            self.table.query_entities("PartitionKey eq 'groups'", results_per_page=100)
        ):
            if time.monotonic() > self.deadline:
                raise TimeoutError("Security mapping timed out")
            if index >= LIMIT:
                raise SecurityLimit("Security mapping exceeded read limit")
            group = decode_group(row)
            number = group.get("issue")
            if ids & group["alerts"] or number in issues:
                raise ValueError("Conflicting security mappings")
            ids.update(group["alerts"])
            if number:
                issues.add(number)
            yield row, group

    def bindings(self, groups):
        result = {}
        for _, group in groups:
            closed = group.get("closed_at")
            if type(closed) is int and closed < self.c.now - 30 * DAY:
                continue
            if issue := group.get("issue"):
                for pr, head in group.get("pulls", {}).items():
                    result.setdefault(int(pr), []).append((issue, head))
        return result

    def maintainer(self, user):
        login = (user or {}).get("login")
        if (user or {}).get("type") != "User" or not (
            isinstance(login, str)
            and re.fullmatch(r"[A-Za-z0-9](?:-?[A-Za-z0-9]){0,38}", login)
        ):
            return False
        if login not in self.maintainers:
            role = self.get(f"/collaborators/{login}/permission").get("role_name")
            self.maintainers[login] = role in MAINTAINER_ROLES
        return self.maintainers[login]

    def maintainer_pulls(self, issue, *, refresh=False):
        """Same-repository PRs to main whose maintainer author wrote `Related to #N`."""
        if not refresh and issue in self.related_pulls:
            return self.related_pulls[issue]
        candidates = set()
        for event in self.pages(f"/issues/{issue}/timeline"):
            source = (event.get("source") or {}).get("issue") or {}
            if (
                event.get("event") == "cross-referenced"
                and isinstance(source.get("pull_request"), dict)
                and (source.get("repository") or {}).get("full_name") == REPO
                and positive(source.get("number"))
            ):
                candidates.add(source["number"])
        if len(candidates) > RELATED_PULL_LIMIT:
            raise ValueError("Too many related PRs to verify")
        found = {}
        for number in sorted(candidates):
            pull = self.get(f"/pulls/{number}")
            head = pull["head"]
            if (
                pull["base"]["repo"]["full_name"] == REPO
                and pull["base"]["ref"] == "main"
                and (head.get("repo") or {}).get("full_name") == REPO
                and sha(head["sha"])
                and (pull["state"] == "open" or pull["merged"] is True)
                and related_to(pull.get("body"), issue)
                and self.maintainer(pull.get("user"))
            ):
                found[str(number)] = head["sha"]
        self.related_pulls[issue] = found
        return found

    def link_maintainer_pulls(self, groups):
        """Add maintainer PR bindings in memory; reviewed private bindings win."""
        linked = []
        for row, group in groups:
            issue = group.get("issue")
            # Skip obsolete issues so their references cannot block active groups.
            if (
                issue
                and type(group.get("closed_at")) is not int
                and is_security_issue(self.get(f"/issues/{issue}"))
            ):
                private = group.get("pulls", {})
                self.private_pulls[issue] = private
                pulls = {**self.maintainer_pulls(issue), **private}
                if pulls != private:
                    group = {**group, "pulls": pulls}
            linked.append((row, group))
        return linked

    def maintainer_links_changed(self, group):
        """Reread references so a PR linked after planning still blocks closure."""
        issue = group["issue"]
        private = self.private_pulls.get(issue, group.get("pulls", {}))
        current = {**self.maintainer_pulls(issue, refresh=True), **private}
        return current != group.get("pulls", {})

    @contextmanager
    def deployment_claim(self, component, claim):
        if component not in {"app", "dashboard"}:
            raise ValueError("Unexpected deployment component")
        table = self.c.service.get_table_client("deployments" + component)
        row = table.get_entity(component, "current")
        state = json.loads(row["payload"])
        if state.get("operation"):
            raise DeploymentBusy("Deployment already claimed")
        state["operation"] = {
            "claim": claim,
            "started_at": time.time(),
            "kind": "security-close",
        }

        def update(row):
            table.update_entity(
                {**row, "payload": json.dumps(state, separators=(",", ":"))},
                mode="replace",
                etag=row.metadata["etag"],
                match_condition=MatchConditions.IfNotModified,
            )

        update(row)
        try:
            yield
        finally:
            row = table.get_entity(component, "current")
            state = json.loads(row["payload"])
            if (state.get("operation") or {}).get("claim") != claim:
                raise ValueError("Security deployment claim is no longer owned")
            state.pop("operation")
            update(row)

    def open_alerts(self):
        alerts = {}
        for source, path in SOURCES.items():
            params = {"state": "open"}
            if source == "codeql":
                params.update(ref=MAIN, tool_name="CodeQL")
            for item in self.pages(f"{path}?{urlencode(params)}"):
                if (
                    source == "codeql"
                    and (item.get("tool") or {}).get("name") != "CodeQL"
                ):
                    continue
                number = item["number"]
                at = timestamp(item["created_at"])
                if not positive(number) or not at or item["state"] != "open":
                    raise ValueError("Incomplete security source")
                alerts[source, number] = at
                self.signatures[source, number] = alert_signature(source, item)
        return alerts

    def rule_rows(self):
        for index, row in enumerate(
            self.table.query_entities("PartitionKey eq 'rules'", results_per_page=100)
        ):
            if time.monotonic() > self.deadline:
                raise TimeoutError("Security rules timed out")
            if index >= 100:
                raise SecurityLimit("Security rule read limit")
            yield row

    def discover(self, groups, alerts):
        claimed = set().union(*(g["alerts"] for _, g in groups))
        keys = {g["key"] for _, g in groups}
        pending = []
        rule_signatures = set()
        for row in self.rule_rows():
            key = row["RowKey"]
            source, signature, policy = intake_rule(row)
            identity = (source, signature)
            if identity in rule_signatures:
                raise ValueError("Conflicting security intake rules")
            rule_signatures.add(identity)
            if key in keys:
                continue
            matches = sorted(
                alert
                for alert in alerts.keys() - claimed
                if alert[0] == source and self.signatures[alert] == signature
            )
            if not 1 <= len(matches) <= 50:
                continue
            entity = {
                "PartitionKey": "groups",
                "RowKey": key,
                "payload": json.dumps(
                    {
                        **policy,
                        "alerts": matches,
                        "publish": True,
                        "rule_generated": True,
                    }
                ),
            }
            group = decode_group(entity)
            claimed.update(group["alerts"])
            pending.append(entity)
        for entity in pending[: max(0, min(5, LIMIT - len(groups)))]:
            try:
                self.table.create_entity(entity)
            except ResourceExistsError:
                continue

    def covers(self, base, head):
        if not sha(base) or not sha(head):
            return False
        return (
            base == head
            or self.get(f"/compare/{base}...{head}?per_page=1")["status"] == "ahead"
        )

    def read_alert(self, source, number):
        path = f"{SOURCES[source]}/{number}"
        params = "?" + urlencode({"ref": MAIN}) if source == "codeql" else ""
        return self.get(path + params)

    def alert_is_open(self, source, number, alert):
        if alert["number"] != number or alert["state"] != "open":
            return False
        if source != "codeql":
            return True
        instance = alert.get("most_recent_instance") or {}
        return (
            (alert.get("tool") or {}).get("name") == "CodeQL"
            and instance.get("ref") == MAIN
            and instance.get("state") == "open"
        )

    def fixed_alert(self, source, number):
        alert = self.read_alert(source, number)
        fixed_at = timestamp(alert.get("fixed_at"))
        if alert["number"] != number or alert["state"] != "fixed" or not fixed_at:
            return None
        if source != "codeql":
            return fixed_at, {}
        instance = alert.get("most_recent_instance") or {}
        if (
            (alert.get("tool") or {}).get("name") != "CodeQL"
            or instance.get("ref") != MAIN
            or instance.get("state") != "fixed"
        ):
            return None
        return fixed_at, {
            key: instance.get(key) for key in ("category", "analysis_key", "commit_sha")
        }

    def verified(self, group, merges, *, claim=None, main=None, alert_evidence=None):
        if not merges:
            return False
        issue = group["issue"]
        explicit = {int(pr): head for pr, head in group.get("pulls", {}).items()}
        worker_numbers = {
            run["pr"]
            for _, run in self.c.rows("runs")
            if run.get("issue") == issue and run.get("pr")
        }
        required = dict(explicit)
        for _, lineage in self.c.rows("pulls"):
            pr = lineage["pr"]
            if (
                pr not in worker_numbers
                or issue not in linked_issues(lineage)
                or pr in explicit
                or lineage.get("off_main")
            ):
                continue
            pull = self.get(f"/pulls/{pr}")
            if pull["state"] == "closed" and pull["merged"] is False:
                continue
            required[pr] = lineage["head"]
        if not required or not required.keys() <= merges.keys():
            return False
        latest = max(merges[pr]["merged"] for pr in required)
        if main is None:
            main = self.get("/branches/main")["commit"]["sha"]
        if not sha(main):
            return False
        revisions = {}
        for pr in sorted(required):
            merge = merges[pr]
            pull = self.get(f"/pulls/{pr}")
            if (
                issue not in linked_issues(merge)
                or not merge["complete"]
                or pull["base"]["repo"]["full_name"] != REPO
                or pull["base"]["ref"] != "main"
                or pull["head"]["sha"] != required[pr]
                or (
                    pr not in explicit
                    and (
                        (pull["head"].get("repo") or {}).get("full_name") != REPO
                        or pull["head"]["ref"] != f"factory/issue-{issue}"
                    )
                )
                or not pull["merged"]
                or pull["merge_commit_sha"] != merge["sha"]
                or not self.covers(merge["sha"], main)
            ):
                return False
            for component, receipt in merge["parts"].items():
                if not receipt:
                    return False
                current = json.loads(
                    self.c.service.get_table_client(
                        "deployments" + component
                    ).get_entity(component, "current")["payload"]
                )
                serving = (current.get("verified") or {}).get("source_sha")
                operation = current.get("operation")
                if (
                    (bool(operation) != bool(claim))
                    or (claim and operation.get("claim") != claim)
                    or current.get("rollback_hold")
                    or "last_error" in current
                    or not sha(serving)
                    or revisions.setdefault(component, serving) != serving
                    or not self.covers(merge["sha"], serving)
                ):
                    return False
        for source, number in sorted(group["alerts"]):
            evidence = self.fixed_alert(source, number)
            if evidence is None:
                return False
            fixed_at, instance = evidence
            if fixed_at < latest:
                return False
            if source == "codeql":
                # GitHub keeps the last commit where the alert was seen in the
                # instance. A later clean analysis of the same job, while the
                # alert stays fixed, is evidence. Walk newest first and stop at
                # the first one meeting every requirement.
                evidence_sha = None
                since = max(latest, fixed_at)
                for analysis in self.pages(
                    "/code-scanning/analyses?"
                    + urlencode({"ref": MAIN, "sort": "created", "direction": "desc"})
                ):
                    created = timestamp(analysis.get("created_at"))
                    if created is None:
                        continue
                    if created < since:
                        break
                    commit = analysis.get("commit_sha")
                    if (
                        analysis.get("ref") == MAIN
                        and analysis.get("error") == ""
                        and instance.get("category")
                        and analysis.get("category") == instance.get("category")
                        and analysis.get("analysis_key") == instance.get("analysis_key")
                        and analysis.get("tool", {}).get("name") == "CodeQL"
                        and sha(commit)
                        and self.serves(
                            group, revisions, main, commit, source, number, fixed_at
                        )
                        and self.covers(commit, main)
                        and all(
                            self.covers(merges[pr]["sha"], commit) for pr in required
                        )
                    ):
                        evidence_sha = commit
                        break
                if not evidence_sha:
                    return False
            else:
                # Dependabot's fixed state is not a revision-bound graph receipt.
                receipts = group.get("dependency_evidence")
                receipt = (
                    receipts.get(str(number)) if isinstance(receipts, dict) else None
                )
                if (
                    not isinstance(receipt, dict)
                    or (timestamp(receipt.get("observed_at")) or 0) < fixed_at
                    or (timestamp(receipt.get("observed_at")) or 0) > self.c.now
                    or not self.covers(receipt.get("sha"), main)
                    or not all(
                        self.covers(merges[pr]["sha"], receipt["sha"])
                        for pr in required
                    )
                ):
                    return False
                evidence_sha = receipt["sha"]
            if not self.serves(
                group, revisions, main, evidence_sha, source, number, fixed_at
            ):
                return False
            if alert_evidence is not None:
                alert_evidence[source, number] = evidence
        return True

    def serves(self, group, revisions, main, evidence_sha, source, number, fixed_at):
        """Evidence must be at current main or at, or reviewed for, each serving revision."""
        if not revisions:
            return evidence_sha == main
        receipts = group.get("serving_evidence")
        for component, serving in revisions.items():
            if serving == evidence_sha:
                continue
            receipt = receipts.get(component) if isinstance(receipts, dict) else None
            if (
                not isinstance(receipt, dict)
                or receipt.get("sha") != serving
                or not fixed_at
                <= (timestamp(receipt.get("observed_at")) or 0)
                <= self.c.now
                or not isinstance(receipt.get("alerts"), list)
                or [source, number] not in receipt["alerts"]
            ):
                return False
        return True

    def open_links(self):
        return {
            issue
            for _, pull in self.c.rows("pulls")
            if pull["open"]
            for issue in linked_issues(pull)
        }

    def live_open_link(self, group):
        issue = group["issue"]
        bound = group.get("pulls", {})
        workers = {
            run["pr"]
            for _, run in self.c.rows("runs")
            if run.get("issue") == issue and run.get("pr")
        }
        for pull in self.pages("/pulls?state=open&base=main"):
            if pull["state"] != "open" or not targets_main(pull):
                raise ValueError("Unexpected open PR evidence")
            number = pull["number"]
            head = pull["head"]
            if not positive(number) or not sha(head["sha"]):
                raise ValueError("Invalid open PR identity")
            if (
                bound.get(str(number)) == head["sha"]
                or factory_issue(pull) == issue
                or (
                    number in workers
                    and head["ref"] == f"factory/issue-{issue}"
                    and (head.get("repo") or {}).get("full_name") == REPO
                )
            ):
                return True

        # Native Development links can also associate an otherwise unrelated PR.
        query = """query($n:Int!){repository(owner:"jplane",name:"aw-test"){
          issue(number:$n){closedByPullRequestsReferences(first:100,includeClosedPrs:false){
          pageInfo{hasNextPage} nodes{state baseRefName repository{nameWithOwner}}}}}}"""
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Open PR verification timed out")
        result = subprocess.run(
            ["gh", "api", "graphql", "-f", "query=" + query, "-F", f"n={issue}"],
            capture_output=True,
            timeout=min(20, remaining),
            check=False,
        )
        if result.returncode:
            raise ValueError("Native PR links unavailable")
        response = json.loads(result.stdout)
        if response.get("errors"):
            raise ValueError("Native PR links incomplete")
        links = response["data"]["repository"]["issue"][
            "closedByPullRequestsReferences"
        ]
        if links["pageInfo"]["hasNextPage"]:
            raise SecurityLimit("Native PR links exceeded read limit")
        return any(
            node["state"] == "OPEN"
            and node["baseRefName"] == "main"
            and node["repository"]["nameWithOwner"] == REPO
            for node in links["nodes"]
        )

    def decisions(self, groups, *, alerts=None, verify=True, plan_publication=True):
        alerts = self.open_alerts() if alerts is None else alerts
        covered, decisions, eligible = set(), [], []
        error = False
        merges = {}
        open_links = set()
        rules = None
        if verify:
            try:
                merges = {item["pr"]: item for _, item in self.c.rows("merges")}
                open_links = self.open_links()
            except SECURITY_ERRORS:
                error, verify = True, False
        for row, group in groups:
            issue = group.get("issue")
            active = group["alerts"] & alerts.keys()
            if not issue:
                if not plan_publication:
                    continue
                if group.get("reserved"):
                    decisions.append(("recover", row, group))
                elif group.get("publish") is True and active == group["alerts"]:
                    if group.get("rule_generated"):
                        try:
                            if rules is None:
                                rules = {}
                                rules = {
                                    rule["RowKey"]: rule for rule in self.rule_rows()
                                }
                            signatures = {
                                (source, self.signatures.get((source, number)))
                                for source, number in active
                            }
                            if not matches_approval(
                                group, rules.get(group["key"]), signatures
                            ):
                                continue
                        except SecurityLimit:
                            continue
                        except SECURITY_ERRORS:
                            error = True
                            continue
                    decisions.append(("create", row, group))
                continue
            try:
                if not is_security_issue(self.get(f"/issues/{issue}")):
                    continue
                covered.update(group["alerts"])
                if (
                    verify
                    and not active
                    and issue not in open_links
                    and not group.get("close_attempt")
                ):
                    eligible.append((row, group))
            except SECURITY_ERRORS:
                covered.update(group["alerts"])
                error = True
        for row, group in eligible:
            try:
                if self.verified(group, merges):
                    decisions.append(("close", row, group))
            except SecurityLimit:
                continue
            except SECURITY_ERRORS:
                error = True
        return {
            "checked": self.c.now,
            "untracked": sum(
                at <= self.c.now - DAY
                for alert, at in alerts.items()
                if alert not in covered
            ),
            **({"error": True} if error else {}),
        }, decisions

    def recovery_cursor(self, decisions):
        if not any(action == "recover" for action, _, _ in decisions):
            return ""
        try:
            row = self.table.get_entity("control", "recovery")
        except ResourceNotFoundError:
            return ""
        cursor = row["cursor"]
        if not isinstance(cursor, str) or not re.fullmatch("[0-9a-f]{32}", cursor):
            raise ValueError("Invalid security recovery cursor")
        return cursor

    def preview(self, decisions):
        cursor = self.recovery_cursor(decisions)
        self.table.upsert_entity(
            {
                "PartitionKey": "control",
                "RowKey": "preview",
                "checked": self.c.now,
                "payload": json.dumps(
                    [
                        {
                            "action": action,
                            "group": group["key"],
                            **(
                                public_issue(group)
                                if action in {"create", "recover"}
                                else {"issue": group["issue"]}
                            ),
                        }
                        for kind in ("recover", "create", "close")
                        for action, _, group in action_batch(decisions, kind, cursor)
                    ]
                ),
            },
            mode="replace",
        )

    def mutate(self, method, path, payload):
        # Never echo HTTP bodies, subprocess arguments or restricted errors.
        result = subprocess.run(
            ["gh", "api", "--method", method, f"repos/{REPO}{path}", "--input", "-"],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            timeout=20,
            check=False,
        )
        if result.returncode:
            raise ValueError("Security issue write failed")
        return json.loads(result.stdout)

    def save_group(self, row, group):
        payload = {
            name: value
            for name, value in group.items()
            if name not in {"key", "alerts"}
        }
        payload["alerts"] = sorted(group["alerts"])
        self.table.update_entity(
            {**row, "payload": json.dumps(payload)},
            mode="replace",
            etag=row.metadata["etag"],
            match_condition=MatchConditions.IfNotModified,
        )

    def require_current_main(self):
        workflow_sha = self.c.workflow_sha
        if (
            not sha(workflow_sha)
            or self.get("/branches/main")["commit"]["sha"] != workflow_sha
        ):
            raise StaleSecurityWriter("Security writer is not on current main")
        return workflow_sha

    def publish(self, row, group):
        fields = public_issue(group)
        if group.get("reserved"):
            matches = [
                item
                for item in self.pages("/issues?state=all&labels=security")
                if "pull_request" not in item
                and (item.get("user") or {}).get("id") == BOT_ID
                and (item.get("body") or "").endswith(fields["body"].split("\n\n")[-1])
            ]
            if len(matches) == 1:
                self.save_group(row, {**group, "issue": matches[0]["number"]})
            return
        self.get("/labels/security")
        signatures = set()
        for source, number in sorted(group["alerts"]):
            alert = self.read_alert(source, number)
            if not self.alert_is_open(source, number, alert):
                return
            if group.get("rule_generated"):
                signatures.add((source, alert_signature(source, alert)))
        if group.get("rule_generated"):
            try:
                rule = self.table.get_entity("rules", group["key"])
            except ResourceNotFoundError:
                return
            if not matches_approval(group, rule, signatures):
                return
        # A lost POST response is ambiguous. Reserve first and never blindly retry.
        self.require_current_main()
        self.save_group(row, {**group, "reserved": True})
        row = self.table.get_entity("groups", group["key"])
        reserved = decode_group(row)
        if reserved != {**group, "reserved": True}:
            return
        item = self.mutate("POST", "/issues", fields)
        if not positive(item.get("number")):
            raise ValueError("Missing security issue receipt")
        self.save_group(row, {**reserved, "issue": item["number"]})

    def checkpoint(self):
        row = self.c.table.get_entity("control", "current")
        if (
            row.get("writing") is False
            and row.get("partial") is False
            and 0 <= self.c.now - row["checked"] <= 30 * 60
        ):
            return row.metadata["etag"]
        return None

    def close_issue(self, row, group):
        if group.get("close_attempt"):
            return
        checkpoint = self.checkpoint()
        if not checkpoint:
            return
        issue = group["issue"]
        merges = {item["pr"]: item for _, item in self.c.rows("merges")}
        parts = {
            component
            for merge in merges.values()
            if issue in linked_issues(merge)
            for component in merge["parts"]
        }
        claim = str(uuid.uuid4()) if parts else None
        try:
            with ExitStack() as stack:
                for component in sorted(parts):
                    stack.enter_context(self.deployment_claim(component, claim))
                self.close_under_claim(row, group, checkpoint, merges, claim)
        except DeploymentBusy:
            return

    def close_under_claim(self, row, group, checkpoint, merges, claim):
        issue = group["issue"]
        main = self.require_current_main()
        alert_evidence = {}
        if (
            issue in self.open_links()
            or not is_security_issue(self.get(f"/issues/{issue}"))
            or not self.verified(
                group, merges, claim=claim, main=main, alert_evidence=alert_evidence
            )
            or self.checkpoint() != checkpoint
        ):
            return
        if (
            issue in self.open_links()
            or self.live_open_link(group)
            or self.maintainer_links_changed(group)
            or any(
                self.fixed_alert(source, number) != evidence
                for (source, number), evidence in alert_evidence.items()
            )
            or not is_security_issue(self.get(f"/issues/{issue}"))
            or self.checkpoint() != checkpoint
        ):
            return
        # The ETag rejects a changed mapping. Don't read between reserving and
        # writing: a lost response or later reopen must not replay the attempt.
        attempted = {**group, "close_attempt": self.c.now}
        self.require_current_main()
        self.save_group(row, attempted)
        closed = self.mutate(
            "PATCH",
            f"/issues/{issue}",
            {"state": "closed", "state_reason": "completed"},
        )
        if closed.get("number") == issue and closed.get("state") == "closed":
            current = self.table.get_entity("groups", group["key"])
            if decode_group(current) == attempted:
                self.save_group(current, {**attempted, "closed_at": self.c.now})

    def write(self, publish, close):
        if not (publish or close):
            return
        self.require_current_main()
        failed = False
        for actions in (
            ("recover", "create") if publish else (),
            ("close",) if close else (),
        ):
            if not actions:
                continue
            self.deadline = time.monotonic() + 90
            try:
                groups = list(self.groups())
                if actions == ("close",):
                    groups = self.link_maintainer_pulls(groups)
                projection, decisions = self.decisions(
                    groups,
                    verify=actions == ("close",),
                    plan_publication=actions != ("close",),
                )
                failed |= projection.get("error") is True
            except SecurityLimit:
                continue
            except SECURITY_ERRORS:
                failed = True
                continue
            for action in actions:
                try:
                    cursor = (
                        self.recovery_cursor(decisions) if action == "recover" else ""
                    )
                    batch = action_batch(decisions, action, cursor)
                    if action == "recover" and batch:
                        # Advance past ambiguous reservations even if none can be recovered.
                        self.table.upsert_entity(
                            {
                                "PartitionKey": "control",
                                "RowKey": "recovery",
                                "cursor": batch[-1][2]["key"],
                            },
                            mode="replace",
                        )
                except SECURITY_ERRORS:
                    failed = True
                    continue
                for _, row, group in batch:
                    try:
                        current = self.table.get_entity("groups", group["key"])
                        if row.metadata["etag"] != current.metadata["etag"]:
                            continue
                        if action == "close":
                            self.close_issue(row, group)
                        else:
                            self.publish(row, group)
                    except StaleSecurityWriter:
                        raise
                    except SecurityLimit:
                        continue
                    except SECURITY_ERRORS:
                        failed = True
        if failed:
            raise ValueError("Some security issue decisions could not be reconciled")
