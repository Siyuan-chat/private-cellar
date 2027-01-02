"""Owner-only private observations. Inventory events never contain tasting text."""

import json
import re
from datetime import date
from hashlib import sha256

from . import application as app, infra
from .domain import Command
from .identity import canonical, require
from .integrity import ensure, valid_id

ACTIONS = ("tasting", "tasting_delete")
FIELDS = "notes pairing preference repurchase condition appearance color clarity intensity aromas development sweetness acidity tannin alcohol body flavor finish temperature context score".split()


def check(ok):
    require(ok, "INVALID_INPUT")


def supported(db):
    return db.execute("PRAGMA user_version").fetchone()[0] == 3


def header(day, title):
    check(type(day) is str and date.fromisoformat(day).isoformat() == day)
    check(type(title) is str and len(title) <= 200 and title.isprintable())


def validate(fields, photo):
    check(type(fields) is dict and (fields or photo) and fields.keys() <= set(FIELDS))
    for key, value in fields.items():
        check(
            type(value) is str
            and value.strip()
            and len(value) <= (5000 if key == "notes" else 200)
        )
        check(value.replace("\n", " ").isprintable())
    if "score" in fields:
        check(re.fullmatch(r"100|[1-9]?[0-9]", fields["score"]))
    if "condition" in fields:
        check(fields["condition"] in ("normal", "abnormal"))


def read(db):
    sessions = {
        r["id"]: dict(r, entries=[])
        for r in db.execute(
            "SELECT * FROM tasting_session ORDER BY day DESC,rowid DESC"
        )
    }
    for oid, sid, bottle, fields, photo in db.execute(
        "SELECT id,session,bottle,fields,observation FROM observation LEFT JOIN tasting_photo ON observation.id=tasting_photo.observation ORDER BY observation.rowid"
    ):
        sessions[sid]["entries"].append(
            dict(
                id=oid,
                bottle=bottle,
                fields=json.loads(fields),
                photo="keep" if photo else None,
                stock="none",
            )
        )
    return list(sessions.values())


def verify(db, full):
    from .catalog import decode_image

    ops = {
        r[0]: tuple(r)[1:]
        for r in db.execute(
            "SELECT id,action,revision,snapshot,digest FROM operation_record WHERE action IN ('tasting','tasting_delete')"
        )
    }
    if not supported(db):
        ensure(not ops)
        return
    cabinet = db.execute("SELECT id FROM cabinet").fetchone()
    for op, actor, key, digest in db.execute("SELECT * FROM tasting_record"):
        ensure(
            op in ops
            and type(actor) is str
            and cabinet
            and re.fullmatch("[A-Za-z0-9_-]{1,128}", key)
            and re.fullmatch("[a-f0-9]{64}", digest)
        )
        owner = actor.split("/")[-1]
        valid_id(owner)
        ensure(actor == "/".join(("svc1", cabinet[0], owner, owner, owner)))
        action, revision, snapshot, proof = ops.pop(op)
        ensure(proof == binding(op, actor, key, digest, action, revision, snapshot))
    ensure(not ops and not db.execute("PRAGMA foreign_key_check").fetchone())
    for t in read(db):
        valid_id(t["id"])
        header(t["day"], t["title"])
        ensure(type(t["version"]) is int and 1 <= len(t["entries"]) <= 50)
        for e in t["entries"]:
            valid_id(e["id"])
            validate(e["fields"], e["photo"])
    for digest, mime, data in db.execute("SELECT digest,mime,data FROM tasting_photo"):
        ensure(type(data) is bytes and sha256(data).hexdigest() == digest)
        if full:
            expected = decode_image(data)
            ensure(mime == expected[1])


def fingerprint(cmd):
    return sha256(canonical(cmd).encode()).hexdigest()


def binding(op, actor, key, digest, action, revision, snapshot):
    return fingerprint(
        ["tasting-v1", op, actor, key, digest, action, revision, snapshot]
    )


def retry(db, actor, cmd):
    require(supported(db), "UNSUPPORTED_SCHEMA")
    key = cmd.get("request_key")
    check(type(key) is str and re.fullmatch("[A-Za-z0-9_-]{1,128}", key))
    row = db.execute(
        "SELECT id,revision,tasting_record.digest FROM tasting_record JOIN operation_record USING(id) WHERE actor=? AND request_key=?",
        (actor, key),
    ).fetchone()
    if row:
        require(row[2] == fingerprint(cmd), "IDEMPOTENCY_CONFLICT")
        return dict(id=row[0], revision=row[1])


def prepare(db, current, c, cmd, op, actor):
    from .catalog import image

    require(supported(db), "UNSUPPORTED_SCHEMA")
    deleting = cmd["action"] == "tasting_delete"
    check(
        set(cmd)
        == {"action", "id", "request_key"}
        | (set() if deleting else {"day", "title", "entries"})
    )
    sid = cmd["id"]
    prior = next((t for t in c["tastings"] if t["id"] == sid), None)
    check(prior or (sid is None and not deleting))
    sid = sid or op
    old = {e["id"]: e["bottle"] for e in prior["entries"]} if prior else {}
    bottles = {b.id: b for b in current}
    ids = set(old.values())
    rows = []
    photos = []
    changes = {}
    if not deleting:
        header(cmd["day"], cmd["title"])
        entries = cmd["entries"]
        check(type(entries) is list and 1 <= len(entries) <= 50)
        for e in entries:
            check(
                type(e) is dict
                and set(e) == {"id", "bottle", "fields", "stock", "photo"}
            )
            oid, bid = e["id"], e["bottle"]
            check(type(bid) is str and bid in bottles)
            check(oid is None or (type(oid) is str and old.pop(oid, None) == bid))
            oid = oid or app.uid()
            ids.add(bid)
            validate(e["fields"], e["photo"])
            rows.append((oid, sid, bid, canonical(e["fields"])))
            photo = e["photo"]
            if photo == "keep":
                check(
                    db.execute(
                        "SELECT 1 FROM tasting_photo WHERE observation=?", (oid,)
                    ).fetchone()
                )
            else:
                check(photo is None or type(photo) is str)
                photos.append((oid, image(photo) if photo is not None else None))
            action = e["stock"]
            if action != "none":
                check(action in ("open", "finish") and bid not in changes)
                b = bottles[bid]
                stock = Command(
                    action, app.uid(), bottle_id=bid, expected_version=b.version
                )
                stock.validate()
                changes[bid] = (stock, b.apply(stock))

    def apply():
        for bid, (stock, changed) in changes.items():
            bottles[bid] = changed
            app._persist(
                db,
                actor,
                stock,
                [changed],
                list(bottles.values()),
                infra.snapshot(db),
                app.uid(),
            )
            if stock.action == "finish":
                db.execute("DELETE FROM bottle_location_detail WHERE id=?", (bid,))
        if deleting:
            db.execute("DELETE FROM tasting_session WHERE id=?", (sid,))
            return
        db.execute(
            "INSERT INTO tasting_session VALUES(?,?,?,1) ON CONFLICT(id) DO UPDATE SET day=excluded.day,title=excluded.title,version=version+1",
            (sid, cmd["day"], cmd["title"]),
        )
        db.executemany("DELETE FROM observation WHERE id=?", [(i,) for i in old])
        db.executemany(
            "INSERT INTO observation VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET fields=excluded.fields",
            rows,
        )
        for oid, asset in photos:
            db.execute("DELETE FROM tasting_photo WHERE observation=?", (oid,))
            if asset:
                db.execute(
                    "INSERT INTO tasting_photo VALUES(?,?,?,?)", (oid, *asset[:3])
                )

    return ids, apply
