import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import patch
from cellar import application as app
from cellar.domain import Command, Error
from cellar.approval import LocalService
from cellar.identity import SCOPES
from test_integrity import state

CMD = Command("receive", "r", wine="合成", vintage="NV", slots=(1, 2))


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "demo.db"
        self.cli = app.Service(self.path, "local", lambda _: True)
        self.cli.execute(Command("init", "i", capacity=4))
        self.vault = {}
        self.now = 0
        self.start(True)
        self.cred, self.agent = self.pair()
        self.before = state(self.path)

    def start(self, create=False):
        self.s = LocalService(
            self.path, self.vault, create=create, clock=lambda: self.now
        )
        self.addCleanup(self.s.close)
        self.o = self.s.unlock()

    def entry(self):
        return next(
            row
            for row in self.s.registrations(self.o)
            if row["client_id"] == self.cred.client_id
        )

    def pair(self, scopes=SCOPES):
        offer = self.s.offer(self.o, scopes)
        ticket = self.s.authorize(self.o, offer)
        cred = self.s.exchange(ticket)
        with self.assertRaises(Error):
            self.s.exchange(ticket)
        return cred, self.s.connect(cred)

    def pending(self, cmd=CMD, **kw):
        p = self.agent.call("preview", command=cmd, **kw)
        return self.s.inspect(self.o, p["operation_id"])

    def lookup(self, p, key="r", client=None):
        return (client or self.agent).call(
            "result", key=key, operation_id=p["preview_id"]
        )

    def approve(self, p):
        return self.s.decide(self.o, p, "approve_execute")

    def test_A01_A04_A09_A17_A24_A25(self):
        p = self.pending(request_id="one")
        self.assertEqual(p, self.pending(request_id="two"))
        self.assertEqual(state(self.path), self.before)
        for method in ("commit", "approve", "execute", "sql", "pair"):
            with self.assertRaises(Error):
                self.agent.call(method)
        with self.assertRaises(Error):
            self.s.decide(self.agent, p, "approve_execute")
        a = self.approve(p)
        self.assertEqual(a["bottles"], p["after"]["bottles"])
        self.assertEqual(a["command_id"], p["preview_id"])
        self.assertEqual(len(set(p["allocated_ids"])), 2)
        self.cli.execute(replace(CMD, idempotency_key="next", slots=(3,)))
        saved = state(self.path)
        self.assertEqual(self.lookup(p)["counts"], a["counts"])
        self.assertTrue(self.agent.call("preview", command=CMD)["replayed"])
        with self.assertRaisesRegex(Error, "CONFLICT"):
            self.pending(replace(CMD, wine="other"))
        _, other = self.pair()
        for bad, key, c in [
            (p, "wrong", None),
            (dict(p, preview_id=app.uid()), "r", None),
            (p, "r", other),
        ]:
            with self.assertRaisesRegex(Error, "RESULT_UNAVAILABLE"):
                self.lookup(bad, key, c)
        self.assertEqual(other.call("history"), [])
        self.assertEqual(state(self.path), saved)
        q = other.call("preview", command=replace(CMD, slots=(4,)))
        self.approve(self.s.inspect(self.o, q["operation_id"]))
        self.assertEqual(len(state(self.path)["receipt"]), 4)

    def test_A06_A07_A10_A28(self):
        p = self.pending()
        with self.assertRaises(Error):
            self.approve(dict(p, allocated_ids=[]))
        q = self.pending(refresh=True)
        with self.assertRaises(Error):
            self.approve(p)
        self.s.decide(self.o, q, "reject")
        with self.assertRaises(Error):
            self.approve(q)
        with self.assertRaises(Error):
            self.pending()
        r = self.pending(refresh=True)
        self.now = 300
        with self.assertRaisesRegex(Error, "EXPIRED"):
            self.approve(r)
        self.assertEqual(state(self.path), self.before)

    def test_A08_A15_A20(self):
        persist = app._persist
        for fault in ("time", "write", "revoke"):
            p = self.pending(refresh=True)
            ready, go = Event(), Event()

            def stop(*args):
                result = persist(*args)
                ready.set()
                self.assertTrue(go.wait(5))
                if fault == "write":
                    raise sqlite3.OperationalError("private")
                return result

            with patch.object(app, "_persist", stop), ThreadPoolExecutor(1) as pool:
                job = pool.submit(self.approve, p)
                self.assertTrue(ready.wait(5))
                if fault == "time":
                    self.now += 300
                if fault == "revoke":
                    self.s.revise(self.o, self.cred.client_id)
                go.set()
                with self.assertRaisesRegex(
                    Error,
                    dict(
                        time="APPROVAL_EXPIRED",
                        write="STORAGE_ERROR",
                        revoke="FORBIDDEN",
                    )[fault],
                ):
                    job.result()
            self.assertEqual(state(self.path), self.before)
            with self.assertRaises(Error):
                self.approve(p)
            if fault == "write":
                self.assertEqual(self.lookup(p)["status"], "failed")
        with self.assertRaises(Error):
            self.agent.call("list")
        self.s.close()
        self.start()
        with self.assertRaises(Error):
            self.s.connect(self.cred)

    def test_A11_A12(self):
        p = self.pending()
        self.cli.execute(replace(CMD, idempotency_key="r", slots=(3,)))
        with self.assertRaisesRegex(Error, "STALE_VERSION"):
            self.approve(p)
        p = self.pending(refresh=True)
        del self.agent
        with ThreadPoolExecutor(4) as pool:
            jobs = [pool.submit(self.approve, p) for _ in range(4)]
        self.assertEqual(sum(j.exception() is None for j in jobs), 1)
        self.assertEqual(len(state(self.path)["event"]), 4)
        self.assertEqual(
            self.s.connect(self.cred).call("preview", command=CMD)["command_id"],
            p["preview_id"],
        )

    def test_A13_A26(self):
        with self.assertRaises(Error):
            LocalService(self.path, self.vault)
        with self.assertRaises(Error):
            self.s.connect(replace(self.cred, secret="bad"))
        with self.assertRaises(Error):
            self.s.offer(self.o, ["inventory.commit"])
        with self.assertRaises(Error):
            self.agent.call("list", principal="local")
        with self.assertRaises(Error):
            self.pair([])[1].call("list")
        ticket = self.s.authorize(self.o, self.s.offer(self.o))
        p = self.pending()
        self.now = 901
        with self.assertRaises(Error):
            self.s.exchange(ticket)
        with self.assertRaises(Error):
            self.agent.call("list")
        with self.assertRaises(Error):
            self.approve(p)
        self.s.close()
        self.start()
        self.s.confirm_registration(self.o, self.entry())
        self.agent = self.s.connect(self.cred)
        with self.assertRaises(Error):
            self.approve(p)
        with self.assertRaisesRegex(Error, "RESULT_UNAVAILABLE"):
            self.lookup(p)
        self.assertNotEqual(self.pending()["preview_id"], p["preview_id"])
        self.vault.clear()
        with self.assertRaises(Error):
            self.agent.call("list")
        self.s.close()
        with self.assertRaises(Error):
            self.start()

    def test_A14_crash(self):
        self.s.close()
        for stage in ("before", "after"):
            child = subprocess.run(
                [sys.executable, "-c", CRASH, stage],
                input=json.dumps([str(self.path), self.vault, vars(self.cred)]),
                text=True,
                capture_output=True,
                timeout=15,
            )
            self.assertEqual(child.returncode, 43)
            p = json.loads(child.stdout)
            self.start()
            self.s.confirm_registration(self.o, self.entry())
            self.agent = self.s.connect(self.cred)
            saved = state(self.path)
            if stage == "before":
                self.assertEqual(saved, self.before)
                with self.assertRaises(Error):
                    self.lookup(p)
                self.s.close()
            else:
                self.assertEqual(saved["snapshot_version"], 2)
                self.assertEqual(len(saved["event"]), 3)
                self.assertEqual(self.lookup(p)["bottles"], p["after"]["bottles"])
                self.assertTrue(self.agent.call("preview", command=CMD)["replayed"])
                self.assertEqual(saved, state(self.path))

    def test_A16(self):
        self.approve(self.pending())
        new = replace(CMD, idempotency_key="new", slots=(3,))
        p = self.pending(new)
        with app.infra.transaction(self.path, write=True) as (db, _):
            db.execute("UPDATE receipt SET result='{}' WHERE key='r'")
        bad = state(self.path)
        for op in (
            lambda: self.pending(),
            lambda: self.pending(new),
            lambda: self.approve(p),
            lambda: self.agent.call("list"),
        ):
            with self.assertRaisesRegex(Error, "INVALID_RECEIPT"):
                op()
            self.assertEqual(state(self.path), bad)

    def test_A18_redaction(self):
        p = self.pending()
        bottle = self.approve(p)["bottles"][0]
        self.s.revise(self.o, self.cred.client_id, SCOPES - {"inventory.location.read"})
        with self.assertRaises(Error):
            self.lookup(p)
        self.agent = self.s.connect(self.cred)
        cmd = Command("open", "o", bottle_id=bottle["id"], expected_version=1)
        short = self.agent.call("preview", command=cmd)
        self.approve(self.s.inspect(self.o, short["operation_id"]))
        for data in (
            self.lookup(p),
            short,
            self.lookup(short, "o"),
            self.agent.call("history"),
            self.agent.call("list"),
        ):
            self.assertNotRegex(json.dumps(data), "slot|occupied|actor|principal")
        for opts in (
            dict(sort="slot"),
            dict(filters=dict(slot=1)),
            dict(filters=dict(cost=1)),
        ):
            with self.assertRaisesRegex(Error, "FORBIDDEN"):
                self.agent.call("list", **opts)
        for slot in [1, 4, 99]:
            with self.assertRaisesRegex(Error, "FORBIDDEN"):
                self.pending(replace(CMD, slots=(slot,)))
        self.s.revise(self.o, self.cred.client_id, ["inventory.read"])
        self.agent = self.s.connect(self.cred)
        with self.assertRaisesRegex(Error, "RESULT_UNAVAILABLE"):
            self.lookup(p)
        with self.assertRaises(Error):
            self.agent.call("history")

    def test_A19_A29(self):
        for copy in (True, False):
            p = self.pending()
            other = self.path.with_name("other.db")
            if copy:
                shutil.copyfile(self.path, other)
            else:
                app.Service(other, "local", lambda _: True).execute(
                    Command("init", "i", capacity=4)
                )
            saved = state(other)
            os.replace(other, self.path)
            with self.assertRaises(Error):
                self.approve(p)
            self.assertEqual(state(self.path), saved)
            self.s.close()
            if copy:
                self.start()
                self.s.confirm_registration(self.o, self.entry())
                self.agent = self.s.connect(self.cred)
                with self.assertRaises(Error):
                    self.approve(p)
        with self.assertRaises(Error):
            self.start()

    def test_revoke_before_marker(self):
        p = self.pending()
        with (
            patch.object(Path, "touch", side_effect=OSError),
            self.assertRaisesRegex(Error, "STORAGE_ERROR"),
        ):
            self.s.revise(self.o, self.cred.client_id)
        with self.assertRaises(Error):
            self.approve(p)
        with self.assertRaises(Error):
            self.agent.call("list")
        self.s.close()
        with self.assertRaises(Error):
            self.start()
        self.assertEqual(state(self.path), self.before)

    def test_first_write_unavailable(self):
        with (
            patch("os.write", side_effect=OSError("private")),
            self.assertRaisesRegex(Error, "^STORAGE_ERROR$"),
        ):
            self.s.revise(self.o, self.cred.client_id)
        with self.assertRaises(Error):
            self.agent.call("list")
        self.s.close()
        self.start()
        with self.assertRaises(Error):
            self.s.connect(self.cred)
        with self.assertRaises(Error):
            self.s.reconnect(self.o, self.cred.client_id)
        with self.assertRaises(Error):
            self.s.confirm_registration(self.agent, self.entry())
        self.s.revise(self.o, self.cred.client_id)
        self.s.close()
        self.start()
        with self.assertRaises(Error):
            self.s.confirm_registration(self.o, self.entry())

    def test_AUTH_F02_to_F08(self):
        self.cli.execute(replace(CMD, slots=(4,)))
        self.before = state(self.path)
        for fault in ("marker_sync", "temporary", "replace", "replace_sync", "cleanup"):
            with self.subTest(fault=fault):
                p = self.pending()
                if fault.endswith("sync"):
                    failure = patch.object(
                        self.s,
                        "sync_directory",
                        side_effect=([None] if fault == "replace_sync" else [])
                        + [OSError()],
                    )
                elif fault == "temporary":
                    failure = patch(
                        "cellar.identity.write_registry", side_effect=OSError()
                    )
                else:
                    failure = patch.object(
                        Path,
                        "unlink" if fault == "cleanup" else "replace",
                        side_effect=OSError(),
                    )
                with failure, self.assertRaisesRegex(Error, "STORAGE_ERROR"):
                    self.s.revise(self.o, self.cred.client_id)
                with self.assertRaises(Error):
                    self.agent.call("list")
                self.s.close()
                with self.assertRaises(Error):
                    self.start()
                self.s = LocalService(
                    self.path, self.vault, revoke_all_on_recovery=True
                )
                self.addCleanup(self.s.close)
                self.o = self.s.unlock()
                with self.assertRaises(Error):
                    self.approve(p)
                with self.assertRaises(Error):
                    self.s.connect(self.cred)
                self.assertEqual(state(self.path), self.before)
                self.cred, self.agent = self.pair()

    def test_pending_limit_and_stale_refresh(self):
        for i in range(64):
            self.pending(replace(CMD, idempotency_key=str(i)))
        with self.assertRaises(Error):
            self.pending()
        self.cli.execute(replace(CMD, slots=(4,)))
        self.pending(replace(CMD, idempotency_key="0"), refresh=True)
        self.now = 301
        self.pending()
        self.assertEqual(len(self.s.active), 1)

    def test_memory(self):
        p = self.pending()
        b = self.approve(p)["bottles"][0]
        self.assertFalse(self.s.active)
        cmd = Command("open", "a", bottle_id=b["id"], expected_version=1)
        for i in range(10):
            q = self.pending(replace(cmd, idempotency_key=str(i)))
            self.s.decide(self.o, q, "reject")
        self.assertFalse(self.s.active)
        self.assertFalse(self.s.status)
        q = self.pending(cmd)
        self.s.offer(self.o)
        self.s.authorize(self.o, self.s.offer(self.o))
        self.now = 310
        self.lookup(p)
        self.assertFalse(self.s.active or self.s.offers or self.s.tickets)
        with self.assertRaises(Error):
            self.pending(cmd)
        with self.assertRaisesRegex(Error, "CONFLICT"):
            self.pending(replace(cmd, expected_version=2))
        self.pending(cmd, refresh=True)
        with self.assertRaises(Error):
            self.approve(q)
        self.s.revise(self.o, self.cred.client_id)
        self.assertFalse(self.s.active)
        self.now = 901
        self.s.unlock()
        self.assertEqual(len(self.s.sessions), 1)

    def test_registry_and_logout(self):
        p = self.pending()
        self.s.logout(self.o)
        with self.assertRaises(Error):
            self.approve(p)
        self.o = self.s.unlock()
        self.assertEqual(self.entry()["client_id"], self.cred.client_id)
        self.assertNotIn(self.cred.secret, self.s.file.read_text())
        self.assertNotIn(self.cred.secret, repr(self.cred))
        self.s.close()
        self.start()
        self.s.confirm_registration(self.o, self.entry())
        self.agent = self.s.reconnect(self.o, self.cred.client_id)
        self.assertEqual(self.agent.call("list")["bottles"], [])
        with patch.object(Path, "replace", side_effect=OSError):
            with self.assertRaisesRegex(Error, "STORAGE_ERROR"):
                self.s.revise(self.o, self.cred.client_id)
        with self.assertRaises(Error):
            self.agent.call("list")
        self.s.close()
        with self.assertRaises(Error):
            self.start()

    def test_backend_failure(self):
        from cellar.vault import SystemVault

        key = app.uid()
        vault = SystemVault()
        with (
            patch("cellar.vault.sys.platform", "linux"),
            patch("cellar.vault.subprocess.run", side_effect=OSError) as run,
        ):
            with self.assertRaises(Error):
                vault[key] = "synthetic-secret"
            self.assertNotIn("synthetic-secret", str(run.call_args.args))
        with (
            patch("cellar.vault.sys.platform", "darwin"),
            patch("cellar.vault.c.CDLL") as lib,
        ):
            lib.return_value.SecKeychainFindGenericPassword.return_value = -1
            with self.assertRaises(Error):
                vault[key]

    def test_cancel_and_repair(self):
        p = self.pending()
        self.assertEqual(self.s.decide(self.o, p, "cancel"), "cancelled")
        with self.assertRaises(Error):
            self.approve(p)
        q = self.pending(refresh=True)
        self.approve(q)
        self.s.revise(self.o, self.cred.client_id)
        _, other = self.pair()
        with self.assertRaisesRegex(Error, "RESULT_UNAVAILABLE"):
            self.lookup(q, client=other)
        self.assertEqual(other.call("history"), [])

    def test_unknown_response(self):
        from contextlib import contextmanager

        p = self.pending()
        original = self.s.verified

        @contextmanager
        def drop(write):
            with original(write) as data:
                yield data
                raise OSError

        with (
            patch.object(self.s, "verified", drop),
            self.assertRaisesRegex(Error, "STORAGE_ERROR"),
        ):
            self.approve(p)
        saved = state(self.path)
        with self.assertRaises(Error):
            self.agent.call("commit", operation_id=p["preview_id"])
        self.assertEqual(self.lookup(p)["command_id"], p["preview_id"])
        self.assertTrue(
            self.agent.call("preview", command=CMD, refresh=True)["replayed"]
        )
        self.assertEqual(state(self.path), saved)

    def test_owner_tty(self):
        import io
        import pty
        from cellar.terminal import review, pair

        master, slave = pty.openpty()
        self.addCleanup(os.close, master)

        def respond():
            import select

            for prompt, answer in [
                (b"allow this client.", b"pair"),
                (b"cancel?", b"approve_execute"),
            ]:
                data = b""
                while prompt not in data:
                    if not select.select([master], [], [], 3)[0]:
                        os.write(master, b"cancel\n")
                        raise AssertionError("terminal timeout")
                    data += os.read(master, 4096)
                os.write(master, answer + b"\n")
            return data

        with (
            ThreadPoolExecutor(1) as pool,
            io.TextIOWrapper(io.FileIO(slave, "r+"), encoding="utf8") as term,
        ):
            output = pool.submit(respond)
            self.s.exchange(pair(self.s, self.o, [], term))
            p = self.pending()
            with self.assertRaises(Error):
                review(self.s, self.o, p["preview_id"], io.StringIO())
            self.assertEqual(
                review(self.s, self.o, p["preview_id"], term)["command_id"],
                p["preview_id"],
            )
            self.assertIn(p["proposal_digest"].encode(), output.result())


CRASH = """
import sys,os,json
from pathlib import Path
from contextlib import contextmanager
from cellar.approval import LocalService
from cellar.domain import Command
from cellar.identity import Credential
path,vault,cred=json.load(sys.stdin)
s=LocalService(Path(path),vault)
o=s.unlock()
s.confirm_registration(o,s.registrations(o)[0])
a=s.connect(Credential(**cred))
p=s.inspect(o,a.call("preview",command=Command("receive","r",wine="合成",vintage="NV",slots=(1,2)))["operation_id"])
print(json.dumps(p),flush=True)
original=s.verified
@contextmanager
def crash(write):
    with original(write) as (db,data):
        if sys.argv[1]=="before":
            db.set_trace_callback(lambda sql:os._exit(43) if sql=="COMMIT" else None)
        yield db,data
        if sys.argv[1]=="after":os._exit(43)
s.verified=crash
s.decide(o,p,"approve_execute")
"""
