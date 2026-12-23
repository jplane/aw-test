"""ASGI hosting for the dashboard behind Container Apps Entra authentication."""

import base64
import copy
import json
import os
import re
import threading
import time
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import server
from azure_observe import AzureObserve
from cloud_deployments import CloudDeployments
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from relay_status import read_relay_status
from starlette.concurrency import run_in_threadpool


def create_app():
    origin = os.environ.get("DASHBOARD_ORIGIN", "")
    tenant = os.environ.get("DASHBOARD_AZURE_TENANT_ID", "")
    parsed = urlsplit(origin)
    if origin and (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.username
        or parsed.port not in (None, 443)
        or not tenant
    ):
        raise ValueError("Configure a fixed HTTPS dashboard origin and tenant")
    allowed_hosts = (
        {parsed.netloc}
        if origin
        else {"127.0.0.1:8765", "localhost:8765", "testserver"}
    )
    allowed_origins = (
        {origin} if origin else {"http://127.0.0.1:8765", "http://localhost:8765"}
    )
    github = server.GitHub(os.getenv("FACTORY_DASHBOARD_GITHUB_TOKEN"))
    observe = AzureObserve.from_environment()
    deployments = CloudDeployments.from_environment()
    relay_port = os.getenv("DASHBOARD_RELAY_PORT") if not origin else None
    relay_port = int(relay_port) if relay_port else None
    relay_host = os.getenv("DASHBOARD_RELAY_HOST", "127.0.0.1")
    if relay_port is not None and (
        not 0 < relay_port <= 65535 or relay_host not in ("127.0.0.1", "factory-relay")
    ):
        raise ValueError("Invalid local relay status configuration")
    relay_tunnel = os.getenv("RELAY_TUNNEL_URL")
    lock = threading.Lock()
    cached = None
    expires = 0.0
    status = None
    if os.environ.get("AZURE_TABLE_ENDPOINT"):
        from cloud_status import CloudStatus

        status = CloudStatus(
            os.environ["AZURE_TABLE_ENDPOINT"], os.getenv("AZURE_CLIENT_ID")
        )

    @asynccontextmanager
    async def lifespan(app):
        yield
        if status:
            status.close()
        observe.close()
        deployments.close()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def protect(request: Request, call_next):
        if request.url.path == "/health/live":
            return JSONResponse({"status": "ok"})
        document_navigation = (
            request.method == "GET"
            and request.url.path == "/"
            and request.headers.get("sec-fetch-mode") == "navigate"
            and request.headers.get("sec-fetch-dest") == "document"
        )
        if (
            request.headers.get("host") not in allowed_hosts
            or request.headers.get("origin", next(iter(allowed_origins)))
            not in allowed_origins
            or (
                request.headers.get("sec-fetch-site") == "cross-site"
                and not document_navigation
            )
        ):
            return Response(status_code=403)
        if origin:
            # Only the Azure ingress may supply this header; its auth gate is mandatory.
            principal = request.headers.get("x-ms-client-principal", "")
            try:
                identity = json.loads(base64.b64decode(principal, validate=True))
                tenants = {
                    claim.get("val")
                    for claim in identity.get("claims", [])
                    if claim.get("typ")
                    in (
                        "tid",
                        "http://schemas.microsoft.com/identity/claims/tenantid",
                    )
                }
                if identity.get("auth_typ") != "aad" or tenants != {tenant}:
                    return Response(status_code=401)
            except (ValueError, TypeError, AttributeError):
                return Response(status_code=401)
        response = await call_next(request)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
            }
        )
        return response

    def relay():
        return (
            status.relay()
            if status
            else read_relay_status(relay_port, relay_host, relay_tunnel)
        )

    def snapshot():
        nonlocal cached, expires
        with lock:
            if cached is None or time.monotonic() >= expires:
                cached = server.snapshot(github)
                expires = time.monotonic() + 60
            value = copy.deepcopy(cached)
            value["relay"] = relay()
            value["deployments"] = deployments.read()
            return value

    @app.get("/api/snapshot")
    async def read_snapshot(request: Request):
        if request.query_params:
            return Response(status_code=400)
        return await run_in_threadpool(snapshot)

    @app.get("/api/{kind}")
    async def api(kind: str, request: Request):
        query = request.query_params
        if kind == "observe":
            if set(query) - {"window", "trace_id"} or any(
                len(query.getlist(key)) != 1 for key in query
            ):
                return Response(status_code=400)
            try:

                def evidence():
                    result = observe.read(
                        window=query.get("window", "15m"),
                        trace_id=query.get("trace_id"),
                    )
                    result["relay"] = relay()
                    return result

                return await run_in_threadpool(evidence)
            except ValueError:
                return Response(status_code=400)
        if kind not in ("runs", "publication-runs"):
            return Response(status_code=404)
        if set(query) != {"page"} or len(query.getlist("page")) != 1:
            return Response(status_code=400)
        if (
            not re.fullmatch(r"[0-9]{1,5}", query["page"])
            or not 2 <= int(query["page"]) <= 10000
        ):
            return Response(status_code=400)

        def page():
            with lock:
                return server.run_page(
                    github, int(query["page"]), kind == "publication-runs"
                )

        return await run_in_threadpool(page)

    @app.get("/{path:path}")
    async def static(path: str, request: Request):
        entry = server.STATIC.get("/" + path)
        if not entry or request.query_params:
            return Response(status_code=404)
        filename, content_type = entry
        return Response(
            (server.ROOT / filename).read_bytes(),
            headers={"Content-Type": content_type},
        )

    return app
