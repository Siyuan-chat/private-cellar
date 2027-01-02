import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
from cellar import schema, infra
from cellar.application import Service
from cellar.domain import Command, Error


class Migration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test"
        self.copy = self.path.with_suffix(".backup")
        self.s = Service(self.path, "local", lambda _: True)
        with patch.object(infra, "MAX_SUPPORTED_SCHEMA", 1):
            self.s.execute(Command("init", "i", capacity=2))

    def sql(self, sql):
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            return db.execute(sql).fetchone()

    def test_publication_sync(self):
        for source, dest in [
            (self.path, self.copy),
            (self.copy, self.path.with_suffix(".restored")),
        ]:
            with (
                patch.object(schema.os, "fsync", side_effect=OSError),
                self.assertRaisesRegex(Error, "PUBLICATION_UNCONFIRMED"),
            ):
                schema.copy_verified(source, dest)
            self.assertTrue(dest.exists())
            with self.assertRaises(FileExistsError):
                schema.copy_verified(source, dest)
            with infra.transaction(dest) as (db, _):
                self.assertEqual(schema.verify(db), (1, 1))

    def test_copy_failure(self):
        class BrokenSource:
            def backup(self, target):
                raise sqlite3.OperationalError("injected")

        with (
            patch.object(infra, "transaction") as transaction,
            patch.object(schema, "verify", return_value=(1, 1)),
        ):
            transaction.return_value.__enter__.return_value = (BrokenSource(), False)
            with self.assertRaises(sqlite3.OperationalError):
                schema.copy_verified(self.path, self.copy)
        self.assertFalse(self.copy.exists())

    def test_replaced_target(self):
        def replace(fd):
            replacement = self.path.with_suffix(".other")
            replacement.write_bytes(b"other")
            replacement.replace(self.copy)
            raise OSError

        with (
            patch.object(schema.os, "fsync", side_effect=replace),
            self.assertRaisesRegex(Error, "PUBLICATION_UNCONFIRMED"),
        ):
            schema.copy_verified(self.path, self.copy)
        self.assertEqual(self.copy.read_bytes(), b"other")

    def test_prepublication_failures(self):
        with (
            patch.object(schema.os, "link", side_effect=OSError),
            self.assertRaises(OSError),
        ):
            schema.copy_verified(self.path, self.copy)
        self.assertFalse(self.copy.exists())
        with (
            patch.object(
                schema, "verify", side_effect=[(1, 1), Error("CORRUPT_STORAGE")]
            ),
            self.assertRaisesRegex(Error, "CORRUPT_STORAGE"),
        ):
            schema.copy_verified(self.path, self.copy)
        self.assertFalse(self.copy.exists())
        with (
            patch.object(schema.os, "fsync", side_effect=OSError),
            self.assertRaisesRegex(Error, "PUBLICATION_UNCONFIRMED"),
        ):
            schema.upgrade(self.path, self.copy)
        self.assertEqual(self.sql("pragma user_version"), (1,))

    def test_interrupted(self):
        install = infra.install

        def interrupt(db, step):
            install(db, step)
            raise RuntimeError

        with patch.object(infra, "install", side_effect=interrupt):
            with self.assertRaises(RuntimeError):
                schema.upgrade(self.path, self.copy)
        self.assertEqual(self.sql("pragma user_version"), (1,))
        self.assertTrue(self.copy.exists())
        self.assertTrue(self.s.read(True, True)[1]["verified"])

    def test_invalid(self):
        for v in [2, 3, 4]:
            self.sql(f"pragma user_version={v}")
            before = self.path.read_bytes()
            with self.assertRaises(Error):
                schema.upgrade(self.path, self.copy)
            self.assertEqual(before, self.path.read_bytes())
        self.sql("pragma user_version=1")
        self.sql("update receipt set key='changed'")
        with self.assertRaises(Error):
            schema.upgrade(self.path, self.copy)
        self.sql("drop trigger immutable_update")
        with self.assertRaisesRegex(Error, "CORRUPT_STORAGE"):
            schema.upgrade(self.path, self.copy)
        self.assertFalse(self.copy.exists())

    def test_restore(self):
        schema.upgrade(self.path, self.copy)
        self.assertEqual(self.sql("pragma user_version"), (3,))
        schema.upgrade(self.path, self.copy)
        with self.assertRaises(FileExistsError):
            schema.copy_verified(self.copy, self.path)
        self.sql("drop table media_link")
        with self.assertRaises(Error):
            self.s.read()
