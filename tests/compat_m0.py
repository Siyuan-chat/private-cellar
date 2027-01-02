"""Run outside the source tree, once with M0 and again with the installed wheel."""

import json
import sqlite3
import sys
from pathlib import Path
from contextlib import closing


def offline(event, args):
    if event.startswith("socket."):
        raise AssertionError("network disabled")


sys.addaudithook(offline)


def rows(path):
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == (
            2 if sys.argv[1] == "upgrade" else 1
        )
        return {
            name: db.execute(f"SELECT * FROM {name} ORDER BY rowid").fetchall()
            for name in ("cabinet", "release", "bottle", "event", "receipt")
        }


def check(mode):
    from cellar.application import Service
    from cellar.domain import Command, Error

    path = Path("fixture.sqlite3")
    old = Path("expected.txt")
    assert mode in ("seed", "check", "reverse", "upgrade", "reject", "restored")
    assert path.exists() == (mode != "seed")
    service = Service(path, "local", lambda _: True)

    if mode == "upgrade":
        from cellar.schema import upgrade

        upgrade(path, Path("original"))
        upgrade(path, Path("original"))
    if mode == "reject":
        before = path.read_bytes()
        try:
            service.read(True, True)
        except Error as e:
            assert e.code == "UNSUPPORTED_SCHEMA"
        else:
            raise AssertionError("old program accepted v2")
        assert path.read_bytes() == before
        return

    def submit(cmd):
        version, result = service.execute(cmd)
        assert result["response_kind"] == (
            "committed" if mode == "seed" else "replayed"
        )
        return version, result["command_id"], result["counts"], result["bottles"]

    results = []
    results.append(submit(Command("init", "i", capacity=3)))
    receive = Command("receive", "r", wine='虚构 É "谷"', vintage="NV", slots=(2, 1))
    results.append(submit(receive))
    a, b = results[-1][3]
    for i, action in enumerate(("open", "move", "finish"), 1):
        results.append(
            submit(
                Command(
                    action,
                    action,
                    bottle_id=a["id"],
                    expected_version=i,
                    destination="outside" if action == "move" else None,
                )
            )
        )
    snapshot, data = service.read(True, True)
    assert data["verified"]
    if mode == "reverse":
        assert snapshot == 6 and data["counts"] == dict(held=1, sealed=0, occupied=1)
        print("M0 verified extended history")
        return
    assert snapshot == 5
    evidence = json.dumps([results, rows(path)], sort_keys=True)
    if mode == "seed":
        old.write_text(evidence)
        return
    assert old.read_text() == evidence
    assert results[1][2] == dict(held=2, sealed=2, occupied=2)
    before = rows(path)
    try:
        service.execute(Command("receive", "r", wine="不同", vintage="NV", slots=(3,)))
    except Error as exc:
        assert exc.code == "IDEMPOTENCY_CONFLICT"
    else:
        raise AssertionError("A05")
    assert rows(path) == before
    if mode == "restored":
        print("M01-M12 cross-version rollback verified")
        return
    from cellar.approval import LocalService
    from cellar.identity import SCOPES

    host = LocalService(path, {}, create=True)
    try:
        owner = host.unlock()
        ticket = host.authorize(owner, host.offer(owner, SCOPES))
        agent = host.connect(host.exchange(ticket))
        cmd = Command("open", "additional", bottle_id=b["id"], expected_version=1)
        operation = agent.call("preview", command=cmd)["operation_id"]
        view = host.inspect(owner, operation)
        assert (
            host.decide(owner, view, "approve_execute")["committed_snapshot_version"]
            == 6
        )
    finally:
        host.close()
    assert service.read(True, True)[1]["verified"]
    print("A05 A22 A23 passed, original five tables unchanged on retries")


if __name__ == "__main__":
    check(sys.argv[1])
