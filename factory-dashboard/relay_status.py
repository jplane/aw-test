"""Credential-free, read-only bridge to the protected local relay."""

import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

STATES = ("queued", "dispatching", "retrying", "failed", "accepted")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def read_relay_status(port):
    if port is None:
        return {"enabled": False}
    if type(port) is not int or not 0 < port <= 65535:
        raise ValueError("Invalid local relay status port.")
    try:
        request = Request(f"http://127.0.0.1:{port}/status", method="GET")
        with build_opener(NoRedirect()).open(request, timeout=2) as response:
            content = response.read(32769)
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
        events = data.get("events")
        if not isinstance(events, list) or len(events) > 20:
            raise ValueError("Invalid relay deliveries.")
        clean = []
        for event in events:
            if not isinstance(event, dict) or event.get("status") not in STATES:
                raise ValueError("Invalid delivery state.")
            for key in ("pull_number", "attempts"):
                value = event.get(key)
                minimum = 1 if key == "pull_number" else 0
                if type(value) is not int or not minimum <= value <= 2**53 - 1:
                    raise ValueError("Invalid delivery number.")
            run = event.get("run_id")
            error = event.get("error_code")
            if run is not None and (type(run) is not int or not 0 < run <= 2**53 - 1):
                raise ValueError("Invalid workflow run.")
            if error is not None and (
                not isinstance(error, str)
                or not re.fullmatch(
                    r"github_[1-5][0-9]{2}|network_error|invalid_response", error
                )
            ):
                raise ValueError("Invalid error code.")
            clean.append(
                {
                    key: event.get(key)
                    for key in (
                        "pull_number",
                        "status",
                        "attempts",
                        "run_id",
                        "error_code",
                    )
                }
            )
        return {
            "enabled": True,
            "running": data["running"],
            "counts": {state: counts[state] for state in STATES},
            "events": clean,
        }
    except (HTTPError, URLError, TimeoutError, OSError, ValueError):
        return {
            "enabled": True,
            "error": "Local relay status is unavailable or invalid.",
        }
