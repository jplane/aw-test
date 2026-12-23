#!/usr/bin/env python3
"""Protected, local GitHub review-event relay; never approves or merges."""

import argparse
import fcntl
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import signal
import sqlite3
import stat
import subprocess
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from queue_errors import DeliveryConflict, QueueFull, StorageError

REPOSITORY = "jplane/aw-test"
REPOSITORY_ID = 1497104379
WORKFLOW = "factory-review-gate.yml"
DEFAULT_DATA = (
    Path(__file__).resolve().parent / "../../.."
).resolve() / ".factory-relay"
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
    def load(cls, directory):
        if os.getenv("RELAY_TABLE_ENDPOINT"):
            secret = os.environ.get("FACTORY_RELAY_WEBHOOK_SECRET", "")
            token = os.environ.get("FACTORY_RELAY_DISPATCH_TOKEN", "")
            if len(secret) < 32 or not re.fullmatch(r"[A-Za-z0-9_]+", token):
                raise ValueError(
                    "Configure separate relay webhook and dispatch secrets."
                )
            return cls(secret, token)
        path = directory / "config.json"
        for item in (directory, path):
            metadata = item.stat()
            if metadata.st_uid != os.getuid() or stat.S_IMODE(metadata.st_mode) & 0o077:
                raise ValueError(
                    "Relay state and config must be private to their owner."
                )
        data = json.loads(path.read_text())
        if not isinstance(data, dict):
            raise TypeError("Relay config must be a JSON object.")
        secret = data.get("webhook_secret")
        token = os.getenv("FACTORY_RELAY_DISPATCH_TOKEN") or data.get("dispatch_token")
        if not isinstance(secret, str) or len(secret) < 32:
            raise ValueError("Configure a webhook secret of at least 32 characters.")
        if not isinstance(token, str) or not token.strip():
            raise ValueError("Set the separate, repository-scoped dispatch_token.")
        if not re.fullmatch(r"[A-Za-z0-9_]+", token.strip()):
            raise ValueError("Invalid dispatch token format.")
        return cls(secret, token.strip())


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


class Queue:
    def __init__(self, directory, capacity=1000):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = directory / "queue.sqlite3"
        self.capacity = capacity
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS deliveries (
                    id TEXT PRIMARY KEY, digest TEXT UNIQUE NOT NULL,
                    pull_number INTEGER NOT NULL, action TEXT NOT NULL,
                    head_sha TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    next_attempt REAL NOT NULL DEFAULT 0,
                    received_at REAL NOT NULL, run_id INTEGER, error_code TEXT
                );
                CREATE TABLE IF NOT EXISTS metrics (
                    name TEXT PRIMARY KEY, value INTEGER NOT NULL
                );
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def recover(self):
        # Only the locked worker recovers abandoned dispatches. Delivery is
        # at-least-once; the trusted gate always rereads current state.
        with self.connect() as db:
            db.execute(
                "UPDATE deliveries SET status='queued' WHERE status='dispatching'"
            )

    @staticmethod
    def increment(db, name):
        db.execute(
            "INSERT INTO metrics VALUES (?, 1) "
            "ON CONFLICT(name) DO UPDATE SET value=value+1",
            (name,),
        )

    def ignored_bot(self):
        with self.connect() as db:
            self.increment(db, "ignored_bots")

    def enqueue(self, delivery, digest, number, action, head):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT id,digest FROM deliveries WHERE id=? OR digest=?",
                (delivery, digest),
            ).fetchall()
            if any(
                row["id"] == delivery and row["digest"] != digest for row in existing
            ):
                raise DeliveryConflict
            if existing:
                self.increment(db, "duplicates")
                return "duplicate"
            count = db.execute(
                "SELECT count(*) FROM deliveries WHERE status!='accepted'"
            ).fetchone()[0]
            if count >= self.capacity:
                raise QueueFull
            db.execute(
                "DELETE FROM deliveries WHERE id IN "
                "(SELECT id FROM deliveries WHERE status='accepted' "
                "ORDER BY received_at DESC LIMIT -1 OFFSET 2000)"
            )
            db.execute(
                "INSERT INTO deliveries(id,digest,pull_number,action,head_sha,received_at) "
                "VALUES (?,?,?,?,?,?)",
                (delivery, digest, number, action, head, time.time()),
            )
        return "queued"

    def claim(self, now=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM deliveries WHERE status IN ('queued','retrying') "
                "AND next_attempt<=? ORDER BY received_at LIMIT 1",
                (time.time() if now is None else now,),
            ).fetchone()
            if row is None:
                return None
            db.execute(
                "UPDATE deliveries SET status='dispatching',attempts=attempts+1 WHERE id=?",
                (row["id"],),
            )
            return {**dict(row), "attempts": row["attempts"] + 1}

    def finish(self, delivery, status, run_id=None, error=None, delay=0):
        with self.connect() as db:
            cursor = db.execute(
                "UPDATE deliveries SET status=?,run_id=?,error_code=?,next_attempt=? "
                "WHERE id=? AND status='dispatching'",
                (status, run_id, error, time.time() + delay, delivery),
            )
            if cursor.rowcount != 1:
                raise sqlite3.IntegrityError("Claimed delivery was not updated.")

    def retry(self, delivery):
        with self.connect() as db:
            cursor = db.execute(
                "UPDATE deliveries SET status='queued',attempts=0,error_code=NULL,"
                "next_attempt=0 WHERE id=? AND status='failed'",
                (delivery,),
            )
            if cursor.rowcount != 1:
                raise ValueError("No failed delivery with that ID.")

    def status(self, running):
        with self.connect() as db:
            counts = {
                name: 0
                for name in ("queued", "dispatching", "retrying", "failed", "accepted")
            }
            counts.update(
                dict(
                    db.execute("SELECT status,count(*) FROM deliveries GROUP BY status")
                )
            )
            metrics = dict(db.execute("SELECT name,value FROM metrics"))
            events = [
                dict(row)
                for row in db.execute(
                    "SELECT id,pull_number,status,attempts,run_id,error_code "
                    "FROM deliveries ORDER BY received_at DESC LIMIT 20"
                )
            ]
        return {
            "running": running,
            "counts": counts,
            "events": events,
            "ignored_bots": metrics.get("ignored_bots", 0),
            "duplicates": metrics.get("duplicates", 0),
        }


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
        ownership = {"claim": delivery["claim"]} if "claim" in delivery else {}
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
            LOG.warning("Delivery %s: %s", delivery["id"], error.code)
        else:
            self.queue.finish(delivery["id"], "accepted", run_id=run_id, **ownership)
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
        except (sqlite3.Error, OSError, StorageError):
            LOG.error("Relay storage failed; dispatch worker stopped.")

    def status(self):
        return self.queue.status(self.worker.is_alive())

    def close(self):
        self.stop.set()
        self.wake.set()
        self.worker.join(timeout=20)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, relay, status_only=False):
        super().__init__(address, Handler)
        self.relay = relay
        self.status_only = status_only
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

    def do_GET(self):
        if self.server.status_only and self.path == "/status":
            port = self.server.server_port
            if (
                self.headers.get("Host")
                not in (f"127.0.0.1:{port}", f"localhost:{port}")
                or self.headers.get("Origin")
                or (self.headers.get("Sec-Fetch-Site") == "cross-site")
            ):
                self.respond(403, {"error": "invalid_status_origin"})
                return
            try:
                self.respond(200, self.server.relay.status())
            except (sqlite3.Error, StorageError):
                self.respond(503, {"error": "queue_storage_unavailable"})
        elif not self.server.status_only and self.path == "/healthz":
            running = self.server.relay.worker.is_alive()
            self.respond(200 if running else 503, {"running": running})
        else:
            self.respond(404, {"error": "not_found"})

    def do_POST(self):
        if self.server.status_only or self.path != "/webhooks/github":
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
        except (sqlite3.Error, StorageError):
            LOG.error("Webhook queue write failed.")
            code, result = 503, {"error": "queue_storage_unavailable"}
        self.respond(code, result)


def initialize(directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if stat.S_IMODE(directory.stat().st_mode) & 0o077:
        raise ValueError("Use a private relay data directory (mode 700).")
    fd = os.open(directory / "config.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as output:
        json.dump(
            {"webhook_secret": secrets.token_hex(32), "dispatch_token": ""},
            output,
            indent=2,
        )
    print(f"Private config created: {directory / 'config.json'}")
    print("Set dispatch_token in that file; do not share or commit its contents.")


def install_hook(config, url):
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.username
        or parsed.password
        or (
            not parsed.hostname
            or not re.fullmatch(r"[a-zA-Z0-9.-]+\.devtunnels\.ms", parsed.hostname)
            or parsed.port not in (None, 443)
            or parsed.query
            or parsed.fragment
        )
    ):
        raise ValueError("Supply the HTTPS devtunnel base URL, without credentials.")
    endpoint = f"https://{parsed.hostname}/webhooks/github"
    payload = {
        "name": "web",
        "active": True,
        "events": ["pull_request_review"],
        "config": {
            "url": endpoint,
            "content_type": "json",
            "secret": config.webhook_secret,
            "insecure_ssl": "0",
        },
    }
    # Setup uses the operator's gh credentials, never the runtime dispatch token.
    result = subprocess.run(
        [
            "gh",
            "api",
            "--hostname",
            "github.com",
            "--method",
            "POST",
            f"repos/{REPOSITORY}/hooks",
            "--input",
            "-",
        ],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(
            "GitHub webhook creation failed; inspect gh access separately."
        )
    response = json.loads(result.stdout)
    print(f"Repository webhook created: {response['id']} -> {endpoint}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    serve = commands.add_parser("serve")
    serve.add_argument("--bind", default="127.0.0.1")
    serve.add_argument("--status-bind", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8767)
    serve.add_argument("--status-port", type=int, default=8768)
    hook = commands.add_parser("hook")
    hook.add_argument("--url", required=True)
    retry = commands.add_parser("retry")
    retry.add_argument("delivery")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.command == "init":
        initialize(args.data_dir)
        return
    config = Config.load(args.data_dir)
    if args.command == "hook":
        install_hook(config, args.url)
        return
    cloud = bool(os.getenv("RELAY_TABLE_ENDPOINT"))
    if cloud:
        from azure.data.tables import TableServiceClient
        from azure.identity import ManagedIdentityCredential
        from table_queue import TableQueue

        endpoint = os.environ["RELAY_TABLE_ENDPOINT"]
        if not re.fullmatch(
            r"https://[a-z0-9]+\.table\.core\.windows\.net/?", endpoint
        ):
            raise ValueError("Configure an Azure Storage Table endpoint.")
        credential = ManagedIdentityCredential(
            client_id=os.environ.get("AZURE_CLIENT_ID")
        )
        service = TableServiceClient(
            endpoint,
            credential=credential,
            retry_total=2,
            connection_timeout=2,
            read_timeout=5,
        )
        queue = TableQueue(
            service.get_table_client("deliveries"),
            service.get_table_client("relaystatus"),
        )
    else:
        queue = Queue(args.data_dir)
    if args.command == "retry":
        if not DELIVERY_ID.fullmatch(args.delivery):
            raise ValueError("Invalid delivery ID.")
        queue.retry(args.delivery.lower())
        print("Delivery queued for retry.")
        return
    lock = None
    if not cloud:
        lock = os.open(args.data_dir / "worker.lock", os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    queue.recover()
    relay = Relay(config, queue)
    public = Server((args.bind, args.port), relay)
    status_server = (
        None
        if cloud
        else Server((args.status_bind, args.status_port), relay, status_only=True)
    )
    relay.worker.start()
    if status_server:
        threading.Thread(target=status_server.serve_forever, daemon=True).start()
    print(
        f"Signed webhook endpoint: http://{args.bind}:{public.server_port}/webhooks/github"
    )
    if status_server:
        print(
            f"Private status endpoint: http://{args.status_bind}:{status_server.server_port}/status"
        )
    previous_sigterm = signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        public.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        signal.signal(signal.SIGTERM, previous_sigterm)
        if status_server:
            status_server.shutdown()
            status_server.server_close()
        public.server_close()
        relay.close()
        if lock is not None:
            os.close(lock)
        if cloud:
            service.close()
            credential.close()


if __name__ == "__main__":
    main()
