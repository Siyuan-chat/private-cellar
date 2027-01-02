"""Read-only v2 checks shared by maintenance and live transactions."""

import io
import json
import re
from hashlib import sha256
from . import infra
from .domain import Error
from uuid import UUID

ACTIONS = {
    "tasting",
    "tasting_delete",
    "metadata",
    "tag",
    "list",
    "members",
    "location",
    "place",
    "media",
    "delete",
}


def ensure(ok):
    if not ok:
        raise Error("CORRUPT_STORAGE")


def valid_id(value):
    ensure(type(value) is str and str(UUID(value)) == value)


def receipts(db):
    version = infra.revision(db)
    last = previous = 0
    snapshots = {row[0] for row in db.execute("SELECT snapshot FROM receipt")}
    for op, n, action, snapshot, digest in db.execute(
        "SELECT id,revision,action,snapshot,digest FROM operation_record ORDER BY rowid"
    ):
        valid_id(op)
        ensure(type(n) is int and n == last + 1)
        ensure(action in ACTIONS and re.fullmatch("[0-9a-f]{64}", digest))
        ensure(type(snapshot) is int and snapshot in snapshots and snapshot >= previous)
        last, previous = n, snapshot
    ensure(type(version) is int and version == last)


def records(db):
    from .catalog import BUILTINS, META, COLORS, string, validate_rules

    ensure(not db.execute("PRAGMA foreign_key_check").fetchone())
    locations = set()
    tags = set()
    for key, name in db.execute("SELECT id,name FROM external_location"):
        if key not in BUILTINS:
            valid_id(key)
        ensure(string(name))
        locations.add(key)
    ensure(set(BUILTINS) <= locations)
    for key, name, color in db.execute("SELECT id,name,color FROM tag"):
        valid_id(key)
        ensure(string(name) and color in ("wine", "olive", "blue", "gold", "amber"))
        tags.add(key)
    for row in db.execute("SELECT * FROM release_metadata"):
        valid_id(row["id"])
        ensure(all(row[k] is None or string(row[k]) for k in META))
        ensure(row["color"] in (*COLORS, None))
        ensure(type(row["metadata_version"]) is int and row["metadata_version"] > 0)
    ensure(
        not db.execute("""SELECT 1 FROM bottle_location_detail d LEFT JOIN bottle b ON d.id=b.id
            WHERE b.id IS NULL OR b.slot IS NOT NULL OR b.state='finished' OR d.location IS NULL""").fetchone()
    )
    ensure(
        not db.execute(
            "SELECT 1 FROM bottle_tag WHERE tag IS NULL OR bottle IS NULL"
        ).fetchone()
    )
    sizes = {}
    for key, bottle, pos in db.execute(
        "SELECT list,bottle,position FROM collection_item ORDER BY list,position"
    ):
        ensure(key and bottle and type(pos) is int and pos == sizes.get(key, 0))
        sizes[key] = pos + 1
    for key, name, desc, raw, version in db.execute(
        "SELECT id,name,description,rules,version FROM collection"
    ):
        valid_id(key)
        ensure(string(name) and (desc == "" or string(desc)))
        ensure(type(version) is int and version > 0)
        if raw is not None:
            ensure(key not in sizes and type(raw) is str)
            validate_rules(json.loads(raw), tags, locations)


def media(db, asset=None):
    from .catalog import decode_image

    ensure(
        not db.execute("""SELECT 1 FROM media_link m WHERE m.side NOT IN ('front','back') OR
        (NOT EXISTS(SELECT 1 FROM bottle WHERE id=m.target) AND
         NOT EXISTS(SELECT 1 FROM release WHERE id=m.target))""").fetchone()
    )
    ensure(
        not db.execute(
            "SELECT 1 FROM media_asset WHERE id NOT IN (SELECT asset FROM media_link)"
        ).fetchone()
    )
    if asset is False:
        return
    sql = "SELECT id,mime,data,thumb FROM media_asset"
    rows = (
        db.execute(sql) if asset is None else db.execute(sql + " WHERE id=?", (asset,))
    )
    for key, mime, raw, thumb in rows:
        ensure(
            type(raw) is bytes
            and type(thumb) is bytes
            and sha256(raw).hexdigest() == key
        )
        try:
            from PIL import Image
        except ImportError:
            raise Error("MEDIA_VALIDATION_UNAVAILABLE") from None
        try:
            original = decode_image(raw)
            ensure(original[1] == mime)
            with Image.open(io.BytesIO(thumb), formats=["JPEG"]) as image:
                ensure(image.format == "JPEG" and max(image.size) <= 320)
                image.load()
                with Image.open(io.BytesIO(original[3])) as expected:
                    ensure(image.size == expected.size)
        except Exception:
            raise Error("CORRUPT_STORAGE") from None


def verify_catalog(db, asset=False):
    if infra.revision(db) is None:
        return
    try:
        receipts(db)
        records(db)
        media(db, asset)
        from . import tasting

        tasting.verify(db, asset is not False)
    except Error as exc:
        if exc.code == "MEDIA_VALIDATION_UNAVAILABLE":
            raise
        raise Error("CORRUPT_STORAGE") from None
    except (TypeError, ValueError, KeyError, RecursionError, OverflowError):
        raise Error("CORRUPT_STORAGE") from None
