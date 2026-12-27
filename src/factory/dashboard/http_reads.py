"""Body limits and absolute socket deadlines shared by read-only HTTP clients."""

import time
from http.client import HTTPConnection, HTTPSConnection
from io import BufferedReader, RawIOBase
from urllib.request import HTTPHandler, HTTPSHandler

MAX_BYTES = 1024 * 1024


def remaining(deadline):
    value = deadline - time.monotonic()
    if value <= 0:
        raise TimeoutError("HTTP read budget exhausted.")
    return value


class DeadlineReader(RawIOBase):
    def __init__(self, stream, sock, deadline):
        self.stream = stream
        self.sock = sock
        self.deadline = deadline

    def readable(self):
        return True

    def readinto(self, buffer):
        self.sock.settimeout(remaining(self.deadline))
        return self.stream.readinto(buffer)

    def close(self):
        try:
            self.stream.close()
        finally:
            super().close()


class DeadlineSocket:
    def __init__(self, sock, deadline):
        self.sock = sock
        self.deadline = deadline

    def __getattr__(self, name):
        return getattr(self.sock, name)

    def sendall(self, data, flags=0):
        self.sock.settimeout(remaining(self.deadline))
        return self.sock.sendall(data, flags)

    def makefile(self, mode):
        stream = self.sock.makefile(mode, buffering=0)
        return BufferedReader(DeadlineReader(stream, self.sock, self.deadline))


class DeadlineHTTPConnection(HTTPConnection):
    def __init__(self, host, *, deadline, **kwargs):
        super().__init__(host, **kwargs)
        self.deadline = deadline

    def connect(self):
        super().connect()
        self.sock = DeadlineSocket(self.sock, self.deadline)


class DeadlineHTTPSConnection(HTTPSConnection):
    def __init__(self, host, *, deadline, **kwargs):
        super().__init__(host, **kwargs)
        self.deadline = deadline

    def connect(self):
        HTTPConnection.connect(self)
        try:
            self.sock.settimeout(remaining(self.deadline))
            self.sock = self._context.wrap_socket(
                self.sock, server_hostname=self._tunnel_host or self.host
            )
        except Exception:
            self.close()
            raise
        self.sock = DeadlineSocket(self.sock, self.deadline)


class DeadlineHTTPHandler(HTTPHandler):
    def __init__(self, deadline):
        super().__init__()
        self.deadline = deadline

    def http_open(self, request):
        return self.do_open(
            lambda host, **kwargs: DeadlineHTTPConnection(
                host, deadline=self.deadline, **kwargs
            ),
            request,
        )


class DeadlineHTTPSHandler(HTTPSHandler):
    def __init__(self, deadline):
        super().__init__()
        self.deadline = deadline

    def https_open(self, request):
        return self.do_open(
            lambda host, **kwargs: DeadlineHTTPSConnection(
                host, deadline=self.deadline, **kwargs
            ),
            request,
            context=self._context,
        )


def read_bytes(response, deadline, limit=MAX_BYTES):
    content = bytearray()
    while True:
        remaining(deadline)
        chunk = response.read1(min(65536, limit + 1 - len(content)))
        if not chunk:
            break
        content.extend(chunk)
        if len(content) > limit:
            raise ValueError("HTTP response exceeds read budget.")
    remaining(deadline)
    return bytes(content)


def read_body(response, deadline):
    return read_bytes(response, deadline).decode("utf-8")
