"""Headless acceptance against a synthetic loopback host only."""

import json
import subprocess
from pathlib import Path
import loopback

case = loopback.Loopback()
try:
    case.setUp()
    client = case.pair()

    def propose(key):
        return case.call(
            "/proposals", client, dict(command=dict(loopback.CMD, idempotency_key=key))
        )["operation_id"]

    propose("expiring")
    case.now = 299.5
    propose("reject")
    op = propose("approve")
    propose("stale")
    run = subprocess.run(
        ["node", str(Path(__file__).with_name("browser.cjs"))],
        input=json.dumps([case.origin, case.server.owner_code(), op]),
        text=True,
        timeout=60,
    )
    run.check_returncode()
    assert [e["kind"] for e in case.cli.read(True, True)[1]["events"]] == [
        "init",
        "receive",
        "receive",
    ]
finally:
    case.doCleanups()
