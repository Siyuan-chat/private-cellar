import json
import sqlite3
from contextlib import contextmanager, closing
from pathlib import Path
from .domain import Bottle, Error


@contextmanager
def transaction(path, write=False, init=False):
    if not path.exists() and not (init and write):
        if init:
            yield None
            return
        raise Error("NOT_INITIALIZED")
    if init and write:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    mode = "rwc" if init and write else "rw" if write else "ro"
    with closing(
        sqlite3.connect(
            path.absolute().as_uri() + "?mode=" + mode, uri=True, isolation_level=None
        )
    ) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0 and init:
                if not write:
                    yield None
                    return
                # executescript would implicitly commit the migration early.
                sql = ""
                for line in (
                    Path(__file__).with_name("001.sql").read_text().splitlines(True)
                ):
                    sql += line
                    if sqlite3.complete_statement(sql):
                        db.execute(sql)
                        sql = ""
            elif version != 1:
                raise Error("UNSUPPORTED_SCHEMA" if version else "NOT_INITIALIZED")
            yield db


def snapshot(db):
    return (
        db.execute("SELECT coalesce(max(snapshot),0) FROM receipt").fetchone()[0]
        if db
        else 0
    )


def bottles(db):
    rows = db.execute("""SELECT b.id,release_id,wine,vintage,slot,state,version
                         FROM bottle b JOIN release r ON r.id=b.release_id ORDER BY b.rowid""")
    return [Bottle(**row) for row in rows]


def save(db, b):
    db.execute(
        """INSERT INTO bottle VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
               state=excluded.state,slot=excluded.slot,version=excluded.version""",
        (b.id, b.release_id, b.state, b.slot, b.version),
    )


def events(db):
    return [
        dict(row, payload=json.loads(row["payload"]))
        for row in db.execute("SELECT * FROM event ORDER BY sequence")
    ]
