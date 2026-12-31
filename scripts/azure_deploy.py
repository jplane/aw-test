"""Deploy one trusted GHCR component without replacing its platform or data."""

import argparse
import copy
import hashlib
import json
import os
import time
import uuid
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from azure_common import az, delete_job, deploy_template, read_configuration, rest
from azure_validate import wait_execution
from release_evidence import github, publication

ROOT = Path(__file__).resolve().parents[1]
COMPONENTS = {
    "app": {"backend": "app-backend", "frontend": "app-frontend"},
    "dashboard": {"dashboard": "factory-dashboard"},
}
COMMON_CONFIG = ("location", "prefix", "environmentId", "environmentDomain")
CONFIG_KEYS = {
    "app": ("tenantId", "databaseHost", "databaseName"),
    "dashboard": (
        "tenantId",
        "vaultUri",
        "databaseHost",
        "metricsEndpoint",
        "storageEndpoint",
        "subscriptionId",
        "componentGroups",
    ),
}
PUBLICATION_KEYS = ("publication_run_id", "publication_run_attempt")


def fingerprint(config, release, component):
    settings = {key: config[key] for key in COMMON_CONFIG + CONFIG_KEYS[component]}
    targets = ("api", "migration") if component == "app" else (component,)
    settings["identities"] = {key: config["identities"][key] for key in targets}
    if component == "app":
        settings["entra"] = {
            key: config["entra"][key]
            for key in (
                "apiClientId",
                "spaClientId",
                "apiScope",
            )
        }
        settings["origins"] = {
            key: config["origins"][key] for key in ("api", "frontend")
        }
    elif component == "dashboard":
        settings["entra"] = {"dashboardClientId": config["entra"]["dashboardClientId"]}
        settings["origins"] = {"dashboard": config["origins"]["dashboard"]}
    templates = (
        ("application.bicep", "database-job.bicep")
        if component == "app"
        else ("factory.bicep",)
    )
    value = {
        "configuration": settings,
        "images": {
            name: release["images"][name] for name in COMPONENTS[component].values()
        },
        "templates": {
            name: (ROOT / "infra/azure" / name).read_text() for name in templates
        },
    }
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def check_order(state, release, rollback, automatic):
    previous = state.get("previous")
    if rollback:
        if not previous or any(
            previous.get(key) != release.get(key)
            for key in (
                "source_sha",
                "manifest_digest",
            )
        ):
            raise ValueError(
                "Rollback must target the recorded immutable previous release"
            )
        return True
    watermark = state.get("watermark")
    if watermark:
        status = (
            "identical"
            if watermark == release["source_sha"]
            else github(f"compare/{watermark}...{release['source_sha']}")["status"]
        )
        if status == "behind":
            return False
        if status not in ("ahead", "identical"):
            raise ValueError("Release ancestry is unknown or diverged")
        if status == "identical":
            incoming = tuple(release[key] for key in PUBLICATION_KEYS)
            for name in ("watermark_publication", "verified", "previous"):
                known = state.get(name) or {}
                if known.get("source_sha") == watermark and all(
                    type(known.get(key)) is int and known[key] > 0
                    for key in PUBLICATION_KEYS
                ):
                    if incoming < tuple(known[key] for key in PUBLICATION_KEYS):
                        return False
        if automatic and state.get("rollback_hold") == release["source_sha"]:
            return False
    return True


def advance_watermark(state, release):
    state["watermark"] = release["source_sha"]
    state["watermark_publication"] = {
        key: release[key] for key in ("source_sha", *PUBLICATION_KEYS)
    }


class State:
    def __init__(self, config, component):
        from azure.data.tables import TableServiceClient
        from azure.identity import AzureCliCredential

        self.credential = AzureCliCredential(tenant_id=config["tenantId"])
        self.service = TableServiceClient(
            config["storageEndpoint"],
            credential=self.credential,
            retry_total=1,
            connection_timeout=5,
            read_timeout=5,
        )
        self.table = self.service.get_table_client("deployments" + component)
        self.component = component
        self.claim = str(uuid.uuid4())

    def read(self):
        from azure.core.exceptions import ResourceNotFoundError

        try:
            row = self.table.get_entity(self.component, "current")
        except ResourceNotFoundError:
            return None, {}
        return row, json.loads(row["payload"])

    def write(self, row, state):
        from azure.core import MatchConditions

        payload = json.dumps(state, separators=(",", ":"), allow_nan=False)
        if len(payload.encode("utf-16-le")) > 60_000:
            raise ValueError("Deployment state exceeds its bounded record size")
        entity = {
            "PartitionKey": self.component,
            "RowKey": "current",
            "payload": payload,
        }
        if row is None:
            self.table.create_entity(entity)
        else:
            self.table.update_entity(
                entity,
                mode="replace",
                etag=row.metadata["etag"],
                match_condition=MatchConditions.IfNotModified,
            )

    def acquire(self):
        from azure.core.exceptions import ResourceModifiedError

        deadline = time.monotonic() + 120
        while True:
            row, state = self.read()
            operation = state.get("operation")
            if operation:
                if operation.get("kind") != "security-close":
                    # Interrupted deployments require inspection, not takeover.
                    raise ValueError(
                        "An unfinished deployment requires operator recovery"
                    )
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ValueError(
                        "Security closure still holds the deployment claim; retry or inspect it"
                    )
                time.sleep(min(2, remaining))
                continue
            state.setdefault("deployment_history_started_at", time.time())
            state["operation"] = {"claim": self.claim, "started_at": time.time()}
            try:
                self.write(row, state)
            except ResourceModifiedError:
                if time.monotonic() >= deadline:
                    raise
            else:
                return state

    def save(self, state, finish=False, event_at=None, unchanged_at=None):
        from azure.core import MatchConditions

        row, current = self.read()
        if current.get("operation", {}).get("claim") != self.claim:
            raise ValueError("Deployment claim is no longer owned")
        value = copy.deepcopy(state)
        if finish:
            value.pop("operation", None)
        if event_at is None and unchanged_at is None:
            self.write(row, value)
            return
        payload = json.dumps(value, separators=(",", ":"), allow_nan=False)
        if len(payload.encode("utf-16-le")) > 60_000:
            raise ValueError("Deployment state exceeds its bounded record size")
        verified = value["verified"]
        if unchanged_at is not None:
            desired = value["desired"]
            publication = value["watermark_publication"]
            if (
                not finish
                or event_at is not None
                or desired.get("outcome") != "unchanged"
                or desired["fingerprint"] != verified["fingerprint"]
                or desired["source_sha"] != publication["source_sha"]
            ):
                raise ValueError("Unchanged release differs from the verified inputs")
            # Separate key range: these checks must never increment deployment counts.
            key = f"unchanged:{int(unchanged_at * 1000):016d}:{self.claim}"
            receipt = {
                "source_sha": desired["source_sha"],
                "manifest_digest": desired["manifest_digest"],
                "serving_sha": verified["source_sha"],
                **{name: publication[name] for name in PUBLICATION_KEYS},
            }
            recorded_at = unchanged_at
        else:
            if event_at != verified["verified_at"]:
                raise ValueError("Deployment event differs from the verified receipt")
            key = f"event:{int(event_at * 1000):016d}:{self.claim}"
            receipt = {
                name: verified[name]
                for name in ("source_sha", "manifest_digest", *PUBLICATION_KEYS)
            }
            receipt["revisions"] = {
                name: {field: revision[field] for field in ("name", "image")}
                for name, revision in verified["revisions"].items()
            }
            recorded_at = event_at
        self.table.submit_transaction(
            [
                (
                    "update",
                    {
                        "PartitionKey": self.component,
                        "RowKey": "current",
                        "payload": payload,
                    },
                    {
                        "mode": "replace",
                        "etag": row.metadata["etag"],
                        "match_condition": MatchConditions.IfNotModified,
                    },
                ),
                (
                    "create",
                    {
                        "PartitionKey": self.component,
                        "RowKey": key,
                        "verified_at": recorded_at,
                        "schema": 2,
                        "receipt": json.dumps(receipt, separators=(",", ":")),
                    },
                ),
            ]
        )

    def prune_history(self):
        from azure.core.exceptions import AzureError

        try:
            deadline = time.monotonic() + 3
            cutoff = int((time.time() - 7 * 24 * 60 * 60) * 1000)
            for prefix in ("event", "unchanged"):
                if time.monotonic() >= deadline:
                    break
                rows = self.table.query_entities(
                    query_filter="PartitionKey eq @component and RowKey ge @first and RowKey lt @last",
                    parameters={
                        "component": self.component,
                        "first": f"{prefix}:",
                        "last": f"{prefix}:{cutoff:016d}:",
                    },
                    results_per_page=10,
                )
                for index, row in enumerate(rows):
                    if index >= 10 or time.monotonic() >= deadline:
                        break
                    self.table.delete_entity(self.component, row["RowKey"])
        except (AzureError, OSError, ValueError, KeyError):
            pass

    def close(self):
        self.service.close()
        self.credential.close()


def applications(config, component):
    group = config["componentGroups"][component]
    return {
        item["name"].removeprefix(config["prefix"] + "-"): item
        for item in az("containerapp", "list", "--resource-group", group)
        if item["name"]
        in {config["prefix"] + "-" + key for key in COMPONENTS[component]}
    }


def traffic_revision(app):
    properties = app["properties"]
    traffic = properties["configuration"]["ingress"].get("traffic", [])
    routed = [entry for entry in traffic if entry.get("weight", 0) > 0]
    if len(routed) != 1 or routed[0]["weight"] != 100:
        raise ValueError("Expected one explicitly routed component revision")
    entry = routed[0]
    return (
        properties["latestReadyRevisionName"]
        if entry.get("latestRevision")
        else entry["revisionName"]
    )


def revision(config, component, name, revision_name, image, source):
    result = az(
        "containerapp",
        "revision",
        "show",
        "--resource-group",
        config["componentGroups"][component],
        "--name",
        config["prefix"] + "-" + name,
        "--revision",
        revision_name,
    )
    properties = result["properties"]
    containers = properties["template"]["containers"]
    environment = {
        entry["name"]: entry.get("value") for entry in containers[0].get("env", [])
    }
    if (
        properties.get("active") is not True
        or properties.get("healthState") != "Healthy"
        or len(containers) != 1
        or containers[0]["image"] != image
        or environment.get("AW_TEST_SOURCE_SHA") != source
    ):
        raise ValueError("Actual ready revision does not match the requested release")
    return {
        "name": revision_name,
        "image": image,
        "source_sha": source,
        "fqdn": properties["fqdn"],
    }


def authentication(config, app):
    value = rest(
        "GET",
        "https://management.azure.com"
        + app["id"]
        + "/authConfigs/current?api-version=2025-01-01",
    )["properties"]
    provider = value.get("identityProviders", {}).get("azureActiveDirectory", {})
    validation = value.get("globalValidation", {})
    issuer = f"https://login.microsoftonline.com/{config['tenantId']}/v2.0"
    if (
        value.get("platform", {}).get("enabled") is not True
        or validation.get("unauthenticatedClientAction")
        not in ("RedirectToLoginPage", "Return401")
        or set(validation.get("excludedPaths", [])) != {"/health/live"}
        or value.get("httpSettings", {}).get("requireHttps") is not True
        or provider.get("enabled") is not True
        or provider.get("registration", {}).get("clientId")
        != config["entra"]["dashboardClientId"]
        or provider.get("registration", {}).get("openIdIssuer", "").rstrip("/")
        != issuer
        or set(provider.get("validation", {}).get("allowedAudiences", []))
        != {config["entra"]["dashboardClientId"]}
    ):
        raise ValueError(
            "Dashboard ingress authentication does not match the tenant policy"
        )


def wait_revision(config, component, name, revision_name, image, source, timeout=180):
    deadline = time.monotonic() + timeout
    while True:
        try:
            return revision(config, component, name, revision_name, image, source)
        except ValueError:
            if time.monotonic() >= deadline:
                raise TimeoutError("Candidate revision did not become ready") from None
            time.sleep(5)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def probe(url, statuses=(200,), expected_json=None):
    opener = build_opener(NoRedirect())
    deadline = time.monotonic() + 180
    while True:
        try:
            with opener.open(Request(url), timeout=5) as response:
                body = response.read(65_537)
                if len(body) > 65_536 or response.status not in statuses:
                    raise ValueError("Invalid smoke response")
                if expected_json is not None and json.loads(body) != expected_json:
                    raise ValueError("Unexpected smoke response")
                return
        except HTTPError as error:
            status = error.code
            error.close()
            if status in statuses and expected_json is None:
                return
        except (URLError, OSError, ValueError):
            pass
        if time.monotonic() >= deadline:
            raise TimeoutError("Component smoke validation did not succeed")
        time.sleep(5)


def database_job(config, release, operation):
    group = (
        config["platformGroup"]
        if operation == "bootstrap"
        else config["componentGroups"]["app"]
    )
    name = config["prefix"] + "-" + operation
    try:
        deploy_template(
            group,
            operation,
            ROOT / "infra/azure/database-job.bicep",
            {
                "configuration": config,
                "image": release["images"]["app-backend"],
                "operation": operation,
            },
        )
        execution = az("containerapp", "job", "start", "-g", group, "-n", name)
        wait_execution(group, name, execution["name"], timeout=660)
    finally:
        if operation == "bootstrap":
            delete_job(group, name)


def recover(config, component, claim):
    """Clear only an inspected claim after Azure reports no in-flight operations."""
    store = State(config, component)
    try:
        row, state = store.read()
        if not claim or state.get("operation", {}).get("claim") != claim:
            raise ValueError("Recovery requires the exact recorded operation claim")
        group = config["componentGroups"][component]
        terminal = {"Succeeded", "Failed", "Canceled"}
        deployments = az("deployment", "group", "list", "-g", group)
        if any(
            item["properties"]["provisioningState"] not in terminal
            for item in deployments
        ):
            raise ValueError("An Azure deployment is still in flight")
        for app in applications(config, component).values():
            if app["properties"].get("provisioningState") not in terminal:
                raise ValueError("A Container App update is still in flight")
        if component == "app":
            jobs = az("containerapp", "job", "list", "-g", group)
            for job in jobs:
                executions = az(
                    "containerapp",
                    "job",
                    "execution",
                    "list",
                    "-g",
                    group,
                    "-n",
                    job["name"],
                )
                if any(
                    item["properties"]["status"]
                    not in {"Succeeded", "Failed", "Stopped"}
                    for item in executions
                ):
                    raise ValueError("A database Job is still in flight")
        state.pop("operation")
        state["recovered_at"] = time.time()
        store.write(row, state)
    finally:
        store.close()


def public_smoke(config, component, current):
    if component == "app":
        probe(
            config["origins"]["api"] + "/api/v1/auth-mode",
            expected_json={"auth_mode": "entra"},
        )
        probe(config["origins"]["api"] + "/api/v1/me", statuses=(401,))
        probe(config["origins"]["frontend"] + "/")
    elif component == "dashboard":
        authentication(config, current["dashboard"])
        probe(config["origins"]["dashboard"] + "/", statuses=(302, 401))


def deactivate_unrouted(config, component, selected):
    for name, info in selected.items():
        arguments = (
            "-g",
            config["componentGroups"][component],
            "-n",
            config["prefix"] + "-" + name,
        )
        for item in az("containerapp", "revision", "list", *arguments):
            if item["properties"].get("active") and item["name"] != info["name"]:
                az(
                    "containerapp",
                    "revision",
                    "deactivate",
                    *arguments,
                    "--revision",
                    item["name"],
                )


def deploy(
    config, release, component, rollback=False, automatic=False, schema_compatible=False
):
    if component == "app" and rollback and not schema_compatible:
        raise ValueError(
            "App rollback requires explicit schema-compatibility confirmation"
        )
    store = State(config, component)
    state = None
    mutation_started = False
    finished = False
    event_commit_uncertain = False
    unchanged_at = None
    try:
        state = store.acquire()
        if not check_order(state, release, rollback, automatic):
            print("Skipping superseded or rollback-held publication")
            return
        if rollback:
            config = state["previous"]["configuration"]
        desired = fingerprint(config, release, component)
        if rollback and desired != state["previous"]["fingerprint"]:
            raise ValueError(
                "Restore the reviewed component template before rolling back across template changes"
            )
        old = state.get("verified")
        current = applications(config, component)
        previous = {name: traffic_revision(app) for name, app in current.items()}
        if component == "dashboard" and current.get("dashboard"):
            authentication(
                (old or {}).get("configuration", config), current["dashboard"]
            )
        if (
            old
            and old["fingerprint"] == desired
            and not rollback
            and all(
                name in previous
                and previous[name] == old.get("revisions", {}).get(name, {}).get("name")
                for name in COMPONENTS[component]
            )
        ):
            for name, image_name in COMPONENTS[component].items():
                revision(
                    config,
                    component,
                    name,
                    previous[name],
                    release["images"][image_name],
                    old["source_sha"],
                )
            public_smoke(config, component, current)
            mutation_started = True
            deactivate_unrouted(
                config,
                component,
                {
                    name: {"name": revision_name}
                    for name, revision_name in previous.items()
                },
            )
            if not rollback:
                advance_watermark(state, release)
                state.pop("rollback_hold", None)
            state["desired"] = {
                "source_sha": release["source_sha"],
                "manifest_digest": release["manifest_digest"],
                "fingerprint": desired,
                "outcome": "unchanged",
            }
            state.pop("last_error", None)
            unchanged_at = time.time()
            finished = True
            return
        pending = copy.deepcopy(state)
        pending["desired"] = {
            "source_sha": release["source_sha"],
            "manifest_digest": release["manifest_digest"],
            "fingerprint": desired,
        }
        if not rollback:
            advance_watermark(pending, release)
            pending.pop("rollback_hold", None)
        else:
            pending["rollback_hold"] = state.get("watermark")
        if old and not rollback:
            pending["previous"] = old
        store.save(pending)
        state = pending
        mutation_started = True
        if component == "app" and not rollback:
            database_job(config, release, "migration")
        parameters = {
            "configuration": config,
            "version": release["source_sha"],
            "revisionSuffix": "r-" + release["source_sha"][:12] + "-" + store.claim[:8],
        }
        if component == "app":
            parameters.update(images=release["images"], previousRevisions=previous)
            template = "application.bicep"
        else:
            template = "factory.bicep"
            parameters.update(
                component=component,
                image=release["images"][COMPONENTS[component][component]],
                previousRevision=previous.get(component, ""),
                dashboardPublic=bool(
                    current.get("dashboard", {})
                    .get("properties", {})
                    .get("configuration", {})
                    .get("ingress", {})
                    .get("external")
                ),
            )
        deploy_template(
            config["componentGroups"][component],
            component,
            ROOT / "infra/azure" / template,
            parameters,
        )
        current = applications(config, component)
        if component == "dashboard":
            authentication(config, current["dashboard"])
            if not current["dashboard"]["properties"]["configuration"]["ingress"][
                "external"
            ]:
                az(
                    "containerapp",
                    "ingress",
                    "enable",
                    "-g",
                    config["componentGroups"][component],
                    "-n",
                    config["prefix"] + "-dashboard",
                    "--type",
                    "external",
                    "--target-port",
                    "8765",
                    "--transport",
                    "http",
                )
        ready = {}
        for name, image_name in COMPONENTS[component].items():
            app = current[name]
            properties = app["properties"]
            ready[name] = wait_revision(
                config,
                component,
                name,
                properties["latestRevisionName"],
                release["images"][image_name],
                release["source_sha"],
            )
            health = (
                "/health/ready"
                if name == "backend"
                else "/health/live"
                if name == "dashboard"
                else "/"
            )
            probe("https://" + ready[name]["fqdn"] + health)
        state["applied"] = {"source_sha": release["source_sha"], "revisions": ready}
        store.save(state)
        for name, info in ready.items():
            az(
                "containerapp",
                "ingress",
                "traffic",
                "set",
                "-g",
                config["componentGroups"][component],
                "-n",
                config["prefix"] + "-" + name,
                "--revision-weight",
                info["name"] + "=100",
            )
        public_smoke(config, component, current)
        actual = applications(config, component)
        for name, image_name in COMPONENTS[component].items():
            selected = traffic_revision(actual[name])
            if selected != ready[name]["name"]:
                raise ValueError("Traffic does not select the ready candidate revision")
            revision(
                config,
                component,
                name,
                selected,
                release["images"][image_name],
                release["source_sha"],
            )
        deactivate_unrouted(config, component, ready)
        completed = copy.deepcopy(state)
        if rollback and old:
            completed["previous"] = old
        completed["verified"] = {
            "source_sha": release["source_sha"],
            "manifest_digest": release["manifest_digest"],
            "publication_run_id": release["publication_run_id"],
            "publication_run_attempt": release["publication_run_attempt"],
            "configuration": config,
            "fingerprint": desired,
            "revisions": ready,
            "verified_at": time.time(),
        }
        completed.pop("last_error", None)
        # A failed transaction response may still mean Azure committed both rows.
        event_commit_uncertain = not rollback
        store.save(
            completed,
            event_at=None if rollback else completed["verified"]["verified_at"],
        )
        event_commit_uncertain = False
        state = completed
        finished = True
    except Exception:
        if state is not None and mutation_started:
            state["last_error"] = (
                "deployment_failed; verify active Azure revisions before recovery"
            )
        raise
    finally:
        try:
            if state is not None and not event_commit_uncertain:
                if unchanged_at is not None:
                    store.save(state, finish=True, unchanged_at=unchanged_at)
                else:
                    store.save(state, finish=finished or not mutation_started)
                if finished:
                    store.prune_history()
        finally:
            store.close()
        if finished and state.get("desired", {}).get("outcome") == "unchanged":
            print("Component inputs and actual ready revisions are unchanged")
    print(
        json.dumps(
            {
                "component": component,
                "verified_source_sha": release["source_sha"],
                "revisions": {name: value["name"] for name, value in ready.items()},
            }
        )
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "component", choices=(*COMPONENTS, "bootstrap", "inspect", "recover")
    )
    parser.add_argument("--publication-run", type=int)
    parser.add_argument("--publication-attempt", type=int)
    parser.add_argument("--manifest-digest")
    parser.add_argument("--configuration")
    parser.add_argument("--target-component", choices=tuple(COMPONENTS))
    parser.add_argument("--recover-claim")
    parser.add_argument("--rollback", action="store_true")
    parser.add_argument("--schema-compatible", action="store_true")
    parser.add_argument("--automatic", action="store_true")
    args = parser.parse_args()
    if args.component == "recover":
        if (
            not args.configuration
            or not args.target_component
            or not args.recover_claim
        ):
            parser.error(
                "Recovery requires configuration, target component and inspected claim"
            )
        recover(
            read_configuration(args.configuration),
            args.target_component,
            args.recover_claim,
        )
        return
    if not args.publication_run:
        parser.error("--publication-run is required")
    release = publication(
        args.publication_run, args.publication_attempt, args.manifest_digest
    )
    if args.component == "inspect":
        if os.getenv("GITHUB_OUTPUT"):
            with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
                output.write(
                    f"source_sha={release['source_sha']}\nrun_id={args.publication_run}\n"
                    f"run_attempt={release['publication_run_attempt']}\n"
                    f"manifest_digest={release['manifest_digest']}\n"
                )
        print(
            json.dumps(
                {
                    "source_sha": release["source_sha"],
                    "manifest_digest": release["manifest_digest"],
                }
            )
        )
        return
    if not args.configuration:
        parser.error("--configuration is required for Azure operations")
    config = read_configuration(args.configuration)
    if args.component == "bootstrap":
        database_job(config, release, "bootstrap")
    else:
        deploy(
            config,
            release,
            args.component,
            args.rollback,
            args.automatic,
            args.schema_compatible,
        )


if __name__ == "__main__":
    main()
