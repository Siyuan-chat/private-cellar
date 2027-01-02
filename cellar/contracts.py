"""M1a-1 local contracts. Context carries provenance, never grants permissions."""

from dataclasses import dataclass
from hashlib import sha256
import json
import sqlite3
from typing import Iterable, Literal, Optional, TypedDict, Union

from .domain import Bottle, Command, Error

InventoryCommandV1 = Command
COMMAND_SCHEMA_VERSION = 1
RESPONSE_SCHEMA_VERSION = 1


class BottleProjectionV1(TypedDict):
    id: str
    release_id: str
    wine: str
    vintage: str
    slot: Optional[int]
    state: str
    version: int


class CabinetV1(TypedDict):
    capacity: int


InventoryEventPayloadV1 = Union[CabinetV1, BottleProjectionV1]


class CountsV1(TypedDict):
    held: int
    sealed: int
    occupied: int


class InventoryReceiptResultV1(TypedDict):
    command_id: str
    bottles: list[BottleProjectionV1]
    counts: CountsV1


class Proposal(TypedDict):
    preview_id: str
    principal: str
    command: dict
    snapshot_version: int
    before: CountsV1
    after: CountsV1
    bottles: list[BottleProjectionV1]
    requires_approval: bool


class ReceiptView(InventoryReceiptResultV1):
    response_kind: Literal["committed", "replayed"]
    replayed: bool
    committed_snapshot_version: int
    current_snapshot_version: int
    requires_approval: bool


class ErrorResponse(TypedDict):
    code: str
    field: Optional[str]
    retryable: bool
    recovery_action: str


@dataclass(frozen=True)
class ApprovalDecision:
    """Contract only. No external path consumes approvals in M1a-1."""

    preview_id: str
    approved_by: str
    decision: Literal["approve_execute", "reject"]


@dataclass(frozen=True)
class ExecutionContext:
    request_id: str
    principal_id: str
    client_id: Optional[str] = None
    session_id: Optional[str] = None
    preview_id: Optional[str] = None

    def __post_init__(self):
        for field in ("request_id", "principal_id"):
            value = getattr(self, field)
            if not isinstance(value, str) or not value.strip():
                raise Error("INVALID_INPUT", field)


@dataclass(frozen=True)
class QuerySpec:
    action: Literal["list", "history"]
    verify: bool = False

    def __post_init__(self):
        if (
            self.action not in ("list", "history")
            or type(self.verify) is not bool
            or (self.verify and self.action != "history")
        ):
            raise Error("INVALID_INPUT", "query")


@dataclass(frozen=True)
class RequestEnvelope:
    context: ExecutionContext
    command: Union[InventoryCommandV1, QuerySpec]
    preview: bool = False
    command_schema_version: int = COMMAND_SCHEMA_VERSION

    def __post_init__(self):
        if (
            type(self.command_schema_version) is not int
            or self.command_schema_version != COMMAND_SCHEMA_VERSION
        ):
            raise Error("INVALID_INPUT", "command_schema_version")
        if (
            not isinstance(self.context, ExecutionContext)
            or type(self.preview) is not bool
        ):
            raise Error("INVALID_INPUT", "request")
        if isinstance(self.command, QuerySpec) and not self.preview:
            return
        if type(self.command) is not InventoryCommandV1 or not isinstance(
            self.command.action, str
        ):
            raise Error("INVALID_INPUT", "command")
        self.command.validate()


@dataclass(frozen=True)
class ExecutionResult:
    request_id: str
    snapshot_version: int
    data: dict
    is_command: bool

    def response(self):
        result = response_base(self.request_id)
        if self.is_command:
            result["command_schema_version"] = COMMAND_SCHEMA_VERSION
        result.update(
            snapshot_version=self.snapshot_version,
            data=self.data,
            evidence=[
                b["id"] + "@" + str(b["version"]) for b in self.data.get("bottles", [])
            ],
        )
        return result


def response_base(request_id):
    return dict(
        schema_version=RESPONSE_SCHEMA_VERSION,
        request_id=request_id,
        snapshot_version=None,
        data=None,
        evidence=[],
        warnings=[],
    )


def command_fields(cmd: InventoryCommandV1) -> dict:
    return dict(
        action=cmd.action,
        idempotency_key=cmd.idempotency_key,
        capacity=cmd.capacity,
        wine=cmd.wine,
        vintage=cmd.vintage,
        slots=cmd.slots,
        bottle_id=cmd.bottle_id,
        expected_version=cmd.expected_version,
        destination=cmd.destination,
    )


def digest(cmd: InventoryCommandV1) -> str:
    raw = json.dumps(
        command_fields(cmd), sort_keys=True, ensure_ascii=True, separators=(", ", ": ")
    )
    return sha256(raw.encode("utf-8")).hexdigest()


def projection(b: Bottle) -> BottleProjectionV1:
    return BottleProjectionV1(
        id=b.id,
        release_id=b.release_id,
        wine=b.wine,
        vintage=b.vintage,
        slot=b.slot,
        state=b.state,
        version=b.version,
    )


def read_projection(payload: dict) -> Bottle:
    """Never fill missing historical fields using today's domain defaults."""
    try:
        b = Bottle(**payload)
        if (
            payload != projection(b)
            or type(b.version) is not int
            or (b.slot is not None and type(b.slot) is not int)
        ):
            raise ValueError
        return b
    except (TypeError, ValueError):
        raise Error("REPLAY_MISMATCH") from None


def event_payload(
    b: Optional[Bottle], capacity: Optional[int]
) -> InventoryEventPayloadV1:
    if b is not None:
        return projection(b)
    if capacity is None:
        raise Error("INVALID_INPUT", "capacity")
    return CabinetV1(capacity=capacity)


def receipt_result(
    command_id: str, bottles: Iterable[Bottle], totals: dict
) -> InventoryReceiptResultV1:
    return InventoryReceiptResultV1(
        command_id=command_id,
        bottles=[projection(b) for b in bottles],
        counts=CountsV1(
            held=totals["held"], sealed=totals["sealed"], occupied=totals["occupied"]
        ),
    )


RECOVERY = {
    "INVALID_INPUT": "correct_input",
    "INVALID_TRANSITION": "refresh",
    "SLOT_CONFLICT": "refresh",
    "ALREADY_INITIALIZED": "stop",
    "NOT_INITIALIZED": "initialize",
    "NOT_FOUND": "refresh",
    "UNSUPPORTED_SCHEMA": "stop",
    "RESOURCE_LIMIT": "wait_or_release_resources",
    "FORBIDDEN": "check_permissions",
    "APPROVAL_REQUIRED": "wait_owner",
    "APPROVAL_REJECTED": "stop",
    "APPROVAL_EXPIRED": "repreview",
    "PREVIEW_NOT_FOUND": "check_result",
    "PREVIEW_MISMATCH": "repreview",
    "STALE_VERSION": "repreview",
    "IDEMPOTENCY_CONFLICT": "check_request",
    "DATABASE_BUSY": "retry_same_key",
    "INVALID_RECEIPT": "stop_writes",
    "CORRUPT_STORAGE": "stop_writes",
    "REPLAY_MISMATCH": "stop_writes",
    "RESULT_UNAVAILABLE": "stop",
    "CANCELLED": "stop",
    "STORAGE_ERROR": "stop",
}


def error_response(exc: BaseException) -> ErrorResponse:
    code, field = "STORAGE_ERROR", None
    if isinstance(exc, Error):
        code, field = exc.code, exc.field
    elif isinstance(exc, KeyboardInterrupt):
        code = "CANCELLED"
    elif isinstance(exc, sqlite3.Error):
        number = getattr(exc, "sqlite_errorcode", 0) & 255
        if number in (5, 6) or "locked" in str(exc):
            code = "DATABASE_BUSY"
        elif number in (11, 26) or "not a database" in str(exc):
            code = "CORRUPT_STORAGE"
    return ErrorResponse(
        code=code,
        field=field,
        retryable=code in ("STALE_VERSION", "APPROVAL_EXPIRED", "DATABASE_BUSY"),
        recovery_action=RECOVERY.get(code, "stop"),
    )
