import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys
from .application import Service, uid
from .domain import Command, Error


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Error("INVALID_INPUT", "arguments")


def parser():
    root = Parser(prog="cellar", allow_abbrev=False)
    root.add_argument("--json", action="store_true")
    commands = root.add_subparsers(dest="action", required=True)
    for action in ("init", "receive", "list", "open", "move", "finish", "history"):
        p = commands.add_parser(action, allow_abbrev=False)
        p.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
        if action == "history":
            p.add_argument("--verify", action="store_true")
        if action in ("list", "history"):
            continue
        p.add_argument(
            "--key", "--idempotency-key", dest="idempotency_key", required=True
        )
        p.add_argument("--preview", action="store_true")
        if action == "init":
            p.add_argument("--capacity", type=int, default=2)
        elif action == "receive":
            p.add_argument("--wine", required=True)
            p.add_argument("--vintage", default="unknown")
            p.add_argument("--slots", nargs="+", type=int, required=True)
        else:
            p.add_argument("bottle_id")
            p.add_argument("--expected-version", type=int, required=True)
            if action == "move":
                p.add_argument(
                    "--to", dest="destination", required=True, metavar="SLOT_OR_OUTSIDE"
                )
    return root


def confirm(proposal):
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        return False
    print(json.dumps(proposal, ensure_ascii=False, indent=2), file=sys.stderr)
    print("确认上述变更请输入 YES，其他输入取消 ", end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip() == "YES"


def main():
    os.umask(0o077)
    response = dict(
        schema_version=1,
        request_id=uid(),
        snapshot_version=None,
        data=None,
        evidence=[],
        warnings=[],
    )
    try:
        args = vars(parser().parse_args())
        args.pop("json")
        service = Service(
            Path.home() / ".private-cellar" / "cellar.sqlite3", "local", confirm
        )
        if args["action"] in ("list", "history"):
            version, data = service.read(
                args["action"] == "history", args.get("verify", False)
            )
        else:
            preview = args.pop("preview")
            if "slots" in args:
                args["slots"] = tuple(args["slots"])
            version, data = service.execute(Command(**args), preview)
        response.update(
            snapshot_version=version,
            data=data,
            evidence=[
                b["id"] + "@" + str(b["version"]) for b in data.get("bottles", [])
            ],
        )
    except (Error, sqlite3.Error, OSError, KeyboardInterrupt) as exc:
        if isinstance(exc, sqlite3.Error):
            code = getattr(exc, "sqlite_errorcode", 0) & 255
            if code in (5, 6) or "locked" in str(exc):
                exc = Error("DATABASE_BUSY")
            elif code in (11, 26) or "not a database" in str(exc):
                exc = Error("CORRUPT_STORAGE")
        if not isinstance(exc, Error):
            exc = Error(
                "CANCELLED" if isinstance(exc, KeyboardInterrupt) else "STORAGE_ERROR"
            )
        response["error"] = dict(
            code=exc.code,
            field=exc.field,
            retryable=exc.code
            in ("STALE_VERSION", "APPROVAL_EXPIRED", "DATABASE_BUSY"),
        )
    print(
        json.dumps(
            response, ensure_ascii=False, indent=None if "--json" in sys.argv else 2
        )
    )
    return 1 if "error" in response else 0
