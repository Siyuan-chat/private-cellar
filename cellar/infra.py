import json
from functools import lru_cache

import sqlite3
from contextlib import contextmanager, closing
from pathlib import Path
from .domain import Bottle, Error

BUSY_TIMEOUT = 2.0


@contextmanager
def transaction(path, write=False, init=False):
    if not path.exists() and not (init and write):
        if init:
            yield None, True
            return
        raise Error("NOT_INITIALIZED")
    if init and write:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    mode = "rwc" if init and write else "rw" if write else "ro"
    with closing(
        sqlite3.connect(
            path.absolute().as_uri() + "?mode=" + mode,
            timeout=BUSY_TIMEOUT,
            uri=True,
            isolation_level=None,
        )
    ) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0 and init:
                if db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                    raise Error("CORRUPT_STORAGE")
                if not write:
                    yield None, True
                    return
                for step in range(1, MAX_SUPPORTED_SCHEMA + 1):
                    install(db, step)
            elif version not in range(1, MAX_SUPPORTED_SCHEMA + 1):
                raise Error("UNSUPPORTED_SCHEMA" if version else "NOT_INITIALIZED")
            validate_schema(db, version or MAX_SUPPORTED_SCHEMA)
            yield db, version == 0


def snapshot(db):
    return (
        db.execute("SELECT coalesce(max(snapshot),0) FROM receipt").fetchone()[0]
        if db
        else 0
    )


def bottles(db):
    rows = db.execute("""SELECT b.id,release_id,wine,vintage,slot,state,version
                         FROM bottle b LEFT JOIN release r ON r.id=b.release_id ORDER BY b.rowid""")
    return [Bottle(**row) for row in rows]


def revision(db):
    if db.execute("pragma user_version").fetchone()[0] >= 2:
        return db.execute("select revision from domain_revision").fetchone()[0]


def save(db, b):
    if (b.slot or b.state == "finished") and revision(db) is not None:
        db.execute("DELETE FROM bottle_location_detail WHERE id=?", (b.id,))
    db.execute(
        """INSERT INTO bottle VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
               state=excluded.state,slot=excluded.slot,version=excluded.version""",
        (b.id, b.release_id, b.state, b.slot, b.version),
    )


def events(db):
    return [
        dict(row, payload=decode(row["payload"]))
        for row in db.execute("SELECT * FROM event ORDER BY sequence")
    ]


def decode(raw, code="CORRUPT_STORAGE"):
    try:
        obj = json.loads(raw)
        if not isinstance(obj, dict):
            raise ValueError
        return obj
    except (ValueError, TypeError, RecursionError):
        raise Error(code) from None


def capacity(db):
    rows = db.execute("SELECT capacity FROM cabinet").fetchall()
    if len(rows) != 1 or type(rows[0][0]) is not int or not 1 <= rows[0][0] <= 10**9:
        raise Error("CORRUPT_STORAGE")
    return rows[0][0]


MAX_SUPPORTED_SCHEMA = 3


def install(db, step):
    sql = ""
    for line in (
        Path(__file__).with_name(f"{step:03d}.sql").read_text().splitlines(True)
    ):
        sql += line
        if sqlite3.complete_statement(sql):
            db.execute(sql)
            sql = ""


def layout(db):
    return dict(db.execute("SELECT name,sql FROM sqlite_master WHERE sql IS NOT NULL"))


@lru_cache(None)
def expected(version):
    with closing(sqlite3.connect(":memory:")) as db:
        for step in range(1, version + 1):
            install(db, step)
        return layout(db)


def validate_schema(db, version):
    actual = layout(db)
    if (
        (version < 3 and "tasting_session" in actual)
        or any(actual.get(k) != v for k, v in expected(version).items())
        or (version == 1 and "domain_revision" in actual)
    ):
        raise Error("CORRUPT_STORAGE")
    if (
        version >= 2
        and not db.execute("SELECT 1 FROM domain_revision WHERE id=1").fetchone()
    ):
        raise Error("CORRUPT_STORAGE")
