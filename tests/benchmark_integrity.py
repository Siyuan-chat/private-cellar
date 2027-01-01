"""Run with the installed package. Each timed operation starts with N events."""

from pathlib import Path
import platform
import sqlite3
from statistics import median
import tempfile
from time import perf_counter
from cellar.application import Service
from cellar.domain import Command

print(
    platform.system(),
    platform.machine(),
    platform.python_version(),
    sqlite3.sqlite_version,
)
for n in (100, 1000, 10000):
    samples = []
    for _ in range(3):
        with tempfile.TemporaryDirectory() as tmp:
            service = Service(Path(tmp) / "synthetic.db", "local", lambda _: True)
            service.execute(Command("init", "i", capacity=n))
            receive = Command(
                "receive", "r", wine="合成", vintage="NV", slots=tuple(range(1, n))
            )
            b = service.execute(receive)[1]["bottles"][0]
            cmd = Command("open", "o", bottle_id=b["id"], expected_version=1)
            start = perf_counter()
            version, history = service.read(True, True)
            verified = perf_counter()
            retry = service.execute(receive)
            retried = perf_counter()
            result = service.execute(cmd)
            end = perf_counter()
            assert (
                len(history["events"]) == n
                and retry[1]["replayed"]
                and result[0] == version + 1
            )
            samples.append((end - retried, retried - verified, verified - start))
    print(
        n,
        "open/retry/verify ms",
        *[round(median(column) * 1000, 2) for column in zip(*samples)],
    )
