"""Offline maintenance. No overwrite or in-place downgrade."""

import argparse
import fcntl
from hashlib import sha256
from contextlib import ExitStack
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile
from . import infra
from .application import checked_state
from .domain import Error


def verify(db):
    if (
        db.execute("pragma integrity_check").fetchone()[0] != "ok"
        or db.execute("pragma foreign_key_check").fetchone()
    ):
        raise Error("CORRUPT_STORAGE")
    checked_state(db)
    if infra.revision(db) is not None:
        for key, raw in db.execute("SELECT id,data FROM media_asset"):
            if sha256(raw).hexdigest() != key:
                raise Error("CORRUPT_STORAGE")
        if db.execute("""SELECT 1 FROM media_link m WHERE NOT EXISTS
                (SELECT 1 FROM bottle WHERE id=m.target) AND NOT EXISTS
                (SELECT 1 FROM release WHERE id=m.target)""").fetchone():
            raise Error("CORRUPT_STORAGE")
    return db.execute("pragma user_version").fetchone()[0], infra.snapshot(db)


def copy_verified(path, dest):
    if dest.exists() or any(
        Path(str(dest) + suffix).exists() for suffix in ("-wal", "-journal", "-shm")
    ):
        raise FileExistsError
    with infra.transaction(path) as (src, _):
        expected = verify(src)
        with NamedTemporaryFile(dir=dest.parent) as tmp:
            tmp_path = Path(tmp.name)
            with closing(sqlite3.connect(tmp_path)) as out:
                src.backup(out)
            with infra.transaction(tmp_path) as (copy, _):
                if verify(copy) != expected:
                    raise Error("CORRUPT_STORAGE")
            os.link(tmp_path, dest)
            fd = os.open(dest.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    return expected


def upgrade(path, dest):
    with ExitStack() as stack:
        lock = path.with_name(path.name + ".authority") / "lock"
        if lock.exists():
            handle = stack.enter_context(lock.open("rb"))
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        db, _ = stack.enter_context(infra.transaction(path, write=True))
        version, snapshot = verify(db)
        if version == 2:
            return "already v2"
        if copy_verified(path, dest) != (version, snapshot):
            raise Error("STALE_VERSION")
        infra.install(db, 2)
        infra.validate_schema(db, 2)
        if verify(db) != (2, snapshot):
            raise Error("CORRUPT_STORAGE")
    return "v2 verified"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["upgrade", "backup", "restore", "verify"])
    parser.add_argument("file", nargs="?", type=Path)
    args = parser.parse_args()
    path = Path.home() / ".private-cellar" / "cellar.sqlite3"
    try:
        if args.action == "verify":
            with infra.transaction(path) as (db, _):
                print(verify(db))
        elif args.action == "upgrade":
            print(upgrade(path, args.file or path.with_suffix(".v1.bak")))
        elif not args.file:
            parser.error("backup/restore requires file")
        elif args.action == "backup":
            print(copy_verified(path, args.file))
        else:
            print(copy_verified(args.file, path))
    except (Error, sqlite3.Error, OSError, ValueError) as exc:
        parser.exit(1, getattr(exc, "code", "COPY_OR_STORAGE_ERROR") + "\n")
