"""Give the coding worker early feedback; Safe Outputs enforces the final patch."""

import json
import os
import re
import subprocess
import sys
from pathlib import PurePosixPath


def git(*args):
    return subprocess.check_output(["git", *args])


def blocked_paths(lock, paths):
    key = "GH_AW_SAFE_OUTPUTS_HANDLER_CONFIG:"
    (config,) = [
        line.strip().removeprefix(key).strip()
        for line in lock.splitlines()
        if line.strip().startswith(key)
    ]
    policy = json.loads(json.loads(config))["create_pull_request"]

    # GH-AW's ** spans separators (including in **.tsx); * does not.
    def patterns(values):
        return [
            re.compile(
                re.escape(pattern).replace(r"\*\*", ".*").replace(r"\*", "[^/]*")
            )
            for pattern in values
        ]

    allowed = patterns(policy["allowed_files"])
    exceptions = patterns(policy.get("protected_files_path_exclude", []))
    protected = policy["protected_files"]
    for path in paths:
        is_protected = path in protected or PurePosixPath(path).name in protected
        exempt = any(pattern.fullmatch(path) for pattern in exceptions)
        if (is_protected and not exempt) or not any(
            pattern.fullmatch(path) for pattern in allowed
        ):
            yield path


def main():
    base = "origin/main"
    # Use the publisher's policy from the baseline, not the edited worktree.
    lock = git("show", f"{base}:.github/workflows/factory-coding-worker.lock.yml")
    # Include both sides of moves, staged changes, working edits and new files.
    diff = ("diff", "--name-only", "--no-renames", "-z")
    changes = git(*diff, "--cached", base, "--") + git(*diff, "--")
    changes += git("ls-files", "--others", "--exclude-standard", "-z")
    paths = {os.fsdecode(raw) for raw in changes.split(b"\0") if raw}
    blocked = sorted(blocked_paths(lock.decode(), paths))
    for path in blocked:
        print(f"Outside coding worker scope: {path!r}", file=sys.stderr)
    return 1 if blocked else 0


if __name__ == "__main__":
    sys.exit(main())
