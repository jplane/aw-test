import importlib.util
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gate = load("ci_release_gate", "scripts/ci_release_gate.py")
builder = load("build_release", "scripts/build_release.py")
registry = load("release_registry_tests", "src/factory/dashboard/release_registry.py")


def run(sha, **changes):
    return {
        "id": 10,
        "head_sha": sha,
        "head_branch": "main",
        "event": "push",
        "status": "completed",
        "conclusion": "success",
        "created_at": "2026-01-01T00:00:00Z",
        **changes,
    }


class CIGateTests(unittest.TestCase):
    def test_requires_all_three_exact_main_push_successes(self):
        sha = "a" * 40
        responses = {
            name: {"total_count": 1, "workflow_runs": [run(sha)]}
            for name in gate.WORKFLOWS
        }

        def get(name, _sha):
            return responses[name]

        self.assertEqual(gate.ci_ready(sha, get), [])
        responses["frontend-ci.yml"]["workflow_runs"][0]["head_sha"] = "b" * 40
        self.assertEqual(gate.ci_ready(sha, get), ["frontend-ci.yml"])
        responses["frontend-ci.yml"]["workflow_runs"] = [
            run(sha, head_branch="feature")
        ]
        self.assertEqual(gate.ci_ready(sha, get), ["frontend-ci.yml"])
        responses["frontend-ci.yml"]["workflow_runs"] = [run(sha, event="pull_request")]
        self.assertEqual(gate.ci_ready(sha, get), ["frontend-ci.yml"])

    def test_newest_run_must_succeed_and_truncation_fails_closed(self):
        sha = "a" * 40
        runs = [
            run(sha),
            run(sha, id=11, conclusion="failure", created_at="2026-01-02T00:00:00Z"),
        ]
        self.assertEqual(
            gate.ci_ready(sha, lambda *_: {"total_count": 2, "workflow_runs": runs}),
            list(gate.WORKFLOWS),
        )
        with self.assertRaisesRegex(ValueError, "exceeds"):
            gate.ci_ready(sha, lambda *_: {"total_count": 3, "workflow_runs": runs})


class ReleaseBuildTests(unittest.TestCase):
    def test_release_names_match_the_dashboard_contract(self):
        source = (ROOT / "src/factory/dashboard/app.js").read_text()
        names = re.search(
            r"const publicationImages = Object.freeze\(\[(.*?)\]\);",
            source,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(names)
        self.assertEqual(
            set(re.findall(r'"([^"]+)"', names.group(1))), set(builder.DOCKERFILES)
        )
        self.assertEqual(set(builder.DOCKERFILES), set(registry.IMAGE_NAMES))

    def test_build_manifest_contains_exact_pushed_digests(self):
        sha = "a" * 40

        def fake_build(command, **_kwargs):
            Path(command[command.index("--metadata-file") + 1]).write_text(
                json.dumps({"containerimage.digest": "sha256:" + "b" * 64})
            )

        with tempfile.TemporaryDirectory() as directory:
            previous = os.getcwd()
            try:
                os.chdir(directory)
                with (
                    patch.dict(os.environ, {"GITHUB_SHA": sha}),
                    patch.object(builder.subprocess, "run", side_effect=fake_build),
                ):
                    builder.main()
                release = json.loads(Path("release.json").read_text())
                registry.validate_release(release, sha)
                self.assertEqual(set(release["images"]), set(builder.DOCKERFILES))
            finally:
                os.chdir(previous)

    def test_invalid_build_digest_never_writes_release(self):
        def fake_build(command, **_kwargs):
            Path(command[command.index("--metadata-file") + 1]).write_text(
                json.dumps({"containerimage.digest": "not-a-digest"})
            )

        with tempfile.TemporaryDirectory() as directory:
            previous = os.getcwd()
            try:
                os.chdir(directory)
                with (
                    patch.dict(os.environ, {"GITHUB_SHA": "a" * 40}),
                    patch.object(builder.subprocess, "run", side_effect=fake_build),
                ):
                    with self.assertRaisesRegex(ValueError, "digest"):
                        builder.main()
                self.assertFalse(Path("release.json").exists())
            finally:
                os.chdir(previous)
