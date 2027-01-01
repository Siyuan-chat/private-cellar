"""Exercise the installed console script outside the source tree."""

import json
import os
import pty
import select
import signal
import subprocess
import tempfile
from pathlib import Path


def invoke(*args, reply=None, error=None):
    master, slave = pty.openpty()
    try:
        with subprocess.Popen(
            ["cellar", *args, "--json"],
            cwd=home,
            env=dict(os.environ, HOME=home, PYTHONPATH=""),
            stdin=slave if reply else subprocess.PIPE,
            stderr=slave if reply else subprocess.PIPE,
            stdout=subprocess.PIPE,
        ) as process:
            try:
                if reply:
                    prompt = b""
                    while b"YES" not in prompt:
                        assert select.select([master], [], [], 5)[0], (
                            "missing confirmation"
                        )
                        prompt += os.read(master, 4096)
                    if reply == "interrupt":
                        process.send_signal(signal.SIGINT)
                    else:
                        os.write(master, reply.encode() + b"\n")
                out, _ = process.communicate(None if reply else b"YES\n", timeout=10)
            finally:
                if process.poll() is None:
                    process.kill()
        result = json.loads(out)
        assert process.returncode == int(bool(error))
        assert result.get("error", {}).get("code") == error
        return result["data"]
    finally:
        os.close(master)
        os.close(slave)


with tempfile.TemporaryDirectory() as home:
    init = ("init", "--key", "start")
    invoke(*init, error="FORBIDDEN")
    invoke(*init, reply="interrupt", error="CANCELLED")
    invoke(*init, reply="NO", error="FORBIDDEN")
    invoke(*init, "--preview")
    assert not (Path(home) / ".private-cellar").exists()
    invoke(*init, reply="YES")
    receive = ("receive", "--wine", "星谷", "--slots", "1", "2", "--key", "r")
    result = invoke(*receive, reply="YES")
    bottle = result["bottles"][0]["id"]
    for i, action in enumerate(("open", "move", "finish"), 1):
        extra = ["--to", "outside"] if action == "move" else []
        invoke(
            action,
            bottle,
            "--expected-version",
            str(i),
            "--key",
            action,
            *extra,
            reply="YES",
        )
    assert invoke(*receive) == dict(
        result, response_kind="replayed", replayed=True, current_snapshot_version=5
    )
    assert invoke("list")["counts"] == dict(held=1, sealed=1, occupied=1)
    assert invoke("history", "--verify")["verified"]
    print("Installed CLI and PTY checks passed")
