"""Installed wheel and temporary local database only."""

import base64
import io
import unittest
from PIL import Image
import loopback
from cellar.domain import Command


class Catalog(loopback.Loopback):
    def setUp(self):
        super().setUp()
        self.path_api = "/owner/catalog"
        self.ids = [
            b["id"]
            for b in self.cli.execute(Command(**dict(loopback.CMD, slots=(1, 2))))[1][
                "bottles"
            ]
        ]

    def read(self):
        return self.call(self.path_api, self.o)

    def preview(self, status=200, **cmd):
        c = self.read()
        return self.call(
            self.path_api + "/preview",
            self.o,
            dict(
                snapshot_version=c["snapshot_version"],
                revision=c["revision"],
                command=cmd,
            ),
            status,
        )

    def apply(self, **cmd):
        p = self.preview(**cmd)
        return self.call(
            self.path_api + "/approve", self.o, dict(id=p["id"], digest=p["digest"])
        )

    def journal_case(self):
        buf = io.BytesIO()
        Image.new("RGB", (3, 4), "blue").save(buf, "PNG")
        return dict(
            action="tasting",
            id=None,
            request_key="alpha",
            day="2026-06-06",
            title="Demo",
            entries=[
                dict(
                    id=None,
                    bottle=self.ids[0],
                    fields=dict(notes="sample"),
                    photo=base64.b64encode(buf.getvalue()).decode(),
                    stock="none",
                )
            ],
        )

    def test_tasting_binding(self):
        import sqlite3
        from contextlib import closing
        from cellar.schema import copy_verified
        from cellar.domain import Error

        from hashlib import sha256
        from cellar.identity import canonical
        from cellar.application import uid

        cmd = self.journal_case()
        start = self.read()
        saved = self.apply(**cmd)
        legacy = sha256(
            canonical(
                [
                    saved["id"],
                    dict(
                        command=cmd,
                        revision=start["revision"],
                        snapshot_version=start["snapshot_version"],
                    ),
                ]
            ).encode()
        ).hexdigest()
        self.apply(action="tasting_delete", id=saved["id"], request_key="remove")
        c = self.read()
        body = dict(
            command=cmd, revision=c["revision"], snapshot_version=c["snapshot_version"]
        )
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            other = uid()
            cabinet = db.execute("SELECT id FROM cabinet").fetchone()[0]
            for table, col, value in [
                ("operation_record", "digest", legacy),
                (
                    "tasting_record",
                    "actor",
                    "/".join(("svc1", cabinet, other, other, other)),
                ),
                ("tasting_record", "request_key", "beta"),
                (
                    "tasting_record",
                    "actor",
                    db.execute("select actor from tasting_record")
                    .fetchone()[0]
                    .replace("svc1/", "svc2/"),
                ),
                ("tasting_record", "digest", "0" * 64),
                ("operation_record", "digest", "1" * 64),
                ("operation_record", "action", "tasting_delete"),
            ]:
                with self.subTest(field=table + "." + col):
                    old = db.execute(
                        f"SELECT {col} FROM {table} WHERE id=?", (saved["id"],)
                    ).fetchone()[0]
                    sql = f"UPDATE {table} SET {col}=? WHERE id=?"
                    db.execute(sql, (value, saved["id"]))
                    try:
                        before = self.path.read_bytes()
                        target = self.path.with_suffix(".invalid")
                        with self.assertRaisesRegex(Error, "CORRUPT_STORAGE"):
                            copy_verified(self.path, target)
                        self.assertFalse(target.exists())
                        self.assertEqual(
                            self.call(self.path_api + "/preview", self.o, body, 503),
                            "CORRUPT_STORAGE",
                        )
                        self.assertEqual(self.path.read_bytes(), before)
                        db.execute("BEGIN IMMEDIATE")
                        db.rollback()
                    finally:
                        db.execute(sql, (old, saved["id"]))
        self.assertEqual(self.preview(**cmd), saved)
        self.assertFalse(self.read()["tastings"])
        self.apply(**dict(cmd, request_key="retaste"))

    def test_tasting_retry_media(self):
        import sqlite3
        from contextlib import closing
        from unittest.mock import patch

        cmd = self.journal_case()
        saved = self.apply(**cmd)
        c = self.read()
        body = dict(
            command=cmd, revision=c["revision"], snapshot_version=c["snapshot_version"]
        )

        def reject(code):
            before = self.path.read_bytes()
            for _ in range(2):
                self.assertEqual(
                    self.call(self.path_api + "/preview", self.o, body, 503), code
                )
            self.assertEqual(self.path.read_bytes(), before)

        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            for col, bad in [("mime", "image/jpeg"), ("data", b"broken")]:
                with self.subTest(field=col):
                    old = db.execute(f"SELECT {col} FROM tasting_photo").fetchone()[0]
                    db.execute(f"UPDATE tasting_photo SET {col}=?", (bad,))
                    try:
                        reject("CORRUPT_STORAGE")
                    finally:
                        db.execute(f"UPDATE tasting_photo SET {col}=?", (old,))
            with patch.dict("sys.modules", {"PIL": None}):
                reject("MEDIA_VALIDATION_UNAVAILABLE")
            db.execute("BEGIN IMMEDIATE")
            db.rollback()
        self.assertEqual(self.preview(**cmd), saved)

    def test_tasting_mixed_rollback(self):
        import sqlite3
        from contextlib import closing

        cmd = self.journal_case()
        a, b = self.ids
        self.apply(action="place", id=a, location="fridge")
        e = cmd["entries"][0]
        self.apply(**dict(cmd, entries=[dict(e, stock="open")]))
        for mixed in (False, True):
            entries = [dict(e, stock="finish")]
            if mixed:
                entries.append(dict(e, bottle=b, stock="open"))
            p = self.preview(
                **dict(cmd, request_key="mixed" + str(mixed), entries=entries)
            )
            click = dict(id=p["id"], digest=p["digest"])
            with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
                db.execute(
                    "CREATE TRIGGER fail BEFORE INSERT ON tasting_record WHEN (SELECT count(*) FROM tasting_photo)>1 BEGIN SELECT RAISE(ABORT,'fail'); END"
                )
                before = list(db.iterdump())
                self.call(self.path_api + "/approve", self.o, click, (409, 503))
                self.assertEqual(before, list(db.iterdump()))
                db.execute("DROP TRIGGER fail")
        self.call(self.path_api + "/approve", self.o, click)
        self.assertNotIn(a, self.read()["places"])
        self.assertEqual(len(self.read()["tastings"]), 2)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(
                dict(db.execute("SELECT id,state FROM bottle")),
                {a: "finished", b: "opened"},
            )

    def test_tasting(self):
        import sqlite3
        from contextlib import closing

        buf = io.BytesIO()
        Image.new("RGB", (5, 6)).save(buf, "PNG")
        note = "<script>approve()</script>"
        a, b = self.ids
        entry = dict(
            id=None,
            bottle=a,
            fields=dict(notes=note),
            stock="open",
            photo=base64.b64encode(buf.getvalue()).decode(),
        )
        cmd = dict(
            action="tasting",
            id=None,
            request_key="quick-1",
            day="2026-01-01",
            title="Demo",
            entries=[entry, dict(entry, bottle=b, stock="none", photo=None)],
        )
        self.preview(400, **dict(cmd, day="2026-02-30"))
        self.preview(400, **dict(cmd, entries=[dict(entry, photo="YWJj")]))
        p = self.preview(**cmd)
        self.call(
            self.path_api + "/reject", self.o, dict(id=p["id"], digest=p["digest"])
        )
        self.assertFalse(self.read()["tastings"])
        saved = self.apply(**cmd)
        self.assertEqual(saved, self.preview(**cmd))
        data = self.read()
        t = data["tastings"][0]
        x, y = t["entries"]
        from cellar.schema import copy_verified
        from cellar import infra, tasting

        backup = self.path.with_suffix(".backup")
        restored = self.path.with_suffix(".restored")
        copy_verified(self.path, backup)
        copy_verified(backup, restored)
        with infra.transaction(restored) as (db, _):
            self.assertEqual(tasting.read(db), [t])
            self.assertEqual(
                db.execute("SELECT data FROM tasting_photo").fetchone()[0],
                buf.getvalue(),
            )
        self.call(self.path_api + "/photo/" + x["id"], self.pair(), status=403)
        self.assertEqual(x["fields"]["notes"], note)
        self.assertTrue(
            self.call(self.path_api + "/photo/" + x["id"], self.o).startswith(
                "data:image/png"
            )
        )
        self.apply(
            **dict(
                cmd,
                id=t["id"],
                request_key="quick-2",
                entries=[
                    dict(x, stock="none"),
                    dict(entry, stock="finish", photo=None),
                ],
            )
        )
        self.assertEqual(
            [r["bottle"] for r in self.read()["tastings"][0]["entries"]], [a, a]
        )
        self.apply(action="tasting_delete", id=t["id"], request_key="remove-1")
        self.assertEqual(saved, self.preview(**cmd))
        self.assertFalse(self.read()["tastings"])
        self.call(self.path_api + "/photo/" + x["id"], self.o, status=404)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(
                db.execute("select state from bottle where id=?", (a,)).fetchone()[0],
                "finished",
            )
            self.assertNotIn(note, "".join(db.iterdump()))

    def test_tasting_atomic(self):
        import sqlite3
        from contextlib import closing

        cmd = dict(
            action="tasting",
            id=None,
            request_key="batch",
            day="2026-01-01",
            title="",
            entries=[
                dict(
                    id=None,
                    bottle=b,
                    fields=dict(preference="yes", condition="abnormal"),
                    stock="open",
                    photo=None,
                )
                for b in self.ids
            ],
        )
        agent = self.pair()
        self.call(self.path_api + "/preview", agent, {}, 403)

        def plan():
            p = self.preview(**cmd)
            return dict(id=p["id"], digest=p["digest"])

        approve = self.path_api + "/approve"
        click = plan()
        self.call(approve, agent, click, 403)
        self.apply(action="tag", name="changed", color="wine")
        self.call(approve, self.o, click, 409)
        click = plan()
        before = self.cli.read(True, True)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute(
                "CREATE TRIGGER fail BEFORE INSERT ON tasting_record BEGIN SELECT RAISE(ABORT,'fail'); END"
            )
            self.call(approve, self.o, click, (409, 503))
            self.assertEqual(before, self.cli.read(True, True))
            self.assertFalse(self.read()["tastings"])
            db.execute("DROP TRIGGER fail")
        saved = self.call(approve, self.o, click)
        self.assertEqual(self.call(approve, self.o, click), saved)
        self.assertEqual(self.cli.read(True, True)[0], before[0] + 2)
        self.preview(409, **dict(cmd, title="changed"))

    def test_tasting_corruption(self):
        self.apply(
            action="tasting",
            id=None,
            request_key="record-1",
            day="2026-01-01",
            title="",
            entries=[
                dict(
                    id=None,
                    bottle=self.ids[0],
                    fields=dict(notes="demo"),
                    stock="none",
                    photo=None,
                )
            ],
        )
        self.corrupt("update observation set fields='{}'")

    def corrupt(self, sql, args=(), click=None):
        from contextlib import closing
        import sqlite3
        from cellar.schema import copy_verified
        from cellar.domain import Error

        target = self.path.with_suffix(".invalid")
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute(sql, args)
        before = self.path.read_bytes()
        with self.assertRaisesRegex(Error, "CORRUPT_STORAGE"):
            copy_verified(self.path, target)
        self.assertFalse(target.exists())
        self.assertEqual(
            self.call(self.path_api, self.o, status=503), "CORRUPT_STORAGE"
        )
        if click:
            self.assertEqual(
                self.call(self.path_api + "/approve", self.o, click, 503),
                "CORRUPT_STORAGE",
            )
        self.assertEqual(before, self.path.read_bytes())

    def test_media_before_approval(self):
        import sqlite3
        from contextlib import closing
        from unittest.mock import patch

        def payload(color):
            buf = io.BytesIO()
            Image.new("RGB", (8, 8), color).save(buf, "PNG")
            return base64.b64encode(buf.getvalue()).decode()

        def plan(data):
            p = self.preview(action="media", id=self.ids[0], side="front", data=data)
            return dict(id=p["id"], digest=p["digest"])

        route = self.path_api + "/approve"
        first = plan(payload("red"))
        result = self.call(route, self.o, first)
        self.assertEqual(self.call(route, self.o, first), result)
        with closing(sqlite3.connect(self.path, timeout=0, isolation_level=None)) as db:
            raw, thumb = db.execute("SELECT data,thumb FROM media_asset").fetchone()

            def refused(click, code="CORRUPT_STORAGE"):
                before = self.path.read_bytes()
                for _ in range(2):
                    self.assertEqual(self.call(route, self.o, click, 503), code)
                    db.execute("BEGIN IMMEDIATE")
                    db.rollback()
                    self.assertEqual(self.path.read_bytes(), before)

            for operation in ("retry", "delete", "replace"):
                for field in ("data", "thumb"):
                    with self.subTest(operation=operation, field=field):
                        click = (
                            first
                            if operation == "retry"
                            else plan(
                                None if operation == "delete" else payload("blue")
                            )
                        )
                        db.execute("UPDATE media_asset SET " + field + "=X'00'")
                        try:
                            refused(click)
                        finally:
                            db.execute(
                                "UPDATE media_asset SET data=?,thumb=?", (raw, thumb)
                            )
            delete = plan(None)
            with patch.dict("sys.modules", {"PIL": None}):
                refused(first, "MEDIA_VALIDATION_UNAVAILABLE")
                refused(delete, "MEDIA_VALIDATION_UNAVAILABLE")
            self.call(route, self.o, delete)
            self.assertEqual(
                db.execute("SELECT count(*) FROM media_asset").fetchone()[0], 0
            )

    def test_bad_revision(self):
        p = self.preview(action="tag", name="S", color="blue")
        click = dict(id=p["id"], digest=p["digest"])
        route = self.path_api + "/approve"
        original = self.call(route, self.o, click)
        self.apply(action="location", name="Demo")
        self.assertEqual(original, self.call(route, self.o, click))
        self.corrupt(
            "UPDATE operation_record SET revision=999 WHERE revision=1", click=click
        )

    def test_bad_rules(self):
        self.apply(
            action="list", name="S", description="", rules=[["state", "eq", "sealed"]]
        )
        self.corrupt("UPDATE collection SET rules='{'")

    def test_bad_place(self):
        self.corrupt(
            "INSERT INTO bottle_location_detail VALUES(?, 'fridge')", (self.ids[0],)
        )

    def test_bad_thumb(self):
        self.photo()
        self.corrupt("UPDATE media_asset SET thumb=X'00'")

    def photo(self, color="red"):
        buf = io.BytesIO()
        Image.new("RGB", (8, 8), color).save(buf, "PNG")
        self.apply(
            action="media",
            id=self.ids[0],
            side="front",
            data=base64.b64encode(buf.getvalue()).decode(),
        )
        return self.read()["links"][0]["asset"]

    def test_receipt_invariants(self):
        self.apply(action="tag", name="A", color="blue")
        self.apply(action="location", name="B")
        for sql in (
            "DELETE FROM operation_record WHERE revision=1",
            "UPDATE domain_revision SET revision=0",
            "UPDATE operation_record SET snapshot=999",
            "UPDATE operation_record SET action='bad'",
            "UPDATE operation_record SET digest='invalid'",
            "UPDATE operation_record SET id='bad' WHERE revision=1",
        ):
            self.invalid(sql)

    def invalid(self, sql, args=()):
        from cellar import infra
        from cellar.schema import verify
        from cellar.domain import Error

        with (
            self.subTest(sql=sql, args=args),
            infra.transaction(self.path, write=True) as (db, _),
        ):
            try:
                db.execute(sql, args)
                with self.assertRaisesRegex(Error, "CORRUPT_STORAGE"):
                    verify(db)
            finally:
                db.rollback()

    def test_rule_boundaries(self):
        import json

        for year, slot in [("2000", 3), ("2020", 4)]:
            self.cli.execute(
                Command("receive", year, wine="Demo", vintage=year, slots=(slot,))
            )
        cmd = dict(action="list", name="S", description="")
        rule = ["vintage", "range", "2000-2020"]
        self.apply(**cmd, rules=[rule] * 20)
        self.assertEqual(len(self.read()["lists"][0]["ids"]), 2)
        self.preview(400, **dict(cmd, name="max"), rules=[rule] * 21)
        key = self.read()["lists"][0]["id"]
        for rules in [
            [rule] * 21,
            [["location", "eq", "missing"]],
            [["tag", "all", "ghost"]],
            [["state", "sql", "sealed"]],
            [["vintage", "eq", "bad"]],
        ]:
            self.invalid("UPDATE collection SET rules=?", (json.dumps(rules),))
        self.invalid("INSERT INTO collection_item VALUES(?,?,0)", (key, self.ids[0]))
        for rule, count in [
            (["vintage", "eq", "NV"], 2),
            (["vintage", "unknown", "unknown"], 0),
            (["producer", "unknown", "unknown"], 4),
        ]:
            self.apply(**cmd, id=key, rules=[rule])
            self.assertEqual(len(self.read()["lists"][0]["ids"]), count)
        rid = self.cli.read()[1]["bottles"][0]["release_id"]
        self.apply(
            action="metadata",
            id=rid,
            producer="Sample",
            country=None,
            region=None,
            color=None,
            classification=None,
            appellation=None,
        )
        self.assertEqual(len(self.read()["lists"][0]["ids"]), 2)

    def test_restart_order(self):
        self.apply(action="list", name="Manual", description="", rules=None)
        key = self.read()["lists"][0]["id"]
        for mode, ids in [("add", self.ids), ("order", self.ids[::-1])]:
            self.apply(action="members", kind="list", id=key, mode=mode, ids=ids)
        self.server.shutdown()
        self.app.close()
        self.start()
        self.assertEqual(self.read()["lists"][0]["ids"], self.ids[::-1])

    def test_legacy_outside(self):
        b = self.ids[0]
        self.cli.execute(
            Command(
                "move", "out", bottle_id=b, expected_version=1, destination="outside"
            )
        )
        self.assertFalse(self.read()["places"])
        self.cli.execute(Command("open", "open", bottle_id=b, expected_version=2))
        self.cli.execute(Command("finish", "finish", bottle_id=b, expected_version=3))
        self.corrupt("INSERT INTO bottle_location_detail VALUES(?, 'table')", (b,))

    def test_media_limits(self):
        from cellar.catalog import image
        from cellar.domain import Error
        from unittest.mock import patch
        from cellar import infra
        from cellar.schema import verify

        def encode(size, **kw):
            buf = io.BytesIO()
            Image.new("L", size, 1).save(buf, "PNG", **kw)
            return buf.getvalue()

        for raw in [
            encode((4001, 4000)),
            encode((8, 8), save_all=True, append_images=[Image.new("L", (8, 8), 2)]),
            encode((8, 8))[:-8],
            encode((8, 8)) + bytes(4194304),
        ]:
            with self.assertRaisesRegex(Error, "INVALID_INPUT"):
                image(base64.b64encode(raw))
        old = self.photo()
        self.photo("blue")
        self.call(self.path_api + "/original/" + old, self.o, status=404)
        for sql in (
            "UPDATE media_asset SET data=X'00'",
            "UPDATE media_asset SET mime='image/jpeg'",
            "DELETE FROM media_link",
            "UPDATE media_link SET target='missing'",
        ):
            self.invalid(sql)
        with (
            infra.transaction(self.path) as (db, _),
            patch.dict("sys.modules", {"PIL": None}),
        ):
            with self.assertRaisesRegex(Error, "MEDIA_VALIDATION_UNAVAILABLE"):
                verify(db)

    def test_freeze(self):
        self.apply(action="tag", name="S", color="blue")
        tag = self.read()["tags"][0]["id"]
        self.apply(
            action="list",
            name="opened",
            description="",
            rules=[["state", "eq", "opened"]],
        )

        def open_one(i):
            self.cli.execute(
                Command("open", "o" + str(i), bottle_id=self.ids[i], expected_version=1)
            )

        open_one(0)
        p = self.preview(
            action="members",
            kind="tag",
            id=tag,
            ids=self.read()["lists"][0]["ids"],
            mode="add",
        )
        click = dict(id=p["id"], digest=p["digest"])
        open_one(1)
        self.assertEqual(len(self.read()["lists"][0]["ids"]), 2)
        self.call(self.path_api + "/approve", self.o, click, 409)
        self.assertFalse(self.read()["tags"][0]["ids"])
        p = self.preview(action="tag", name="Edit", id=tag, color="gold")
        click = dict(id=p["id"], digest=p["digest"])
        self.call(self.path_api + "/approve", self.o, dict(click, digest="wrong"), 409)
        self.call(self.path_api + "/reject", self.o, click)
        self.call(self.path_api + "/approve", self.o, click, 409)
        self.assertEqual(self.read()["tags"][0]["name"], "S")

    def test_atomic(self):
        import sqlite3
        from contextlib import closing

        p = self.preview(action="place", location="fridge", id=self.ids[0])
        click = dict(id=p["id"], digest=p["digest"])
        with closing(sqlite3.connect(self.path)) as db:
            db.execute(
                "CREATE TRIGGER fail BEFORE INSERT ON operation_record BEGIN SELECT RAISE(ABORT,'fail'); END"
            )
            before = self.cli.read(True, True)
            self.call(self.path_api + "/approve", self.o, click, (409, 503))
            self.assertEqual(self.cli.read(True, True), before)
            self.assertFalse(self.read()["places"])
            db.execute("DROP TRIGGER fail")
        r = self.call(self.path_api + "/approve", self.o, click)
        self.assertEqual(self.call(self.path_api + "/approve", self.o, click), r)
        self.assertEqual(self.cli.read()[0], before[0] + 1)

    def test_custom(self):
        self.apply(action="location", name="Custom")
        key = self.read()["locations"][-1]["id"]
        self.apply(action="place", location=key, id=self.ids[1])
        self.preview(400, action="delete", kind="location", id=key)
        self.apply(action="place", location=None, id=self.ids[1])
        self.apply(action="delete", kind="location", id=key)
        self.assertFalse(self.read()["places"])
        self.preview(
            400, action="list", name="bad", rules=[["sql", "eq", "no"]], description=""
        )

    def test_lists(self):
        agent = self.pair()
        self.call(self.path_api, agent, status=403)
        self.call(self.path_api + "/preview", agent, {}, 403)
        self.apply(action="tag", name="private", color="wine")
        tag = self.read()["tags"][0]["id"]
        for name in ("A", "B"):
            self.apply(action="list", name=name, description="test", rules=None)
            self.apply(
                action="members",
                kind="list",
                id=self.read()["lists"][-1]["id"],
                ids=self.ids,
                mode="add",
            )
        self.apply(
            action="list", name="S", description="", rules=[["state", "eq", "sealed"]]
        )
        self.assertEqual(self.read()["lists"][-1]["ids"], self.ids)
        p = self.preview(action="members", kind="tag", id=tag, ids=self.ids, mode="add")
        self.cli.execute(
            Command("open", "o", bottle_id=self.ids[0], expected_version=1)
        )
        self.call(
            self.path_api + "/approve",
            self.o,
            dict(id=p["id"], digest=p["digest"]),
            409,
        )
        self.assertEqual(self.read()["lists"][-1]["ids"], self.ids[1:])
        self.assertEqual(self.read()["tags"][0]["ids"], [])
        self.apply(action="members", kind="tag", id=tag, ids=self.ids, mode="add")
        self.assertEqual(set(self.read()["tags"][0]["ids"]), set(self.ids))
        self.apply(action="delete", kind="tag", id=tag)
        self.assertEqual(
            self.cli.read()[1]["counts"], dict(held=2, sealed=1, occupied=2)
        )

    def test_places(self):
        b = self.ids[0]
        self.apply(action="place", id=b, location="fridge")
        self.assertEqual(self.cli.read()[1]["counts"]["occupied"], 1)
        v = self.cli.read()[0]
        self.apply(action="place", id=b, location="table")
        self.assertEqual(self.cli.read()[0], v)
        self.assertEqual(self.read()["places"][b], "table")
        self.cli.execute(
            Command("move", "m", bottle_id=b, expected_version=2, destination="1")
        )
        self.assertNotIn(b, self.read()["places"])
        self.assertTrue(self.cli.read(True, True)[1]["verified"])

    def test_archive(self):
        from cellar.schema import copy_verified
        from cellar import infra

        b = self.ids[0]
        self.apply(action="place", id=b, location="fridge")
        buf = io.BytesIO()
        Image.new("RGB", (20, 40), "red").save(buf, "PNG")
        self.apply(
            action="media",
            id=b,
            side="back",
            data=base64.b64encode(buf.getvalue()).decode(),
        )
        saved = self.path.with_suffix(".copy")
        restored = self.path.with_suffix(".restored")
        copy_verified(self.path, saved)
        copy_verified(saved, restored)
        with infra.transaction(restored) as (db, _):
            self.assertEqual(
                db.execute("SELECT data FROM media_asset").fetchone()[0], buf.getvalue()
            )
            self.assertEqual(
                db.execute("SELECT location FROM bottle_location_detail").fetchone()[0],
                "fridge",
            )
            with Image.open(
                io.BytesIO(db.execute("SELECT thumb FROM media_asset").fetchone()[0])
            ) as thumb:
                thumb.load()
                self.assertEqual((thumb.format, thumb.size), ("JPEG", (20, 40)))
            self.assertEqual(infra.revision(db), 2)

    def test_media(self):
        agent = self.pair()
        for fmt in ("JPEG", "PNG", "WEBP"):
            buf = io.BytesIO()
            Image.new("RGB", (360, 200), "green").save(buf, fmt)
            data = base64.b64encode(buf.getvalue()).decode()
            for b in self.ids:
                self.apply(action="media", id=b, side="front", data=data)
            links = self.read()["links"]
            self.assertEqual(links[0]["asset"], links[1]["asset"])
            url = self.path_api + "/thumb/" + links[0]["asset"]
            self.call(url, agent, status=403)
            self.apply(action="media", id=self.ids[0], side="front", data=None)
            self.assertTrue(self.call(url, self.o).startswith("data:image/"))
            self.apply(action="media", id=self.ids[1], side="front", data=None)
            self.call(url, self.o, status=404)
        self.preview(400, action="media", id=b, side="front", data="YWJj")


if __name__ == "__main__":
    suite = unittest.TestSuite(
        Catalog(n) for n in vars(Catalog) if n.startswith("test_")
    )
    raise SystemExit(
        not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()
    )
