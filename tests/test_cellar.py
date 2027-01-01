import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from cellar.application import Service
from cellar.domain import Command, Error


def offline(event, args):
    if event.startswith("socket."):
        raise AssertionError("network disabled")


sys.addaudithook(offline)


class Inventory(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.path = self.home / ".private-cellar" / "cellar.sqlite3"
        self.service = Service(self.path, "local", lambda _: True)
        self.init = Command("init", "start", capacity=2)
        self.receive = Command(
            "receive", "batch", wine="虚构星谷", vintage="NV", slots=(1, 2)
        )

    def cli(self, *args, fail=False, authorize=True):
        # Inject the test adapter in this child only.
        script = """import sys
def block(event,args):
    if event.startswith('socket.'):
        raise AssertionError('offline')
sys.addaudithook(block)
import cellar.cli as cli
"""
        if authorize:
            script += "cli.confirm=lambda _:True\n"
        p = subprocess.run(
            [sys.executable, "-c", script + "sys.exit(cli.main())", *args, "--json"],
            env=dict(os.environ, HOME=str(self.home)),
            input="YES\n",
            text=True,
            capture_output=True,
        )
        self.assertEqual(p.returncode, int(fail), p.stderr)
        return json.loads(p.stdout)["error" if fail else "data"]

    def test_restart(self):
        self.assertEqual(
            self.cli("init", "--key", "i", authorize=False, fail=True)["code"],
            "FORBIDDEN",
        )
        self.cli("init", "--key", "i", "--preview")
        self.assertFalse(self.path.exists())
        self.cli("init", "--key", "i")
        args = ("receive", "--key", "r", "--wine", "星谷", "--slots", "1", "2")
        data = self.cli(*args)
        a, b = data["bottles"]
        self.assertNotEqual(a["id"], b["id"])
        self.assertEqual(a["release_id"], b["release_id"])

        def check(h, s, o):
            self.assertEqual(
                self.cli("list")["counts"], dict(held=h, sealed=s, occupied=o)
            )

        check(2, 2, 2)
        self.cli("open", a["id"], "--key", "o", "--expected-version", "1")
        check(2, 1, 2)
        self.cli(
            "move", a["id"], "--to", "outside", "--key", "m", "--expected-version", "2"
        )
        check(2, 1, 1)
        self.cli("finish", a["id"], "--key", "f", "--expected-version", "3")
        check(1, 1, 1)
        self.assertEqual(self.cli(*args), data)
        history = self.cli("history", "--verify")
        self.assertTrue(history["verified"])
        self.assertEqual(len(history["events"]), 6)
        self.assertEqual(history["counts"], self.cli("list")["counts"])

    def test_errors(self):
        run = self.service.execute
        with self.assertRaisesRegex(Error, "NOT_INITIALIZED"):
            run(self.receive)
        run(self.init)
        run(self.receive, preview=True)
        self.assertFalse(self.service.read()[1]["bottles"])
        b = run(self.receive)[1]["bottles"][0]["id"]
        for action, version, to, code in [
            ("finish", 1, None, "INVALID_TRANSITION"),
            ("move", 1, "2", "SLOT_CONFLICT"),
            ("open", 2, None, "STALE_VERSION"),
            ("move", 1, "3", "INVALID_INPUT"),
        ]:
            with self.assertRaisesRegex(Error, code):
                run(
                    Command(
                        action,
                        "x",
                        bottle_id=b,
                        expected_version=version,
                        destination=to,
                    )
                )
        cmd = Command("open", "o", bottle_id=b, expected_version=1)
        run(cmd)
        run(Command("finish", "f", bottle_id=b, expected_version=2))
        self.assertEqual(run(cmd)[0], 3)
        self.assertEqual(self.service.read()[1]["counts"]["occupied"], 1)
        for action in ("open", "finish", "move"):
            with self.assertRaisesRegex(Error, "INVALID_TRANSITION"):
                run(
                    Command(
                        action,
                        "x",
                        bottle_id=b,
                        expected_version=3,
                        destination="outside" if action == "move" else None,
                    )
                )
        with self.assertRaisesRegex(Error, "IDEMPOTENCY_CONFLICT"):
            run(Command("init", "start", capacity=3))
        with self.assertRaisesRegex(Error, "ALREADY_INITIALIZED"):
            run(Command("init", "other", capacity=2))

    def test_expiry(self):
        self.service.execute(self.init)
        with patch("cellar.application.monotonic", side_effect=[1, 301]):
            with self.assertRaisesRegex(Error, "APPROVAL_EXPIRED"):
                self.service.execute(self.receive)
        self.assertEqual(self.service.read()[0], 1)

    def test_rollback(self):
        self.service.execute(self.init)
        with sqlite3.connect(self.path) as db:
            db.execute("""CREATE TRIGGER stop BEFORE INSERT ON receipt
                           BEGIN SELECT RAISE(ABORT,'test'); END""")
            with self.assertRaises(sqlite3.IntegrityError):
                self.service.execute(self.receive)
            for table, n in [
                ("release", 0),
                ("bottle", 0),
                ("event", 1),
                ("receipt", 1),
            ]:
                self.assertEqual(
                    db.execute("SELECT count(*) FROM " + table).fetchone()[0], n
                )
            db.execute("DROP TRIGGER stop")
            self.service.execute(self.receive)
            db.execute("UPDATE bottle SET state='opened'")
        db.close()
        with self.assertRaisesRegex(Error, "REPLAY_MISMATCH"):
            self.service.read(True, True)

    def race(self, keys):
        self.service.execute(Command("init", "i", capacity=1))
        barrier = threading.Barrier(2, timeout=5)

        def approve(_):
            barrier.wait()
            return True

        def worker(key):
            try:
                return Service(self.path, "local", approve).execute(
                    Command("receive", key, wine="虚构", vintage="unknown", slots=(1,))
                )[1]["command_id"]
            except Error as exc:
                return exc.code

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(worker, keys))
        self.assertEqual(len(self.service.read(True, True)[1]["events"]), 2)
        self.assertEqual(len(self.service.read()[1]["bottles"]), 1)
        return results

    def test_last_slot(self):
        self.assertEqual(self.race(["a", "b"]).count("STALE_VERSION"), 1)

    def test_same_key(self):
        a, b = self.race(["a", "a"])
        self.assertEqual(a, b)

    def test_validation(self):
        self.assertEqual(
            self.cli("init", "--key", "k", "--capacity", "0", fail=True)["code"],
            "INVALID_INPUT",
        )
        self.service.execute(self.init)
        for slots in ((1, 1), (0,), (3,), ()):
            with self.assertRaises(Error):
                self.service.execute(
                    Command("receive", "bad", wine="合成", vintage="NV", slots=slots)
                )
        self.assertEqual(self.service.read()[0], 1)
        with sqlite3.connect(self.path) as db:
            for sql in ("DELETE FROM event", "UPDATE event SET kind='move'"):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(sql)
            db.execute("PRAGMA user_version=2")
        db.close()
        with self.assertRaisesRegex(Error, "UNSUPPORTED_SCHEMA"):
            self.service.read()

    def test_move_between_slots(self):
        self.service.execute(self.init)
        b = self.service.execute(
            Command("receive", "r", wine="合成", vintage="2020", slots=(1,))
        )[1]["bottles"][0]
        self.service.execute(
            Command("move", "m", bottle_id=b["id"], expected_version=1, destination="2")
        )
        self.assertEqual(self.service.read()[1]["bottles"][0]["slot"], 2)
        self.assertTrue(self.service.read(True, True)[1]["verified"])
