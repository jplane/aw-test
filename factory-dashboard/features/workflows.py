"""Presentation data for dashboard workflows."""


def enrich_snapshot(snapshot, lookup):
    workflows = snapshot["workflows"].get("data")
    if workflows is None:
        return
    for workflow in workflows.get("workflows", []):
        workflow["trigger"] = lookup(workflow.get("path") or "")
