#!/usr/bin/env python3
"""Protected Azure Table-backed GitHub review relay; never approves or merges."""

import argparse
import hashlib
import hmac
import json
import logging
import os
import re
import signal
import sys
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import factory_telemetry
from queue_errors import DeliveryConflict, QueueFull, StorageError

REPOSITORY = "jplane/aw-test"
REPOSITORY_ID = 1497104379
WORKFLOW = "factory-review-gate.yml"
MAX_BODY = 1024 * 1024
DELIVERY_ID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
LOG = logging.getLogger("factory-relay")


@dataclass(frozen=True)
class Config:
    webhook_secret: str = field(repr=False)
    dispatch_token: str = field(repr=False)

    @classmethod
    def load(cls):
        secret = os.environ.get("FACTORY_RELAY_WEBHOOK_SECRET", "")
        token = os.environ.get("FACTORY_RELAY_DISPATCH_TOKEN", "")
        if len(secret) < 32 or not re.fullmatch(r"[A-Za-z0-9_]+", token):
            raise ValueError("Configure separate relay webhook and dispatch secrets.")
        return cls(secret, token)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class DispatchError(Exception):
    def __init__(self, code, retryable):
        super().__init__(code)
        self.code = code
        self.retryable = retryable


class Dispatcher:
    def __init__(self, token, opener=None):
        self._token = token
        self.opener = opener or build_opener(NoRedirect())

    def dispatch(self, number):
        request = Request(
            f"https://api.github.com/repos/{REPOSITORY}/actions/workflows/{WORKFLOW}/dispatches",
            data=json.dumps(
                {"ref": "main", "inputs": {"pull_request_number": str(number)}}
            ).encode(),
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/vnd.github+json",
                "Content-Type": "application/json",
                "User-Agent": "factory-review-relay",
                "X-GitHub-Api-Version": "2026-03-10",
            },
            method="POST",
        )
        try:
            with self.opener.open(request, timeout=15) as response:
                if response.status == 204:
                    return None
                if response.status != 200:
                    raise DispatchError("invalid_response", False)
                content = response.read(65537)
                if len(content) > 65536:
                    raise DispatchError("invalid_response", False)
                result = json.loads(content)
                run_id = (
                    result.get("workflow_run_id") if isinstance(result, dict) else None
                )
                if type(run_id) is not int or not 0 < run_id <= 2**53 - 1:
                    raise DispatchError("invalid_response", False)
                return run_id
        except HTTPError as error:
            error.close()
            raise DispatchError(
                f"github_{error.code}", error.code == 429 or 500 <= error.code <= 599
            ) from None
        except (URLError, TimeoutError, OSError):
            raise DispatchError("network_error", True) from None
        except (ValueError, UnicodeError):
            raise DispatchError("invalid_response", False) from None


class Relay:
    def __init__(self, config, queue, dispatcher=None):
        self.config = config
        self.queue = queue
        self.dispatcher = dispatcher or Dispatcher(config.dispatch_token)
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.worker = threading.Thread(
            target=self.work, name="review-dispatch", daemon=True
        )

    def ingest(self, body, signature, event, delivery):
        expected = (
            "sha256="
            + hmac.new(
                self.config.webhook_secret.encode(), body, hashlib.sha256
            ).hexdigest()
        )
        if (
            not isinstance(signature, str)
            or not re.fullmatch(r"sha256=[0-9a-f]{64}", signature)
            or not hmac.compare_digest(expected, signature)
        ):
            return 403, {"error": "invalid_signature"}
        if not isinstance(delivery, str) or not DELIVERY_ID.fullmatch(delivery):
            return 400, {"error": "invalid_delivery_id"}
        try:
            data = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeError):
            return 400, {"error": "invalid_json"}
        if not isinstance(data, dict):
            return 400, {"error": "invalid_payload"}
        repository = data.get("repository")
        if not isinstance(repository, dict) or (
            repository.get("id") != REPOSITORY_ID
            or repository.get("full_name") != REPOSITORY
        ):
            return 403, {"error": "wrong_repository"}
        if event == "ping":
            return 200, {"status": "ping"}
        if event != "pull_request_review":
            return 200, {"status": "ignored", "reason": "unsupported_event"}
        review = data.get("review")
        pull = data.get("pull_request")
        if not isinstance(review, dict) or not isinstance(pull, dict):
            return 400, {"error": "invalid_payload"}
        user = review.get("user")
        if not isinstance(user, dict):
            return 400, {"error": "invalid_reviewer"}
        if user.get("type") == "Bot":
            self.queue.ignored_bot()
            return 200, {"status": "ignored", "reason": "bot_review"}
        login = user.get("login")
        if not isinstance(login, str):
            return 400, {"error": "invalid_reviewer"}
        if user.get("type") != "User" or login.lower() != "jplane":
            return 200, {"status": "ignored", "reason": "not_designated_owner"}
        action = data.get("action")
        base = pull.get("base")
        head = pull.get("head")
        if action not in ("submitted", "edited", "dismissed") or (
            pull.get("state") != "open"
            or not isinstance(base, dict)
            or base.get("ref") != "main"
        ):
            return 200, {"status": "ignored", "reason": "outside_scope"}
        number = pull.get("number")
        if type(number) is not int or not 0 < number <= 2**53 - 1:
            return 400, {"error": "invalid_pull_number"}
        sha = head.get("sha") if isinstance(head, dict) else None
        if not isinstance(sha, str) or not re.fullmatch(r"[a-fA-F0-9]{40}", sha):
            return 400, {"error": "invalid_head"}
        result = self.queue.enqueue(
            delivery.lower(), hashlib.sha256(body).hexdigest(), number, action, sha
        )
        self.wake.set()
        return 202, {"status": result}

    def process_one(self):
        delivery = self.queue.claim()
        if delivery is None:
            return False
        started = time.monotonic()
        ownership = {"claim": delivery["claim"]}
        try:
            run_id = self.dispatcher.dispatch(delivery["pull_number"])
        except DispatchError as error:
            retry = error.retryable and delivery["attempts"] < 5
            self.queue.finish(
                delivery["id"],
                "retrying" if retry else "failed",
                error=error.code,
                delay=min(300, 10 * 2 ** (delivery["attempts"] - 1)),
                **ownership,
            )
            factory_telemetry.record(
                "relay.dispatch", "retry" if retry else "failure", started
            )
            LOG.warning("Delivery %s: %s", delivery["id"], error.code)
        else:
            self.queue.finish(delivery["id"], "accepted", run_id=run_id, **ownership)
            factory_telemetry.record("relay.dispatch", "success", started)
            LOG.info(
                "Delivery %s: refresh accepted for PR %s",
                delivery["id"],
                delivery["pull_number"],
            )
        return True

    def work(self):
        published = 0.0
        try:
            while not self.stop.is_set():
                if (
                    hasattr(self.queue, "publish_status")
                    and time.monotonic() - published >= 15
                ):
                    self.queue.publish_status(True)
                    published = time.monotonic()
                self.wake.clear()
                if not self.process_one():
                    self.wake.wait(1)
        except (OSError, StorageError):
            LOG.error("Relay storage failed; dispatch worker stopped.")

    def status(self):
        return self.queue.status(self.worker.is_alive())

    def close(self):
        self.stop.set()
        self.wake.set()
        self.worker.join(timeout=20)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, relay):
        super().__init__(address, Handler)
        self.relay = relay
        self.slots = threading.BoundedSemaphore(32)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            try:
                request.sendall(
                    b"HTTP/1.0 503 Service Unavailable\r\nContent-Length: 0\r\n\r\n"
                )
            except OSError:
                LOG.warning("Over-capacity connection closed.")
            finally:
                self.shutdown_request(request)
            return
        started = False
        try:
            super().process_request(request, client_address)
            started = True
        finally:
            if not started:
                self.slots.release()

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def log_message(self, format, *args):
        # Never log request paths, headers, bodies or credentials.
        pass

    def respond(self, code, data):
        content = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(content)
        started = getattr(self, "_factory_started", None)
        if started is not None:
            self._factory_started = None
            outcome = (
                "failure" if code >= 500 else "rejected" if code >= 400 else "success"
            )
            factory_telemetry.record("relay.webhook", outcome, started)

    def do_GET(self):
        if self.path == "/healthz":
            running = self.server.relay.worker.is_alive()
            self.respond(200 if running else 503, {"running": running})
        else:
            self.respond(404, {"error": "not_found"})

    def do_POST(self):
        self._factory_started = time.monotonic()
        if self.path != "/webhooks/github":
            self.respond(404, {"error": "not_found"})
            return
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") or len(lengths) != 1:
            self.respond(411, {"error": "content_length_required"})
            return
        if not re.fullmatch(r"[0-9]+", lengths[0]) or len(lengths[0]) > 10:
            self.respond(400, {"error": "invalid_content_length"})
            return
        length = int(lengths[0])
        if length > MAX_BODY:
            self.respond(413, {"error": "payload_too_large"})
            return
        if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != (
            "application/json"
        ):
            self.respond(415, {"error": "json_required"})
            return
        try:
            body = self.rfile.read(length)
        except TimeoutError:
            self.respond(408, {"error": "request_timed_out"})
            return
        if len(body) != length:
            self.respond(400, {"error": "incomplete_body"})
            return
        try:
            code, result = self.server.relay.ingest(
                body,
                self.headers.get("X-Hub-Signature-256"),
                self.headers.get("X-GitHub-Event"),
                self.headers.get("X-GitHub-Delivery"),
            )
        except QueueFull:
            code, result = 503, {"error": "queue_full"}
        except DeliveryConflict:
            code, result = 409, {"error": "delivery_id_conflict"}
        except StorageError:
            LOG.error("Webhook queue write failed.")
            code, result = 503, {"error": "queue_storage_unavailable"}
        self.respond(code, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("--bind", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8767)
    retry = commands.add_parser("retry")
    retry.add_argument("delivery")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.command == "retry" and not DELIVERY_ID.fullmatch(args.delivery):
        parser.error("Invalid delivery ID.")
    endpoint = os.environ.get("RELAY_TABLE_ENDPOINT", "")
    if not re.fullmatch(r"https://[a-z0-9]+\.table\.core\.windows\.net/?", endpoint):
        raise ValueError("Configure an Azure Storage Table endpoint.")
    config = Config.load()

    from azure.data.tables import TableServiceClient
    from azure.identity import ManagedIdentityCredential
    from table_queue import TableQueue

    with (
        ManagedIdentityCredential(
            client_id=os.environ.get("AZURE_CLIENT_ID")
        ) as credential,
        TableServiceClient(
            endpoint,
            credential=credential,
            retry_total=2,
            connection_timeout=2,
            read_timeout=5,
        ) as service,
    ):
        queue = TableQueue(
            service.get_table_client("deliveries"),
            service.get_table_client("relaystatus"),
        )
        if args.command == "retry":
            queue.retry(args.delivery.lower())
            print("Delivery queued for retry.")
            return
        relay = Relay(config, queue)
        factory_telemetry.configure("aw-test-factory-relay")
        with Server((args.bind, args.port), relay) as public:
            relay.worker.start()
            previous_sigterm = signal.signal(signal.SIGTERM, signal.default_int_handler)
            try:
                public.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                signal.signal(signal.SIGTERM, previous_sigterm)
                relay.close()
                factory_telemetry.close()


if __name__ == "__main__":
    main()
