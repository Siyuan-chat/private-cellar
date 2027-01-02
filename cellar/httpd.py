"""Loopback transport. No cookies, redirects, proxy headers or access logs."""

import json
import os
import secrets
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote
from .application import uid
from . import catalog
from .approval import LocalService, InventoryRead
from .contracts import error_response, response_base
from .domain import Command, Error
from .identity import require, SCOPES, READ, PREVIEW, LOCATION, Credential


def fields(data, *names):
    require(type(data) is dict and set(data) == set(names), "INVALID_INPUT")


def parse_command(cmd):
    require(type(cmd) is dict, "INVALID_INPUT")
    if "slots" in cmd:
        require(type(cmd["slots"]) is list, "INVALID_INPUT")
        cmd["slots"] = tuple(cmd["slots"])
    return Command(**cmd)


def unique(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "INVALID_INPUT")
    return data


class Server(ThreadingHTTPServer):
    daemon_threads = False

    def __init__(self, app, port):
        self.app = app
        self.codes = {}
        self.tokens = {}
        self.slots = threading.BoundedSemaphore(24)
        super().__init__(("127.0.0.1", port), Handler)
        self.origin = "http://127.0.0.1:" + str(self.server_port)

    def server_bind(self):
        # No DNS resolution, even for the local hostname.
        socket.socket.bind(self.socket, self.server_address)
        self.server_address = self.socket.getsockname()
        self.server_name, self.server_port = self.server_address

    def process_request(self, request, address):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        request.settimeout(5)
        super().process_request(request, address)

    def process_request_thread(self, *args):
        try:
            super().process_request_thread(*args)
        finally:
            self.slots.release()

    def handle_error(self, *args):
        pass

    def prune(self):
        a = self.app
        a.sweep()
        for k, (_, _, end) in list(self.codes.items()):
            if a.clock() >= end:
                del self.codes[k]
        for k, t in list(self.tokens.items()):
            if t not in a.sessions:
                del self.tokens[k]

    def issue(self, kind, value):
        self.prune()
        require(len(self.codes) < 128)
        code = secrets.token_urlsafe(24)
        self.codes[code] = (kind, value, self.app.clock() + 120)
        return dict(code=code)

    def owner_code(self):
        with self.app.lock:
            self.codes = {k: v for k, v in self.codes.items() if v[0] != "owner"}
            return self.issue("owner", None)["code"]

    def login(self, kind, data):
        fields(data, "code")
        a = self.app
        with a.lock:
            self.prune()
            require(len(self.tokens) < 256)
            entry = self.codes.pop(data["code"], None)
            require(entry and kind == entry[0])
            if kind == "owner":
                session = a.unlock()
            else:
                owner, ticket, client = entry[1]
                a.owner_only(owner)
                if ticket:
                    session = a.authenticate(a.exchange(ticket))
                else:
                    require(client in a.registrations(owner))
                    cid = client["client_id"]
                    session = a.authenticate(Credential(cid, a.vault[cid]))
            token = secrets.token_urlsafe(32)
            self.tokens[token] = session
            return dict(token=token)

    def is_owner(self, token):
        with self.app.lock:
            t = self.tokens.get(token)
            return t in self.app.sessions and self.app.sessions[t][0] is None

    def route(self, method, parts, token, data, key, request_id):
        a = self.app
        post = method == "POST"
        if not post and parts == ["health"]:
            return dict(running=True, verified=False)
        if post and parts in (["session", "owner"], ["session", "client"]):
            return self.login(parts[1], data)
        with a.lock:
            self.prune()
            t = self.tokens.get(token)
            g = a.check(t)
            if post and parts == ["logout"]:
                fields(data)
                if g:
                    del a.sessions[t]
                else:
                    a.logout(t)
                return dict(logged_out=True)
        if parts[0] == "owner":
            require(g is None)
            if parts[1:2] == ["catalog"]:
                return catalog.handle(a, t, parts[2:], post, data)
            if parts == ["owner", "view"]:
                if post:
                    fields(data, "view")
                    require(type(data["view"]) is str, "INVALID_INPUT")
                return a.view_preference(t, data.get("view"))
            if post and parts == ["owner", "proposals"]:
                fields(data, "command", "snapshot_version")
                return a.owner_propose(
                    t,
                    parse_command(data["command"]),
                    data["snapshot_version"],
                    request_id,
                )
            return self.owner(t, parts[1:], post, data)
        if not post and parts == ["capabilities"]:
            scopes = g.scopes if g else SCOPES
            return dict(
                scopes=sorted(scopes),
                owner=g is None,
                actions=["open", "finish"]
                + (["move", "receive"] if LOCATION in scopes else [])
                if {READ, PREVIEW} <= scopes and g
                else [],
            )
        if post and parts in (["inventory", "search"], ["inventory", "counts"]):
            totals = parts[1] == "counts"
            require(
                data.keys()
                <= ({"filters"} if totals else {"filters", "sort", "limit", "cursor"}),
                "INVALID_INPUT",
            )
            require(
                "filters" not in data or type(data["filters"]) is dict, "INVALID_INPUT"
            )
            return a.search_read(t, totals=totals, **data)
        if not post and parts in (["locations"], ["history"], ["inventory"]):
            return a.inventory_read(t, parts[0])
        if not post and parts[0] == "inventory" and len(parts) == 2:
            return a.inventory_read(t, "inventory", parts[1])
        if post and parts == ["proposals"]:
            require(g is not None)
            refresh = data.pop("refresh", False)
            fields(data, "command")
            return a._call(
                t,
                "preview",
                command=parse_command(data["command"]),
                refresh=refresh,
                request_id=request_id,
            )
        if not post and (
            (len(parts) == 2 and parts[0] in ("proposals", "operations"))
            or (len(parts) == 3 and parts[0] == "operations" and parts[2] == "result")
        ):
            if not g and parts[0] == "proposals":
                return a.inspect(t, parts[1])
            require(g and key, "RESULT_UNAVAILABLE")
            result = a._call(
                t, "result", key=unquote(key, errors="strict"), operation_id=parts[1]
            )
            if len(parts) == 3:
                return result
            if "command_id" in result:
                return dict(status="committed", operation_id=parts[1])
            return result
        raise Error("NOT_FOUND")

    def owner(self, t, p, post, data):
        a = self.app
        if not post:
            if p == ["clients"]:
                return a.registrations(t)
            if p in (["approvals"], ["results"]):
                return a.owner_read(t, p[0])
            if len(p) == 2 and p[0] == "approvals":
                return a.inspect(t, p[1])
        elif p == ["storage", "verify"]:
            fields(data)
            return a.owner_read(t, "verify")
        elif p == ["clients"]:
            fields(data, "scopes")
            require(type(data["scopes"]) is list, "INVALID_INPUT")
            with a.lock:
                offer = a.offer(t, data["scopes"])
                return dict(
                    self.issue("client", (t, a.authorize(t, offer), None)),
                    client_id=offer.client_id,
                )
        elif len(p) == 3 and p[0] == "clients":
            if p[2] == "revoke":
                fields(data)
                a.revise(t, p[1])
                return dict(revoked=True)
            if p[2] == "connect":
                with a.lock:
                    require(
                        data.get("client_id") == p[1]
                        and type(data.get("scopes")) is list
                    )
                    data["scopes"] = tuple(data["scopes"])
                    a.confirm_registration(t, data)
                    return self.issue("client", (t, None, data.copy()))
        elif (
            len(p) == 3
            and p[0] == "approvals"
            and p[2] in ("approve-execute", "reject")
        ):
            fields(data, "proposal_digest")
            view = a.inspect(t, p[1])
            require(
                data["proposal_digest"] == view["proposal_digest"], "PREVIEW_MISMATCH"
            )
            return a.decide(
                t, view, "reject" if p[2] == "reject" else "approve_execute"
            )
        raise Error("NOT_FOUND")


STATIC = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/app.css": ("app.css", "text/css"),
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_error(self, *args, **kwargs):
        self.close_connection = True
        self.reply(400, b'{"error":{"code":"INVALID_INPUT"}}')

    def reply(self, status, raw, mime="application/json"):
        self.send_response_only(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; connect-src 'self'; script-src 'self'; style-src 'self'; img-src data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(raw)

    def dispatch(self):
        self.close_connection = True
        response = response_base(uid())
        status = 200
        try:
            h = self.headers
            for name in (
                "Host",
                "Origin",
                "Sec-Fetch-Site",
                "Authorization",
                "Content-Length",
                "Content-Type",
                "X-Cellar",
                "X-Cellar-Key",
            ):
                require(len(h.get_all(name, [])) <= 1)
            require(
                h.get("Host") == self.server.origin[7:] and "Transfer-Encoding" not in h
            )
            require(h.get("Origin", self.server.origin) == self.server.origin)
            require(h.get("Sec-Fetch-Site", "none") in ("none", "same-origin"))
            require(self.command in ("GET", "POST"))
            if self.command == "GET" and self.path in STATIC:
                file, mime = STATIC[self.path]
                return self.reply(
                    200, (Path(__file__).with_name("web") / file).read_bytes(), mime
                )
            require(h.get("X-Cellar") == "1")
            require(
                self.path.startswith("/api/v1/") and "?" not in self.path, "NOT_FOUND"
            )
            parts = self.path[8:].split("/")
            auth = h.get("Authorization", "")
            token = auth[7:] if auth.startswith("Bearer ") else ""
            if (
                parts[0] == "owner"
                or parts == ["session", "owner"]
                or (token and self.server.is_owner(token))
            ):
                require(
                    "Origin" in h
                    or (
                        self.command == "GET"
                        and h.get("Sec-Fetch-Site") == "same-origin"
                    )
                )
            data = {}
            if self.command == "POST":
                require(
                    h.get("Content-Type", "").lower() == "application/json",
                    "INVALID_INPUT",
                )
                size = int(h.get("Content-Length", "0"))
                limit = (
                    6000000
                    if parts == ["owner", "catalog", "preview"]
                    and self.server.is_owner(token)
                    else 65536
                )
                require(0 < size <= limit, "INVALID_INPUT")
                raw = self.rfile.read(size)
                require(len(raw) == size, "INVALID_INPUT")
                data = json.loads(raw.decode(), object_pairs_hook=unique)
                require(type(data) is dict, "INVALID_INPUT")
            result = self.server.route(
                self.command,
                parts,
                token,
                data,
                h.get("X-Cellar-Key"),
                response["request_id"],
            )
            if isinstance(result, InventoryRead):
                response["snapshot_version"] = result.version
                result = result.data
            payload = response["data"] = result
            if isinstance(payload, dict):
                response["snapshot_version"] = payload.get(
                    "snapshot_version",
                    payload.get(
                        "committed_snapshot_version", response["snapshot_version"]
                    ),
                )
                bottles = payload.get("bottles", [])
                if parts[0] == "inventory" and "id" in payload:
                    bottles = [payload]
                response["evidence"] = [
                    b["id"] + "@" + str(b["version"]) for b in bottles
                ]
        except Exception as exc:
            if isinstance(exc, (ValueError, TypeError, RecursionError, OverflowError)):
                exc = Error("INVALID_INPUT")
            error = error_response(exc)
            response["error"] = error
            code = error["code"]
            status = (
                429
                if code == "RESOURCE_LIMIT"
                else 403
                if code == "FORBIDDEN"
                else 404
                if code in ("RESULT_UNAVAILABLE", "NOT_FOUND", "PREVIEW_NOT_FOUND")
                else 400
                if code == "INVALID_INPUT"
                else 503
                if code
                in (
                    "DATABASE_BUSY",
                    "STORAGE_ERROR",
                    "INVALID_RECEIPT",
                    "REPLAY_MISMATCH",
                    "MEDIA_VALIDATION_UNAVAILABLE",
                    "CORRUPT_STORAGE",
                )
                else 409
            )
        self.reply(status, json.dumps(response).encode())

    do_GET = do_POST = do_OPTIONS = dispatch


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Private Cellar · local approvals")
    parser.add_argument("--register", action="store_true", help="首次登记本机 Owner")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    if not all(
        (Path(__file__).with_name("web") / file).is_file()
        for file, _ in STATIC.values()
    ):
        print(
            "UI_NOT_BUILT: npm --prefix frontend run build; reinstall wheel",
            file=sys.stderr,
        )
        return 1
    os.umask(0o077)
    try:
        with open("/dev/tty", "w") as tty, open("/dev/tty") as reader:
            a = LocalService(
                Path.home() / ".private-cellar" / "cellar.sqlite3", create=args.register
            )
            try:
                with Server(a, args.port) as server:
                    thread = threading.Thread(target=server.serve_forever, daemon=True)
                    thread.start()
                    try:
                        while True:
                            print(
                                server.origin,
                                "\nOwner 一次性登录码（120 秒）",
                                server.owner_code(),
                                "\n回车刷新登录码，输入 q 退出",
                                file=tty,
                                flush=True,
                            )
                            if reader.readline() in ("", "q\n"):
                                break
                    finally:
                        server.shutdown()
            finally:
                a.close()
    except KeyboardInterrupt:
        return
    except Exception as exc:
        print(error_response(exc)["code"], file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
