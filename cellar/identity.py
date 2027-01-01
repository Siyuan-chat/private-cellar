"""Trusted local launcher only. Session handles never cross the adapter."""

import fcntl
import hashlib
import hmac
import json
import os
import secrets
import stat
from dataclasses import dataclass, field
from threading import RLock
from uuid import UUID
from .application import uid
from .domain import Error

READ = "inventory.read"
LOCATION = "inventory.location.read"
HISTORY = "inventory.history.read"
PREVIEW = "inventory.preview"
RESULT = "result.read"
SCOPES = frozenset((READ, LOCATION, HISTORY, PREVIEW, RESULT))


def require(ok, code="FORBIDDEN"):
    if not ok:
        raise Error(code)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def valid_id(value):
    try:
        require(type(value) is str and str(UUID(value)) == value)
    except ValueError:
        raise Error("FORBIDDEN") from None


@dataclass(frozen=True)
class Credential:
    client_id: str
    secret: str = field(repr=False)


@dataclass(frozen=True)
class Offer:
    client_id: str
    scopes: tuple


@dataclass(frozen=True)
class Grant:
    actor: str
    client_id: str
    revision: int
    scopes: frozenset


def write_registry(stream, record):
    stream.write(record)
    stream.flush()
    os.fsync(stream.fileno())


class Authority:
    def __init__(self, path, cabinet, vault, create, clock, recover=False):
        valid_id(cabinet)
        self.clock = clock
        self.cabinet = cabinet
        self.vault = vault
        self.lock = RLock()
        self.pid = os.getpid()
        self.confirmed = set()
        self.sessions = {}
        self.tickets = {}
        self.offers = {}
        self.disabled = False
        root = path.with_name(path.name + ".authority")
        root.mkdir(mode=0o700, exist_ok=True)
        info = root.lstat()
        require(
            stat.S_ISDIR(info.st_mode)
            and info.st_uid == os.getuid()
            and not info.st_mode & 0o077
        )
        self.file = root / "registry"
        self.marker = root / "updating"
        self.handle = (root / "lock").open("a")
        try:
            fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            dirty = os.fstat(self.handle.fileno()).st_size != 0 or self.marker.exists()
            require(
                (not dirty and recover is False)
                or (dirty and recover is True and not create)
            )
            if create:
                require(not self.file.exists())
                self.owner = uid()
                self.clients = {}
                self.secret = secrets.token_hex(32)
                vault[self.owner] = self.secret
                self.save()
            else:
                data = json.loads(self.file.read_text())
                self.owner = data["owner"]
                valid_id(self.owner)
                self.clients = data["clients"]
                self.secret = vault[self.owner]
                if recover:
                    require(
                        len(self.secret) == 64
                        and self.file.read_text() == self.record()
                    )
                    for row in self.clients.values():
                        row.update(
                            active=False, revision=row["revision"] + 1, scopes=[]
                        )
                    self.save(recovery=True)
                    self.clear_fence()
            self.live()
        except BaseException as exc:
            self.handle.close()
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            raise Error("FORBIDDEN") from None

    def record(self):
        body = dict(cabinet=self.cabinet, owner=self.owner, clients=self.clients)
        tag = hmac.digest(
            self.secret.encode(), canonical(body).encode(), "sha256"
        ).hex()
        return canonical(dict(body, tag=tag))

    def clear_fence(self):
        fd = self.handle.fileno()
        os.ftruncate(fd, 0)
        os.fsync(fd)

    def save(self, recovery=False):
        self.disabled = True
        self.marker.touch(exist_ok=recovery)
        self.sync_directory()
        tmp = self.file.with_name(uid())
        with os.fdopen(
            os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
        ) as stream:
            write_registry(stream, self.record())
        tmp.replace(self.file)
        self.sync_directory()
        self.marker.unlink()
        self.sync_directory()
        self.disabled = False

    def sync_directory(self):
        fd = os.open(self.file.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def sweep(self):
        now = self.clock()
        for mapping in (self.sessions, self.tickets, self.offers):
            for key, (_, end) in list(mapping.items()):
                if now >= end:
                    del mapping[key]

    def live(self):
        self.sweep()
        require(
            not self.handle.closed and not self.disabled and os.getpid() == self.pid
        )
        try:
            require(
                not self.marker.exists()
                and len(self.secret) == 64
                and self.file.read_text() == self.record()
                and hmac.compare_digest(self.secret, self.vault[self.owner])
            )
        except Exception:
            self.disabled = True
            raise Error("FORBIDDEN") from None

    def close(self):
        with self.lock:
            self.sessions.clear()
            self.handle.close()

    def session(self, grant):
        token = object()
        self.sessions[token] = (grant, self.clock() + 900)
        return token

    def unlock(self):
        # Only the OS-trusted host can open an Owner session.
        with self.lock:
            self.live()
            return self.session(None)

    def check(self, token):
        self.live()
        grant, until = self.sessions.get(token, (None, float("-inf")))
        require(self.clock() < until)
        if grant:
            self.current(grant)
        return grant

    def owner_only(self, token):
        require(self.check(token) is None)

    def current(self, grant):
        row = self.clients.get(grant.client_id)
        require(row and row["revision"] == grant.revision and row["active"])

    def offer(self, owner, scopes=()):
        with self.lock:
            self.owner_only(owner)
            scopes = frozenset(scopes)
            require(scopes <= SCOPES)
            offer = Offer(uid(), tuple(sorted(set(scopes))))
            self.offers[offer] = (owner, self.clock() + 120)
            return offer

    def authorize(self, owner, offer):
        with self.lock:
            self.owner_only(owner)
            who, end = self.offers.pop(offer, (None, 0))
            require(who is owner and self.clock() < end)
            ticket = object()
            self.tickets[ticket] = (offer, end)
            return ticket

    def exchange(self, ticket):
        with self.lock:
            self.live()
            offer, end = self.tickets.pop(ticket, (None, 0))
            require(offer and self.clock() < end)
            cred = Credential(offer.client_id, secrets.token_hex(32))
            self.vault[cred.client_id] = cred.secret
            require(self.vault[cred.client_id] == cred.secret)
            self.clients[cred.client_id] = dict(
                principal=uid(),
                revision=1,
                active=True,
                scopes=list(offer.scopes),
                verifier=hashlib.sha256(cred.secret.encode()).hexdigest(),
            )
            self.save()
            self.confirmed.add(cred.client_id)
            return cred

    def registrations(self, owner):
        with self.lock:
            self.owner_only(owner)
            return [
                dict(
                    client_id=k,
                    revision=row["revision"],
                    active=row["active"],
                    scopes=tuple(row["scopes"]),
                )
                for k, row in self.clients.items()
            ]

    def confirm_registration(self, owner, entry):
        with self.lock:
            require(entry in self.registrations(owner) and entry["active"])
            self.confirmed.add(entry["client_id"])

    def logout(self, owner):
        with self.lock:
            self.owner_only(owner)
            del self.sessions[owner]
            self.offers.clear()
            self.tickets.clear()

    def authenticate(self, cred):
        with self.lock:
            self.live()
            require(type(cred) is Credential and type(cred.secret) is str)
            valid_id(cred.client_id)
            require(cred.client_id in self.confirmed)
            row = self.clients.get(cred.client_id)
            require(
                row
                and row["active"]
                and hmac.compare_digest(
                    row["verifier"], hashlib.sha256(cred.secret.encode()).hexdigest()
                )
            )
            try:
                require(hmac.compare_digest(self.vault[cred.client_id], cred.secret))
            except Exception:
                raise Error("FORBIDDEN") from None
            valid_id(row["principal"])
            actor = "/".join(
                ("svc1", self.cabinet, row["principal"], cred.client_id, self.owner)
            )
            return self.session(
                Grant(actor, cred.client_id, row["revision"], frozenset(row["scopes"]))
            )

    def revise(self, owner, client_id, scopes=None):
        with self.lock:
            self.owner_only(owner)
            row = self.clients.get(client_id)
            require(row and row["active"])
            new = frozenset(scopes or ())
            require(new <= SCOPES)
            # Fence restart before mutating permissions, even if directory
            # entry creation subsequently fails (e.g. quota exhausted).
            self.disabled = True
            try:
                fd = self.handle.fileno()
                require(os.write(fd, b"!") == 1, "STORAGE_ERROR")
                os.fsync(fd)
                row.update(
                    revision=row["revision"] + 1,
                    active=scopes is not None,
                    scopes=sorted(new),
                )
                self.save()
                self.clear_fence()
            except BaseException as exc:
                self.disabled = True
                if isinstance(exc, OSError):
                    raise Error("STORAGE_ERROR") from None
                raise
            finally:
                self.invalidate(client_id)

    def invalidate(self, client_id):
        for token, (grant, _) in list(self.sessions.items()):
            if grant and grant.client_id == client_id:
                del self.sessions[token]
