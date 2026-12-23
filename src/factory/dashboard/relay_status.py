"""Read-only, credential-free relay and tunnel status."""

import json
import re
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

STATES = ("queued", "dispatching", "retrying", "failed", "accepted")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def tunnel_health(url):
    if not url:
        return None
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or not re.fullmatch(
                r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.devtunnels\.ms", parsed.hostname
            )
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 443)
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            return False
        request = Request(f"https://{parsed.hostname}/healthz", method="GET")
        with build_opener(NoRedirect()).open(request, timeout=3) as response:
            data = json.loads(response.read(1025))
        return isinstance(data, dict) and data.get("running") is True
    except (HTTPError, HTTPException, URLError, TimeoutError, OSError, ValueError):
        return False


def read_relay_status(port, host="127.0.0.1", tunnel_url=None):
    if port is None:
        return {"enabled": False}
    if type(port) is not int or not 0 < port <= 65535:
        raise ValueError("Invalid local relay status port.")
    if host not in ("127.0.0.1", "factory-relay"):
        raise ValueError("Invalid relay status host.")
    try:
        request = Request(
            f"http://{host}:{port}/status",
            headers={"Host": f"127.0.0.1:{port}"},
            method="GET",
        )
        with build_opener(ProxyHandler({}), NoRedirect()).open(
            request, timeout=2
        ) as response:
            content = response.read(32769)
    except (HTTPError, HTTPException):
        return {
            "enabled": True,
            "state": "error",
            "reason": "Relay status request failed.",
        }
    except (URLError, TimeoutError, OSError):
        return {"enabled": True, "state": "down", "reason": "Relay is unreachable."}
    try:
        if len(content) > 32768:
            raise ValueError("Oversized relay status.")
        data = json.loads(content)
        if not isinstance(data, dict) or type(data.get("running")) is not bool:
            raise ValueError("Invalid relay state.")
        counts = data.get("counts")
        if not isinstance(counts, dict) or any(
            type(counts.get(state)) is not int or not 0 <= counts[state] <= 2**53 - 1
            for state in STATES
        ):
            raise ValueError("Invalid relay counts.")
        if not data["running"] or counts["failed"] or counts["retrying"]:
            return {
                "enabled": True,
                "state": "error",
                "reason": "Worker stopped or deliveries need attention.",
            }
        tunnel = tunnel_health(tunnel_url)
        if tunnel is None:
            return {
                "enabled": True,
                "state": "unknown",
                "reason": "Tunnel URL is not configured.",
            }
        if not tunnel:
            return {
                "enabled": True,
                "state": "error",
                "reason": "Tunnel is unavailable or invalid.",
            }
        return {
            "enabled": True,
            "state": "up",
            "reason": "Relay and tunnel responded; GitHub reviews remain authoritative.",
        }
    except (ValueError, TypeError):
        return {"enabled": True, "state": "error", "reason": "Relay status is invalid."}
