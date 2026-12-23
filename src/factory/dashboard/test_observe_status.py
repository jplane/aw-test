import base64
import http.client
import json
import threading
import time
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError

import observe_status as observe
import server as dashboard

TRACE_ID = "1234567890abcdef1234567890abcdef"


def traces():
    timestamp = int(datetime.now(timezone.utc).timestamp() * 1e9) - 1000000000
    attributes = [
        {"key": "service.name", "value": {"stringValue": "enterprise-api"}},
        {"key": "deployment.environment.name", "value": {"stringValue": "development"}},
    ]
    return {"result": {"resourceSpans": [{
        "resource": {"attributes": attributes},
        "scopeSpans": [{"spans": [{
            "traceId": TRACE_ID,
            "kind": "SPAN_KIND_SERVER",
            "name": "GET /api/v1/projects/{id}",
            "startTimeUnixNano": str(timestamp),
            "endTimeUnixNano": str(timestamp + 2000000),
            "status": {"code": "STATUS_CODE_ERROR"},
            "attributes": [
                {"key": "http.response.status_code", "value": {"intValue": "503"}},
                {"key": "private", "value": {"stringValue": "never return"}},
            ],
        }]}],
    }]}}


def metrics(values=None):
    values = values if values is not None else {
        "request_rate": "2", "error_rate": "0.5", "p50_ms": "10", "p95_ms": "20"
    }
    return {"status": "success", "data": {"resultType": "vector", "result": [
        {"metric": {"observe_stat": key}, "value": [1, value]}
        for key, value in values.items()
    ]}}


def logs():
    timestamp = str(int(datetime.now(timezone.utc).timestamp() * 1e9))
    return {"status": "success", "data": {"resultType": "streams", "result": [{
        "stream": {"service_name": "enterprise-api", "deployment_environment_name": "development"},
        "values": [[timestamp, "<safe text>", {
            "trace_id": TRACE_ID, "severity_text": "INFO", "private": "never return",
            "http_request_method": "GET", "http_route": "/api/v1/projects/{id}",
            "http_response_status_code": "503",
        }]],
    }]}}


class ObserveTests(unittest.TestCase):
    config = observe.ObserveConfig(16686, 9090, 3100)

    def read(self, **kwargs):
        payloads = {16686: traces(), 9090: metrics(), 3100: logs()}
        with patch.object(observe, "_read", side_effect=lambda port, *_: json.dumps(payloads[port])):
            return observe.read_observe(self.config, **kwargs)

    def test_normalizes_all_signals_and_correlates_without_exposing_attributes(self):
        result = self.read(trace_id=TRACE_ID)
        self.assertTrue(all(source["available"] for source in result["sources"].values()))
        span = result["sources"]["traces"]["data"][0]
        self.assertEqual(span["trace_id"], TRACE_ID)
        self.assertEqual(span["duration_ms"], 2)
        self.assertEqual(span["http_status"], 503)
        self.assertEqual(span["status"], "error")
        self.assertEqual(result["sources"]["logs"]["data"][0]["trace_id"], TRACE_ID)
        self.assertEqual(result["sources"]["logs"]["data"][0]["operation"], "GET /api/v1/projects/{id}")
        self.assertEqual(result["sources"]["metrics"]["data"]["request_rate"], 2)
        self.assertNotIn("never return", json.dumps(result))

    def test_disabled_does_not_read_any_store(self):
        with patch.object(observe, "_read") as read:
            self.assertFalse(observe.read_observe()["enabled"])
            read.assert_not_called()

    def test_partial_failures_do_not_hide_other_sources(self):
        def read(port, *_):
            if port == 9090:
                raise TimeoutError()
            return json.dumps(traces() if port == 16686 else logs())
        with patch.object(observe, "_read", side_effect=read):
            result = observe.read_observe(self.config)
        self.assertTrue(result["sources"]["logs"]["available"])
        self.assertFalse(result["sources"]["metrics"]["available"])
        self.assertNotIn("data", result["sources"]["metrics"])
        self.assertEqual(observe.read_observe(observe.ObserveConfig(loki_port=1))
                         ["sources"]["metrics"]["error"], "not_configured")

    def test_malformed_trace_resources_do_not_hide_other_sources(self):
        for malformed in (None, "invalid", []):
            for include_valid in (False, True):
                with self.subTest(malformed=malformed, include_valid=include_valid):
                    payload = traces()
                    resources = payload["result"]["resourceSpans"]
                    resources[:] = (resources if include_valid else []) + [malformed]
                    payloads = {16686: payload, 9090: metrics(), 3100: logs()}
                    with patch.object(
                        observe, "_read",
                        side_effect=lambda port, *_: json.dumps(payloads[port]),
                    ) as read:
                        result = observe.read_observe(self.config)
                    self.assertFalse(result["sources"]["traces"]["available"])
                    self.assertEqual(
                        result["sources"]["traces"]["error"], "unavailable_or_invalid"
                    )
                    self.assertNotIn("data", result["sources"]["traces"])
                    self.assertTrue(result["sources"]["metrics"]["available"])
                    self.assertTrue(result["sources"]["logs"]["available"])
                    self.assertEqual(
                        result["sources"]["metrics"]["data"]["request_rate"], 2
                    )
                    self.assertEqual(
                        result["sources"]["logs"]["data"][0]["trace_id"], TRACE_ID
                    )
                    self.assertEqual(
                        [call.args[0] for call in read.call_args_list], [16686, 9090, 3100]
                    )

    def test_query_is_bounded_and_not_affected_by_browser_input(self):
        calls = []
        def read(port, path, params, deadline):
            calls.append((path, params))
            return json.dumps({16686: traces(), 9090: metrics(), 3100: logs()}[port])
        with patch.object(observe, "_read", side_effect=read):
            observe.read_observe(self.config, "5m", TRACE_ID)
        self.assertIn("[5m]", calls[1][1]["query"])
        self.assertIn('deployment_environment_name="development"', calls[1][1]["query"])
        self.assertEqual(calls[2][1]["limit"], 51)
        self.assertIn(f'| trace_id="{TRACE_ID}"', calls[2][1]["query"])
        for window, trace_id in [("all", None), ("5m", "x"), ("1h", "0" * 32)]:
            with self.assertRaises(ValueError):
                observe.read_observe(self.config, window, trace_id)
        for args in [(0,), (True,), (None, None, 65536), (None, None, None, 'x"}')]:
            with self.assertRaises(ValueError):
                observe.ObserveConfig(*args)

    def test_trace_stream_filters_environment_kind_and_normalizes_base64(self):
        data = traces()
        span = data["result"]["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
        span["traceId"] = base64.b64encode(bytes.fromhex(TRACE_ID)).decode()
        now = datetime.now(timezone.utc)
        start = now - observe.timedelta(minutes=5)
        result, _ = observe._traces(json.dumps(data), self.config, start, now)
        self.assertEqual(result[0]["trace_id"], TRACE_ID)
        result, _ = observe._traces(
            json.dumps(data) + "\n" + json.dumps(data), self.config, start, now
        )
        self.assertEqual(len(result), 1)
        span["kind"] = "SPAN_KIND_INTERNAL"
        self.assertEqual(observe._traces(json.dumps(data), self.config, start, now)[0], [])
        span["kind"] = 2
        data["result"]["resourceSpans"][0]["resource"]["attributes"][1]["value"]["stringValue"] = "other"
        self.assertEqual(observe._traces(json.dumps(data), self.config, start, now)[0], [])
        with self.assertRaises(ValueError):
            observe._traces('{"error":{"message":"private"}}', self.config, start, now)

    def test_trace_search_filters_environment_before_limiting_results(self):
        with patch.object(observe, "_read", return_value="") as read:
            observe.read_observe(observe.ObserveConfig(jaeger_port=16686))
        _, path, params, _ = read.call_args.args
        self.assertEqual(path, "/api/v3/traces")
        self.assertEqual(params["query.serviceName"], "enterprise-api")
        self.assertEqual(
            json.loads(params["query.attributes"]),
            {"deployment.environment.name": "development"},
        )
        self.assertEqual(params["query.searchDepth"], 51)

    def test_jaeger_legacy_status_and_empty_search_are_normalized(self):
        data = traces()
        attrs = data["result"]["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["attributes"]
        attrs[0]["key"] = "http.status_code"
        now = datetime.now(timezone.utc)
        items, _ = observe._traces(json.dumps(data), self.config, now - observe.timedelta(minutes=5), now)
        self.assertEqual(items[0]["http_status"], 503)
        with patch.object(observe, "build_opener") as build:
            build.return_value.open.side_effect = HTTPError(
                "http://127.0.0.1:16686/api/v3/traces", 404, "Not Found",
                {}, BytesIO(b'{"error":{"httpCode":404,"message":"No traces found"}}'),
            )
            content = observe._read(16686, "/api/v3/traces", {}, observe.time.monotonic() + 6)
            self.assertEqual(observe._traces(content, self.config, now, now), ([], False))
        with patch.object(observe, "build_opener") as build:
            build.return_value.open.side_effect = HTTPError(
                "http://127.0.0.1:16686/api/v3/traces", 404, "Not Found",
                {}, BytesIO(b"wrong endpoint"),
            )
            with self.assertRaises(ValueError):
                observe._read(16686, "/api/v3/traces", {}, observe.time.monotonic() + 6)

    def test_metrics_missing_nan_and_invalid_are_not_healthy_zeroes(self):
        self.assertIsNone(observe._metrics(json.dumps(metrics({})))["request_rate"])
        self.assertIsNone(observe._metrics(json.dumps(metrics({"p95_ms": "NaN"})))["p95_ms"])
        for payload in ({"status": "error"}, metrics({"error_rate": "2"}),
                        metrics({"unknown": "0"})):
            with self.assertRaises(ValueError):
                observe._metrics(json.dumps(payload))

    def test_trace_truncation_requires_more_than_fifty_candidates(self):
        for count, expected in ((49, False), (50, False), (51, True)):
            with self.subTest(count=count):
                data = traces()
                scope = data["result"]["resourceSpans"][0]["scopeSpans"][0]
                span = scope["spans"][0]
                scope["spans"] = [
                    {**span, "traceId": f"{index + 1:032x}"}
                    for index in range(count)
                ]
                now = datetime.now(timezone.utc)
                items, truncated = observe._traces(
                    json.dumps(data), self.config, now - observe.timedelta(minutes=5), now
                )
                self.assertEqual(len(items), min(count, 50))
                self.assertEqual(truncated, expected)

    def test_log_truncation_requires_more_than_fifty_entries(self):
        for count, expected in ((49, False), (50, False), (51, True)):
            with self.subTest(count=count):
                data = logs()
                stream = data["data"]["result"][0]
                stream["values"] = stream["values"] * count
                items, truncated = observe._logs(json.dumps(data), TRACE_ID)
                self.assertEqual(len(items), min(count, 50))
                self.assertEqual(truncated, expected)

    def test_logs_are_bounded_and_filtered_by_trace(self):
        data = logs()
        rows = data["data"]["result"][0]["values"]
        rows[0][1] = "x" * 1000
        rows.extend([rows[0]] * 50)
        items, truncated = observe._logs(json.dumps(data), TRACE_ID)
        self.assertEqual(len(items), 50)
        self.assertEqual(len(items[0]["message"]), 512)
        self.assertTrue(truncated)
        self.assertEqual(observe._logs(json.dumps(data), "a" * 32)[0], [])
        with self.assertRaises(ValueError):
            observe._logs('{"status":"success","data":{"resultType":"streams","result":[{}]}}', None)

    def test_store_transport_has_no_proxy_credentials_redirects_or_unbounded_reads(self):
        class FakeResponse:
            consumed = False
            def __enter__(self):
                return self
            def __exit__(self, *_):
                pass
            def read1(self, limit):
                self.limit = limit
                if self.consumed:
                    return b""
                self.consumed = True
                return b"{}"
        response = FakeResponse()
        with patch.object(observe, "build_opener") as build:
            build.return_value.open.return_value = response
            observe._read(3100, "/fixed", {"query": "{}"}, observe.time.monotonic() + 6)
            handlers = build.call_args.args
            self.assertEqual(handlers[0].proxies, {})
            self.assertIsInstance(handlers[1], observe.NoRedirect)
            request = build.return_value.open.call_args.args[0]
            self.assertEqual(request.get_method(), "GET")
            self.assertEqual(dict(request.header_items()), {"Accept": "application/json"})
            self.assertEqual(response.limit, 65536)
            response.read1 = lambda _: b"x" * (observe.MAX_BYTES + 1)
            with self.assertRaises(ValueError):
                observe._read(3100, "/fixed", {}, observe.time.monotonic() + 6)
        self.assertIsNone(observe.NoRedirect().redirect_request(None, None, 302, "", {}, "http://other"))

    def test_slow_sources_do_not_starve_healthy_logs(self):
        for mode, trace_status in (
            ("split_body", 200), ("split_body", 404),
            ("trickle_headers", 200), ("trickle_chunk_size", 200),
        ):
            with self.subTest(mode=mode, trace_status=trace_status):
                calls = []
                payloads = {
                    "/api/v3/traces": traces() if trace_status == 200 else {
                        "error": {"httpCode": 404, "message": "No traces found"}
                    },
                    "/api/v1/query": metrics(),
                    "/loki/api/v1/query_range": logs(),
                }

                class Handler(BaseHTTPRequestHandler):
                    protocol_version = "HTTP/1.1"

                    def do_GET(
                        self, calls=calls, payloads=payloads,
                        trace_status=trace_status, mode=mode,
                    ):
                        path = self.path.partition("?")[0]
                        calls.append(path)
                        content = json.dumps(payloads[path]).encode()
                        status = trace_status if path == "/api/v3/traces" else 200
                        try:
                            if path == "/loki/api/v1/query_range":
                                self.send_response(200)
                                self.send_header("Content-Length", str(len(content)))
                                self.end_headers()
                                self.wfile.write(content)
                            elif mode == "split_body":
                                time.sleep(0.4)
                                self.send_response(status)
                                self.send_header("Content-Length", str(len(content)))
                                self.end_headers()
                                time.sleep(0.4)
                                self.wfile.write(content)
                            elif mode == "trickle_headers":
                                self.wfile.write(b"HTTP/1.1 200 OK\r\n")
                                for header in (
                                    b"X-Slow: 1\r\n", b"X-Slow: 2\r\n",
                                    f"Content-Length: {len(content)}\r\n\r\n".encode(),
                                ):
                                    time.sleep(0.27)
                                    self.wfile.write(header)
                                self.wfile.write(content)
                            else:
                                self.send_response(status)
                                self.send_header("Transfer-Encoding", "chunked")
                                self.end_headers()
                                rest = content[16:]
                                for fragment in (
                                    b"1", b"0",
                                    b"\r\n" + content[:16] + b"\r\n"
                                    + f"{len(rest):x}\r\n".encode() + rest + b"\r\n0\r\n\r\n",
                                ):
                                    time.sleep(0.27)
                                    self.wfile.write(fragment)
                        except OSError:
                            pass

                    def log_message(self, *_):
                        pass

                upstream = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
                upstream.daemon_threads = False
                thread = threading.Thread(
                    target=upstream.serve_forever, kwargs={"poll_interval": 0.01}
                )
                thread.start()
                try:
                    port = upstream.server_port
                    with patch.object(observe, "SOURCE_TIMEOUT", 0.5), \
                            patch.object(observe, "READ_BUDGET", 1.5):
                        result = observe.read_observe(observe.ObserveConfig(port, port, port))
                    self.assertFalse(result["sources"]["traces"]["available"])
                    self.assertFalse(result["sources"]["metrics"]["available"])
                    self.assertTrue(result["sources"]["logs"]["available"])
                    self.assertEqual(
                        result["sources"]["logs"]["data"][0]["trace_id"], TRACE_ID
                    )
                    self.assertEqual(calls, list(payloads))
                finally:
                    upstream.shutdown()
                    upstream.server_close()
                    thread.join()

    def test_truncated_chunked_responses_are_isolated_per_source(self):
        class TruncatedBody(BytesIO):
            def read1(self, size):
                raise http.client.IncompleteRead(b"partial", 100)

        for error_response in (False, True):
            with self.subTest(error_response=error_response):
                body = TruncatedBody()
                response = (
                    HTTPError(
                        "http://127.0.0.1:16686/api/v3/traces", 404,
                        "Not Found", {}, body,
                    )
                    if error_response else body
                )
                with patch.object(observe, "build_opener") as build:
                    build.return_value.open.side_effect = [
                        response,
                        BytesIO(json.dumps(metrics()).encode()),
                        BytesIO(json.dumps(logs()).encode()),
                    ]
                    result = observe.read_observe(self.config)
                self.assertFalse(result["sources"]["traces"]["available"])
                self.assertTrue(result["sources"]["metrics"]["available"])
                self.assertTrue(result["sources"]["logs"]["available"])
                self.assertTrue(body.closed)

    def test_error_response_body_respects_deadline_during_reads_and_at_eof(self):
        for mode in ("trickle", "slow_eof"):
            with self.subTest(mode=mode):
                clock = [0.0]

                class SlowBody(BytesIO):
                    def read(self, size=-1):
                        clock[0] += 10
                        return super().read(size)

                    def read1(self, size=-1):
                        chunk = super().read(1 if mode == "trickle" else size)
                        clock[0] += 0.75 if chunk else 3
                        return chunk

                body = SlowBody(b'{"error":{"httpCode":404,"message":"No traces found"}}')
                error = HTTPError(
                    "http://127.0.0.1:16686/api/v3/traces", 404, "Not Found", {}, body
                )
                with patch.object(observe.time, "monotonic", side_effect=lambda: clock[0]), \
                        patch.object(observe, "build_opener") as build:
                    build.return_value.open.side_effect = [
                        error,
                        BytesIO(json.dumps(metrics()).encode()),
                        BytesIO(json.dumps(logs()).encode()),
                    ]
                    result = observe.read_observe(self.config)
                self.assertFalse(result["sources"]["traces"]["available"])
                self.assertTrue(result["sources"]["metrics"]["available"])
                self.assertTrue(result["sources"]["logs"]["available"])
                self.assertLess(clock[0], 6)
                self.assertTrue(body.closed)


class ObserveRouteTests(unittest.TestCase):
    def setUp(self):
        self.server = dashboard.DashboardServer(("127.0.0.1", 0), None)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        conn.request("GET", path, headers=headers or {})
        response = conn.getresponse()
        result = response.status, response.read()
        conn.close()
        return result

    def test_observe_does_not_need_github_or_expose_write_operations(self):
        status, content = self.request("/api/observe?window=15m")
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(content)["enabled"])
        self.assertEqual(self.request("/api/observe", {"Origin": "https://other.invalid"})[0], 403)

    def test_bad_windows_duplicate_blank_and_unknown_parameters_fail(self):
        for query in ("window=", "window=all", "window=5m&window=1h",
                      "trace_id=", "url=http://other", "trace_id=x"):
            self.assertEqual(self.request("/api/observe?" + query)[0], 400)

    def test_real_upstream_read_rejects_redirect(self):
        class Redirect(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:1/private")
                self.end_headers()
            def log_message(self, *_):
                pass
        upstream = ThreadingHTTPServer(("127.0.0.1", 0), Redirect)
        thread = threading.Thread(target=upstream.serve_forever, daemon=True)
        thread.start()
        try:
            result = observe.read_observe(observe.ObserveConfig(loki_port=upstream.server_port))
            self.assertEqual(result["sources"]["logs"]["error"], "unavailable_or_invalid")
        finally:
            upstream.shutdown()
            upstream.server_close()
            thread.join()


class RelayObserveIntegrationTests(unittest.TestCase):
    def test_relay_host_and_observe_configuration_coexist(self):
        config = observe.ObserveConfig(16686, 9090, 3100)
        server = dashboard.DashboardServer(
            ("127.0.0.1", 0), None, relay_port=8768,
            observe_config=config, relay_host="factory-relay",
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with (
                patch.object(dashboard, "snapshot", return_value={"relay": {"state": "up"}}) as snapshot,
                patch.object(dashboard, "read_observe", return_value={"enabled": True}) as read_observe,
                patch.object(dashboard, "read_relay_status", return_value={"state": "up"}) as relay,
            ):
                conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                try:
                    conn.request("GET", "/api/snapshot")
                    response = conn.getresponse()
                    self.assertEqual(json.loads(response.read())["relay"]["state"], "up")
                    conn.request("GET", "/api/observe?window=15m")
                    response = conn.getresponse()
                    data = json.loads(response.read())
                    self.assertTrue(data["enabled"])
                    self.assertEqual(data["relay"]["state"], "up")
                finally:
                    conn.close()
                snapshot.assert_called_once_with(None, 8768, "factory-relay")
                read_observe.assert_called_once_with(config, window="15m", trace_id=None)
                self.assertEqual(relay.call_args.args[:2], (8768, "factory-relay"))
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    unittest.main()
