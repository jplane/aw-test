"""Azure CLI helpers that do not print command output containing credentials."""

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path


def cli_path(path):
    executable = shutil.which("az") or ""
    if executable.startswith("/mnt/") and shutil.which("wslpath"):
        return subprocess.check_output(
            ["wslpath", "-w", str(Path(path).resolve())], text=True
        ).strip()
    return str(Path(path).resolve())


def az(*arguments):
    result = subprocess.run(
        ["az", *map(str, arguments), "--only-show-errors", "--output", "json"],
        text=True,
        capture_output=True,
        check=False,
        timeout=900,
    )
    if result.returncode:
        raise RuntimeError(f"Azure operation failed: {' '.join(arguments[:3])}")
    return json.loads(result.stdout) if result.stdout.strip() else None


def graph(method, path, body=None):
    return rest(method, "https://graph.microsoft.com/v1.0" + path, body)


def rest(method, url, body=None, resource=None):
    arguments = ["rest", "--method", method, "--url", url]
    if resource:
        arguments.extend(["--resource", resource])
    if body is None:
        return az(*arguments)
    with tempfile.TemporaryDirectory(prefix="aw-test-graph-") as directory:
        target = Path(directory) / "body.json"
        target.write_text(json.dumps(body))
        target.chmod(0o600)
        return az(*arguments, "--body", "@" + cli_path(target))


def store_secret(vault, name, value):
    with tempfile.TemporaryDirectory(prefix="aw-test-secret-") as directory:
        target = Path(directory) / "value"
        target.write_text(value)
        target.chmod(0o600)
        az(
            "keyvault",
            "secret",
            "set",
            "--vault-name",
            vault,
            "--name",
            name,
            "--file",
            cli_path(target),
        )


def read_configuration(path):
    value = json.loads(Path(path).read_text())
    if value.get("schema") != 1 or not value.get("prefix", "").startswith("aw-test-"):
        raise ValueError("Provide the validated aw-test Azure configuration")
    current = az("account", "show")
    if (current["id"], current["tenantId"]) != (
        value["subscriptionId"],
        value["tenantId"],
    ):
        raise ValueError("Azure subscription/tenant differs from the configuration")
    return value


def write_configuration(path, value):
    path = Path(path)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n")
    temporary.chmod(0o600)
    os.replace(temporary, path)


def deploy_template(group, name, template, parameters):
    with tempfile.TemporaryDirectory(prefix="aw-test-deploy-") as directory:
        target = Path(directory) / "parameters.json"
        target.write_text(
            json.dumps(
                {
                    "$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#",
                    "contentVersion": "1.0.0.0",
                    "parameters": {
                        key: {"value": value} for key, value in parameters.items()
                    },
                }
            )
        )
        target.chmod(0o600)
        return az(
            "deployment",
            "group",
            "create",
            "--resource-group",
            group,
            "--name",
            name,
            "--template-file",
            cli_path(template),
            "--parameters",
            "@" + cli_path(target),
            "--mode",
            "Incremental",
        )


def delete_job(group, name):
    for attempt in range(3):
        try:
            jobs = az("containerapp", "job", "list", "-g", group)
            if not any(item["name"] == name for item in jobs):
                return
            az("containerapp", "job", "delete", "-g", group, "-n", name, "--yes")
            jobs = az("containerapp", "job", "list", "-g", group)
            if not any(item["name"] == name for item in jobs):
                return
        except RuntimeError:
            if attempt == 2:
                raise
        time.sleep(2 * (attempt + 1))
    raise RuntimeError("Temporary Azure Job cleanup could not be verified")
