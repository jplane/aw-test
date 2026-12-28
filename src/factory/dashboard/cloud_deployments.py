"""Observe traffic-selected Azure revisions independently of image publication."""

import copy
import json
import os
import re
import threading
import time
from datetime import UTC, datetime
from http.client import HTTPException
from uuid import UUID

from azure.core.exceptions import AzureError
from azure.identity import ManagedIdentityCredential
from http_reads import DeadlineHTTPSConnection, read_body, remaining

COMPONENTS = {
    "app": ("backend", "frontend"),
    "dashboard": ("dashboard",),
}
IMAGES = {
    "backend": "app-backend",
    "frontend": "app-frontend",
    "dashboard": "factory-dashboard",
}


def project_revision(name, revision, source_app):
    properties = revision["properties"]
    containers = properties["template"]["containers"]
    if len(containers) != 1:
        raise ValueError("Unexpected component container count")
    container = containers[0]
    source = next(
        (
            entry.get("value")
            for entry in container.get("env", [])
            if entry["name"] == "AW_TEST_SOURCE_SHA"
        ),
        None,
    )
    if not re.fullmatch(r"[a-f0-9]{40}", source or "") or not re.fullmatch(
        rf"ghcr\.io/jplane/aw-test-{IMAGES[name]}@sha256:[a-f0-9]{{64}}",
        container["image"],
    ):
        raise ValueError("Revision provenance is unavailable")
    return {
        "application": source_app["name"],
        "revision": revision["name"],
        "source_sha": source,
        "image": container["image"],
        "ready": properties.get("active") is True
        and properties.get("healthState") == "Healthy",
    }


class CloudDeployments:
    def __init__(self, subscription=None, prefix=None, groups=None, credential=None):
        self.enabled = bool(subscription or prefix or groups)
        group_prefix = prefix if isinstance(prefix, str) else ""
        expected = {name: group_prefix + "-" + name for name in COMPONENTS}
        legacy = {**expected, "relay": group_prefix + "-relay"}
        if self.enabled and (
            not isinstance(subscription, str)
            or str(UUID(subscription)) != subscription
            or not re.fullmatch(r"aw-test-[a-z0-9-]{1,9}", prefix or "")
            or groups not in (expected, legacy)
        ):
            raise ValueError("Configure fixed Azure component resources")
        self.subscription, self.prefix, self.groups = subscription, prefix, expected
        self.credential = credential or (
            ManagedIdentityCredential(
                client_id=os.getenv("AZURE_CLIENT_ID"),
                retry_total=0,
                connection_timeout=2,
                read_timeout=2,
            )
            if self.enabled
            else None
        )
        self.lock = threading.Lock()
        self.cached = None
        self.expires = 0
        self.token = None

    @classmethod
    def from_environment(cls):
        return cls(
            os.getenv("DASHBOARD_AZURE_SUBSCRIPTION_ID"),
            os.getenv("DASHBOARD_AZURE_RESOURCE_PREFIX"),
            json.loads(os.environ["DASHBOARD_AZURE_COMPONENT_GROUPS"])
            if os.getenv("DASHBOARD_AZURE_COMPONENT_GROUPS")
            else None,
        )

    def close(self):
        if self.credential:
            self.credential.close()

    def _query(self, path, deadline):
        if self.token is None or self.token.expires_on <= time.time() + 300:
            self.token = self.credential.get_token(
                "https://management.azure.com/.default"
            )
        deadline = min(deadline, time.monotonic() + 3)
        connection = DeadlineHTTPSConnection(
            "management.azure.com",
            timeout=remaining(deadline),
            deadline=deadline,
        )
        try:
            connection.request(
                "GET",
                path + "?api-version=2025-01-01",
                headers={
                    "Authorization": "Bearer " + self.token.token,
                    "Accept": "application/json",
                },
            )
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError("Azure deployment state unavailable")
            return json.loads(read_body(response, deadline))
        finally:
            connection.close()

    def read(self):
        if not self.enabled:
            return {"enabled": False}
        with self.lock:
            if self.cached and time.monotonic() < self.expires:
                return copy.deepcopy(self.cached)
            value = {
                "enabled": True,
                "checked_at": datetime.now(UTC).isoformat(),
                "components": {},
            }
            deadline = time.monotonic() + 12
            for component, names in COMPONENTS.items():
                try:
                    base = f"/subscriptions/{self.subscription}/resourceGroups/{self.groups[component]}/providers/Microsoft.App/containerApps"
                    response = self._query(base, deadline)
                    if response.get("nextLink") or len(response["value"]) > 10:
                        raise ValueError("Component list is incomplete")
                    revisions = []
                    for name in names:
                        app = next(
                            item
                            for item in response["value"]
                            if item["name"] == self.prefix + "-" + name
                        )
                        properties = app["properties"]
                        traffic = [
                            item
                            for item in properties["configuration"]["ingress"].get(
                                "traffic", []
                            )
                            if item.get("weight", 0) > 0
                        ]
                        if len(traffic) != 1 or traffic[0]["weight"] != 100:
                            raise ValueError(
                                "Component traffic is split or unavailable"
                            )
                        selected = (
                            properties["latestReadyRevisionName"]
                            if traffic[0].get("latestRevision")
                            else traffic[0]["revisionName"]
                        )
                        if not re.fullmatch(
                            re.escape(app["name"]) + r"--[a-z0-9-]{1,64}", selected
                        ):
                            raise ValueError("Invalid selected revision")
                        revision = self._query(
                            base + "/" + app["name"] + "/revisions/" + selected,
                            deadline,
                        )
                        if revision["name"] != selected:
                            raise ValueError("Unexpected revision identity")
                        revisions.append(project_revision(name, revision, app))
                    value["components"][component] = {
                        "state": "ready"
                        if all(item["ready"] for item in revisions)
                        else "not_ready",
                        "revisions": revisions,
                    }
                except (
                    AzureError,
                    HTTPException,
                    OSError,
                    ValueError,
                    TypeError,
                    KeyError,
                    AttributeError,
                    IndexError,
                    StopIteration,
                ):
                    value["components"][component] = {
                        "state": "unknown",
                        "revisions": [],
                    }
            self.cached, self.expires = copy.deepcopy(value), time.monotonic() + 30
            return value
