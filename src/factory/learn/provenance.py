"""Verify that application evidence names the active backend source."""

import re


def backend_source(observation):
    try:
        app = observation["components"]["app"]
        revisions = app["revisions"]
        matches = [
            item
            for item in revisions
            if item["application"].endswith("-backend") and item["ready"] is True
        ]
        if (
            observation["enabled"] is not True
            or app["state"] != "ready"
            or len(matches) != 1
            or not re.fullmatch(r"[a-f0-9]{40}", matches[0]["source_sha"])
        ):
            raise ValueError("Active backend provenance is unavailable")
        return matches[0]["source_sha"]
    except (AttributeError, KeyError, TypeError):
        raise ValueError("Active backend provenance is unavailable") from None
