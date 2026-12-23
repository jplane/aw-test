import json
import os
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def runtime_config():
    keys = (
        "VITE_API_URL",
        "VITE_AUTH_MODE",
        "VITE_ENTRA_TENANT_ID",
        "VITE_ENTRA_SPA_CLIENT_ID",
        "VITE_ENTRA_API_SCOPE",
    )
    config = {key: os.environ.get(key, "") for key in keys}
    return f"window.__APP_CONFIG__ = {json.dumps(config)};\n".encode()


class Handler(SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/runtime-config.js":
            body = runtime_config()
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--write-config":
        Path(sys.argv[2]).write_bytes(runtime_config())
    else:
        ThreadingHTTPServer(("127.0.0.1", 8080), Handler).serve_forever()
