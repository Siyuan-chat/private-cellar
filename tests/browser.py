"""Headless acceptance against a synthetic loopback host only."""

import json
import subprocess
from pathlib import Path
import loopback


class LargeRack(loopback.Loopback):
    capacity = 52


case = LargeRack()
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

    def browser(op):
        run = subprocess.run(
            ["node", str(Path(__file__).with_name("browser.cjs"))],
            input=json.dumps([case.origin, case.server.owner_code(), op]),
            text=True,
            timeout=60,
        )
        run.check_returncode()

    browser(op)
    case.server.shutdown()
    case.app.close()
    case.start()
    browser(None)
    assert [e["kind"] for e in case.cli.read(True, True)[1]["events"]] == [
        "init",
        "receive",
        "receive",
        "open",
        "move",
        "finish",
        "receive",
        "receive",
        "move",
    ]
finally:
    case.doCleanups()
