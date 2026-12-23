"""Start and stop the local review relay and an existing devtunnel."""

import argparse
import fcntl
import json
import os
import re
import signal
import stat
import subprocess
import sys
import time
from http.client import HTTPException
from pathlib import Path
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src/factory/dashboard"))
from release_registry import fetch_release  # noqa: E402

STATE = ROOT / ".factory-relay"
NETWORK = "aw-test-relay-status"
PROJECT = "aw-test-relay"


def command(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def output(*args):
    return subprocess.check_output(args, text=True)


def process_start(pid):
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        fields = stat[stat.rfind(")") + 2 :].split()
        return None if fields[0] == "Z" else fields[19]
    except (OSError, IndexError):
        return None


def require_process_tracking():
    message = "The relay manager requires Linux with accessible procfs."
    if sys.platform != "linux" or process_start(os.getpid()) is None:
        raise RuntimeError(message)
    try:
        process = Path(f"/proc/{os.getpid()}")
        if (
            process.stat().st_uid != os.getuid()
            or not (process / "cmdline").read_bytes()
        ):
            raise RuntimeError(message)
    except OSError as error:
        raise RuntimeError(message) from error


def owned_tunnel():
    path = STATE / "tunnel-process.json"
    try:
        state = json.loads(path.read_text())
        pid = state["pid"]
        if type(pid) is not int or pid <= 1 or process_start(pid) != state["start"]:
            return None
        args = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        if len(args) < 3 or Path(os.fsdecode(args[0])).name != "devtunnel":
            return None
        if os.fsdecode(args[1]) != "host" or os.fsdecode(args[2]) != state["tunnel_id"]:
            return None
        if Path(f"/proc/{pid}").stat().st_uid != os.getuid():
            return None
        return pid
    except (OSError, ValueError, KeyError, TypeError):
        return None


def stop_tunnel():
    pid = owned_tunnel()
    if pid:
        os.kill(pid, signal.SIGTERM)
        for _ in range(50):
            if not owned_tunnel():
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("Tunnel did not stop; inspect the owned process.")
    (STATE / "tunnel-process.json").unlink(missing_ok=True)


def compose(env, *args):
    return command(
        "docker",
        "compose",
        "--project-name",
        PROJECT,
        "--project-directory",
        str(ROOT),
        "-f",
        str(ROOT / "compose.relay.yaml"),
        *args,
        env=env,
    )


def ensure_project_owner():
    ids = output(
        "docker", "ps", "-aq", "--filter", f"label=com.docker.compose.project={PROJECT}"
    ).split()
    if not ids:
        return
    labels = json.loads(output("docker", "inspect", *ids))
    for container in labels:
        directory = container["Config"]["Labels"].get(
            "com.docker.compose.project.working_dir"
        )
        if not directory or Path(directory).resolve() != ROOT.resolve():
            raise ValueError(
                "The relay project belongs to another checkout; manage it from that checkout."
            )


def tunnel_info(tunnel_id):
    if not re.fullmatch(r"[a-zA-Z0-9.-]+", tunnel_id):
        raise ValueError("Invalid tunnel ID.")
    data = json.loads(output("devtunnel", "show", tunnel_id, "--json"))["tunnel"]
    ports = data.get("ports")
    if (
        not isinstance(ports, list)
        or len(ports) != 1
        or not isinstance(ports[0], dict)
        or ports[0].get("portNumber") != 8767
    ):
        raise ValueError("Existing tunnel must expose only port 8767.")
    url = ports[0]["portUri"].rstrip("/")
    if not re.fullmatch(r"https://[a-z0-9-]+(?:\.[a-z0-9-]+)*\.devtunnels\.ms", url):
        raise ValueError("Invalid existing tunnel URL.")
    hooks = json.loads(
        output("gh", "api", "--paginate", "--slurp", "repos/jplane/aw-test/hooks")
    )
    matching = [
        hook
        for page in hooks
        for hook in page
        if hook.get("active")
        and "pull_request_review" in hook.get("events", [])
        and hook.get("config", {}).get("url") == url + "/webhooks/github"
    ]
    if len(matching) != 1:
        raise ValueError(
            "Expected exactly one active review webhook for the existing tunnel."
        )
    return url, data.get("hostConnections", 0)


def healthy(url):
    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    try:
        with build_opener(NoRedirect()).open(url + "/healthz", timeout=3) as response:
            data = json.loads(response.read(1025))
            return isinstance(data, dict) and data.get("running") is True
    except (HTTPException, URLError, OSError, ValueError):
        return False


def start(tunnel_id):
    url, connections = tunnel_info(tunnel_id)
    if not (STATE / "config.json").is_file():
        raise ValueError(
            "Initialize .factory-relay/config.json as described in the relay guide."
        )
    existing_pid = owned_tunnel()
    if existing_pid:
        recorded = json.loads((STATE / "tunnel-process.json").read_text())
        if recorded["tunnel_id"] != tunnel_id:
            raise ValueError("A different script-managed tunnel is running.")
    if connections and not existing_pid:
        raise ValueError(
            "Tunnel already has a host; stop it before using the managed scripts."
        )
    ensure_project_owner()
    reference = os.getenv("RELEASE_REF") or output("git", "rev-parse", "HEAD").strip()
    release = fetch_release(reference)
    env = os.environ.copy()
    env.update(
        {
            "FACTORY_RELAY_IMAGE": release["images"]["factory-relay"],
            "LOCAL_UID": str(os.getuid()),
            "LOCAL_GID": str(os.getgid()),
        }
    )
    print(
        f"Release {release['source_sha']} · manifest {release['manifest_digest']}",
        flush=True,
    )
    probe = subprocess.run(
        ["docker", "network", "inspect", NETWORK],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if probe.returncode:
        command("docker", "network", "create", NETWORK)
    running = bool(
        output(
            "docker",
            "compose",
            "--project-name",
            PROJECT,
            "--project-directory",
            str(ROOT),
            "-f",
            str(ROOT / "compose.relay.yaml"),
            "ps",
            "--status",
            "running",
            "-q",
        ).strip()
    )
    started_tunnel = False
    proc = None
    try:
        compose(env, "pull")
        compose(env, "up", "-d", "--wait")
        if not existing_pid:
            with (STATE / "tunnel.log").open("a") as log:
                proc = subprocess.Popen(
                    ["devtunnel", "host", tunnel_id],
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
                started_tunnel = True
            started = process_start(proc.pid)
            if not started:
                proc.terminate()
                raise RuntimeError(
                    "Tunnel failed to start; inspect the private tunnel log."
                )
            path = STATE / "tunnel-process.json"
            path.write_text(
                json.dumps({"pid": proc.pid, "start": started, "tunnel_id": tunnel_id})
            )
            path.chmod(0o600)
        for _ in range(30):
            if healthy(url):
                print(
                    f"Relay and tunnel ready. Set RELAY_TUNNEL_URL={url} for the dashboard."
                )
                return
            if not owned_tunnel():
                break
            time.sleep(1)
        raise RuntimeError(
            "Tunnel health check failed; inspect the private tunnel log."
        )
    except (Exception, KeyboardInterrupt):
        try:
            if started_tunnel:
                if owned_tunnel():
                    stop_tunnel()
                elif proc is not None and proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=5)
        finally:
            if not running:
                compose(env, "stop")
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "stop"))
    parser.add_argument("--tunnel-id", default=os.getenv("RELAY_TUNNEL_ID"))
    args = parser.parse_args()
    require_process_tracking()
    os.chdir(ROOT)
    if not STATE.is_dir():
        raise ValueError("Initialize .factory-relay as described in the relay guide.")
    metadata = STATE.stat()
    if metadata.st_uid != os.getuid() or stat.S_IMODE(metadata.st_mode) & 0o077:
        raise ValueError("Relay state directory must be private to its owner.")
    os.umask(0o077)
    with (STATE / "manager.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.action == "start":
            if not args.tunnel_id:
                parser.error("start requires --tunnel-id or RELAY_TUNNEL_ID")
            start(args.tunnel_id)
        else:
            ensure_project_owner()
            stop_tunnel()
            compose(os.environ.copy(), "stop")


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError,
        KeyError,
        OSError,
        RuntimeError,
        subprocess.CalledProcessError,
    ) as error:
        print(f"Relay management failed: {error}", file=sys.stderr)
        sys.exit(1)
