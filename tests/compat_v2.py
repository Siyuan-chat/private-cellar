"""Exercise sealed v2 against the installed v3 wheel, synthetic DB only."""

import sys
import sqlite3
from pathlib import Path
from contextlib import closing
from cellar import schema
from cellar.application import Service
from cellar.domain import Command, Error

p = Path("synthetic.sqlite3")
s = Service(p, "local", lambda _: True)


def rows():
    with closing(sqlite3.connect(p)) as db:
        return [
            db.execute("select * from " + t).fetchall()
            for t in (
                "cabinet",
                "release",
                "bottle",
                "event",
                "receipt",
                "tag",
                "operation_record",
                "domain_revision",
            )
        ]


mode = sys.argv[1]
if mode == "seed":
    s.execute(Command("init", "i", capacity=5))
    s.execute(Command("receive", "r", wine="Demo", vintage="NV", slots=(1, 2)))
    from cellar.approval import LocalService
    from cellar.catalog import handle

    host = LocalService(p, {}, create=True)
    token = host.unlock()
    draft = handle(
        host,
        token,
        ["preview"],
        True,
        dict(
            snapshot_version=2,
            revision=0,
            command=dict(action="tag", name="Synthetic", color="wine"),
        ),
    )
    handle(host, token, ["approve"], True, dict(id=draft["id"], digest=draft["digest"]))
    host.close()
    Path("before").write_text(repr(rows()))
elif mode == "upgrade":
    from unittest.mock import patch
    from cellar import infra

    install = infra.install

    def stop(db, step):
        install(db, step)
        raise RuntimeError

    with patch.object(infra, "install", stop):
        try:
            schema.upgrade(p, Path("interrupted"))
        except RuntimeError:
            pass
        else:
            raise AssertionError
    assert repr(rows()) == Path("before").read_text()
    assert schema.upgrade(p, Path("old")) == "v3 verified"
    assert schema.upgrade(p, Path("old")) == "already v3"
    assert repr(rows()) == Path("before").read_text()
    assert schema.copy_verified(p, Path("saved")) == (3, 2)
elif mode == "reject":
    before = p.read_bytes()
    try:
        s.read(True, True)
    except Error as e:
        assert e.code == "UNSUPPORTED_SCHEMA"
    else:
        raise AssertionError
    assert before == p.read_bytes()
elif mode == "restore":
    p.rename("preserved")
    assert schema.copy_verified(Path("old"), p) == (2, 2)
elif mode == "verify":
    assert (
        s.read(True, True)[1]["verified"] and repr(rows()) == Path("before").read_text()
    )
    print("Sealed v2 to v3: interruption, upgrade, rejection and rollback passed")
