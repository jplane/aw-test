import importlib.util
import json
import os
import re
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gate = load("ci_release_gate", "scripts/ci_release_gate.py")
builder = load("build_release", "scripts/build_release.py")
publisher = load("publish_release", "scripts/publish_release.py")
registry = load("release_registry_tests", "src/factory/dashboard/release_registry.py")


class HostedBackendTests(unittest.TestCase):
    @unittest.skipUnless(
        os.getenv("AW_TEST_BACKEND_IMAGE"), "Requires a freshly built backend image"
    )
    def test_libpq_loads_system_certificate_authorities(self):
        subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--entrypoint",
                "python",
                os.environ["AW_TEST_BACKEND_IMAGE"],
                "-c",
                """
import ctypes
import psycopg
import psycopg_binary.pq

# Test libpq's bundled OpenSSL, not Python's separately configured SSL library.
crypto = ctypes.CDLL(psycopg_binary.pq.__file__)
crypto.X509_STORE_new.restype = ctypes.c_void_p
crypto.X509_STORE_set_default_paths.argtypes = [ctypes.c_void_p]
crypto.X509_STORE_get0_objects.argtypes = [ctypes.c_void_p]
crypto.X509_STORE_get0_objects.restype = ctypes.c_void_p
crypto.OPENSSL_sk_num.argtypes = [ctypes.c_void_p]
crypto.X509_STORE_free.argtypes = [ctypes.c_void_p]
store = crypto.X509_STORE_new()
assert store
try:
    assert crypto.X509_STORE_set_default_paths(store) == 1
    certificates = crypto.OPENSSL_sk_num(crypto.X509_STORE_get0_objects(store))
    assert certificates > 0, "libpq did not load any system certificate authorities"
finally:
    crypto.X509_STORE_free(store)
""",
            ],
            check=True,
            timeout=30,
        )


@unittest.skipUnless(
    os.getenv("AW_TEST_DASHBOARD_IMAGE"), "Requires a freshly built dashboard image"
)
class HostedDashboardTests(unittest.TestCase):
    def test_python_and_imports_work_as_non_root_user(self):
        subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--entrypoint",
                "python",
                os.environ["AW_TEST_DASHBOARD_IMAGE"],
                "-c",
                """
import os
import sys

assert os.geteuid() != 0, "Dashboard must run as a non-root user"
assert sys.version_info[:2] == (3, 13), sys.version
sys.path.insert(0, "/repo/src/factory/dashboard")
import uvicorn
import hosted

assert callable(uvicorn.run)
assert callable(hosted.create_app)
""",
            ],
            check=True,
            timeout=30,
        )

    def test_default_command_serves_liveness(self):
        container = subprocess.check_output(
            [
                "docker",
                "create",
                "--publish",
                "127.0.0.1::8765",
                os.environ["AW_TEST_DASHBOARD_IMAGE"],
            ],
            text=True,
            timeout=30,
        ).strip()
        try:
            subprocess.run(
                ["docker", "start", container],
                check=True,
                stdout=subprocess.DEVNULL,
                timeout=30,
            )
            address = subprocess.check_output(
                ["docker", "port", container, "8765/tcp"], text=True, timeout=10
            ).strip()
            self.assertRegex(address, r"^127\.0\.0\.1:[0-9]+$")
            for attempt in range(50):
                try:
                    with urlopen(
                        f"http://{address}/health/live", timeout=3
                    ) as response:
                        self.assertEqual(response.status, 200)
                        self.assertEqual(
                            json.loads(response.read(1024)), {"status": "ok"}
                        )
                    break
                except (URLError, OSError):
                    if attempt == 49:
                        raise
                    time.sleep(0.2)
        finally:
            subprocess.run(
                ["docker", "rm", "--force", container],
                check=True,
                stdout=subprocess.DEVNULL,
                timeout=30,
            )


class HostedFrontendTests(unittest.TestCase):
    @unittest.skipUnless(
        os.getenv("AW_TEST_FRONTEND_IMAGE"), "Requires a freshly built frontend image"
    )
    def test_nginx_public_configuration_popup_and_cache_contract(self):
        public = {
            "VITE_API_URL": "https://api.example",
            "VITE_AUTH_MODE": "entra",
            "VITE_ENTRA_TENANT_ID": "tenant",
            "VITE_ENTRA_SPA_CLIENT_ID": "spa",
            "VITE_ENTRA_API_SCOPE": 'api://example/access_as_user"quoted',
        }
        arguments = [
            "docker",
            "run",
            "--detach",
            "--publish",
            "127.0.0.1::8080",
            "--env",
            "NOT_PUBLIC=must-not-be-exported",
        ]
        for key, value in public.items():
            arguments.extend(["--env", f"{key}={value}"])
        container = subprocess.check_output(
            [*arguments, os.environ["AW_TEST_FRONTEND_IMAGE"]], text=True, timeout=30
        ).strip()
        try:
            address = subprocess.check_output(
                ["docker", "port", container, "8080/tcp"], text=True, timeout=10
            ).strip()
            self.assertRegex(address, r"^127\.0\.0\.1:[0-9]+$")

            def read(path):
                with urlopen("http://" + address + path, timeout=3) as response:
                    self.assertEqual(response.status, 200)
                    self.assertEqual(
                        response.headers["X-Content-Type-Options"], "nosniff"
                    )
                    self.assertEqual(response.headers["Referrer-Policy"], "same-origin")
                    return response.headers, response.read(1_048_576)

            for attempt in range(50):
                try:
                    headers, html = read("/")
                    break
                except (URLError, OSError):
                    if attempt == 49:
                        raise
                    time.sleep(0.2)
            self.assertEqual(headers["Cache-Control"], "no-cache")
            headers, body = read("/runtime-config.js")
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertEqual(
                json.loads(
                    body.decode()
                    .removeprefix("window.__APP_CONFIG__ = ")
                    .removesuffix(";\n")
                ),
                public,
            )
            headers, _ = read("/auth-popup.html")
            self.assertEqual(headers["Cache-Control"], "no-store")
            headers, _ = read("/projects")
            self.assertEqual(headers["Cache-Control"], "no-cache")
            asset = re.search(rb'src="(/assets/[^"]+\.js)"', html)
            self.assertIsNotNone(asset)
            headers, _ = read(asset[1].decode())
            self.assertIn("immutable", headers["Cache-Control"])
        finally:
            subprocess.run(
                ["docker", "rm", "--force", container],
                check=True,
                stdout=subprocess.DEVNULL,
                timeout=30,
            )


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
            set(re.findall(r'"([^"]+)"', names.group(1))), set(registry.IMAGE_NAMES)
        )
        self.assertEqual(set(builder.DOCKERFILES), set(registry.REQUIRED_IMAGE_NAMES))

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


class ReleasePublishTests(unittest.TestCase):
    def test_readback_retries_not_found_and_mismatched_digest(self):
        digest = "sha256:" + "a" * 64
        current = [0]
        run = Mock(
            side_effect=[
                subprocess.CalledProcessError(
                    1, ["oras", "resolve"], stderr="not found"
                ),
                Mock(stdout="sha256:" + "b" * 64),
                Mock(stdout=digest + "\n"),
            ]
        )

        def sleep(seconds):
            current[0] += seconds

        publisher.wait_for_manifest(
            "ghcr.io/jplane/aw-test-release:tag",
            digest,
            run=run,
            clock=lambda: current[0],
            sleep=sleep,
            timeout=30,
        )
        self.assertEqual(run.call_count, 3)
        self.assertEqual(current[0], 20)

    def test_readback_timeout_fails_closed(self):
        current = [0]

        def sleep(seconds):
            current[0] += seconds

        run = Mock(return_value=Mock(stdout="sha256:" + "b" * 64))
        with self.assertRaisesRegex(TimeoutError, "different or invalid"):
            publisher.wait_for_manifest(
                "ghcr.io/jplane/aw-test-release:tag",
                "sha256:" + "a" * 64,
                run=run,
                clock=lambda: current[0],
                sleep=sleep,
                timeout=20,
            )
        self.assertEqual(run.call_count, 2)

    def test_push_digest_is_verified_before_writing_summary(self):
        digest = "sha256:" + "a" * 64
        with tempfile.TemporaryDirectory() as directory:
            summary = Path(directory) / "summary"
            with (
                patch.dict(
                    os.environ,
                    {
                        "RELEASE_SHA": "b" * 40,
                        "GITHUB_STEP_SUMMARY": str(summary),
                        "GITHUB_RUN_ID": "123",
                        "GITHUB_RUN_ATTEMPT": "2",
                    },
                ),
                patch.object(
                    publisher, "Path", side_effect=lambda value: Path(directory) / value
                ),
                patch.object(
                    publisher.subprocess,
                    "run",
                    side_effect=[
                        Mock(stdout=json.dumps({"digest": digest})),
                        Mock(stdout=digest + "\n"),
                    ],
                ) as run,
            ):
                publisher.main()
            self.assertIn(
                f"ghcr.io/jplane/aw-test-release@{digest}", summary.read_text()
            )
            self.assertEqual(run.call_count, 2)
            self.assertEqual(
                json.loads((Path(directory) / "release-receipt.json").read_text()),
                {
                    "schema": 1,
                    "source_sha": "b" * 40,
                    "manifest_digest": digest,
                    "publication_run_id": 123,
                    "publication_run_attempt": 2,
                },
            )
            self.assertEqual(
                run.call_args_list[1].args[0],
                ["oras", "resolve", f"ghcr.io/jplane/aw-test-release:{'b' * 40}"],
            )

    def test_unverified_manifest_does_not_write_summary(self):
        digest = "sha256:" + "a" * 64
        with tempfile.TemporaryDirectory() as directory:
            summary = Path(directory) / "summary"
            with (
                patch.dict(
                    os.environ,
                    {"RELEASE_SHA": "b" * 40, "GITHUB_STEP_SUMMARY": str(summary)},
                ),
                patch.object(
                    publisher.subprocess,
                    "run",
                    return_value=Mock(stdout=json.dumps({"digest": digest})),
                ),
                patch.object(
                    publisher,
                    "wait_for_manifest",
                    side_effect=TimeoutError("unverified"),
                ),
            ):
                with self.assertRaisesRegex(TimeoutError, "unverified"):
                    publisher.main()
            self.assertFalse(summary.exists())

    def test_invalid_push_digest_is_not_published_as_success(self):
        with tempfile.TemporaryDirectory() as directory:
            summary = Path(directory) / "summary"
            with (
                patch.dict(
                    os.environ,
                    {"RELEASE_SHA": "b" * 40, "GITHUB_STEP_SUMMARY": str(summary)},
                ),
                patch.object(
                    publisher.subprocess,
                    "run",
                    return_value=Mock(stdout=json.dumps({"digest": "invalid"})),
                ) as run,
            ):
                with self.assertRaisesRegex(ValueError, "invalid release digest"):
                    publisher.main()
            self.assertFalse(summary.exists())
            self.assertEqual(run.call_count, 1)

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
