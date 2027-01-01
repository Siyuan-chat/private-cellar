"""Exercise the installed launcher with an isolated HOME and in-memory vault."""

import http.client
import json
import os
import pty
import re
import select
import sys
import tempfile
from pathlib import Path
from cellar.application import Service
from cellar.domain import Command

with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / ".private-cellar" / "cellar.sqlite3"
    Service(path, "local", lambda _: True).execute(Command("init", "i", capacity=2))
    pid, fd = pty.fork()
    if not pid:
        os.environ["HOME"] = tmp
        os.execv(
            sys.executable,
            [
                sys.executable,
                "-c",
                """import runpy,sys,shutil
import cellar.vault
cellar.vault.SystemVault=dict
sys.argv=["cellar-serve","--register"]
runpy.run_path(shutil.which("cellar-serve"),run_name="__main__")
""",
            ],
        )
    try:
        output = b""
        while b" q " not in output:
            assert select.select([fd], [], [], 8)[0], "no launcher prompt"
            chunk = os.read(fd, 4096)
            assert chunk
            output += chunk
        port = int(re.search(rb"http://127[.]0[.]0[.]1:(\d+)", output)[1])
        code = re.search(rb"[a-zA-Z0-9_-]{32}", output)[0].decode()
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
        c.request(
            "POST",
            "/api/v1/session/owner",
            json.dumps(dict(code=code)),
            {
                "Origin": "http://127.0.0.1:" + str(port),
                "X-Cellar": "1",
                "Content-Type": "application/json",
            },
        )
        r = c.getresponse()
        assert r.status == 200 and json.load(r)["data"]["token"]
        c.close()
    finally:
        os.write(fd, b"q\n")
        while select.select([fd], [], [], 6)[0]:
            try:
                if not os.read(fd, 4096):
                    break
            except OSError:
                break
        os.close(fd)
        _, status = os.waitpid(pid, 0)
    assert status == 0
    print("Installed launcher PTY login and shutdown passed")
