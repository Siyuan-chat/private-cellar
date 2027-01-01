import json
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
from time import monotonic
from uuid import uuid4
from typing import Protocol
from . import infra
from .domain import Bottle, Command, Error, counts


class Approval(Protocol):
    def __call__(self, preview: dict) -> bool: ...


def uid():
    return str(uuid4())


def digest(cmd):
    return sha256(json.dumps(asdict(cmd), sort_keys=True).encode()).hexdigest()


def receipt(db, principal, cmd):
    if db:
        row = db.execute(
            "SELECT * FROM receipt WHERE principal=? AND key=?",
            (principal, cmd.idempotency_key),
        ).fetchone()
        if row:
            if row["digest"] != digest(cmd):
                raise Error("IDEMPOTENCY_CONFLICT", "idempotency_key")
            return row["snapshot"], json.loads(row["result"])


def plan(db, cmd):
    if cmd.action == "init":
        if infra.snapshot(db):
            raise Error("ALREADY_INITIALIZED")
        return [], []
    current = infra.bottles(db)
    capacity = db.execute("SELECT capacity FROM cabinet").fetchone()[0]
    if cmd.action == "receive":
        release = next(
            (
                b.release_id
                for b in current
                if (b.wine, b.vintage) == (cmd.wine, cmd.vintage)
            ),
            uid(),
        )
        changed = [Bottle(uid(), release, cmd.wine, cmd.vintage, s) for s in cmd.slots]
    else:
        old = next((b for b in current if b.id == cmd.bottle_id), None)
        if not old:
            raise Error("NOT_FOUND", "bottle_id")
        changed = [old.apply(cmd)]
    occupied = {b.slot for b in current if b.id != cmd.bottle_id}
    for b in changed:
        if b.slot is not None:
            if not 1 <= b.slot <= capacity:
                raise Error("INVALID_INPUT", "slot")
            if b.slot in occupied:
                raise Error("SLOT_CONFLICT", "slot")
            occupied.add(b.slot)
    return current, changed


class Service:
    def __init__(self, path, principal, approve: Approval):
        self.path, self.principal, self.approve = path, principal, approve

    def execute(self, cmd: Command, preview=False):
        cmd.validate()
        actor, path = self.principal, self.path
        init = cmd.action == "init"
        with infra.transaction(path, init=init) as db:
            cached = receipt(db, actor, cmd)
            if cached:
                return cached
            version = infra.snapshot(db)
            current, changed = plan(db, cmd)
        after = [b for b in current if b.id != cmd.bottle_id] + changed
        proposal = dict(
            preview_id=uid(),
            principal=actor,
            command=asdict(cmd),
            snapshot_version=version,
            before=counts(current),
            after=counts(after),
            bottles=[asdict(b) for b in changed],
            requires_approval=True,
        )
        if preview:
            return version, proposal
        expires = monotonic() + 300
        if self.approve(proposal) is not True:
            raise Error("FORBIDDEN")
        with infra.transaction(path, write=True, init=init) as db:
            cached = receipt(db, actor, cmd)
            if cached:
                return cached
            if monotonic() >= expires:
                raise Error("APPROVAL_EXPIRED")
            if infra.snapshot(db) != version:
                raise Error("STALE_VERSION", "snapshot_version")
            command_id = uid()
            now = datetime.now(timezone.utc).isoformat()
            if init:
                db.execute("INSERT INTO cabinet VALUES(?,?)", (uid(), cmd.capacity))
            if cmd.action == "receive":
                db.execute(
                    "INSERT INTO release VALUES(?,?,?) ON CONFLICT(wine,vintage) DO NOTHING",
                    (changed[0].release_id, cmd.wine, cmd.vintage),
                )
            for b in changed or [None]:
                if b:
                    infra.save(db, b)
                payload = asdict(b) if b else dict(capacity=cmd.capacity)
                db.execute(
                    "INSERT INTO event VALUES(NULL,?,?,?,?,?,?,1,?)",
                    (
                        uid(),
                        command_id,
                        b.id if b else None,
                        cmd.action,
                        now,
                        actor,
                        json.dumps(payload),
                    ),
                )
            result = dict(
                command_id=command_id,
                bottles=[asdict(b) for b in changed],
                counts=counts(after),
            )
            db.execute(
                "INSERT INTO receipt VALUES(?,?,?,?,?,?)",
                (
                    actor,
                    cmd.idempotency_key,
                    digest(cmd),
                    json.dumps(result),
                    command_id,
                    version + 1,
                ),
            )
            return version + 1, result

    def read(self, history=False, verify=False):
        with infra.transaction(self.path) as db:
            version = infra.snapshot(db)
            current = infra.bottles(db)
            capacity = db.execute("SELECT capacity FROM cabinet").fetchone()[0]
            if not history:
                return version, dict(
                    capacity=capacity,
                    counts=counts(current),
                    bottles=[asdict(b) for b in current],
                )
            events = infra.events(db)
            result = dict(events=events)
            if verify:
                try:
                    replay = replay_events(events, capacity)
                except (TypeError, KeyError, ValueError, Error):
                    raise Error("REPLAY_MISMATCH") from None
                if replay != {b.id: b for b in current}:
                    raise Error("REPLAY_MISMATCH")
                result.update(verified=True, counts=counts(replay.values()))
            return version, result


def replay_events(events, capacity):
    replay = {}
    occupied = set()
    if (
        not events
        or events[0]["kind"] != "init"
        or events[0]["payload"] != {"capacity": capacity}
    ):
        raise Error("REPLAY_MISMATCH")
    for index, event in enumerate(events, 1):
        if event["payload_version"] != 1 or event["sequence"] != index:
            raise Error("REPLAY_MISMATCH")
        if index == 1:
            continue
        b = Bottle(**event["payload"])
        old = replay.get(b.id)
        if event["kind"] == "receive" and old is None and b.slot is not None:
            expected = Bottle(b.id, b.release_id, b.wine, b.vintage, b.slot)
        elif old:
            occupied.discard(old.slot)
            cmd = Command(
                event["kind"],
                event["command_id"],
                bottle_id=b.id,
                expected_version=old.version,
                destination="outside" if b.slot is None else str(b.slot),
            )
            expected = old.apply(cmd)
        else:
            raise Error("REPLAY_MISMATCH")
        if expected != b or event["bottle_id"] != b.id:
            raise Error("REPLAY_MISMATCH")
        if b.slot is not None:
            if b.slot in occupied or not 1 <= b.slot <= capacity:
                raise Error("REPLAY_MISMATCH")
            occupied.add(b.slot)
        replay[b.id] = b
    return replay
