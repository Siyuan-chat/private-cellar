"""In-process service boundary. Only Client.call is for restricted adapters."""

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from threading import Lock
from time import monotonic, time
import sqlite3
from . import application as app, infra
from .contracts import (
    command_fields,
    digest,
    projection,
    error_response,
    ExecutionContext,
)
from .filters import validate
from .domain import Command, Error, counts
from .identity import (
    Authority,
    Grant,
    SCOPES,
    READ,
    LOCATION,
    HISTORY,
    PREVIEW,
    RESULT,
    canonical,
    require,
)


@dataclass(frozen=True)
class Plan:
    grant: Grant
    cmd: Command
    context: ExecutionContext
    version: int
    current: tuple
    changed: tuple
    capacity: int
    created: float
    deadline: float
    generation: str
    catalog_revision: object

    @property
    def key(self):
        return self.grant.actor, self.cmd.idempotency_key

    @property
    def id(self):
        return self.context.preview_id

    @property
    def after(self):
        return [b for b in self.current if b.id != self.cmd.bottle_id] + list(
            self.changed
        )

    def view(self):
        old = [b for b in self.current if b.id == self.cmd.bottle_id]
        _, cabinet, principal, client, owner = self.grant.actor.split("/")
        data = dict(
            proposal_schema_version=1,
            preview_id=self.id,
            operation_id=self.id,
            requester_principal=principal,
            client_id=client,
            cellar_id=cabinet,
            owner_id=owner,
            executed_by="local_service",
            grant_revision=self.grant.revision,
            binding=self.generation,
            canonical_command=command_fields(self.cmd),
            command_digest=digest(self.cmd),
            snapshot_version=self.version,
            dependency_versions={b.id: b.version for b in old},
            allocated_ids=[b.id for b in self.changed if not old],
            idempotency_key=self.cmd.idempotency_key,
            before=dict(
                counts=counts(self.current), bottles=list(map(projection, old))
            ),
            after=dict(
                counts=counts(self.after), bottles=list(map(projection, self.changed))
            ),
            affected_objects=[b.id for b in self.changed],
            created_at=self.created,
            expires_at=self.created + 300,
            status="pending",
        )
        return dict(data, proposal_digest=sha256(canonical(data).encode()).hexdigest())


def visible(row, g):
    return {
        k: v
        for k, v in row.items()
        if LOCATION in g.scopes or k not in ("slot", "occupied")
    }


def filtered(result, g):
    require(RESULT in g.scopes, "RESULT_UNAVAILABLE")
    return dict(
        result,
        bottles=[visible(b, g) for b in result["bottles"]],
        counts=visible(result["counts"], g),
    )


@dataclass(frozen=True)
class InventoryRead:
    version: int
    data: object


def query(method, g, current, events, capacity, sort="id", filters=None):
    if method == "history":
        require(HISTORY in g.scopes and filters is None and sort == "id")
        return [
            dict(action=e["kind"], bottle=visible(e["payload"], g))
            for e in events
            if e["actor"] == g.actor and (LOCATION in g.scopes or e["kind"] != "move")
        ]
    if filters is None:
        filters = {}
    validate(filters, sort, LOCATION in g.scopes, capacity)
    rows = [b for b in current if all(getattr(b, k) == v for k, v in filters.items())]
    rows.sort(key=lambda b: (getattr(b, sort) is None, getattr(b, sort)))
    return dict(
        bottles=[visible(projection(b), g) for b in rows],
        counts=visible(counts(rows), g),
    )


class Client:
    def __init__(self, service, token):
        self.__service = service
        self.__token = token

    def call(self, method, **kwargs):
        try:
            return self.__service._call(self.__token, method, **kwargs)
        except (TypeError, ValueError):
            raise Error("INVALID_INPUT") from None
        except (sqlite3.Error, OSError) as exc:
            raise Error(error_response(exc)["code"]) from None


class LocalService(Authority):
    def __init__(
        self,
        path,
        vault=None,
        *,
        create=False,
        clock=monotonic,
        revoke_all_on_recovery=False,
    ):
        if vault is None:
            from .vault import SystemVault

            vault = SystemVault()
        self.path = path.resolve()
        require(self.path.stat().st_nlink == 1)
        self.file_id = self.identity()
        self.generation = app.uid()
        self.work = Lock()
        self.cursors = {}
        self.drafts = {}
        self.retired = {}
        self.active = {}
        self.status = {}
        with infra.transaction(self.path, write=True) as (db, _):
            app.checked_state(db)
            cabinet = db.execute("SELECT id FROM cabinet").fetchone()[0]
            if create:
                require(
                    not db.execute(
                        "SELECT 1 FROM receipt WHERE principal LIKE 'svc1/%'"
                    ).fetchone()
                )
        super().__init__(
            self.path, cabinet, vault, create, clock, revoke_all_on_recovery
        )

    def retire(self, p, status):
        self.active.pop(p.key, None)
        self.status.pop(p.id, None)
        if status != "committed":
            self.retired[p.key] = (
                digest(p.cmd),
                dict(
                    operation_id=p.id,
                    preview_id=p.id,
                    status=status,
                    action=p.cmd.action,
                    requires_owner_action=False,
                ),
            )

    def sweep(self):
        super().sweep()
        for token, draft in list(self.drafts.items()):
            if token not in self.sessions or self.clock() >= draft[2]:
                del self.drafts[token]
        for cursor, (session, end, *_) in list(self.cursors.items()):
            if session not in self.sessions or self.clock() >= end:
                del self.cursors[cursor]
        for p in list(self.active.values()):
            if self.status[p.id] == "pending" and self.clock() >= p.deadline:
                self.retire(p, "expired")

    def invalidate(self, client_id):
        super().invalidate(client_id)
        self.sweep()
        for p in list(self.active.values()):
            if p.grant.client_id == client_id and self.status[p.id] == "pending":
                self.retire(p, "invalidated")

    def close(self):
        with self.work, self.lock:
            super().close()
            self.cursors.clear()
            self.drafts.clear()
            for mapping in (
                self.active,
                self.status,
                self.retired,
                self.offers,
                self.tickets,
            ):
                mapping.clear()

    def identity(self):
        st = self.path.stat()
        return st.st_dev, st.st_ino

    def bound(self, db):
        try:
            require(
                self.path.stat().st_nlink == 1
                and self.identity() == self.file_id
                and db.execute("SELECT id FROM cabinet").fetchone()[0] == self.cabinet,
                "PREVIEW_MISMATCH",
            )
        except (OSError, Error):
            self.disabled = True
            raise Error("PREVIEW_MISMATCH") from None

    @contextmanager
    def verified(self, write=False):
        with infra.transaction(self.path, write=write) as (db, _):
            data = app.checked_state(db)
            self.bound(db)
            yield db, data

    def reconnect(self, owner, client_id):
        from .identity import Credential

        with self.lock:
            self.owner_only(owner)
            require(client_id in self.clients)
            try:
                cred = Credential(client_id, self.vault[client_id])
            except Exception:
                raise Error("FORBIDDEN") from None
            return self.connect(cred)

    def connect(self, cred):
        return Client(self, self.authenticate(cred))

    def _call(
        self,
        token,
        method,
        *,
        command=None,
        refresh=False,
        request_id=None,
        key=None,
        operation_id=None,
        **options,
    ):
        with self.work, self.lock:
            g = self.check(token)
            require(g and method in ("list", "history", "preview", "result"))
            result = method == "result"
            require(result or (key is None and operation_id is None))
            require(method == "preview" or (command is None and refresh is False))
            require(
                READ in g.scopes and (not result or RESULT in g.scopes),
                "RESULT_UNAVAILABLE" if result else "FORBIDDEN",
            )
            require(
                not options.keys() - {"sort", "filters"}
                and (not options or method in ("list", "history"))
            )
            with self.verified() as (db, (current, capacity, events)):
                self.check(token)
                if result:
                    require(
                        type(key) is str and type(operation_id) is str,
                        "RESULT_UNAVAILABLE",
                    )
                    row = db.execute(
                        "SELECT result,snapshot FROM receipt WHERE principal=? AND key=? AND command_id=?",
                        (g.actor, key, operation_id),
                    ).fetchone()
                    if row:
                        self.retired.pop((g.actor, key), None)
                        return filtered(
                            app.outcome(
                                "replayed",
                                row["snapshot"],
                                infra.snapshot(db),
                                infra.decode(row["result"]),
                            )[1],
                            g,
                        )
                    retired = self.retired.get((g.actor, key))
                    if retired and retired[1]["operation_id"] == operation_id:
                        if retired[1]["status"] == "unknown":
                            retired[1]["status"] = "invalidated"
                        return retired[1].copy()
                    p = self.active.get((g.actor, key))
                    require(p and p.id == operation_id, "RESULT_UNAVAILABLE")
                    return self.summary(p, infra.snapshot(db))
                if method == "preview":
                    return self.propose(
                        db, g, command, current, capacity, refresh, request_id
                    )
                return query(method, g, current, events, capacity, **options)

    def owner_grant(self):
        actor = "/".join(("svc1", self.cabinet, self.owner, self.owner, self.owner))
        return Grant(actor, self.owner, 1, SCOPES)

    def owner_propose(self, token, cmd, version, request_id):
        with self.work, self.lock:
            self.owner_only(token)
            with self.verified() as (db, (current, capacity, _)):
                self.owner_only(token)
                require(type(version) is int, "INVALID_INPUT")
                require(version == infra.snapshot(db), "STALE_VERSION")
                return self.propose(
                    db, self.owner_grant(), cmd, current, capacity, False, request_id
                )

    def view_preference(self, token, view=None):
        with self.lock:
            self.owner_only(token)
            path = self.file.with_name("view")
            allowed = ("wall", "table", "rack")
            if view is None:
                if not path.is_file() or path.is_symlink():
                    return "wall"
                with path.open("rb") as stream:
                    value = stream.read(6)
                return next((v for v in allowed if v.encode() == value), "wall")
            require(view in allowed, "INVALID_INPUT")
            tmp = self.file.with_name(app.uid())
            with tmp.open("x") as stream:
                stream.write(view)
            tmp.replace(path)
            return view

    def summary(self, p, version):
        if self.status[p.id] == "pending":
            if self.clock() >= p.deadline:
                self.status[p.id] = "expired"
            elif p.version != version or (
                p.grant != self.owner_grant()
                and self.clients[p.grant.client_id]["revision"] != p.grant.revision
            ):
                self.status[p.id] = "invalidated"
        if self.status[p.id] == "unknown":
            self.status[p.id] = "invalidated"
        status = self.status[p.id]
        if status != "pending":
            self.retire(p, status)
        return dict(
            operation_id=p.id,
            preview_id=p.id,
            status=status,
            action=p.cmd.action,
            requires_owner_action=status == "pending",
        )

    def propose(self, db, g, cmd, current, capacity, refresh, request_id):
        require(
            PREVIEW in g.scopes
            and type(cmd) is Command
            and cmd.action != "init"
            and type(refresh) is bool
        )
        require(LOCATION in g.scopes or cmd.action in ("open", "finish"))
        cmd = Command(**command_fields(cmd))
        cmd.validate()
        cached = app.receipt(db, g.actor, cmd)
        if cached:
            self.retired.pop((g.actor, cmd.idempotency_key), None)
            return filtered(cached[1], g)
        version = infra.snapshot(db)
        key = (g.actor, cmd.idempotency_key)
        old = self.active.get(key)
        previous = self.retired.get(key)
        if previous:
            require(previous[0] == digest(cmd), "IDEMPOTENCY_CONFLICT")
            require(refresh, "PREVIEW_MISMATCH")
        if not old:
            require(
                len(self.active) < 64
                and (previous or len(self.active) + len(self.retired) < 4096)
            )
        if old:
            require(digest(old.cmd) == digest(cmd), "IDEMPOTENCY_CONFLICT")
            view = self.summary(old, version)
            if not refresh:
                require(view["status"] == "pending", "PREVIEW_MISMATCH")
                return view
        _, changed = app.plan(db, cmd, current, capacity)
        ctx = ExecutionContext(
            request_id or app.uid(), g.actor, g.client_id, preview_id=app.uid()
        )
        p = Plan(
            g,
            cmd,
            ctx,
            version,
            tuple(current),
            tuple(changed),
            capacity,
            time(),
            self.clock() + 300,
            self.generation,
            infra.revision(db),
        )
        if old:
            self.status.pop(old.id, None)
        self.retired.pop(p.key, None)
        self.active[p.key] = p
        self.status[p.id] = "pending"
        return self.summary(p, version)

    def find(self, owner, operation):
        self.owner_only(owner)
        p = next((p for p in self.active.values() if p.id == operation), None)
        if not p and any(
            v["operation_id"] == operation and v["status"] == "expired"
            for _, v in self.retired.values()
        ):
            raise Error("APPROVAL_EXPIRED")
        require(p, "PREVIEW_NOT_FOUND")
        if p.grant != self.owner_grant():
            self.current(p.grant)
        if self.status[p.id] == "pending" and self.clock() >= p.deadline:
            self.retire(p, "expired")
            raise Error("APPROVAL_EXPIRED")
        require(self.status[p.id] == "pending", "PREVIEW_MISMATCH")
        return p

    def inspect(self, owner, operation):
        with self.work, self.lock:
            p = self.find(owner, operation)
            with self.verified() as (db, _):
                require(
                    self.summary(p, infra.snapshot(db))["status"] == "pending",
                    "STALE_VERSION",
                )
                return p.view()

    def guard(self, owner, p, db):
        self.owner_only(owner)
        if p.grant != self.owner_grant():
            self.current(p.grant)
        self.bound(db)
        require(
            self.active[p.key] is p
            and self.status[p.id] == "executing"
            and p.generation == self.generation,
            "PREVIEW_MISMATCH",
        )
        require(self.clock() < p.deadline, "APPROVAL_EXPIRED")

    def decide(self, owner, shown, action):
        with self.work:
            with self.lock:
                self.owner_only(owner)
                require(
                    type(shown) is dict
                    and action in ("approve_execute", "reject", "cancel")
                )
                p = self.find(owner, shown.get("preview_id"))
                require(canonical(shown) == canonical(p.view()), "PREVIEW_MISMATCH")
                if action != "approve_execute":
                    self.status[p.id] = (
                        "rejected" if action == "reject" else "cancelled"
                    )
                    status = self.status[p.id]
                    self.retire(p, status)
                    return status
                self.status[p.id] = "executing"
            try:
                with self.verified(True) as (db, (current, capacity, _)):
                    with self.lock:
                        self.guard(owner, p, db)
                        cached = app.receipt(db, p.grant.actor, p.cmd)
                        if cached:
                            require(cached[1]["command_id"] == p.id, "PREVIEW_MISMATCH")
                            self.status[p.id] = "committed"
                            return cached[1]
                        require(
                            infra.snapshot(db) == p.version
                            and tuple(current) == p.current
                            and capacity == p.capacity
                            and infra.revision(db) == p.catalog_revision,
                            "STALE_VERSION",
                        )
                    result = app._persist(
                        db, p.grant.actor, p.cmd, p.changed, p.after, p.version, p.id
                    )[1]
                    with self.lock:
                        self.guard(owner, p, db)
                        self.status[p.id] = "unknown"
                        db.commit()
                self.status[p.id] = "committed"
                return result
            except BaseException as exc:
                if self.status[p.id] == "executing":
                    self.status[p.id] = "failed"
                    if isinstance(exc, Error):
                        self.status[p.id] = (
                            "expired"
                            if exc.code == "APPROVAL_EXPIRED"
                            else "invalidated"
                        )
                if isinstance(exc, (sqlite3.Error, OSError)):
                    raise Error(error_response(exc)["code"]) from None
                raise
            finally:
                with self.lock:
                    self.retire(p, self.status[p.id])

    def owner_read(self, owner, resource):
        """Authoritative Owner views, including recovery after a lost response."""
        with self.work, self.lock:
            self.owner_only(owner)
            with self.verified() as (db, (current, capacity, events)):
                version = infra.snapshot(db)
                self.owner_only(owner)
                if resource == "approvals":
                    return dict(
                        snapshot_version=version,
                        server_time=time(),
                        items=[
                            dict(p.view(), remaining=max(0, p.deadline - self.clock()))
                            for p in self.active.values()
                            if self.status[p.id] == "pending"
                        ],
                    )
                if resource == "results":
                    rows = db.execute(
                        "SELECT principal,result,snapshot FROM receipt ORDER BY snapshot DESC"
                    )
                    return [
                        dict(
                            infra.decode(row["result"]),
                            committed_snapshot_version=row["snapshot"],
                            client_id=row["principal"].split("/")[3],
                        )
                        for row in rows
                        if row["principal"].startswith("svc1/" + self.cabinet + "/")
                        and row["principal"].endswith("/" + self.owner)
                        and len(row["principal"].split("/")) == 5
                    ]
                if resource == "verify":
                    app.verify_catalog(db, None)
                    return dict(
                        verified=True,
                        events=len(events),
                        snapshot_version=version,
                        counts=counts(current),
                    )
                if resource == "history":
                    return events
                require(resource == "list")
                return dict(
                    bottles=list(map(projection, current)),
                    counts=counts(current),
                    capacity=capacity,
                )

    def locations(self, token):
        return self.inventory_read(token, "locations").data

    def inventory_read(self, token, resource, selector=None):
        with self.work, self.lock:
            grant = self.check(token)
            require(not grant or READ in grant.scopes)
            with self.verified() as (db, (current, capacity, events)):
                self.check(token)
                version = infra.snapshot(db)
                if resource == "locations":
                    require(not grant or LOCATION in grant.scopes)
                    data = dict(
                        capacity=capacity,
                        occupied=[
                            dict(slot=b.slot, bottle_id=b.id)
                            for b in current
                            if b.slot is not None
                        ],
                    )
                elif resource == "history":
                    data = (
                        query("history", grant, current, events, capacity)
                        if grant
                        else events
                    )
                else:
                    require(resource == "inventory")
                    data = (
                        query("list", grant, current, events, capacity)
                        if grant
                        else dict(
                            bottles=list(map(projection, current)),
                            counts=counts(current),
                            capacity=capacity,
                        )
                    )
                    if selector == "counts":
                        data = data["counts"]
                    elif selector is not None:
                        data = next(
                            (b for b in data["bottles"] if b["id"] == selector), None
                        )
                        require(data is not None, "NOT_FOUND")
                return InventoryRead(version, data)

    def search(self, token, **options):
        return self.search_read(token, **options).data

    def search_read(
        self, token, *, filters=None, sort="id", limit=50, cursor=None, totals=False
    ):
        with self.work, self.lock:
            grant = self.check(token)
            require(grant and READ in grant.scopes)
            require(
                type(limit) is int and 1 <= limit <= 100 and type(sort) is str,
                "INVALID_INPUT",
            )
            with self.verified() as (db, (current, capacity, events)):
                result = query("list", grant, current, events, capacity, sort, filters)
                version = infra.snapshot(db)
                self.check(token)
                if totals:
                    return InventoryRead(version, result["counts"])
                signature = sha256(canonical([filters, sort, limit]).encode()).digest()
                start = 0
                if cursor is not None:
                    page = self.cursors.get(cursor) if type(cursor) is str else None
                    require(
                        page and page[0] is token and page[2] == signature,
                        "INVALID_INPUT",
                    )
                    require(page[3] == version, "STALE_VERSION")
                    start = page[4]
                end = start + limit
                rows = result["bottles"]
                more = None
                if end < len(rows):
                    require(len(self.cursors) < 2048, "RESOURCE_LIMIT")
                    more = app.uid()
                    self.cursors[more] = (
                        token,
                        self.clock() + 120,
                        signature,
                        version,
                        end,
                    )
                return InventoryRead(
                    version,
                    dict(
                        snapshot_version=version,
                        counts=result["counts"],
                        bottles=rows[start:end],
                        next_cursor=more,
                    ),
                )
