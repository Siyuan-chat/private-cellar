import json
from itertools import groupby, zip_longest
from copy import deepcopy
from .contracts import (
    digest,
    command_fields,
    event_payload,
    read_projection,
    projection,
    receipt_result,
    Proposal,
    RequestEnvelope,
    QuerySpec,
    ExecutionResult,
)
from datetime import datetime, timezone
from time import monotonic
from uuid import uuid4
from typing import Protocol
from . import infra
from .integrity import verify_catalog
from .domain import Bottle, Command, Error, counts


class Approval(Protocol):
    def __call__(self, preview: Proposal) -> bool: ...


def uid():
    return str(uuid4())


def receipt(db, principal, cmd):
    if db:
        row = db.execute(
            "SELECT * FROM receipt WHERE principal=? AND key=?",
            (principal, cmd.idempotency_key),
        ).fetchone()
        if row:
            if row["digest"] != digest(cmd):
                raise Error("IDEMPOTENCY_CONFLICT", "idempotency_key")
            return outcome(
                "replayed",
                row["snapshot"],
                infra.snapshot(db),
                infra.decode(row["result"], "INVALID_RECEIPT"),
            )


def plan(db, cmd, current, capacity):
    if cmd.action == "init":
        if infra.snapshot(db):
            raise Error("ALREADY_INITIALIZED")
        return [], []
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

    def dispatch(self, request: RequestEnvelope) -> ExecutionResult:
        if request.context.principal_id != self.principal:
            raise Error("FORBIDDEN")
        command = request.command
        if isinstance(command, QuerySpec):
            version, data = self.read(command.action == "history", command.verify)
        else:
            version, data = self.execute(command, request.preview)
        return ExecutionResult(
            request.context.request_id, version, data, isinstance(command, Command)
        )

    def execute(self, cmd: Command, preview=False):
        cmd.validate()
        actor, path = self.principal, self.path
        init = cmd.action == "init"
        with infra.transaction(path, init=init) as (db, fresh):
            current, capacity, _ = checked_state(db) if not fresh else ([], None, [])
            cached = receipt(db, actor, cmd)
            if cached:
                return cached
            version = infra.snapshot(db)
            catalog_revision = infra.revision(db) if db else None
            current, changed = plan(db, cmd, current, capacity)
        after = [b for b in current if b.id != cmd.bottle_id] + changed
        proposal = Proposal(
            preview_id=uid(),
            principal=actor,
            command=command_fields(cmd),
            snapshot_version=version,
            before=counts(current),
            after=counts(after),
            bottles=[projection(b) for b in changed],
            requires_approval=True,
        )
        if preview:
            return outcome("preview", version, version, proposal)
        expires = monotonic() + 300
        shown = deepcopy(proposal)
        if self.approve(shown) is not True or shown != proposal:
            raise Error("FORBIDDEN")
        with infra.transaction(path, write=True, init=init) as (db, fresh):
            if not fresh:
                checked_state(db)
            cached = receipt(db, actor, cmd)
            if cached:
                return cached
            if monotonic() >= expires:
                raise Error("APPROVAL_EXPIRED")
            if infra.snapshot(db) != version or (
                not fresh and infra.revision(db) != catalog_revision
            ):
                raise Error("STALE_VERSION", "snapshot_version")
            return _persist(db, actor, cmd, changed, after, version, uid())

    def read(self, history=False, verify=False):
        with infra.transaction(self.path) as (db, _):
            version = infra.snapshot(db)
            if verify:
                current, _, events = checked_state(db, full=True)
                return version, dict(
                    events=events, verified=True, counts=counts(current)
                )
            if history:
                return version, dict(events=infra.events(db))
            current = infra.bottles(db)
            return version, dict(
                capacity=infra.capacity(db),
                counts=counts(current),
                bottles=[projection(b) for b in current],
            )


def _persist(db, actor, cmd, changed, after, version, command_id):
    init = cmd.action == "init"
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
        payload = event_payload(b, cmd.capacity)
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
    result = receipt_result(command_id, changed, counts(after))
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
    return outcome("committed", version + 1, version + 1, result)


def checked_state(db, *, full=False):
    """Verify the caller's transaction snapshot before trusting even a cached result."""
    capacity = infra.capacity(db)
    events = infra.events(db)
    try:
        replay = replay_events(events, capacity)
    except (TypeError, KeyError, ValueError, Error):
        raise Error("REPLAY_MISMATCH") from None
    verify_receipts(db, events)
    current = infra.bottles(db)
    if replay != {b.id: b for b in current}:
        raise Error("REPLAY_MISMATCH")
    releases = {(b.release_id, b.wine, b.vintage) for b in current}
    if releases != {
        tuple(row) for row in db.execute("SELECT id,wine,vintage FROM release")
    }:
        raise Error("REPLAY_MISMATCH")
    verify_catalog(db, None if full else False)
    return current, capacity, events


def replay_events(events, capacity):
    replay = {}
    occupied = set()
    if (
        not events
        or events[0]["kind"] != "init"
        or type(events[0]["payload"].get("capacity")) is not int
        or events[0]["payload"] != {"capacity": capacity}
    ):
        raise Error("REPLAY_MISMATCH")
    for index, event in enumerate(events, 1):
        if event["payload_version"] != 1 or event["sequence"] != index:
            raise Error("REPLAY_MISMATCH")
        if index == 1:
            continue
        b = read_projection(event["payload"])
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


def outcome(kind, version, current, data):
    return version, dict(
        data,
        response_kind=kind,
        replayed=kind == "replayed",
        committed_snapshot_version=None if kind == "preview" else version,
        current_snapshot_version=current,
        requires_approval=kind == "preview",
    )


def original_command(group, key):
    first = group[0]
    kind = first["kind"]
    payload = first["payload"]
    if kind != "receive" and len(group) != 1:
        raise ValueError
    if kind == "init":
        if first["bottle_id"] is not None:
            raise ValueError
        return Command(kind, key, capacity=payload["capacity"])
    if kind == "receive":
        if any(
            (e["payload"]["wine"], e["payload"]["vintage"], e["payload"]["release_id"])
            != (payload["wine"], payload["vintage"], payload["release_id"])
            for e in group
        ):
            raise ValueError
        return Command(
            kind,
            key,
            wine=payload["wine"],
            vintage=payload["vintage"],
            slots=tuple(e["payload"]["slot"] for e in group),
        )
    destination = None
    if kind == "move":
        destination = "outside" if payload["slot"] is None else str(payload["slot"])
    return Command(
        kind,
        key,
        bottle_id=first["bottle_id"],
        expected_version=payload["version"] - 1,
        destination=destination,
    )


def verify_receipts(db, events):
    # Compare historical totals at each command boundary, never against today's counts.
    groups = groupby(events, key=lambda e: e["command_id"])
    rows = db.execute("SELECT * FROM receipt ORDER BY snapshot")
    state = {}
    totals = counts([])
    try:
        for version, (entry, row) in enumerate(zip_longest(groups, rows), 1):
            command_id, items = entry
            group = list(items)
            if row["snapshot"] != version or row["command_id"] != command_id:
                raise ValueError
            cmd = original_command(group, row["key"])
            cmd.validate()
            if digest(cmd) != row["digest"]:
                raise ValueError
            changed = []
            for event in group:
                if event["actor"] != row["principal"] or event["kind"] != cmd.action:
                    raise ValueError
                if cmd.action == "init":
                    continue
                b = read_projection(event["payload"])
                if event["bottle_id"] != b.id:
                    raise ValueError
                before = counts([state[b.id]] if b.id in state else [])
                after = counts([b])
                for name in totals:
                    totals[name] += after[name] - before[name]
                state[b.id] = b
                changed.append(b)
            expected = receipt_result(command_id, changed, totals)
            actual = infra.decode(row["result"], "INVALID_RECEIPT")
            if json.dumps(actual, sort_keys=True) != json.dumps(
                expected, sort_keys=True
            ):
                raise ValueError
    except (ValueError, TypeError, KeyError, Error, RecursionError):
        raise Error("INVALID_RECEIPT") from None
