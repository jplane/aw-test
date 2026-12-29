import importlib.util
import io
import json
import time
import unittest
import warnings
import zipfile
import zlib
from datetime import UTC, datetime, timedelta
from http.client import IncompleteRead
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

import hosted
import http_reads
from fastapi.testclient import TestClient

spec = importlib.util.spec_from_file_location(
    "dashboard_jobs", Path(__file__).with_name("server.py")
)
dashboard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dashboard)

WORKFLOWS = {
    "workflows": [{"id": 2, "path": ".github/workflows/factory-coding-worker.lock.yml"}]
}


def corrupt_usage_archive():
    archive = io.BytesIO()
    name = "agent/token_usage.jsonl"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr(name, json.dumps({"aic": 1}))
    with zipfile.ZipFile(archive) as bundle:
        info = bundle.getinfo(name)
        offset = info.header_offset + 30 + len(name.encode()) + len(info.extra)
    content = bytearray(archive.getvalue())
    content[offset] = 0x06
    return bytes(content)


class FakeGitHub:
    def __init__(self):
        self.paths = []

    def get(self, path, *, deadline=None):
        self.paths.append(path)
        if path.startswith("/actions/runs/3/"):
            return {"data": None, "error": "Unavailable"}
        return {
            "data": {
                "jobs": [
                    {
                        "id": 27,
                        "name": "agent",
                        "status": "in_progress",
                        "conclusion": None,
                        "started_at": "2026-01-01T00:00:00Z",
                        "completed_at": None,
                        "steps": [{"name": "private log"}],
                        "html_url": "https://example.invalid",
                    }
                ]
            },
            "checked_at": "2026-01-01T00:00:00Z",
            "truncated": True,
        }


class WorkerJobsTests(unittest.TestCase):
    def test_https_handshake_uses_remaining_deadline_after_tcp_connect(self):
        for elapsed in (4, 5):
            with self.subTest(elapsed=elapsed):
                clock = [0]
                sock = MagicMock()
                connection = http_reads.DeadlineHTTPSConnection(
                    "example.invalid", deadline=5
                )
                connection._context = MagicMock()

                def connect(instance):
                    instance.sock = sock
                    clock[0] = elapsed

                with (
                    patch.object(http_reads.HTTPConnection, "connect", connect),
                    patch.object(
                        http_reads.time, "monotonic", side_effect=lambda: clock[0]
                    ),
                ):
                    if elapsed == 5:
                        with self.assertRaises(TimeoutError):
                            connection.connect()
                        connection._context.wrap_socket.assert_not_called()
                        sock.close.assert_called_once()
                    else:
                        connection.connect()
                        sock.settimeout.assert_called_once_with(1)
                        connection._context.wrap_socket.assert_called_once_with(
                            sock, server_hostname="example.invalid"
                        )

    def test_usage_archive_is_parsed_and_aggregated_safely(self):
        archive = io.BytesIO()
        usage = {
            "aic": 2.5,
            "input_tokens": 1200,
            "output_tokens": 300,
            "cache_read_tokens": 900,
            "cache_write_tokens": 100,
        }
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("agent_usage.json", json.dumps(usage))
        parsed = dashboard._parse_usage_archive(archive.getvalue())
        self.assertEqual(parsed["aic"], 2.5)
        self.assertEqual(parsed["input_tokens"], 1200)
        self.assertEqual(parsed["output_tokens"], 300)

    def test_usage_archive_reads_ai_credits_and_prefers_canonical_records(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr(
                "usage/agent/agent_usage.json",
                json.dumps({"aic": 9.0, "input_tokens": 9000}),
            )
            bundle.writestr(
                "usage/agent/token_usage.jsonl",
                "\n".join(
                    [
                        json.dumps(
                            {
                                "ai_credits": 2.5,
                                "input_tokens": 1200,
                                "output_tokens": 300,
                            }
                        ),
                        json.dumps(
                            {
                                "ai_credits": "1.5",
                                "input_tokens": "800",
                                "output_tokens": "200",
                            }
                        ),
                    ]
                ),
            )
        parsed = dashboard._parse_usage_archive(archive.getvalue())
        self.assertEqual(parsed["aic"], 4.0)
        self.assertEqual(parsed["input_tokens"], 2000)
        self.assertEqual(parsed["output_tokens"], 500)
        self.assertFalse(parsed["_complete"]["aic"])

    def test_usage_archive_rejects_nonfinite_and_preserves_unknown_counters(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr(
                "usage/agent/token_usage.jsonl",
                json.dumps(
                    {
                        "ai_credits": "Infinity",
                        "input_tokens": "NaN",
                        "output_tokens": 300,
                    }
                ),
            )
        parsed = dashboard._parse_usage_archive(archive.getvalue())
        self.assertIsNone(parsed["aic"])
        self.assertIsNone(parsed["input_tokens"])
        self.assertEqual(parsed["output_tokens"], 300)

    def test_usage_archive_rejects_oversized_integer_parse_errors(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr(
                "agent/token_usage.jsonl", '{"input_tokens":' + "9" * 10000 + "}"
            )
        self.assertIsNone(dashboard._parse_usage_archive(archive.getvalue()))
        with patch.object(
            dashboard.json, "loads", side_effect=ValueError("integer too large")
        ):
            self.assertIsNone(dashboard._parse_usage_archive(archive.getvalue()))

    def test_usage_archive_handles_overflow_and_invalid_records_as_incomplete(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr(
                "agent/token_usage.jsonl",
                "\n".join(
                    [
                        json.dumps({"aic": 1, "output_tokens": 2}),
                        json.dumps({"aic": 10**400}),
                    ]
                ),
            )
        parsed = dashboard._parse_usage_archive(archive.getvalue())
        self.assertEqual(parsed["aic"], 1)
        self.assertFalse(any(parsed["_complete"].values()))
        self.assertIsNone(dashboard._usage_number(10**400))

    def test_usage_archive_uses_detection_fallback_and_deduplicates_agent_summary(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("usage/agent_usage.json", json.dumps({"aic": 2}))
            bundle.writestr("usage/agent_usage.jsonl", json.dumps({"aic": 2}))
            bundle.writestr("usage/detection/token_usage.jsonl", "")
            bundle.writestr("usage/detection_usage.jsonl", json.dumps({"aic": 3}))
        parsed = dashboard._parse_usage_archive(archive.getvalue())
        self.assertEqual(parsed["aic"], 5)

    def test_usage_archive_keeps_nonempty_detection_canonical_precedence(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("detection/token_usage.jsonl", json.dumps({"aic": 3}))
            bundle.writestr("detection_usage.jsonl", json.dumps({"aic": 5}))
        parsed = dashboard._parse_usage_archive(archive.getvalue())
        self.assertEqual(parsed["aic"], 3)
        self.assertFalse(parsed["_complete"]["aic"])

    def test_usage_archive_compares_fallback_and_canonical_credits_with_rounding(self):
        for summary, expected in ((1.235, True), (1.24, False)):
            with self.subTest(summary=summary):
                archive = io.BytesIO()
                with zipfile.ZipFile(archive, "w") as bundle:
                    bundle.writestr(
                        "agent/token_usage.jsonl",
                        json.dumps({"ai_credits_this_response": 1.23456}),
                    )
                    bundle.writestr(
                        "agent_usage.json", json.dumps({"ai_credits": summary})
                    )
                parsed = dashboard._parse_usage_archive(archive.getvalue())
                self.assertEqual(parsed["_complete"]["aic"], expected)

    def test_usage_archive_marks_conflicting_agent_summary_files_incomplete(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("agent_usage.json", json.dumps({"aic": 1}))
            bundle.writestr("agent_usage.jsonl", json.dumps({"aic": 2}))
        parsed = dashboard._parse_usage_archive(archive.getvalue())
        self.assertEqual(parsed["aic"], 1)
        self.assertFalse(parsed["_complete"]["aic"])

    def test_missing_or_empty_agent_usage_does_not_make_other_usage_complete(self):
        usage = {
            "aic": 1,
            "input_tokens": 2,
            "output_tokens": 3,
            "cache_read_tokens": 4,
            "cache_write_tokens": 5,
        }
        for agent in (None, "", " \n"):
            with self.subTest(agent=agent):
                archive = io.BytesIO()
                with zipfile.ZipFile(archive, "w") as bundle:
                    if agent is not None:
                        bundle.writestr("agent/token_usage.jsonl", agent)
                    bundle.writestr("detection_usage.jsonl", json.dumps(usage))
                parsed = dashboard._parse_usage_archive(archive.getvalue())
                self.assertEqual(parsed["aic"], 1)
                self.assertFalse(any(parsed["_complete"].values()))

    def test_usage_archive_deduplicates_canonical_requests_per_producer_and_event(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr(
                "agent/token_usage.jsonl",
                "\n".join(
                    json.dumps(record)
                    for record in [
                        {"request_id": " id-1 ", "aic": 1},
                        {"request_id": "id-1", "event": "token_usage", "aic": 1},
                        {"request_id": "id-1", "event": "other", "aic": 2},
                        {"aic": 3},
                        {"aic": 3},
                    ]
                ),
            )
            bundle.writestr(
                "detection/token_usage.jsonl",
                json.dumps({"request_id": "id-1", "aic": 4}),
            )
        self.assertEqual(dashboard._parse_usage_archive(archive.getvalue())["aic"], 13)

    def test_usage_archive_rejects_conflicting_canonical_request_records(self):
        for records in (
            ({"aic": 1}, {"aic": 2}),
            ({"aic": 1}, {"aic": 1, "input_tokens": 10}),
            ({"aic": 1}, {"aic": "invalid"}),
            ({"aic": "invalid"}, {"aic": 1}),
            (
                {"aic": 1, "ai_credits_total": 1},
                {"aic": 1, "ai_credits_total": 2},
            ),
        ):
            with self.subTest(records=records):
                archive = io.BytesIO()
                with zipfile.ZipFile(archive, "w") as bundle:
                    bundle.writestr(
                        "agent/token_usage.jsonl",
                        "\n".join(
                            json.dumps({"request_id": "id-1", **record})
                            for record in records
                        ),
                    )
                self.assertIsNone(dashboard._parse_usage_archive(archive.getvalue()))

    def test_usage_archive_checks_cumulative_credits_in_timestamp_order(self):
        for first_total, last_total, complete in (
            (1, 3, True),
            (1, 2, False),
            (5, 3, False),
        ):
            with self.subTest(first_total=first_total, last_total=last_total):
                archive = io.BytesIO()
                with zipfile.ZipFile(archive, "w") as bundle:
                    bundle.writestr(
                        "agent/token_usage.jsonl",
                        "\n".join(
                            json.dumps(record)
                            for record in (
                                {
                                    "timestamp": "2026-01-02T00:00:00Z",
                                    "ai_credits_this_response": 2,
                                    "ai_credits_total": last_total,
                                },
                                {
                                    "timestamp": "2026-01-01T00:00:00Z",
                                    "ai_credits_this_response": 1,
                                    "ai_credits_total": first_total,
                                },
                            )
                        ),
                    )
                parsed = dashboard._parse_usage_archive(archive.getvalue())
                self.assertEqual(parsed["aic"], 3)
                self.assertEqual(parsed["_complete"]["aic"], complete)

    def test_usage_archive_rejects_cross_producer_paths(self):
        for name in (
            "agent/detection/evals/token_usage.jsonl",
            "usage/detection/agent/token_usage.jsonl",
            "evals\\agent\\token_usage.jsonl",
        ):
            with self.subTest(name=name):
                archive = io.BytesIO()
                with zipfile.ZipFile(archive, "w") as bundle:
                    bundle.writestr(
                        name,
                        json.dumps(
                            {
                                "aic": 1,
                                "input_tokens": 2,
                                "output_tokens": 3,
                                "cache_read_tokens": 4,
                                "cache_write_tokens": 5,
                            }
                        ),
                    )
                self.assertIsNone(dashboard._parse_usage_archive(archive.getvalue()))

    def test_usage_archive_marks_missing_or_empty_optional_producers_partial(self):
        usage = json.dumps(
            {
                "aic": 1,
                "input_tokens": 2,
                "output_tokens": 3,
                "cache_read_tokens": 4,
                "cache_write_tokens": 5,
            }
        )
        for detection, evals, partial in (
            (usage, usage, False),
            (None, usage, True),
            ("", usage, True),
            (usage, None, True),
            (usage, " \n", True),
        ):
            with self.subTest(detection=detection, evals=evals):
                archive = io.BytesIO()
                with zipfile.ZipFile(archive, "w") as bundle:
                    bundle.writestr("agent_usage.json", usage)
                    if detection is not None:
                        bundle.writestr("detection/token_usage.jsonl", detection)
                    if evals is not None:
                        bundle.writestr("evals/token_usage.jsonl", evals)
                parsed = dashboard._parse_usage_archive(archive.getvalue())
                self.assertEqual(parsed["_incomplete"], partial)
                self.assertTrue(all(parsed["_complete"].values()))

    def test_usage_archive_rejects_duplicate_and_ambiguous_usage_files(self):
        for names in (
            ("agent/token_usage.jsonl", "agent/token_usage.jsonl"),
            ("agent/token_usage.jsonl", "./agent/token_usage.jsonl"),
            ("agent/token_usage.jsonl", "usage/agent/token_usage.jsonl"),
            ("agent_usage.json", "usage/agent_usage.json"),
        ):
            with self.subTest(names=names):
                archive = io.BytesIO()
                with warnings.catch_warnings(), zipfile.ZipFile(archive, "w") as bundle:
                    warnings.simplefilter("ignore", UserWarning)
                    for name in names:
                        bundle.writestr(name, json.dumps({"aic": 1}))
                self.assertIsNone(dashboard._parse_usage_archive(archive.getvalue()))

    def test_usage_archive_rejects_more_than_100_json_entries(self):
        for extra_entries in (99, 100):
            with self.subTest(extra_entries=extra_entries):
                archive = io.BytesIO()
                with zipfile.ZipFile(archive, "w") as bundle:
                    bundle.writestr("agent_usage.json", json.dumps({"aic": 1}))
                    for index in range(extra_entries):
                        bundle.writestr(f"metadata/{index}.json", "{}")
                parsed = dashboard._parse_usage_archive(archive.getvalue())
                if extra_entries == 99:
                    self.assertEqual(parsed["aic"], 1)
                else:
                    self.assertIsNone(parsed)

    def test_empty_authoritative_agent_log_does_not_claim_complete_fallback(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("agent/token_usage.jsonl", "")
            bundle.writestr("agent_usage.json", json.dumps({"aic": 5}))
            bundle.writestr("detection_usage.jsonl", json.dumps({"aic": 1}))
        parsed = dashboard._parse_usage_archive(archive.getvalue())
        self.assertFalse(parsed["_complete"]["aic"])

    def test_usage_archive_reads_per_response_credits_and_producer_fallbacks(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr(
                "usage/agent/agent_usage.json",
                json.dumps({"aic": 3.0, "input_tokens": 1000}),
            )
            bundle.writestr(
                "usage/detection/token_usage.jsonl",
                json.dumps(
                    {
                        "ai_credits_this_response": 1.25,
                        "input_tokens": 250,
                        "output_tokens": 50,
                    }
                ),
            )
        parsed = dashboard._parse_usage_archive(archive.getvalue())
        self.assertEqual(parsed["aic"], 4.25)
        self.assertEqual(parsed["input_tokens"], 1250)
        self.assertEqual(parsed["output_tokens"], 50)

    def test_usage_archive_marks_missing_counters_incomplete(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr(
                "usage/agent/token_usage.jsonl",
                json.dumps({"ai_credits": 1.0}),
            )
        parsed = dashboard._parse_usage_archive(archive.getvalue())
        self.assertEqual(parsed["aic"], 1.0)
        self.assertFalse(parsed["_complete"]["input_tokens"])

    def test_usage_archive_enforces_expanded_entry_budget(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr(
                "usage/agent/token_usage.jsonl",
                "x" * (600 * 1024),
            )
        self.assertIsNone(dashboard._parse_usage_archive(archive.getvalue()))

    def test_usage_archive_rejects_corrupt_deflate_data(self):
        archive = corrupt_usage_archive()
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            with self.assertRaises(zlib.error):
                bundle.read("agent/token_usage.jsonl")
        self.assertIsNone(dashboard._parse_usage_archive(archive))

    def test_usage_projection_marks_missing_artifacts_incomplete(self):
        class UsageGitHub(FakeGitHub):
            def download_artifact(self, archive_url, *, deadline=None):
                return {"data": None, "error": "Unavailable"}

        github = UsageGitHub()
        runs = {
            "workflow_runs": [
                {
                    "id": 5,
                    "workflow_id": 2,
                    "run_attempt": 1,
                    "status": "completed",
                    "created_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
                }
            ]
        }
        result = dashboard.gh_aw_usage(github, WORKFLOWS, runs)
        self.assertFalse(result["available"])
        self.assertTrue(result["incomplete"])
        self.assertIn("Usage", result["error"] or "")

    def test_usage_projection_suppresses_spend_for_conflicting_or_missing_agent_usage(
        self,
    ):
        complete_record = {
            "aic": 1,
            "input_tokens": 2,
            "output_tokens": 3,
            "cache_read_tokens": 4,
            "cache_write_tokens": 5,
        }
        runs = {
            "workflow_runs": [
                {
                    "id": 5,
                    "workflow_id": 2,
                    "run_attempt": 1,
                    "status": "completed",
                    "created_at": datetime.now(UTC).isoformat(),
                }
            ]
        }
        for case in (
            "missing agent",
            "conflicting summary",
            "conflicting cumulative",
            "conflicting intermediate cumulative",
        ):
            with self.subTest(case=case):
                archive = io.BytesIO()
                with zipfile.ZipFile(archive, "w") as bundle:
                    bundle.writestr(
                        "detection_usage.jsonl", json.dumps(complete_record)
                    )
                    if case == "conflicting summary":
                        bundle.writestr(
                            "agent/token_usage.jsonl", json.dumps(complete_record)
                        )
                        bundle.writestr("agent_usage.json", json.dumps({"aic": 2}))
                    elif case == "conflicting cumulative":
                        bundle.writestr(
                            "agent/token_usage.jsonl",
                            json.dumps({**complete_record, "ai_credits_total": 2}),
                        )
                    elif case == "conflicting intermediate cumulative":
                        bundle.writestr(
                            "agent/token_usage.jsonl",
                            "\n".join(
                                json.dumps(
                                    {
                                        **complete_record,
                                        "aic": amount,
                                        "ai_credits_total": total,
                                    }
                                )
                                for amount, total in ((1, 5), (2, 3))
                            ),
                        )

                class UsageGitHub:
                    def get(self, path, *, deadline=None):
                        return {
                            "data": {
                                "artifacts": [
                                    {"name": "usage", "archive_download_url": "url"}
                                ]
                            }
                        }

                    def download_artifact(self, archive_url, *, deadline=None):
                        return {"data": archive.getvalue()}

                result = dashboard.gh_aw_usage(UsageGitHub(), WORKFLOWS, runs)
                self.assertTrue(result["available"])
                self.assertTrue(result["incomplete"])
                self.assertIsNone(result["aic"])
                self.assertIsNone(result["runs"][0]["aic"])
                self.assertIsNone(result["by_workflow"][0]["aic"])

    def test_usage_projection_handles_failed_and_truncated_workflow_mappings(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr(
                "agent_usage.json",
                json.dumps(
                    {
                        "aic": 1,
                        "input_tokens": 2,
                        "output_tokens": 3,
                        "cache_read_tokens": 4,
                        "cache_write_tokens": 5,
                    }
                ),
            )

        class UsageGitHub:
            def get(self, path, *, deadline):
                return {
                    "data": {
                        "artifacts": [{"name": "usage", "archive_download_url": "url"}]
                    }
                }

            def download_artifact(self, url, *, deadline):
                return {"data": archive.getvalue()}

        github = UsageGitHub()
        runs = {
            "data": {
                "workflow_runs": [
                    {
                        "id": 1,
                        "workflow_id": 2,
                        "run_attempt": 1,
                        "created_at": datetime.now(UTC).isoformat(),
                    }
                ]
            }
        }
        missing_producers = dashboard.gh_aw_usage(github, {"data": WORKFLOWS}, runs)
        self.assertTrue(missing_producers["incomplete"])
        self.assertEqual(missing_producers["aic"], 1)
        self.assertTrue(missing_producers["runs"][0]["incomplete"])
        failed = dashboard.gh_aw_usage(
            github, {"data": None, "error": "HTTP 403"}, runs
        )
        self.assertFalse(failed["available"])
        self.assertTrue(failed["incomplete"])
        self.assertIn("workflow mapping is unavailable", failed["error"])
        for metadata in ({"truncated": True}, {"error": "stale"}):
            with self.subTest(metadata=metadata):
                partial = dashboard.gh_aw_usage(
                    github, {"data": WORKFLOWS, **metadata}, runs
                )
                self.assertTrue(partial["available"])
                self.assertEqual(partial["aic"], 1)
                self.assertTrue(partial["incomplete"])
                if "error" in metadata:
                    self.assertEqual(
                        partial["error"], "Could not load agent usage data."
                    )
        missing = dashboard.gh_aw_usage(
            github, {"data": {"workflows": []}, "truncated": True}, runs
        )
        self.assertFalse(missing["available"])
        self.assertTrue(missing["incomplete"])
        self.assertIn("workflow mapping is incomplete", missing["error"])

    def test_usage_projection_marks_over_budget_archive_as_partial(self):
        complete_archive = io.BytesIO()
        truncated_archive = io.BytesIO()
        usage = json.dumps(
            {
                "aic": 1,
                "input_tokens": 2,
                "output_tokens": 3,
                "cache_read_tokens": 4,
                "cache_write_tokens": 5,
            }
        )
        for archive, extra_entries in ((complete_archive, 0), (truncated_archive, 100)):
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("agent_usage.json", usage)
                for index in range(extra_entries):
                    bundle.writestr(f"metadata/{index}.json", "{}")

        class UsageGitHub:
            def get(self, path, *, deadline):
                run_id = path.split("/")[3]
                return {
                    "data": {
                        "artifacts": [{"name": "usage", "archive_download_url": run_id}]
                    }
                }

            def download_artifact(self, url, *, deadline):
                return {
                    "data": (
                        complete_archive if url == "1" else truncated_archive
                    ).getvalue()
                }

        runs = {
            "workflow_runs": [
                {
                    "id": run_id,
                    "workflow_id": 2,
                    "run_attempt": 1,
                    "created_at": datetime.now(UTC).isoformat(),
                }
                for run_id in (1, 2)
            ]
        }
        result = dashboard.gh_aw_usage(UsageGitHub(), WORKFLOWS, runs)
        self.assertTrue(result["available"])
        self.assertTrue(result["incomplete"])
        self.assertEqual(result["aic"], 1)

    def test_usage_projection_excludes_ambiguous_attempts_and_keeps_totals_partial(
        self,
    ):
        now = datetime.now(UTC)
        recent = (now - timedelta(hours=1)).isoformat()
        old = (now - timedelta(days=2)).isoformat()
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr(
                "agent_usage.json",
                json.dumps(
                    {
                        "aic": 1,
                        "input_tokens": 2,
                        "output_tokens": 3,
                        "cache_read_tokens": 4,
                        "cache_write_tokens": 5,
                    }
                ),
            )

        class UsageGitHub:
            def __init__(self):
                self.paths = []

            def get(self, path, *, deadline):
                self.paths.append(path)
                return {
                    "data": {
                        "artifacts": [{"name": "usage", "archive_download_url": "url"}]
                    }
                }

            def download_artifact(self, url, *, deadline):
                return {"data": archive.getvalue()}

        github = UsageGitHub()
        runs = {
            "workflow_runs": [
                {"id": 1, "workflow_id": 2, "run_attempt": 1, "created_at": recent},
                {
                    "id": 2,
                    "workflow_id": 2,
                    "run_attempt": 2,
                    "created_at": old,
                    "run_started_at": recent,
                    "updated_at": recent,
                    "status": "completed",
                },
                {
                    "id": 3,
                    "workflow_id": 2,
                    "run_attempt": 2,
                    "created_at": old,
                    "run_started_at": old,
                    "updated_at": recent,
                    "status": "completed",
                },
                {"id": 4, "workflow_id": 2, "created_at": recent},
            ]
        }
        result = dashboard.gh_aw_usage(github, WORKFLOWS, runs)
        self.assertEqual(github.paths, ["/actions/runs/1/artifacts?per_page=100"])
        self.assertEqual(result["aic"], 1)
        self.assertEqual(
            [(run["run_id"], run["attempt"]) for run in result["runs"]], [(1, 1)]
        )
        self.assertTrue(result["incomplete"])

    def test_usage_projection_ignores_only_provably_old_completed_reruns(self):
        now = datetime.now(UTC)
        old = (now - timedelta(days=3)).isoformat()
        last_updated = (now - timedelta(days=2)).isoformat()
        run = {
            "id": 2,
            "workflow_id": 2,
            "run_attempt": 2,
            "created_at": old,
            "updated_at": last_updated,
            "status": "completed",
        }

        class UsageGitHub:
            def get(self, path, *, deadline):
                raise AssertionError("Rerun artifacts must not be fetched")

            def download_artifact(self, url, *, deadline):
                raise AssertionError("Rerun artifacts must not be downloaded")

        github = UsageGitHub()
        result = dashboard.gh_aw_usage(github, WORKFLOWS, {"workflow_runs": [run]})
        self.assertFalse(result["incomplete"])
        self.assertFalse(result["available"])
        run["status"] = "in_progress"
        result = dashboard.gh_aw_usage(github, WORKFLOWS, {"workflow_runs": [run]})
        self.assertTrue(result["incomplete"])
        run["status"] = "completed"
        run["run_started_at"] = "invalid"
        result = dashboard.gh_aw_usage(github, WORKFLOWS, {"workflow_runs": [run]})
        self.assertTrue(result["incomplete"])

    def test_usage_projection_rejects_multiple_same_name_artifacts(self):
        class UsageGitHub:
            def get(self, path, *, deadline):
                return {
                    "data": {
                        "artifacts": [
                            {"name": "usage", "archive_download_url": "old"},
                            {"name": "usage", "archive_download_url": "new"},
                        ]
                    }
                }

            def download_artifact(self, url, *, deadline):
                raise AssertionError("Ambiguous artifacts must not be downloaded")

        runs = {
            "workflow_runs": [
                {
                    "id": 1,
                    "workflow_id": 2,
                    "run_attempt": 1,
                    "created_at": datetime.now(UTC).isoformat(),
                }
            ]
        }
        result = dashboard.gh_aw_usage(UsageGitHub(), WORKFLOWS, runs)
        self.assertTrue(result["incomplete"])
        self.assertFalse(result["available"])

    def test_usage_completeness_is_independent_per_workflow_and_run_order(self):
        workflows = {
            "workflows": [
                {"id": 2, "name": "A", "path": "a.lock.yml"},
                {"id": 3, "name": "B", "path": "b.lock.yml"},
            ]
        }
        records = {
            1: {"aic": 1, "output_tokens": 10},
            2: {"aic": 2, "input_tokens": 200, "output_tokens": 20},
            3: {"aic": 3, "input_tokens": 300, "output_tokens": 30},
        }

        class UsageGitHub:
            def get(self, path, *, deadline=None):
                run_id = int(path.split("/")[3])
                return {
                    "data": {
                        "artifacts": [
                            {"name": "usage", "archive_download_url": str(run_id)}
                        ]
                    }
                }

            def download_artifact(self, archive_url, *, deadline=None):
                archive = io.BytesIO()
                with zipfile.ZipFile(archive, "w") as bundle:
                    bundle.writestr(
                        "agent_usage.json", json.dumps(records[int(archive_url)])
                    )
                return {"data": archive.getvalue()}

        for order in [(1, 2, 3), (3, 2, 1)]:
            with self.subTest(order=order):
                runs = {
                    "workflow_runs": [
                        {
                            "id": run_id,
                            "workflow_id": 3 if run_id == 3 else 2,
                            "run_attempt": 1,
                            "created_at": (
                                datetime.now(UTC) - timedelta(minutes=index)
                            ).isoformat(),
                        }
                        for index, run_id in enumerate(order)
                    ]
                }
                result = dashboard.gh_aw_usage(UsageGitHub(), workflows, runs)
                by_workflow = {
                    entry["workflow"]: entry for entry in result["by_workflow"]
                }
                self.assertIsNone(result["input_tokens"])
                self.assertIsNone(by_workflow["A"]["input_tokens"])
                self.assertEqual(by_workflow["B"]["input_tokens"], 300)
                self.assertEqual(by_workflow["A"]["output_tokens"], 30)
                self.assertEqual(by_workflow["B"]["output_tokens"], 30)
                self.assertTrue(result["incomplete"])

    def test_usage_deadline_is_shared_and_unfinished_runs_are_partial(self):
        clock = [0]
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr(
                "agent_usage.json",
                json.dumps(
                    {
                        "aic": 1,
                        "input_tokens": 2,
                        "output_tokens": 3,
                        "cache_read_tokens": 4,
                        "cache_write_tokens": 5,
                    }
                ),
            )

        class UsageGitHub:
            def get(self, path, *, deadline):
                self.deadlines.append(deadline)
                return {
                    "data": {
                        "artifacts": [{"name": "usage", "archive_download_url": "url"}]
                    }
                }

            def download_artifact(self, url, *, deadline):
                self.deadlines.append(deadline)
                clock[0] = deadline
                return {"data": archive.getvalue()}

            def __init__(self):
                self.deadlines = []

        github = UsageGitHub()
        runs = {
            "workflow_runs": [
                {
                    "id": run_id,
                    "workflow_id": 2,
                    "run_attempt": 1,
                    "created_at": datetime.now(UTC).isoformat(),
                }
                for run_id in (1, 2)
            ]
        }
        with patch.object(dashboard.time, "monotonic", side_effect=lambda: clock[0]):
            result = dashboard.gh_aw_usage(github, WORKFLOWS, runs)
        self.assertEqual(github.deadlines, [dashboard.USAGE_READ_SECONDS] * 2)
        self.assertEqual(result["aic"], 1)
        self.assertTrue(result["incomplete"])
        self.assertEqual(len(result["runs"]), 1)

    def test_snapshot_deadline_bounds_metadata_and_artifact_reads(self):
        github = dashboard.GitHub()
        github.deadline = 15
        for deadline, timeout in ((None, 3), (20, 3), (13, 1)):
            with (
                self.subTest(deadline=deadline),
                patch.object(dashboard.time, "monotonic", return_value=12),
                patch.object(dashboard, "build_opener") as build,
            ):
                opener = build.return_value
                github.opener = opener
                opener.open.side_effect = TimeoutError()
                github.get("/actions/runs/1/artifacts", deadline=deadline)
                github.download_artifact(
                    "https://api.github.com/artifact", deadline=deadline
                )
                self.assertEqual(
                    [call.kwargs["timeout"] for call in opener.open.call_args_list],
                    [timeout, timeout],
                )

    def test_artifact_redirect_uses_remaining_budget_without_forwarding_credentials(
        self,
    ):
        github = dashboard.GitHub("not-a-real-token")
        github.deadline = 8
        clock = [0]
        first = MagicMock()
        second = MagicMock()

        def redirect(*args, **kwargs):
            clock[0] = 2
            raise HTTPError(
                "https://api.github.com/artifact",
                302,
                "redirect",
                {"Location": "https://example.blob.core.windows.net/artifact"},
                None,
            )

        first.open.side_effect = redirect
        response = second.open.return_value.__enter__.return_value
        response.read1.side_effect = [b"archive", b""]
        with (
            patch.object(dashboard.time, "monotonic", side_effect=lambda: clock[0]),
            patch.object(dashboard, "build_opener", side_effect=[first, second]),
        ):
            result = github.download_artifact(
                "https://api.github.com/artifact", deadline=20
            )
        self.assertEqual(result["data"], b"archive")
        self.assertEqual(first.open.call_args.kwargs["timeout"], 8)
        self.assertEqual(second.open.call_args.kwargs["timeout"], 6)
        request = second.open.call_args.args[0]
        self.assertFalse(request.has_header("Authorization"))

    def test_artifact_listing_slow_body_cannot_exceed_absolute_deadline(self):
        github = dashboard.GitHub("not-a-real-token")
        clock = [0]
        opener = MagicMock()
        response = opener.open.return_value.__enter__.return_value

        def slow_chunk(size):
            clock[0] += 1
            return b" "

        response.read1.side_effect = slow_chunk
        with (
            patch.object(dashboard.time, "monotonic", side_effect=lambda: clock[0]),
            patch.object(dashboard, "build_opener", return_value=opener),
        ):
            result = github.get("/actions/runs/1/artifacts", deadline=3)
        self.assertIsNone(result["data"])
        self.assertIn("error", result)
        self.assertEqual(response.read1.call_count, 3)

    def test_artifact_listing_protocol_errors_are_reported_without_caching(self):
        for deadline in (None, time.monotonic() + 60):
            with self.subTest(deadline=deadline):
                github = dashboard.GitHub("not-a-real-token")
                opener = MagicMock()
                github.opener = opener
                response = opener.open.return_value.__enter__.return_value
                response.read.side_effect = IncompleteRead(b"partial")
                response.read1.side_effect = IncompleteRead(b"partial")
                with patch.object(dashboard, "build_opener", return_value=opener):
                    result = github.get("/actions/runs/1/artifacts", deadline=deadline)
                self.assertIsNone(result["data"])
                self.assertIn("error", result)
                self.assertEqual(github.cache, {})

    def test_artifact_download_protocol_errors_are_reported_on_both_paths(self):
        for deadline in (None, time.monotonic() + 60):
            for redirect in (False, True):
                with self.subTest(deadline=deadline, redirect=redirect):
                    github = dashboard.GitHub("not-a-real-token")
                    first, second = MagicMock(), MagicMock()
                    github.opener = first
                    if redirect:
                        first.open.side_effect = HTTPError(
                            "https://api.github.com/artifact",
                            302,
                            "redirect",
                            {
                                "Location": "https://example.blob.core.windows.net/artifact"
                            },
                            None,
                        )
                    response = (
                        second if redirect else first
                    ).open.return_value.__enter__.return_value
                    response.read.side_effect = IncompleteRead(b"partial")
                    response.read1.side_effect = IncompleteRead(b"partial")
                    openers = [first, second] if deadline is not None else [second]
                    with patch.object(dashboard, "build_opener", side_effect=openers):
                        result = github.download_artifact(
                            "https://api.github.com/artifact", deadline=deadline
                        )
                    self.assertIsNone(result["data"])
                    self.assertIn("error", result)
                    self.assertNotIn("partial", result["error"])

    def test_snapshot_remains_available_when_usage_is_unusable(self):
        class SnapshotGitHub(dashboard.GitHub):
            def get(self, path, *, deadline=None):
                if path == "/actions/workflows?per_page=100":
                    return {"data": WORKFLOWS}
                if path == "/actions/runs?per_page=100":
                    return {
                        "data": {
                            "workflow_runs": [
                                {
                                    "id": 1,
                                    "workflow_id": 2,
                                    "run_attempt": 1,
                                    "status": "completed",
                                    "created_at": datetime.now(UTC).isoformat(),
                                }
                            ]
                        }
                    }
                if path.startswith("/actions/runs/1/artifacts?"):
                    return {
                        "data": {
                            "artifacts": [
                                {
                                    "id": 2,
                                    "name": "usage",
                                    "archive_download_url": "https://api.github.com/artifact",
                                }
                            ]
                        }
                    }
                if "/jobs?" in path:
                    return {"data": {"jobs": []}}
                if path in (
                    "/issues?state=open&per_page=100",
                    "/pulls?state=open&per_page=100",
                ):
                    return {"data": []}
                raise AssertionError(f"Unexpected path: {path}")

        conflicting_archive = io.BytesIO()
        with zipfile.ZipFile(conflicting_archive, "w") as bundle:
            bundle.writestr(
                "agent/token_usage.jsonl",
                '{"request_id":"same","aic":1}\n{"request_id":"same","aic":2}',
            )
        cases = {
            "truncated download": IncompleteRead(b"partial"),
            "corrupt deflate": [corrupt_usage_archive(), b""],
            "conflicting requests": [conflicting_archive.getvalue(), b""],
        }
        for case, chunks in cases.items():
            with self.subTest(case=case):
                github = SnapshotGitHub()
                opener = MagicMock()
                opener.open.return_value.__enter__.return_value.read1.side_effect = (
                    chunks
                )
                with (
                    patch.object(hosted, "server", dashboard),
                    patch.object(dashboard, "GitHub", return_value=github),
                    patch.object(dashboard, "build_opener", return_value=opener),
                    TestClient(
                        hosted.create_app(preview_port=8766),
                        base_url="http://127.0.0.1:8766",
                    ) as client,
                ):
                    response = client.get("/api/snapshot")
                self.assertEqual(response.status_code, 200)
                result = response.json()
                self.assertEqual(result["issues"]["data"], [])
                self.assertEqual(result["runs"]["data"]["workflow_runs"][0]["id"], 1)
                self.assertFalse(result["ai_usage"]["available"])
                self.assertTrue(result["ai_usage"]["incomplete"])
                self.assertEqual(github.usage_cache, {})

    def test_artifact_redirect_does_not_start_after_deadline(self):
        github = dashboard.GitHub("not-a-real-token")
        clock = [0]
        first = MagicMock()
        second = MagicMock()

        def redirect(*args, **kwargs):
            clock[0] = 8
            raise HTTPError(
                "https://api.github.com/artifact",
                302,
                "redirect",
                {"Location": "https://example.blob.core.windows.net/artifact"},
                None,
            )

        first.open.side_effect = redirect
        with (
            patch.object(dashboard.time, "monotonic", side_effect=lambda: clock[0]),
            patch.object(dashboard, "build_opener", side_effect=[first, second]),
        ):
            result = github.download_artifact(
                "https://api.github.com/artifact", deadline=8
            )
        self.assertIsNone(result["data"])
        second.open.assert_not_called()

    def test_budget_attempts_and_safe_projection(self):
        github = FakeGitHub()
        runs = {
            "workflow_runs": [
                {"id": n, "workflow_id": 2, "status": "in_progress", "run_attempt": 2}
                for n in range(1, 8)
            ]
            + [{"id": 99, "workflow_id": 8, "status": "in_progress", "run_attempt": 1}]
        }
        result = dashboard.worker_jobs(github, WORKFLOWS, runs)
        self.assertEqual(len(github.paths), 5)
        self.assertEqual(result["omitted"], 2)
        self.assertEqual(
            github.paths[0], "/actions/runs/1/attempts/2/jobs?per_page=100"
        )
        self.assertEqual(result["runs"][0]["attempt"], 2)
        self.assertTrue(result["runs"][0]["truncated"])
        self.assertEqual(
            result["runs"][0]["jobs"],
            [
                {
                    "id": 27,
                    "name": "agent",
                    "status": "in_progress",
                    "conclusion": None,
                    "started_at": "2026-01-01T00:00:00Z",
                    "completed_at": None,
                }
            ],
        )
        self.assertEqual(result["runs"][2]["error"], "Unavailable")

    def test_job_identifiers_are_bounded_safe_integers(self):
        for value in (None, True, 0, -1, 9007199254740992, "27"):
            github = FakeGitHub()
            original_get = github.get

            def get(path, *, deadline=None):
                result = original_get(path, deadline=deadline)
                result["data"]["jobs"][0]["id"] = value
                return result

            github.get = get
            result = dashboard.worker_jobs(
                github,
                WORKFLOWS,
                {"workflow_runs": [{"id": 1, "workflow_id": 2, "run_attempt": 1}]},
            )
            self.assertIsNone(result["runs"][0]["jobs"][0]["id"])

    def test_job_reads_share_deadline_and_mark_remaining_runs_unavailable(self):
        clock = [0]

        class SlowGitHub(FakeGitHub):
            def __init__(self):
                super().__init__()
                self.deadlines = []

            def get(self, path, *, deadline=None):
                self.deadlines.append(deadline)
                result = super().get(path, deadline=deadline)
                clock[0] = deadline
                return result

        github = SlowGitHub()
        runs = {
            "workflow_runs": [
                {"id": n, "workflow_id": 2, "status": "in_progress", "run_attempt": 1}
                for n in range(1, 4)
            ]
        }
        with patch.object(dashboard.time, "monotonic", side_effect=lambda: clock[0]):
            result = dashboard.worker_jobs(github, WORKFLOWS, runs)
        self.assertEqual(github.deadlines, [dashboard.WORKER_JOBS_READ_SECONDS])
        self.assertEqual(len(result["runs"]), 3)
        self.assertEqual(result["runs"][1]["error"], "Job read budget exhausted.")
        self.assertEqual(result["runs"][2]["error"], "Job read budget exhausted.")

    def test_job_projection_includes_mapped_actions_and_prioritizes_active_runs(self):
        workflows = {
            "workflows": WORKFLOWS["workflows"]
            + [
                {"id": 3, "path": ".github/workflows/frontend-ci.yml"},
                {"id": 4, "path": ".github/workflows/unmapped.yml"},
            ]
        }
        runs = {
            "workflow_runs": [
                {"id": 7, "workflow_id": 3, "status": "completed", "run_attempt": 1},
                {"id": 8, "workflow_id": 2, "status": "in_progress", "run_attempt": 2},
                {"id": 9, "workflow_id": 4, "status": "in_progress", "run_attempt": 1},
            ]
        }
        github = FakeGitHub()
        result = dashboard.worker_jobs(github, workflows, runs)
        self.assertEqual([run["run_id"] for run in result["runs"]], [8, 7])
        self.assertEqual(
            github.paths,
            [
                "/actions/runs/8/attempts/2/jobs?per_page=100",
                "/actions/runs/7/attempts/1/jobs?per_page=100",
            ],
        )
        self.assertNotIn("steps", result["runs"][1]["jobs"][0])

    def test_invalid_ids_or_attempts_do_not_construct_paths(self):
        github = FakeGitHub()
        runs = {
            "workflow_runs": [
                {
                    "id": "../other",
                    "workflow_id": 2,
                    "status": "queued",
                    "run_attempt": 1,
                },
                {
                    "id": 7,
                    "workflow_id": 2,
                    "status": "in_progress",
                    "run_attempt": None,
                },
                {"id": True, "workflow_id": 2, "status": "waiting", "run_attempt": 1},
            ]
        }
        result = dashboard.worker_jobs(github, WORKFLOWS, runs)
        self.assertEqual(github.paths, [])
        self.assertTrue(all(entry.get("error") for entry in result["runs"]))
        self.assertIsNone(result["runs"][0]["run_id"])

    def test_missing_workflow_or_runs_are_unknown(self):
        github = FakeGitHub()
        for workflows, runs in [(None, {}), (WORKFLOWS, None), ({"workflows": []}, {})]:
            self.assertIn("error", dashboard.worker_jobs(github, workflows, runs))
        self.assertEqual(github.paths, [])

    def test_snapshot_defers_worker_job_projection(self):
        class SnapshotGitHub(FakeGitHub):
            token = None

            def get(self, path, *, deadline=None):
                responses = {
                    "/actions/workflows?per_page=100": WORKFLOWS,
                    "/actions/runs?per_page=100": {
                        "workflow_runs": [
                            {
                                "id": 4,
                                "workflow_id": 2,
                                "status": "in_progress",
                                "run_attempt": 3,
                            }
                        ]
                    },
                    "/issues?state=open&per_page=100": [],
                    "/pulls?state=open&per_page=100": [],
                }
                if path in responses:
                    return {
                        "data": responses[path],
                        "truncated": path == "/actions/workflows?per_page=100",
                    }
                return super().get(path, deadline=deadline)

        github = SnapshotGitHub()
        with patch.object(
            dashboard, "gh_aw_usage", wraps=dashboard.gh_aw_usage
        ) as usage:
            result = dashboard.snapshot(github)
        self.assertIs(usage.call_args.args[1], result["workflows"])
        self.assertTrue(usage.call_args.args[1]["truncated"])
        self.assertEqual(github.paths, [])
        self.assertNotIn("worker_jobs", result)


if __name__ == "__main__":
    unittest.main()
