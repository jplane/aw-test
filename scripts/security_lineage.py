"""Trusted security reconciliation. Only the final projection may reach the HUD."""

import json
import re
import subprocess
import time
from urllib.parse import urlencode

from azure.core import MatchConditions
from azure.core.exceptions import ResourceExistsError
from lineage import DAY, REPO, positive, timestamp

TABLE = "factorysecurity"
SOURCES = {
    "codeql": "/code-scanning/alerts",
    "dependabot": "/dependabot/alerts",
}
MAIN = "refs/heads/main"
BOT_ID = 41898282
LIMIT = 500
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


def sha(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{40}", value)


def decode_group(row):
    group = json.loads(row["payload"])
    key = row["RowKey"]
    if not re.fullmatch("[0-9a-f]{32}", key):
        raise ValueError("Invalid security group key")
    if group.get("template") not in TEMPLATES or not 1 <= len(group["alerts"]) <= 50:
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
        "body": f"{body}\n\nDo not close on merge; wait for verification.\n\n"
        f"<!-- factory-remediation:{group['key']} -->",
        "labels": ["security"],
    }


def is_security_issue(item):
    return (
        item.get("state") == "open"
        and "pull_request" not in item
        and any(label.get("name") == "security" for label in item["labels"])
    )


class Security:
    def __init__(self, collector, dependency_reader):
        self.c = collector
        self.dependency_reader = dependency_reader
        self.table = collector.service.get_table_client(TABLE)
        self.deadline = time.monotonic() + 90
        self.signatures = {}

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
            if issue := group.get("issue"):
                for pr, head in group.get("pulls", {}).items():
                    result.setdefault(int(pr), []).append((issue, head))
        return result

    def open_alerts(self):
        alerts = {}
        for source, path in SOURCES.items():
            params = {"state": "open"}
            if source == "codeql":
                params["ref"] = MAIN
            for item in self.pages(f"{path}?{urlencode(params)}"):
                number = item["number"]
                at = timestamp(item["created_at"])
                if not positive(number) or not at or item["state"] != "open":
                    raise ValueError("Incomplete security source")
                alerts[source, number] = at
                if source == "dependabot":
                    dependency = item.get("dependency") or {}
                    package = dependency.get("package") or {}
                    vulnerability = item.get("security_vulnerability") or {}
                    patched = vulnerability.get("first_patched_version") or {}
                    self.signatures[source, number] = (
                        package.get("ecosystem"),
                        dependency.get("manifest_path"),
                        package.get("name"),
                        patched.get("identifier"),
                    )
                else:
                    instance = item.get("most_recent_instance") or {}
                    self.signatures[source, number] = (
                        (item.get("rule") or {}).get("id"),
                        (instance.get("location") or {}).get("path"),
                    )
        return alerts

    def discover(self, groups, alerts):
        claimed = set().union(*(g["alerts"] for _, g in groups))
        keys = {g["key"] for _, g in groups}
        pending = []
        rule_signatures = set()
        for index, row in enumerate(
            self.table.query_entities("PartitionKey eq 'rules'", results_per_page=100)
        ):
            if time.monotonic() > self.deadline:
                raise TimeoutError("Security rules timed out")
            if index >= 100:
                raise SecurityLimit("Security rule read limit")
            key = row["RowKey"]
            rule = json.loads(row["payload"])
            source = rule["source"]
            signature = rule["match"]
            if (
                source not in SOURCES
                or not re.fullmatch("[0-9a-f]{32}", key)
                or not isinstance(signature, list)
                or len(signature) != (2 if source == "codeql" else 4)
                or any(not isinstance(value, str) or not value for value in signature)
            ):
                raise ValueError("Invalid security intake rule")
            identity = (source, tuple(signature))
            if identity in rule_signatures:
                raise ValueError("Conflicting security intake rules")
            rule_signatures.add(identity)
            if key in keys:
                continue
            matches = sorted(
                alert
                for alert in alerts.keys() - claimed
                if alert[0] == source and self.signatures[alert] == tuple(signature)
            )
            if not matches:
                continue
            policy = {field: rule[field] for field in ("template",)}
            if source == "dependabot":
                ecosystem, manifest, package, version = signature
                if (
                    ecosystem == "npm"
                    and manifest == "src/app/frontend/package-lock.json"
                    and policy["template"] == "frontend-npm"
                ):
                    policy.update(package=package, version=version)
                elif (
                    ecosystem == "pip"
                    and manifest in ("src/app/backend/uv.lock", "src/factory/uv.lock")
                    and policy["template"] == "python"
                ):
                    policy.update(
                        package=package,
                        version=version,
                        project=manifest.rsplit("/", 1)[0],
                    )
                else:
                    raise ValueError("Unapproved dependency intake template")
            elif policy["template"] != "maintainer-hardening":
                raise ValueError("Unapproved CodeQL intake template")
            entity = {
                "PartitionKey": "groups",
                "RowKey": key,
                "payload": json.dumps({**policy, "alerts": matches, "publish": True}),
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

    def verified(self, group, merges):
        if not merges:
            return False
        issue = group["issue"]
        explicit = {int(pr): head for pr, head in group.get("pulls", {}).items()}
        worker_numbers = {
            run["pr"]
            for _, run in self.c.rows("runs")
            if run.get("issue") == issue and run.get("pr")
        }
        required = explicit | {
            pull["pr"]: pull["head"]
            for _, pull in self.c.rows("pulls")
            if pull["pr"] in worker_numbers
            and issue in pull["issues"]
            and pull["pr"] not in explicit
            and not pull.get("off_main")
        }
        if not required or not required.keys() <= merges.keys():
            return False
        latest = max(merges[pr]["merged"] for pr in required)
        main = self.get("/branches/main")["commit"]["sha"]
        for pr in sorted(required):
            merge = merges[pr]
            pull = self.get(f"/pulls/{pr}")
            if (
                issue not in merge["issues"]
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
                if (
                    current.get("operation")
                    or current.get("rollback_hold")
                    or not self.covers(merge["sha"], serving)
                ):
                    return False
        for source, number in sorted(group["alerts"]):
            path = f"{SOURCES[source]}/{number}"
            params = "?" + urlencode({"ref": MAIN}) if source == "codeql" else ""
            alert = self.get(path + params)
            if alert["number"] != number or alert["state"] != "fixed":
                return False
            fixed_at = timestamp(alert.get("fixed_at"))
            if not fixed_at or fixed_at < latest:
                return False
            if source == "codeql":
                instance = alert.get("most_recent_instance") or {}
                if instance.get("ref") != MAIN or instance.get("state") != "fixed":
                    return False
                analyses = self.pages(f"/code-scanning/analyses{params}")
                if not any(
                    analysis.get("ref") == MAIN
                    and analysis.get("error") == ""
                    and analysis.get("category") == instance.get("category")
                    and instance.get("category")
                    and analysis.get("analysis_key") == instance.get("analysis_key")
                    and analysis.get("commit_sha") == instance.get("commit_sha")
                    and analysis.get("tool", {}).get("name") == "CodeQL"
                    and (timestamp(analysis.get("created_at")) or 0) >= latest
                    and self.covers(analysis["commit_sha"], main)
                    and all(
                        self.covers(merges[pr]["sha"], analysis["commit_sha"])
                        for pr in required
                    )
                    for analysis in analyses
                ):
                    return False
            else:
                # Dependabot's fixed state is not a revision-bound graph receipt.
                receipt = group.get("dependency_evidence", {}).get(str(number), {})
                if (
                    (timestamp(receipt.get("observed_at")) or 0) < fixed_at
                    or (timestamp(receipt.get("observed_at")) or 0) > self.c.now
                    or not self.covers(receipt.get("sha"), main)
                    or not all(
                        self.covers(merges[pr]["sha"], receipt["sha"])
                        for pr in required
                    )
                ):
                    return False
        return True

    def decisions(self, groups, *, alerts=None):
        alerts = self.open_alerts() if alerts is None else alerts
        covered, statuses, decisions = set(), {}, []
        merges = {item["pr"]: item for _, item in self.c.rows("merges")}
        open_links = {
            issue
            for _, pull in self.c.rows("pulls")
            if pull["open"]
            for issue in pull["issues"]
        }
        for row, group in groups:
            issue = group.get("issue")
            active = group["alerts"] & alerts.keys()
            if not issue:
                if group.get("reserved") or (
                    group.get("publish") is True and active == group["alerts"]
                ):
                    decisions.append(("create", row, group))
                continue
            item = self.get(f"/issues/{issue}")
            if not is_security_issue(item):
                continue
            covered.update(group["alerts"])
            linked = [merge for merge in merges.values() if issue in merge["issues"]]
            if linked:
                settled = all(
                    m.get("complete") and all(m["parts"].values()) for m in linked
                )
                if settled:
                    at = max(
                        [m["merged"] for m in linked]
                        + [p["at"] for m in linked for p in m["parts"].values()]
                    )
                    statuses[str(issue)] = at
                    if (
                        not active
                        and issue not in open_links
                        and self.verified(group, merges)
                    ):
                        decisions.append(("close", row, group))
        return {
            "checked": self.c.now,
            "untracked": sum(
                at <= self.c.now - DAY
                for alert, at in alerts.items()
                if alert not in covered
            ),
            "waiting": statuses,
        }, decisions

    def preview(self, decisions):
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
                                if action == "create"
                                else {"issue": group["issue"]}
                            ),
                        }
                        for action, _, group in decisions[:20]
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
        # A lost POST response is ambiguous. Reserve first and never blindly retry.
        self.get("/labels/security")
        self.save_group(row, {**group, "reserved": True})
        row = self.table.get_entity("groups", group["key"])
        reserved = decode_group(row)
        if reserved != {**group, "reserved": True}:
            return
        item = self.mutate("POST", "/issues", fields)
        if not positive(item.get("number")):
            raise ValueError("Missing security issue receipt")
        self.save_group(row, {**reserved, "issue": item["number"]})

    def write(self, publish, close):
        if not (publish or close):
            return
        if self.get("/branches/main")["commit"]["sha"] != self.c.workflow_sha:
            raise ValueError("Security writer is not on current main")
        try:
            _, decisions = self.decisions(list(self.groups()))
        except SecurityLimit:
            return
        decisions = [
            entry
            for entry in decisions
            if (entry[0] == "create" and publish) or (entry[0] == "close" and close)
        ]
        for action, row, group in decisions[:5]:
            if (
                row.metadata["etag"]
                != self.table.get_entity("groups", group["key"]).metadata["etag"]
            ):
                continue
            if action == "create":
                self.publish(row, group)
            else:
                issue = group["issue"]
                merges = {item["pr"]: item for _, item in self.c.rows("merges")}
                if (
                    is_security_issue(self.get(f"/issues/{issue}"))
                    and self.verified(group, merges)
                    and row.metadata["etag"]
                    == self.table.get_entity("groups", group["key"]).metadata["etag"]
                ):
                    self.mutate(
                        "PATCH",
                        f"/issues/{issue}",
                        {"state": "closed", "state_reason": "completed"},
                    )
