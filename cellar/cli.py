import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys
from .application import Service, uid
from .domain import Command, Error
from .contracts import (
    ExecutionContext,
    RequestEnvelope,
    QuerySpec,
    response_base,
    error_response,
)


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
    response = response_base(uid())
    try:
        args = vars(parser().parse_args())
        args.pop("json")
        service = Service(
            Path.home() / ".private-cellar" / "cellar.sqlite3", "local", confirm
        )
        context = ExecutionContext(response["request_id"], service.principal)
        preview = args.pop("preview", False)
        if args["action"] in ("list", "history"):
            command = QuerySpec(**args)
        else:
            if "slots" in args:
                args["slots"] = tuple(args["slots"])
            command = Command(**args)
        response = service.dispatch(
            RequestEnvelope(context, command, preview)
        ).response()
    except (Error, sqlite3.Error, OSError, KeyboardInterrupt) as exc:
        response["error"] = error_response(exc)
    print(
        json.dumps(
            response, ensure_ascii=False, indent=None if "--json" in sys.argv else 2
        )
    )
    return 1 if "error" in response else 0
