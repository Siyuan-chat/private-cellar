"""Run separately in a network namespace with only lo enabled."""

import http.client
import json
import tempfile
import unittest
import threading
from pathlib import Path
from cellar.application import Service
from cellar.domain import Command
from cellar.approval import LocalService
from cellar.httpd import Server

CMD = dict(
    action="receive",
    wine="<script>private-sentinel</script>",
    vintage="NV",
    slots=[1, 2],
    idempotency_key="r",
)


class Loopback(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / ".private-cellar" / "cellar.sqlite3"
        self.cli = Service(self.path, "local", lambda _: True)
        self.cli.execute(Command("init", "i", capacity=getattr(self, "capacity", 4)))
        self.vault = {}
        self.now = 0
        self.start(True)

    def start(self, create=False):
        self.app = LocalService(
            self.path, self.vault, create=create, clock=lambda: self.now
        )
        self.addCleanup(self.app.close)
        self.server = Server(self.app, 0)
        self.addCleanup(self.server.server_close)
        self.assertEqual(self.server.socket.getsockname()[0], "127.0.0.1")
        worker = threading.Thread(target=self.server.serve_forever, args=(0.02,))
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)
        self.origin = "http://127.0.0.1:" + str(self.server.server_port)
        code = self.server.owner_code()
        self.o = self.call("/session/owner", body=dict(code=code))["token"]
        self.call("/session/owner", body=dict(code=code), status=403)

    def call(
        self,
        path,
        token=None,
        body=None,
        status=200,
        headers=None,
        verb=None,
        envelope=False,
    ):
        c = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        h = {"X-Cellar": "1", "Content-Type": "application/json", "Origin": self.origin}
        if token:
            h["Authorization"] = "Bearer " + token
        h.update(headers or {})
        try:
            c.request(
                verb or ("GET" if body is None else "POST"),
                "/api/v1" + path,
                None if body is None else json.dumps(body),
                {k: v for k, v in h.items() if v is not None},
            )
            r = c.getresponse()
            self.assertIsNone(r.getheader("Access-Control-Allow-Origin"))
            self.assertEqual(r.getheader("Cache-Control"), "no-store")
            doc = json.load(r)
            if type(status) is tuple:
                self.assertIn(r.status, status)
                return r.status
            self.assertEqual(r.status, status, doc.get("error", {}).get("code"))
            if envelope:
                return doc
            return doc.get("data") if status == 200 else doc["error"]["code"]
        finally:
            c.close()

    def pair(self, scopes=None):
        offer = self.call(
            "/owner/clients",
            self.o,
            dict(
                scopes=scopes
                if scopes is not None
                else [
                    "inventory.read",
                    "inventory.preview",
                    "inventory.location.read",
                    "inventory.history.read",
                    "result.read",
                ]
            ),
        )
        return self.call(
            "/session/client", body=dict(code=offer["code"]), headers={"Origin": None}
        )["token"]

    def test_owner_inventory(self):
        client = self.pair()
        v = self.call("/inventory", self.o, envelope=True)["snapshot_version"]
        body = dict(snapshot_version=v, command=CMD)
        for path, data in [
            ("/owner/proposals", body),
            ("/owner/view", dict(view="rack")),
        ]:
            self.call(path, client, data, 403)
        self.assertEqual(self.call("/owner/view", self.o), "wall")
        self.call("/owner/view", self.o, dict(view="../invalid"), 400)
        self.call("/owner/view", self.o, dict(view="rack"))
        self.assertEqual(self.call("/owner/view", self.o), "rack")
        path = "/owner/proposals"
        proposal = self.call(path, self.o, body)
        self.assertEqual(self.call(path, self.o, body), proposal)
        self.assertFalse(self.call("/inventory", self.o)["bottles"])
        self.call(path, self.o, dict(body, snapshot_version=v + 1), 409)
        self.assertEqual(len(self.call("/owner/approvals", self.o)["items"]), 1)

    def test_boundary(self):
        self.assertFalse(self.call("/health")["verified"])
        c = self.pair()
        for h in [
            {"Host": "other.test"},
            {"Origin": "null"},
            {"Origin": "https://example.invalid"},
            {"X-Cellar": None},
            {"Sec-Fetch-Site": "cross-site"},
        ]:
            self.call("/inventory", c, status=403, headers=h)
        self.call("/owner/clients", self.o, status=403, headers={"Origin": None})
        self.call("/inventory", "bad", status=403)
        self.call("/inventory", c, verb="OPTIONS", status=403)
        self.call("/proposals", c, dict(command=CMD, role="owner"), 400)
        self.call("/owner/clients", c, status=403)
        self.call("/owner/storage/verify", c, {}, 403)
        self.call("/logout", self.o, {})
        self.call("/owner/approvals", self.o, status=403)

    def test_approve_restart(self):
        c = self.pair()
        op = self.call("/proposals", c, dict(command=CMD))["operation_id"]
        route = "/owner/approvals/" + op
        self.assertEqual(self.call("/inventory/counts", c)["held"], 0)
        p = self.call(route, self.o)
        click = dict(proposal_digest=p["proposal_digest"])
        self.call(route + "/approve-execute", c, click, 403)
        self.call(route + "/approve-execute", self.o, dict(proposal_digest="bad"), 409)
        self.call(route + "/approve-execute", self.o, status=404)
        result = self.call(route + "/approve-execute", self.o, click)
        self.assertEqual(result["bottles"], p["after"]["bottles"])
        self.assertEqual(self.call("/owner/storage/verify", self.o, {})["events"], 3)
        self.server.shutdown()
        self.app.close()
        self.start()
        self.call("/inventory", c, status=403)
        entry = self.call("/owner/clients", self.o)[0]
        url = "/owner/clients/" + entry["client_id"]
        code = self.call(url + "/connect", self.o, entry)["code"]
        c = self.call("/session/client", body=dict(code=code))["token"]
        path = "/operations/" + op + "/result"
        self.assertEqual(
            self.call(path, c, headers={"X-Cellar-Key": "r"})["command_id"], op
        )
        self.call(path, c, headers={"X-Cellar-Key": "wrong"}, status=404)
        self.assertEqual(self.call("/owner/results", self.o)[0]["command_id"], op)
        self.call(url + "/revoke", self.o, {})
        self.call("/inventory", c, status=403)

    def test_codes_and_logout(self):
        ticket = self.call("/owner/clients", self.o, dict(scopes=["inventory.read"]))
        self.call("/session/owner", body=dict(code=ticket["code"]), status=403)
        self.call(
            "/session/client", body=dict(code=self.server.owner_code()), status=403
        )
        self.call("/owner/clients", self.o, dict(scopes=["inventory.commit"]), 403)
        c = self.pair()
        self.call("/commands/commit", c, {}, 404)
        self.call("/agent/approve", c, {}, 404)
        self.call(
            "/owner/clients", self.o, dict(scopes=[]), 403, headers={"Origin": None}
        )
        self.call(
            "/session/client",
            body=dict(code="bad"),
            status=400,
            headers={"Content-Type": "text/plain"},
        )
        code = self.server.owner_code()
        self.now = 121
        self.call("/session/owner", body=dict(code=code), status=403)
        pending = self.call("/proposals", c, dict(command=CMD))
        self.call("/logout", self.o, {})
        self.call(
            "/owner/approvals/" + pending["operation_id"] + "/approve-execute",
            self.o,
            {},
            403,
        )
        self.assertEqual(self.cli.read()[1]["counts"]["held"], 0)

    def test_assets_and_logs(self):
        import contextlib
        import io

        log = io.StringIO()
        with contextlib.redirect_stderr(log), contextlib.redirect_stdout(log):
            c = self.pair()
            self.call("/proposals", c, dict(command=CMD))
            self.call("/inventory?private-sentinel", c, status=404)
            for path in ("/", "/app.css", "/app.js"):
                conn = http.client.HTTPConnection(
                    *self.server.server_address, timeout=4
                )
                conn.request("GET", path)
                r = conn.getresponse()
                self.assertIn(
                    "frame-ancestors 'none'", r.getheader("Content-Security-Policy")
                )
                self.assertEqual(r.status, 200)
                raw = r.read()
                if path == "/":
                    self.assertIn(b'src="/app.js"', raw)
                    self.assertIn(b'href="/app.css"', raw)
                else:
                    self.assertGreater(len(raw), 500)
                conn.close()
        self.assertEqual(log.getvalue(), "")

    def test_rejection_expiry_conflict(self):
        c = self.pair()

        def proposal():
            op = self.call("/proposals", c, dict(command=CMD, refresh=True))[
                "operation_id"
            ]
            view = self.call("/proposals/" + op, self.o)
            return "/owner/approvals/" + op + "/", dict(
                proposal_digest=view["proposal_digest"]
            )

        route, click = proposal()
        self.assertEqual(self.call(route + "reject", self.o, click), "rejected")
        self.call(route + "approve-execute", self.o, click, 404)
        route, click = proposal()
        self.now = 300
        self.assertEqual(
            self.call(route + "approve-execute", self.o, click, 409), "APPROVAL_EXPIRED"
        )
        route, click = proposal()
        self.cli.execute(
            Command("receive", "else", wine="test", vintage="NV", slots=(4,))
        )
        self.assertEqual(
            self.call(route + "approve-execute", self.o, click, 409), "STALE_VERSION"
        )
        self.assertEqual(self.call("/locations", c)["occupied"][0]["slot"], 4)
        self.now = 901
        self.call("/inventory", c, status=403)
        self.call("/owner/results", self.o, status=403)

    def test_permissions_and_race(self):
        from concurrent.futures import ThreadPoolExecutor

        c = self.pair()
        limited = self.pair(
            [
                "inventory.read",
                "inventory.history.read",
                "inventory.preview",
                "result.read",
            ]
        )
        self.assertNotIn("commit", str(self.call("/capabilities", c)))
        self.call("/locations", limited, status=403)
        self.call("/proposals", limited, dict(command=CMD), 403)
        op = self.call("/proposals", c, dict(command=CMD))["operation_id"]
        url = "/operations/" + op
        key = {"X-Cellar-Key": "r"}
        self.call(url, limited, headers=key, status=404)
        self.assertEqual(self.call(url, c, headers=key)["status"], "pending")
        digest = self.call("/owner/approvals", self.o)["items"][0]["proposal_digest"]

        def decide(_):
            return (
                self.call(
                    "/owner/approvals/" + op + "/approve-execute",
                    self.o,
                    dict(proposal_digest=digest),
                    status=(200, 404),
                )
                == 200
            )

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(decide, range(2))), 1)
        self.assertEqual(self.call(url, c, headers=key)["status"], "committed")
        self.assertEqual(self.call("/history", limited), [])
        self.assertEqual(len(self.call("/history", c)), 2)
        b = self.call("/inventory", limited)["bottles"][0]
        self.assertNotIn("slot", self.call("/inventory/" + b["id"], limited))
        self.assertNotIn("occupied", self.call("/inventory/counts", limited))
        self.assertEqual(
            [e["kind"] for e in self.cli.read(True, True)[1]["events"]],
            ["init", "receive", "receive"],
        )

    def test_integrity(self):
        from cellar.infra import transaction

        c = self.pair()
        op = self.call("/proposals", c, dict(command=CMD))["operation_id"]
        url = "/owner/approvals/" + op
        p = self.call(url, self.o)
        with transaction(self.path, write=True) as (db, _):
            db.execute("UPDATE receipt SET result='{}'")
        for route, who, data in [
            ("/inventory", c, None),
            ("/owner/storage/verify", self.o, {}),
            ("/owner/results", self.o, None),
            (
                url + "/approve-execute",
                self.o,
                dict(proposal_digest=p["proposal_digest"]),
            ),
        ]:
            self.assertEqual(self.call(route, who, data, 503), "INVALID_RECEIPT")
        self.assertFalse(self.call("/health")["verified"])


if __name__ == "__main__":
    unittest.main()
