"""Load complete Learn issue history using fixed GitHub endpoints."""

from findings import issue_fingerprint
from history import BOT, project_issue


def load_history(github, identifier, verify_fix):
    issues = github._pages("issues?state=all&labels=learn", None)
    matches = []
    for issue in issues:
        if not isinstance(issue, dict) or issue.get("pull_request"):
            continue
        if (issue.get("user") or {}).get("login") != BOT:
            raise ValueError("Unexpected Learn issue author")
        if issue_fingerprint(issue.get("body")) != identifier:
            continue
        number = issue.get("number")
        if type(number) is not int or number < 1:
            raise ValueError("Invalid Learn issue")
        comments = github._pages(f"issues/{number}/comments", None)
        fixed = bool(verify_fix(issue)) if issue.get("state") == "closed" else False
        matches.append(project_issue(issue, comments, fix_verified=fixed))
    return matches
