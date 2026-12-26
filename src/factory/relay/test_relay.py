import hashlib
import hmac
import http.client
import importlib.util
import io
import json
import os
import sys
import threading
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from table_queue import LEASE_SECONDS, TableQueue
from test_table_queue import MemoryTable

spec = importlib.util.spec_from_file_location(
    "factory_relay", Path(__file__).with_name("relay.py")
)
relay = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = relay
spec.loader.exec_module(relay)
SECRET = "a-test-webhook-secret-not-a-live-credential"
TOKEN = "test_only_dispatch_token"


def payload(user=None, **overrides):
    return {
        "repository": {"id": relay.REPOSITORY_ID, "full_name": relay.REPOSITORY},
        "action": "submitted",
        "review": {
            "user": user or {"login": "jplane", "type": "User"},
            "body": "private review body",
        },
        "pull_request": {
            "number": 77,
            "state": "open",
            "base": {"ref": "main"},
            "head": {"sha": "a" * 40},
            "body": "private PR body",
        },
        **overrides,
    }


def signed(data):
    body = json.dumps(data).encode()
    signature = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return body, signature


class RelayTests(unittest.TestCase):
    def setUp(self):
        self.client = MemoryTable()
        self.status = MemoryTable()
        self.queue = TableQueue(self.client, self.status)
        self.relay = relay.Relay(relay.Config(SECRET, TOKEN), self.queue)

    def ingest(self, data=None, delivery=None):
        body, signature = signed(payload() if data is None else data)
        return self.relay.ingest(
            body, signature, "pull_request_review", delivery or str(uuid.uuid4())
        )

    def test_signed_owner_event_is_durable_and_contains_no_payload_or_credentials(self):
        self.assertEqual(self.ingest()[1], {"status": "queued"})
        reopened = TableQueue(self.client, self.status)
        status = reopened.status(False)
        self.assertEqual(status["counts"]["queued"], 1)
        serialized = json.dumps(status)
        for private in (SECRET, TOKEN, "private review body", "private PR body"):
            self.assertNotIn(private, serialized)
        self.assertEqual(reopened.claim()["pull_number"], 77)

    def test_bot_other_user_and_out_of_scope_events_never_dispatch(self):
        for user in (
            {"login": "Copilot", "type": "Bot"},
            {"login": "someone-else", "type": "User"},
        ):
            self.assertEqual(self.ingest(payload(user=user))[1]["status"], "ignored")
        data = payload()
        data["pull_request"]["base"]["ref"] = "other"
        self.assertEqual(self.ingest(data)[1]["status"], "ignored")
        self.assertIsNone(self.queue.claim())
        self.assertEqual(self.queue.status(False)["ignored_bots"], 1)

    def test_bad_signatures_repositories_ids_and_payloads_are_rejected(self):
        body, signature = signed(payload())
        for invalid in (None, "", signature + "0", "sha256=" + "é" * 64):
            self.assertEqual(
                self.relay.ingest(
                    body, invalid, "pull_request_review", str(uuid.uuid4())
                )[0],
                403,
            )
        self.assertEqual(
            self.relay.ingest(
                body + b" ", signature, "pull_request_review", str(uuid.uuid4())
            )[0],
            403,
        )
        self.assertEqual(
            self.relay.ingest(
                body, signature, "pull_request_review", "not-a-delivery-id"
            )[0],
            400,
        )
        self.assertEqual(
            self.ingest(payload(repository={"id": 1, "full_name": "other/repo"}))[0],
            403,
        )
        for number in (True, 0, -1, "77", 2**53):
            data = payload()
            data["pull_request"]["number"] = number
            self.assertEqual(self.ingest(data)[0], 400)
        self.assertEqual(
            self.ingest(payload(review={"user": {"type": "User", "login": 42}}))[0], 400
        )
        self.assertIsNone(self.queue.claim())

    def test_duplicates_and_replays_do_not_enqueue_again_but_conflicts_fail(self):
        delivery = str(uuid.uuid4())
        self.assertEqual(self.ingest(delivery=delivery)[1]["status"], "queued")
        self.assertEqual(self.ingest(delivery=delivery)[1]["status"], "duplicate")
        self.assertEqual(
            self.ingest(delivery=str(uuid.uuid4()))[1]["status"], "duplicate"
        )
        with self.assertRaises(relay.DeliveryConflict):
            self.ingest(payload(action="dismissed"), delivery)
        self.assertEqual(self.queue.status(False)["counts"]["queued"], 1)

    def test_edited_and_dismissed_owner_reviews_are_refresh_hints_too(self):
        for action in ("edited", "dismissed"):
            self.assertEqual(self.ingest(payload(action=action))[1]["status"], "queued")
        self.assertEqual(self.queue.status(False)["counts"]["queued"], 2)

    def test_queue_capacity_rejects_new_work_without_discarding_it(self):
        self.queue.capacity = 1
        self.ingest()
        with self.assertRaises(relay.QueueFull):
            self.ingest(payload(action="dismissed"))
        self.assertEqual(self.queue.status(False)["counts"]["queued"], 1)

    def test_unclaimed_delivery_cannot_silently_finish(self):
        self.ingest()
        delivery = self.queue.status(False)["events"][0]["id"]
        with self.assertRaises(relay.StorageError):
            self.queue.finish(delivery, "accepted")
        self.assertEqual(self.queue.status(False)["counts"]["queued"], 1)

    def test_transient_failure_retries_but_auth_failure_requires_operator(self):
        self.ingest()
        with patch.object(
            self.relay.dispatcher,
            "dispatch",
            side_effect=relay.DispatchError("github_503", True),
        ):
            self.assertTrue(self.relay.process_one())
        self.assertEqual(self.queue.status(False)["counts"]["retrying"], 1)
        self.assertIsNone(self.queue.claim(now=0))
        for key, row in self.client.rows.items():
            if key.startswith("delivery:"):
                row["next_attempt"] = 0
        with patch.object(
            self.relay.dispatcher,
            "dispatch",
            side_effect=relay.DispatchError("github_403", False),
        ):
            self.relay.process_one()
        status = self.queue.status(False)
        self.assertEqual(status["counts"]["failed"], 1)
        self.queue.retry(status["events"][0]["id"])
        with patch.object(self.relay.dispatcher, "dispatch", return_value=123):
            self.relay.process_one()
        self.assertEqual(self.queue.status(False)["events"][0]["run_id"], "123")

    def test_dispatch_telemetry_is_bounded_and_excludes_delivery_data(self):
        self.ingest()
        with (
            patch.object(self.relay.dispatcher, "dispatch", return_value=123),
            patch.object(relay.factory_telemetry, "record") as record,
        ):
            self.assertTrue(self.relay.process_one())
        self.assertEqual(record.call_args.args[:2], ("relay.dispatch", "success"))
        for private in (SECRET, TOKEN, "private review body"):
            self.assertNotIn(private, str(record.call_args))

    def test_retry_budget_is_bounded_and_recovery_is_explicit(self):
        self.ingest()
        with patch.object(
            self.relay.dispatcher,
            "dispatch",
            side_effect=relay.DispatchError("network_error", True),
        ):
            for _ in range(5):
                self.relay.process_one()
                for key, row in self.client.rows.items():
                    if key.startswith("delivery:"):
                        row["next_attempt"] = 0
        self.assertEqual(self.queue.status(False)["counts"]["failed"], 1)
        self.queue.retry(self.queue.status(False)["events"][0]["id"])
        original = self.queue.claim(now=100)
        another = TableQueue(self.client, self.status)
        self.assertEqual(another.status(False)["counts"]["dispatching"], 1)
        another.recover()
        self.assertIsNone(another.claim(now=101))
        recovered = another.claim(now=100 + LEASE_SECONDS + 1)
        self.assertNotEqual(original["claim"], recovered["claim"])
        with self.assertRaises(relay.StorageError):
            self.queue.finish(original["id"], "accepted", claim=original["claim"])
        another.finish(recovered["id"], "accepted", claim=recovered["claim"])
        self.assertEqual(another.status(False)["counts"]["accepted"], 1)

    def test_runtime_configuration_is_private_and_does_not_print_secrets(self):
        environment = {
            "FACTORY_RELAY_WEBHOOK_SECRET": SECRET,
            "FACTORY_RELAY_DISPATCH_TOKEN": TOKEN,
        }
        with (
            patch.dict(os.environ, environment, clear=True),
            patch("sys.stdout", new_callable=io.StringIO) as output,
        ):
            config = relay.Config.load()
        for secret in (SECRET, TOKEN):
            self.assertNotIn(secret, repr(config))
            self.assertNotIn(secret, output.getvalue())
        for invalid in (
            {},
            {**environment, "FACTORY_RELAY_WEBHOOK_SECRET": "short"},
            {**environment, "FACTORY_RELAY_DISPATCH_TOKEN": "invalid token"},
        ):
            with (
                self.subTest(environment=list(invalid)),
                patch.dict(os.environ, invalid, clear=True),
                self.assertRaises(ValueError),
            ):
                relay.Config.load()


class Response(io.BytesIO):
    def __init__(self, status, body=b""):
        super().__init__(body)
        self.status = status


class CommandTests(unittest.TestCase):
    def test_operator_retry_closes_storage_and_identity_even_on_failure(self):
        delivery = str(uuid.uuid4())
        for error in (None, relay.StorageError("test storage outage")):
            with (
                self.subTest(failure=error is not None),
                patch.dict(
                    os.environ,
                    {
                        "RELAY_TABLE_ENDPOINT": "https://example.table.core.windows.net",
                        "FACTORY_RELAY_WEBHOOK_SECRET": SECRET,
                        "FACTORY_RELAY_DISPATCH_TOKEN": TOKEN,
                    },
                    clear=True,
                ),
                patch("sys.argv", ["relay.py", "retry", delivery]),
                patch("sys.stdout", new_callable=io.StringIO),
                patch("azure.identity.ManagedIdentityCredential") as identity,
                patch("azure.data.tables.TableServiceClient") as service,
                patch("table_queue.TableQueue") as queue,
            ):
                queue.return_value.retry.side_effect = error
                if error:
                    with self.assertRaises(relay.StorageError):
                        relay.main()
                else:
                    relay.main()
                queue.return_value.retry.assert_called_once_with(delivery)
                service.return_value.__exit__.assert_called_once()
                identity.return_value.__exit__.assert_called_once()

    def test_commands_require_a_fixed_azure_table_endpoint_before_storage_access(self):
        for endpoint in (
            "",
            "http://example.table.core.windows.net",
            "https://attacker.example",
        ):
            with (
                self.subTest(endpoint=endpoint),
                patch.dict(os.environ, {"RELAY_TABLE_ENDPOINT": endpoint}, clear=True),
                patch("sys.argv", ["relay.py", "serve"]),
                patch("azure.data.tables.TableServiceClient") as service,
                self.assertRaises(ValueError),
            ):
                relay.main()
            service.assert_not_called()


class DispatcherTests(unittest.TestCase):
    def test_only_fixed_main_workflow_receives_a_pr_number_not_webhook_data(self):
        class Opener:
            def open(inner, request, timeout):
                self.assertEqual(
                    request.full_url,
                    "https://api.github.com/repos/jplane/aw-test/actions/workflows/factory-review-gate.yml/dispatches",
                )
                self.assertEqual(
                    json.loads(request.data),
                    {"ref": "main", "inputs": {"pull_request_number": "77"}},
                )
                self.assertEqual(request.get_header("Authorization"), "Bearer " + TOKEN)
                return Response(
                    200, b'{"workflow_run_id":123,"html_url":"https://evil.example"}'
                )

        self.assertEqual(relay.Dispatcher(TOKEN, Opener()).dispatch(77), 123)

    def test_auth_errors_are_not_retried_or_echoed_and_malformed_success_fails(self):
        for error, expected, retryable in (
            (
                HTTPError("url", 403, TOKEN, {}, io.BytesIO(TOKEN.encode())),
                "github_403",
                False,
            ),
            (HTTPError("url", 503, TOKEN, {}, io.BytesIO()), "github_503", True),
            (URLError(TOKEN), "network_error", True),
        ):
            dispatcher = relay.Dispatcher(TOKEN)
            with patch.object(dispatcher.opener, "open", side_effect=error):
                with self.assertRaises(relay.DispatchError) as raised:
                    dispatcher.dispatch(77)
                self.assertEqual(raised.exception.code, expected)
                self.assertEqual(raised.exception.retryable, retryable)
                self.assertNotIn(TOKEN, str(raised.exception))
        for body in (b"not-json", b'{"workflow_run_id":true}', b"{}"):
            dispatcher = relay.Dispatcher(TOKEN)
            with (
                patch.object(
                    dispatcher.opener, "open", return_value=Response(200, body)
                ),
                self.assertRaises(relay.DispatchError),
            ):
                dispatcher.dispatch(77)


class HttpTests(unittest.TestCase):
    def test_public_port_exposes_only_signed_ingress_and_health_not_status(self):
        instance = relay.Relay(
            relay.Config(SECRET, TOKEN), TableQueue(MemoryTable(), MemoryTable())
        )
        with (
            patch.object(relay.factory_telemetry, "record") as record,
            relay.Server(("127.0.0.1", 0), instance) as server,
        ):
            recorded = threading.Event()
            record.side_effect = lambda *args: recorded.set()
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:

                def request(method, path, body=None, headers=None):
                    connection = http.client.HTTPConnection(
                        "127.0.0.1", server.server_port
                    )
                    connection.request(method, path, body=body, headers=headers or {})
                    response = connection.getresponse()
                    result = response.status, json.loads(response.read())
                    connection.close()
                    return result

                self.assertEqual(request("GET", "/status")[0], 404)
                self.assertEqual(request("GET", "/healthz")[0], 503)
                record.assert_not_called()
                body, signature = signed(payload())
                headers = {
                    "Content-Type": "application/json",
                    "X-GitHub-Delivery": str(uuid.uuid4()),
                    "X-GitHub-Event": "pull_request_review",
                }
                self.assertEqual(
                    request("POST", "/webhooks/github", body, headers)[0], 403
                )
                self.assertTrue(recorded.wait(2))
                self.assertEqual(
                    record.call_args.args[:2], ("relay.webhook", "rejected")
                )
                recorded.clear()
                headers["X-Hub-Signature-256"] = signature
                self.assertEqual(
                    request("POST", "/webhooks/github", body, headers)[0], 202
                )
                self.assertTrue(recorded.wait(2))
                self.assertEqual(
                    record.call_args.args[:2], ("relay.webhook", "success")
                )
                for private in (SECRET, TOKEN, "private review body", signature):
                    self.assertNotIn(private, str(record.mock_calls))
                self.assertEqual(
                    request(
                        "POST",
                        "/webhooks/github",
                        b"",
                        {
                            "Content-Length": str(relay.MAX_BODY + 1),
                        },
                    )[0],
                    413,
                )
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
