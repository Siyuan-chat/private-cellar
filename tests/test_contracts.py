import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from cellar.application import Service, digest
from cellar.domain import Bottle, Command, Error
from cellar.contracts import (
    ExecutionContext,
    RequestEnvelope,
    QuerySpec,
    event_payload,
    receipt_result,
    projection,
    read_projection,
    error_response,
    command_fields,
)

# Captured from 8113b3e before the serializer change.
GOLDEN = [
    "2d66e9c1869be6a437b8cb738ac3307883dc3242c51f737a4c399d593d9866a9",
    "189ee68eac10d126c61b113580765416f1e975e02e5cf02b70b29a19f2190139",
    "ab33329e6b3ac8a1b560ffa4496c9d8b52c707cd65da85429f82501613786bec",
    "cd25293fed8594d7a7ddb11465ea73196e71e658fdc58a5dfaaf8b067c606aa4",
    "c84ae58c965dd4908cb1fdcd3213b2741a35938c7f6e8b952fc9cbf5b3ce70db",
]
BID = "00000000-0000-4000-8000-000000000001"


class Contracts(unittest.TestCase):
    def test_a21_all_commands(self):
        commands = [
            Command("init", "i", capacity=3),
            Command("receive", "r", wine='虚构 É "谷"', vintage="NV", slots=(2, 1)),
        ]
        for i, action in enumerate(("open", "move", "finish"), 1):
            commands.append(
                Command(
                    action,
                    action,
                    bottle_id=BID,
                    expected_version=i,
                    destination="outside" if action == "move" else None,
                )
            )
        for cmd, expected in zip(commands, GOLDEN):
            for request in ("one", "two"):
                ctx = ExecutionContext(
                    request,
                    "local",
                    client_id=request,
                    session_id=request,
                    preview_id=request,
                )
                envelope = RequestEnvelope(ctx, cmd)
                self.assertEqual(digest(envelope.command), expected)
                self.assertEqual(len(command_fields(cmd)), 9)
        self.assertEqual(command_fields(commands[1])["slots"], (2, 1))

    def test_a27_display_extension(self):
        @dataclass(frozen=True)
        class DisplayBottle(Bottle):
            label: str = "PRIVATE_SENTINEL"

        bottle = DisplayBottle(BID, "release", "合成", "unknown", None)
        expected = dict(
            id=BID,
            release_id="release",
            wine="合成",
            vintage="unknown",
            slot=None,
            state="sealed",
            version=1,
        )
        self.assertEqual(projection(bottle), expected)
        self.assertEqual(projection(read_projection(expected)), expected)
        for payload in (
            dict(expected, label="extra"),
            dict(expected, version=True),
            {k: v for k, v in expected.items() if k != "state"},
        ):
            with self.assertRaisesRegex(Error, "REPLAY_MISMATCH"):
                read_projection(payload)
        self.assertEqual(event_payload(bottle, None), expected)
        self.assertEqual(event_payload(None, 3), {"capacity": 3})
        self.assertEqual(
            receipt_result("c", [bottle], dict(held=1, sealed=1, occupied=0, extra=42)),
            dict(
                command_id="c",
                bottles=[expected],
                counts=dict(held=1, sealed=1, occupied=0),
            ),
        )

    def test_context_is_not_authority(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "db"
            svc = Service(path, "local", lambda _: True)
            cmd = Command("init", "i", capacity=2)
            with self.assertRaisesRegex(Error, "FORBIDDEN"):
                svc.dispatch(RequestEnvelope(ExecutionContext("request", "other"), cmd))
            self.assertFalse(path.exists())
            with self.assertRaisesRegex(Error, "INVALID_INPUT"):
                RequestEnvelope(
                    ExecutionContext("r", "local"), cmd, command_schema_version=2
                )
            with self.assertRaisesRegex(Error, "INVALID_INPUT"):
                QuerySpec("unknown")
            self.assertFalse(path.exists())

    def test_a05_request_context_and_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            svc = Service(Path(tmp) / "db", "local", lambda _: True)

            def dispatch(r, n):
                return svc.dispatch(
                    RequestEnvelope(
                        ExecutionContext(r, "local"), Command("init", "i", capacity=n)
                    )
                )

            original = dispatch("first", 2)
            replay = dispatch("second", 2)
            self.assertEqual(original.data["command_id"], replay.data["command_id"])
            self.assertEqual(replay.data["response_kind"], "replayed")
            with self.assertRaisesRegex(Error, "IDEMPOTENCY_CONFLICT"):
                dispatch("third", 3)
            self.assertEqual(svc.read(True, True)[0], 1)

    def test_recovery(self):
        for exc, action, retry in [
            (Error("STALE_VERSION"), "repreview", True),
            (Error("APPROVAL_EXPIRED"), "repreview", True),
            (sqlite3.OperationalError("database is locked"), "retry_same_key", True),
            (Error("INVALID_RECEIPT"), "stop_writes", False),
            (OSError("PRIVATE_SENTINEL"), "stop", False),
        ]:
            result = error_response(exc)
            self.assertEqual(
                (result["recovery_action"], result["retryable"]), (action, retry)
            )
            self.assertNotIn("PRIVATE_SENTINEL", str(result))

    def test_cli_envelope(self):
        with tempfile.TemporaryDirectory() as home:

            def run(*args):
                p = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        "import sys,runpy\ndef block(event,args):\n if event.startswith('socket.'): raise AssertionError\nsys.addaudithook(block)\nrunpy.run_module('cellar',run_name='__main__')",
                        *args,
                        "--json",
                    ],
                    env=dict(os.environ, HOME=home),
                    capture_output=True,
                    text=True,
                )
                return json.loads(p.stdout)

            result = run("init", "--key", "i", "--preview")
            self.assertEqual(result["command_schema_version"], 1)
            self.assertEqual(result["data"]["response_kind"], "preview")
            self.assertEqual(run("list")["error"]["recovery_action"], "initialize")
