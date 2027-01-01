from dataclasses import dataclass, replace
from typing import Optional
from uuid import UUID
import re


class Error(Exception):
    def __init__(self, code, field=None):
        self.code, self.field = code, field
        super().__init__(code)


@dataclass(frozen=True)
class Command:
    action: str
    idempotency_key: str
    capacity: Optional[int] = None
    wine: Optional[str] = None
    vintage: Optional[str] = None
    slots: tuple = ()
    bottle_id: Optional[str] = None
    expected_version: Optional[int] = None
    destination: Optional[str] = None

    def validate(self):
        fields = dict(
            init={"capacity"},
            receive={"wine", "vintage", "slots"},
            open=set(),
            move={"destination"},
            finish=set(),
        )
        if self.action not in fields:
            raise Error("INVALID_INPUT", "action")
        required = fields[self.action]
        if self.action in ("open", "move", "finish"):
            required.update(("bottle_id", "expected_version"))
        for name, value in vars(self).items():
            if name in ("action", "idempotency_key"):
                continue
            if name not in required and value != (() if name == "slots" else None):
                raise Error("INVALID_INPUT", name)
            if name in required and value is None:
                raise Error("INVALID_INPUT", name)
        for name in ("idempotency_key", "wine", "vintage", "bottle_id", "destination"):
            value = getattr(self, name)
            if value is not None and (
                not isinstance(value, str)
                or not value.strip()
                or not value.isprintable()
                or len(value) > 200
            ):
                raise Error("INVALID_INPUT", name)
        if not self.idempotency_key:
            raise Error("INVALID_INPUT", "idempotency_key")
        if self.vintage and not re.fullmatch(r"NV|unknown|[1-9][0-9]{3}", self.vintage):
            raise Error("INVALID_INPUT", "vintage")
        if self.bottle_id:
            try:
                if str(UUID(self.bottle_id)) != self.bottle_id:
                    raise ValueError
            except ValueError:
                raise Error("INVALID_INPUT", "bottle_id")
        for name in ("capacity", "expected_version"):
            n = getattr(self, name)
            if n is not None and (type(n) is not int or not 1 <= n <= 10**9):
                raise Error("INVALID_INPUT", name)
        if self.destination and not re.fullmatch(
            "outside|1000000000|[1-9][0-9]{0,8}", self.destination
        ):
            raise Error("INVALID_INPUT", "destination")
        if self.action == "receive" and (
            type(self.slots) is not tuple
            or not self.slots
            or any(type(n) is not int for n in self.slots)
        ):
            raise Error("INVALID_INPUT", "slots")


@dataclass(frozen=True)
class Bottle:
    id: str
    release_id: str
    wine: str
    vintage: str
    slot: Optional[int]
    state: str = "sealed"
    version: int = 1

    def apply(self, cmd):
        if cmd.expected_version != self.version:
            raise Error("STALE_VERSION", "expected_version")
        if cmd.action == "open" and self.state == "sealed":
            return replace(self, state="opened", version=self.version + 1)
        if cmd.action == "finish" and self.state == "opened":
            return replace(self, state="finished", slot=None, version=self.version + 1)
        if cmd.action == "move" and self.state != "finished":
            slot = None if cmd.destination == "outside" else int(cmd.destination)
            if slot != self.slot:
                return replace(self, slot=slot, version=self.version + 1)
        raise Error("INVALID_TRANSITION", "action")


def counts(bottles):
    return dict(
        held=sum(b.state != "finished" for b in bottles),
        sealed=sum(b.state == "sealed" for b in bottles),
        occupied=sum(b.slot is not None for b in bottles),
    )
