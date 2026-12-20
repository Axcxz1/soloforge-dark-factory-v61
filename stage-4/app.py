"""Exposure HTTP service. Run one process per persistent working directory."""

from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import re
import sys
from threading import Lock
from urllib.parse import unquote

from journal import Journal
import validation
from validation import Error, conflict, decode, encode, require

sys.set_int_max_str_digits(0)  # The contract has no upper bound on day.

DASHBOARD = Path(__file__).with_name("dashboard.html").read_bytes()

ROUTES = {
    "GET": [
        (r"/deployments/([^/]+)", "deployment"),
        (r"/advisories/([^/]+)", "advisory"),
        (r"/exposures", "exposures"),
        (r"/summary", "summary"),
    ],
    "POST": [
        (r"/tokens", "token"),
        (r"/acceptances", "accept"),
        (r"/advisories/([^/]+)/amendments", "amend"),
        (r"/advisories/([^/]+)/withdrawal", "withdraw"),
        (r"/yanks", "yank"),
        (r"/freezes", "freeze"),
        (r"/releases", "release"),
        (r"/advisories", "publish"),
        (r"/advisories/([^/]+)/exploited", "flag"),
        (r"/deployments/([^/]+)/scans", "scan"),
        (r"/deployments/([^/]+)/changes", "change"),
        (r"/plans", "plan"),
    ],
}


def route(method, path):
    for pattern, action in ROUTES.get(method, ()):
        match = re.fullmatch(pattern, path)
        if match:
            return action, unquote(match[1]) if match.lastindex else None
    raise Error(404, "not_found")


def single(headers, name):
    values = headers.get_all(name, [])
    return values[0] if len(values) == 1 else ""


class Service:
    def __init__(self, filename):
        self.lock = Lock()
        self.log = Journal(filename)

    def dispatch(self, method, target, headers, raw):
        path, _, query = target.partition("?")
        if method == "GET" and path == "/dashboard":
            return 200, DASHBOARD
        if method == "GET" and path == "/health":
            return 200, b'{"status":"ok"}'
        try:
            with self.lock:
                if method == "POST" and path == "/_test/reset":
                    config = decode(raw)
                    validation.reset(config)
                    self.log.reset(config)
                    return 204, b""
                if method == "GET" and path == "/_test/export":
                    return 200, self.log.export()
                if method == "POST" and path == "/_test/import":
                    self.log.restore(decode(raw))
                    return 204, b""
                fleet = self.log.fleet
                caller = fleet.identify(single(headers, "Authorization"))
                action, name = route(method, path)
                if method == "GET":
                    fleet.authorize(caller, action, name)
                    require(not raw)
                    return 200, encode(fleet.read(caller, action, name, query))
                key = single(headers, "Idempotency-Key")
                return self.write(caller, key, path, action, name, raw)
        except Error as exc:
            status, body = exc.response()
            return status, encode(body)

    def write(self, caller, key, path, action, name, raw):
        fleet = self.log.fleet
        # A named caller's first refusal is durable too. Preserve precedence
        # even when this request also has a used key or a malformed body.
        earlier = None
        try:
            fleet.authorize(caller, action, name)
        except Error as exc:
            earlier = exc
        if not 1 <= len(key) <= 200:
            raise earlier or Error()

        fingerprint = None
        try:
            data = decode(raw)
            fingerprint = sha256(encode([path, data], canonical=True)).hexdigest()
            if not earlier:
                eco = fleet.advisory(name)["ecosystem"] if action == "amend" else None
                validation.request(action, data, eco)
        except (Error, RecursionError):
            earlier = earlier or Error()

        previous = self.log.lookup(caller, key)
        if previous:
            if earlier:
                raise earlier
            identity, status, payload = previous
            if identity != fingerprint:
                conflict("idempotency_key_reuse")
            return status, payload

        day = detail = None
        try:
            if earlier:
                raise earlier
            status, result = fleet.prepare(caller, action, name, data)
            day = data["day"]
            detail = data.get("token")
            # A late scan can be absent from its own response. Retain the
            # reported inventory for replay, even when the list was empty.
            if action == "scan" and result["deployment"]["last_scan_day"] > day:
                detail = data["packages"]
        except Error as exc:
            status, result = exc.response()
        payload = encode(result)
        meta = [caller, key, fingerprint, status, action, day, detail]
        self.log.commit(meta, payload, result)
        return status, payload


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_message(self, *args):
        # Do not copy request targets or headers into service logs.
        pass

    def read_body(self):
        transfers = self.headers.get_all("Transfer-Encoding", [])
        lengths = self.headers.get_all("Content-Length", [])
        if transfers:
            require(not lengths and len(transfers) == 1 and transfers[0].lower() == "chunked")
            body = bytearray()
            while True:
                line = self.rfile.readline(65537)
                require(line.endswith(b"\r\n"))
                size = line[:-2].partition(b";")[0]
                require(re.fullmatch(rb"[0-9A-Fa-f]+", size))
                n = int(size, 16)
                if not n:
                    while True:
                        trailer = self.rfile.readline(65537)
                        require(trailer.endswith(b"\r\n"))
                        if trailer == b"\r\n":
                            return bytes(body)
                body.extend(self.rfile.read(n))
                require(self.rfile.read(2) == b"\r\n")
        if not lengths:
            return b""
        require(len(lengths) == 1 and re.fullmatch("[0-9]+", lengths[0]))
        n = int(lengths[0])
        body = self.rfile.read(n)
        require(len(body) == n)
        return body

    def handle_api(self):
        try:
            try:
                raw = self.read_body()
            except (Error, OverflowError, ValueError):
                self.close_connection = True
                raw = b"\x00"  # Framing fault. Authorization still takes priority.
            status, payload = self.server.service.dispatch(self.command, self.path, self.headers, raw)
            self.send_response(status)
            if status != 204:
                mime = "text/html; charset=utf-8" if payload is DASHBOARD else "application/json"
                self.send_header("Content-Type", mime)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                if payload is DASHBOARD:
                    self.send_header("Content-Security-Policy",
                                     "default-src 'none'; connect-src 'self'; "
                                     "style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                                     "base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
                self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if payload:
                self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    do_GET = do_POST = handle_api


class Server(ThreadingHTTPServer):
    request_queue_size = 128
    daemon_threads = True


if __name__ == "__main__":
    service = Service("exposure.sqlite")
    with Server(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler) as server:
        server.service = service
        server.serve_forever()
