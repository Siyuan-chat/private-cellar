"""Owner-only collection domain. Immutable inventory facts remain in application."""

import base64
import io
import json
import re
from .integrity import verify_catalog
from hashlib import sha256
from . import application as app, infra, tasting
from .domain import Command, Error
from .identity import require, canonical

COLORS = ("红", "白", "桃红", "其他")
META = ("producer", "country", "region", "color", "appellation", "classification")
TABLES = {"location": "external_location", "tag": "tag", "list": "collection"}
BUILTINS = ("fridge", "table", "temporary", "unknown")


def check(ok):
    require(ok, "INVALID_INPUT")


def string(x):
    return type(x) is str and 0 < len(x) <= 200 and x.isprintable() and bool(x.strip())


def validate_rules(rules, tags=None, locations=None):
    check(type(rules) is list and 1 <= len(rules) <= 20)
    for rule in rules:
        check(type(rule) is list and len(rule) == 3)
        k, op, v = rule
        check(string(v))
        if k == "tag":
            check(op in ("any", "all", "none"))
            if tags is not None:
                check(set(v.split(",")) <= tags)
        elif k == "vintage":
            check(op in ("eq", "range", "unknown"))
            if op == "eq":
                check(re.fullmatch("NV|unknown|[1-9][0-9]{3}", v))
            if op == "range":
                parts = v.split("-")
                check(
                    len(parts) == 2
                    and all(re.fullmatch("[1-9][0-9]{3}", x) for x in parts)
                    and parts[0] <= parts[1]
                )
        elif k in ("producer", "region"):
            check(op in ("eq", "contains", "unknown"))
        elif k == "color":
            check(op == "eq" and v in (*COLORS, "unknown"))
        elif k == "state":
            check(op == "eq" and v in ("sealed", "opened", "finished"))
        else:
            check(k == "location" and op == "eq")
            if locations is not None:
                check(v in {"in", "out", "outside"} | locations)


def matches(rule, b, c):
    k, op, v = rule
    if k == "tag":
        tags = {t["id"] for t in c["tags"] if b.id in t["ids"]}
        wanted = set(v.split(","))
        return {
            "any": bool(tags & wanted),
            "all": wanted <= tags,
            "none": not tags & wanted,
        }[op]
    if k == "location":
        if b.state == "finished":
            return False
        if b.slot:
            return v == "in"
        return v == "out" or v == c["places"].get(b.id, "outside")
    value = getattr(b, k, None) or c["metadata"].get(b.release_id, {}).get(k)
    if op == "unknown":
        return not value or (k == "vintage" and value == "unknown")
    if op == "contains":
        return v.casefold() in (value or "").casefold()
    if op == "range":
        return v[:4] <= value <= v[-4:]
    return (value or "unknown") == v


def read(db, current):
    def rows(q):
        return [dict(r) for r in db.execute(q)]

    c = dict(
        snapshot_version=infra.snapshot(db),
        revision=infra.revision(db),
        metadata={r["id"]: r for r in rows("SELECT * FROM release_metadata")},
        places=dict(db.execute("SELECT id,location FROM bottle_location_detail")),
        locations=rows("SELECT * FROM external_location ORDER BY rowid"),
        tags=rows("SELECT * FROM tag ORDER BY rowid"),
        lists=rows("SELECT * FROM collection ORDER BY rowid"),
        links=rows("SELECT * FROM media_link"),
        recent=rows(
            "SELECT id,revision,action,snapshot FROM operation_record ORDER BY revision DESC LIMIT 10"
        ),
    )
    for t in c["tags"]:
        t["ids"] = [
            r[0]
            for r in db.execute("SELECT bottle FROM bottle_tag WHERE tag=?", (t["id"],))
        ]
    for item in c["lists"]:
        if item["rules"]:
            item["rules"] = json.loads(item["rules"])
            validate_rules(item["rules"])
            item["ids"] = [
                b.id for b in current if all(matches(r, b, c) for r in item["rules"])
            ]
        else:
            item["ids"] = [
                r[0]
                for r in db.execute(
                    "SELECT bottle FROM collection_item WHERE list=? ORDER BY position",
                    (item["id"],),
                )
            ]
    if tasting.supported(db):
        c["tastings"] = tasting.read(db)
    return c


def image(data):
    return decode_image(base64.b64decode(data, validate=True))


def decode_image(raw):
    try:
        from PIL import Image, ImageOps
    except ImportError:
        raise Error("MEDIA_VALIDATION_UNAVAILABLE") from None
    try:
        check(len(raw) <= 4 * 1024 * 1024)
        if raw.startswith(bytes.fromhex("89504e47")):
            with Image.open(io.BytesIO(raw), formats=["PNG"]) as png:
                png.verify()
            check(raw.endswith(bytes.fromhex("0000000049454e44ae426082")))
        with Image.open(io.BytesIO(raw), formats=["JPEG", "PNG", "WEBP"]) as im:
            check(
                im.width * im.height <= 16000000
                and not getattr(im, "is_animated", False)
            )
            im.load()
            thumb = ImageOps.exif_transpose(im).convert("RGB")
            thumb.thumbnail((320, 320))
            buf = io.BytesIO()
            thumb.save(buf, "JPEG", quality=85)
            return sha256(raw).hexdigest(), Image.MIME[im.format], raw, buf.getvalue()
    except Exception:
        raise Error("INVALID_INPUT") from None


def prepare(db, current, c, cmd, op, actor):
    """Produce a write closure and a concrete impact set without writing."""
    check(type(cmd) is dict)
    action = cmd.get("action")
    if action in tasting.ACTIONS:
        return tasting.prepare(db, current, c, cmd, op, actor)
    key = cmd.get("id")
    bids = {b.id: b for b in current}
    releases = {b.release_id for b in current}

    def fields(*names):
        check(set(cmd) == {"action", *names})

    if action == "metadata":
        fields("id", *META)
        check(key in releases and all(cmd[k] is None or string(cmd[k]) for k in META))
        check(cmd["color"] in (*COLORS, None))
        values = [cmd[k] for k in META]
        version = c["metadata"].get(key, {}).get("metadata_version", 0) + 1
        return [b.id for b in current if b.release_id == key], lambda: db.execute(
            "INSERT OR REPLACE INTO release_metadata VALUES(?,?,?,?,?,?,?,?)",
            (key, *values, version),
        )
    if action == "place":
        fields("id", "location")
        dest = cmd["location"]
        b = bids.get(key)
        check(
            b
            and b.state != "finished"
            and (dest is None or dest in {x["id"] for x in c["locations"]})
        )
        check(b.slot or dest != c["places"].get(key))

        def move():
            if b.slot:
                stock = Command(
                    "move",
                    op,
                    bottle_id=key,
                    expected_version=b.version,
                    destination="outside",
                )
                changed = [b.apply(stock)]
                after = [x for x in current if x.id != key] + changed
                app._persist(
                    db,
                    actor,
                    stock,
                    changed,
                    after,
                    c["snapshot_version"],
                    op,
                )
            db.execute("DELETE FROM bottle_location_detail WHERE id=?", (key,))
            if dest:
                db.execute(
                    "INSERT INTO bottle_location_detail VALUES(?,?)", (key, dest)
                )

        return [key], move
    if action == "media":
        fields("id", "side", "data")
        check((key in bids or key in releases) and cmd["side"] in ("front", "back"))
        args = (key, cmd["side"])
        asset = image(cmd["data"]) if cmd["data"] is not None else None
        check(
            asset
            or db.execute(
                "SELECT 1 FROM media_link WHERE target=? AND side=?", args
            ).fetchone()
        )

        def link():
            db.execute("DELETE FROM media_link WHERE target=? AND side=?", args)
            if asset:
                db.execute("INSERT OR IGNORE INTO media_asset VALUES(?,?,?,?)", asset)
                db.execute("INSERT INTO media_link VALUES(?,?,?)", (*args, asset[0]))
            db.execute(
                "DELETE FROM media_asset WHERE id NOT IN (SELECT asset FROM media_link)"
            )

        return [b.id for b in current if key in (b.id, b.release_id)], link
    kind = cmd.get("kind", action)
    check(kind in TABLES)
    objects = c[kind + "s"]
    old = next((x for x in objects if x["id"] == key), None)
    check(key is None or old)
    affected = (
        old.get("ids", [i for i, v in c["places"].items() if v == key]) if old else []
    )
    if action == "members":
        fields("id", "kind", "ids", "mode")
        ids, mode = cmd["ids"], cmd["mode"]
        check(old and kind in ("tag", "list") and not old.get("rules"))
        check(
            type(ids) is list
            and ids
            and len(ids) == len(set(ids))
            and set(ids) <= set(bids)
        )
        check(
            mode in ("add", "remove")
            or (mode == "order" and kind == "list" and set(ids) == set(affected))
        )

        def assign():
            if kind == "tag":
                sql = (
                    "INSERT OR IGNORE INTO bottle_tag VALUES(?,?)"
                    if mode == "add"
                    else "DELETE FROM bottle_tag WHERE tag=? AND bottle=?"
                )
                db.executemany(sql, [(key, i) for i in ids])
            else:
                new = (
                    ids
                    if mode == "order"
                    else list(dict.fromkeys(affected + ids))
                    if mode == "add"
                    else [i for i in affected if i not in ids]
                )
                db.execute("DELETE FROM collection_item WHERE list=?", (key,))
                db.executemany(
                    "INSERT INTO collection_item VALUES(?,?,?)",
                    [(key, i, n) for n, i in enumerate(new)],
                )
                db.execute("UPDATE collection SET version=version+1 WHERE id=?", (key,))

        return ids, assign
    check(key not in BUILTINS)
    if action == "delete":
        fields("kind", "id")
        check(old)
        if kind == "location":
            check(not affected)
        if kind in ("tag", "location"):
            check(
                not any(
                    k == kind and key in v.split(",")
                    for item in c["lists"]
                    for k, _, v in item["rules"] or []
                )
            )
        return affected, lambda: db.execute(
            "DELETE FROM " + TABLES[kind] + " WHERE id=?", (key,)
        )
    check(action == kind)
    name = cmd.get("name")
    check(
        string(name) and not any(x["name"] == name and x["id"] != key for x in objects)
    )
    base = ["name"] + (["id"] if old else [])
    if kind == "location":
        fields(*base)
        return affected, lambda: db.execute(
            "UPDATE external_location SET name=? WHERE id=?"
            if old
            else "INSERT INTO external_location(name,id) VALUES(?,?)",
            (name, key or op),
        )
    if kind == "tag":
        fields(*base, "color")
        check(cmd["color"] in ("wine", "olive", "blue", "gold", "amber"))
        return affected, lambda: db.execute(
            "UPDATE tag SET name=?,color=? WHERE id=?"
            if old
            else "INSERT INTO tag(name,color,id) VALUES(?,?,?)",
            (name, cmd["color"], key or op),
        )
    fields(*base, "description", "rules")
    rules = cmd["rules"]
    check(cmd["description"] == "" or string(cmd["description"]))
    check(not old or bool(old["rules"]) == bool(rules))
    if rules is not None:
        validate_rules(
            rules, {t["id"] for t in c["tags"]}, {x["id"] for x in c["locations"]}
        )
        affected = list(
            dict.fromkeys(
                affected
                + [b.id for b in current if all(matches(r, b, c) for r in rules)]
            )
        )
    args = (name, cmd["description"], canonical(rules) if rules else None, key or op)
    return affected, lambda: db.execute(
        "UPDATE collection SET name=?,description=?,rules=?,version=version+1 WHERE id=?"
        if old
        else "INSERT INTO collection(name,description,rules,id,version) VALUES(?,?,?, ?,1)",
        args,
    )


def approval_digest(op, body, actor):
    cmd = body["command"]
    if cmd["action"] not in tasting.ACTIONS:
        return sha256(canonical([op, body]).encode()).hexdigest()
    # Validated entries each advance the stock snapshot by zero or one.
    advances = sum(e["stock"] != "none" for e in cmd.get("entries", ()))
    return tasting.binding(
        op,
        actor,
        cmd["request_key"],
        tasting.fingerprint(cmd),
        cmd["action"],
        body["revision"] + 1,
        body["snapshot_version"] + advances,
    )


def handle(service, token, path, post, body):
    approve = path == ["approve"] and post
    with service.work, service.lock:
        service.owner_only(token)
        with service.verified(approve) as (db, (current, _, _)):
            service.owner_only(token)
            if infra.revision(db) is None:
                if not path and not post:
                    return None
                raise Error("UNSUPPORTED_SCHEMA")
            if not post:
                if not path:
                    verify_catalog(db, None)
                    return read(db, current)
                if len(path) == 2 and path[0] == "photo" and tasting.supported(db):
                    verify_catalog(db, None)
                    row = db.execute(
                        "SELECT mime,data FROM tasting_photo WHERE observation=?",
                        (path[1],),
                    ).fetchone()
                    require(row, "NOT_FOUND")
                    return (
                        "data:"
                        + row[0]
                        + ";base64,"
                        + base64.b64encode(row[1]).decode()
                    )
                check(len(path) == 2 and path[0] in ("thumb", "original"))
                verify_catalog(db, path[1])
                row = db.execute(
                    "SELECT mime,data,thumb FROM media_asset WHERE id=? AND EXISTS(SELECT 1 FROM media_link WHERE asset=?)",
                    (path[1], path[1]),
                ).fetchone()
                require(row, "NOT_FOUND")
                mime, raw = (
                    (row[0], row[1])
                    if path[0] == "original"
                    else ("image/jpeg", row[2])
                )
                return "data:" + mime + ";base64," + base64.b64encode(raw).decode()
            if path == ["preview"]:
                check(set(body) == {"command", "snapshot_version", "revision"})
                cmd = body["command"]
                check(type(cmd) is dict)
                if cmd.get("action") in tasting.ACTIONS:
                    verify_catalog(db, None)
                    service.owner_only(token)
                    saved = tasting.retry(db, service.owner_grant().actor, cmd)
                    if saved:
                        return saved
                c = read(db, current)
                require(
                    all(
                        type(body[k]) is int and body[k] == c[k]
                        for k in ("snapshot_version", "revision")
                    ),
                    "STALE_VERSION",
                )
                op = app.uid()
                cmd = body["command"]
                ids, _ = prepare(db, current, c, cmd, op, service.owner_grant().actor)
                versions = {b.id: b.version for b in current}
                digest = approval_digest(op, body, service.owner_grant().actor)
                service.owner_only(token)
                require(
                    token in service.drafts or len(service.drafts) < 4, "RESOURCE_LIMIT"
                )
                service.drafts[token] = (op, digest, service.clock() + 300, body)
                return dict(
                    id=op, digest=digest, versions={i: versions[i] for i in ids}
                )
            check((approve or path == ["reject"]) and set(body) == {"id", "digest"})
            op = body["id"]
            if approve:
                # Verify the original assets under the write lock, before a replay
                # can return success or a mutation can remove the last reference.
                verify_catalog(db, None)
                service.owner_only(token)
                saved = db.execute(
                    "SELECT revision,digest FROM operation_record WHERE id=?", (op,)
                ).fetchone()
                if saved:
                    require(saved[1] == body["digest"], "PREVIEW_MISMATCH")
                    return dict(id=op, revision=saved[0])
            draft = service.drafts.get(token)
            require(draft and draft[:2] == (op, body["digest"]), "PREVIEW_MISMATCH")
            _, digest, deadline, spec = draft
            if not approve:
                del service.drafts[token]
                return "rejected"
            c = read(db, current)
            require(
                all(spec[k] == c[k] for k in ("revision", "snapshot_version")),
                "STALE_VERSION",
            )
            require(
                approval_digest(op, spec, service.owner_grant().actor) == digest,
                "PREVIEW_MISMATCH",
            )
            cmd = spec["command"]
            _, apply = prepare(db, current, c, cmd, op, service.owner_grant().actor)
            apply()
            rev = c["revision"] + 1
            db.execute("UPDATE domain_revision SET revision=?", (rev,))
            db.execute(
                "INSERT INTO operation_record VALUES(?,?,?,?,?)",
                (op, rev, cmd["action"], infra.snapshot(db), digest),
            )
            if cmd["action"] in tasting.ACTIONS:
                db.execute(
                    "INSERT INTO tasting_record VALUES(?,?,?,?)",
                    (
                        op,
                        service.owner_grant().actor,
                        cmd["request_key"],
                        tasting.fingerprint(cmd),
                    ),
                )
                app.checked_state(db, full=True)
            else:
                verify_catalog(db, None)
            service.owner_only(token)
            service.bound(db)
            require(service.clock() < deadline, "APPROVAL_EXPIRED")
            db.commit()
            service.drafts.pop(token, None)
            return dict(id=op, revision=rev)
