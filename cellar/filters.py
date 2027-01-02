"""Shared inventory filter contract for discovery and execution."""

from uuid import UUID
from .domain import Error

STATES = ("sealed", "opened", "finished")
TEXT = {"type": "string", "minLength": 1, "maxLength": 200, "pattern": r"\S"}
IDENT = {
    "type": "string",
    "format": "uuid",
    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
}


def filter_fields(location):
    fields = dict(
        id=IDENT,
        release_id=IDENT,
        wine=TEXT,
        vintage=TEXT,
        state=dict(type="string", enum=list(STATES)),
        version=dict(type="integer", minimum=1),
    )
    if location:
        fields["slot"] = dict(type=["integer", "null"], minimum=1)
    return fields


def validate(filters, sort, location, capacity):
    if type(filters) is not dict or type(sort) is not str:
        raise Error("INVALID_INPUT")
    allowed = filter_fields(location)
    if sort not in allowed or not filters.keys() <= allowed.keys():
        raise Error("FORBIDDEN")
    for key, value in filters.items():
        if key == "slot":
            valid = value is None or (type(value) is int and 1 <= value <= capacity)
        elif key == "version":
            valid = type(value) is int and value >= 1
        elif key == "state":
            valid = type(value) is str and value in STATES
        elif key in ("id", "release_id"):
            try:
                valid = type(value) is str and str(UUID(value)) == value
            except ValueError:
                valid = False
        else:
            valid = (
                type(value) is str
                and bool(value.strip())
                and value.isprintable()
                and len(value) <= TEXT["maxLength"]
            )
        if not valid:
            raise Error("INVALID_INPUT", key)
