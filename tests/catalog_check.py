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
