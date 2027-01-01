import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from cellar.application import Service
from cellar.domain import Command, Error

TABLES = ("cabinet", "release", "bottle", "event", "receipt")


def state(path):
    with closing(sqlite3.connect(path, timeout=0)) as db:
        # A competing writer can acquire the lock immediately after rejection.
        db.execute("BEGIN IMMEDIATE")
        return {
            **{
                table: db.execute(
                    "SELECT * FROM " + table + " ORDER BY rowid"
                ).fetchall()
                for table in TABLES
            },
            "snapshot_version": db.execute(
                "SELECT max(snapshot) FROM receipt"
            ).fetchone()[0],
        }


class Integrity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "synthetic.db"
        self.service = Service(self.path, "local", lambda _: True)
        run = self.service.execute
        run(Command("init", "i", capacity=2))
        self.original = Command("receive", "r", wine="合成", vintage="NV", slots=(1, 2))
        self.new = replace(self.original, idempotency_key="new")
        a, b = run(self.original)[1]["bottles"]
        for key, (action, bottle, version) in enumerate(
            [("open", a, 1), ("move", a, 2), ("finish", a, 3), ("move", b, 1)]
        ):
            run(
                Command(
                    action,
                    str(key),
                    bottle_id=bottle["id"],
                    expected_version=version,
                    destination="outside" if action == "move" else None,
                )
            )
        version, data = self.service.read(True, True)
        self.assertEqual(
            (version, data["counts"]), (6, dict(held=1, sealed=1, occupied=0))
        )

    def inject(self, sql, params=()):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(sql, params)

    def check_blocked(self, code, first=None):
        with self.assertRaisesRegex(Error, code):
            self.service.read(True, True)
        before = state(self.path)
        for cmd in (
            first or self.original,
            self.new,
            self.original,
            Command("init", "i", capacity=2),
        ):
            for preview in (False, True):
                try:
                    result = self.service.execute(cmd, preview)
                except Error as exc:
                    self.assertEqual(exc.code, code)
                else:
                    self.fail(
                        f"accepted {result[1]['response_kind']} {result[1].get('counts')}"
                    )
                self.assertEqual(state(self.path), before)

    def test_changed_key(self):
        self.inject("UPDATE receipt SET key='changed' WHERE key='r'")
        self.check_blocked("INVALID_RECEIPT")

    def test_empty_result(self):
        self.inject("UPDATE receipt SET result='{}' WHERE key='r'")
        self.check_blocked("INVALID_RECEIPT", self.new)

    def test_changed_projection(self):
        self.inject("UPDATE bottle SET state='opened' WHERE state='sealed'")
        self.check_blocked("REPLAY_MISMATCH", self.new)

    def test_bad_result_shapes(self):
        result = json.loads(state(self.path)["receipt"][1][3])
        result["counts"]["held"] = 1
        for value in (json.dumps(result), "{", "null", '{"counts":{}}'):
            self.inject("UPDATE receipt SET result=? WHERE key='r'", (value,))
            self.check_blocked("INVALID_RECEIPT")

    def test_missing_receipt(self):
        self.inject("DELETE FROM receipt WHERE key='r'")
        self.check_blocked("INVALID_RECEIPT")

    def test_snapshot_gap(self):
        self.inject("UPDATE receipt SET snapshot=10 WHERE snapshot=6")
        self.check_blocked("INVALID_RECEIPT")

    def test_wrong_command(self):
        self.inject("UPDATE receipt SET command_id='other' WHERE key='r'")
        self.check_blocked("INVALID_RECEIPT")

    def test_extra_bottle(self):
        self.inject(
            "INSERT INTO bottle SELECT 'extra',release_id,state,NULL,version FROM bottle LIMIT 1"
        )
        self.check_blocked("REPLAY_MISMATCH")

    def test_missing_bottle(self):
        self.inject("DELETE FROM bottle WHERE state='sealed'")
        self.check_blocked("REPLAY_MISMATCH")

    def test_during_confirmation(self):
        def approve(_):
            self.inject("UPDATE receipt SET result='{}' WHERE key='r'")
            self.after_injection = state(self.path)
            return True

        with self.assertRaisesRegex(Error, "INVALID_RECEIPT"):
            Service(self.path, "local", approve).execute(self.new)
        self.assertEqual(state(self.path), self.after_injection)

    def test_valid_retry_and_write(self):
        before = state(self.path)
        self.assertTrue(self.service.execute(self.original)[1]["replayed"])
        self.assertEqual(state(self.path), before)
        self.assertEqual(self.service.execute(self.new)[0], 7)
        self.assertTrue(self.service.read(True, True)[1]["verified"])
