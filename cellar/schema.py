"""Offline maintenance. No overwrite or in-place downgrade."""

import argparse
import fcntl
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
    checked_state(db, full=True)
    return db.execute("pragma user_version").fetchone()[0], infra.snapshot(db)


def copy_verified(path, dest):
    if dest.exists() or any(
        Path(str(dest) + suffix).exists() for suffix in ("-wal", "-journal", "-shm")
    ):
        raise FileExistsError
    # Once linked, a pathname may already belong to another process. Never
    # unlink it on a sync failure, even after an inode comparison (TOCTOU).
    published = False
    try:
        with ExitStack() as stack:
            fd = os.open(dest.parent, os.O_RDONLY)
            stack.callback(os.close, fd)
            with NamedTemporaryFile(dir=dest.parent) as tmp:
                tmp_path = Path(tmp.name)
                with infra.transaction(path) as (src, _):
                    expected = verify(src)
                    with closing(sqlite3.connect(tmp_path)) as out:
                        src.backup(out)
                with infra.transaction(tmp_path) as (copy, _):
                    if verify(copy) != expected:
                        raise Error("CORRUPT_STORAGE")
                os.link(tmp_path, dest)
                published = True
            # Persist both the new name and removal of the staging name.
            os.fsync(fd)
    except OSError:
        if published:
            raise Error("PUBLICATION_UNCONFIRMED") from None
        raise
    return expected


def upgrade(path, dest):
    with ExitStack() as stack:
        lock = path.with_name(path.name + ".authority") / "lock"
        if lock.exists():
            handle = stack.enter_context(lock.open("rb"))
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        db, _ = stack.enter_context(infra.transaction(path, write=True))
        version, snapshot = verify(db)
        if version == 3:
            return "already v3"
        if copy_verified(path, dest) != (version, snapshot):
            raise Error("STALE_VERSION")
        for step in range(version + 1, 4):
            infra.install(db, step)
        infra.validate_schema(db, 3)
        if verify(db) != (3, snapshot):
            raise Error("CORRUPT_STORAGE")
    return "v3 verified"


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
            print(upgrade(path, args.file or path.with_suffix(".before-v3.bak")))
        elif not args.file:
            parser.error("backup/restore requires file")
        elif args.action == "backup":
            print(copy_verified(path, args.file))
        else:
            print(copy_verified(args.file, path))
    except (Error, sqlite3.Error, OSError, ValueError) as exc:
        code = getattr(exc, "code", "COPY_OR_STORAGE_ERROR")
        if code == "PUBLICATION_UNCONFIRMED":
            parser.exit(
                1,
                code
                + " · 目标可能已存在，持久性未确认。请保持停服，核验目标，勿覆盖或直接重试。\n",
            )
        parser.exit(1, code + "\n")
