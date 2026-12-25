"""Isolated process round trips and an independent reference persistence baseline."""
import hashlib
import json
import os
import platform
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from ocpp_csms.evidence.store import EventStore

CORPUS = Path("frames.jsonl").read_bytes()
FRAMES = list(map(json.loads, CORPUS.splitlines()))
PYTHON = """
import sys, json
lines = sys.stdin.buffer.read().decode().splitlines()
sys.stdout.buffer.write(b''.join((json.dumps(json.loads(line), ensure_ascii=False,
    separators=(',', ':')) + '\\n').encode() for line in lines))
"""


def replay(command, copies):
    start = time.perf_counter_ns()
    result = subprocess.run(command, input=CORPUS * copies, capture_output=True,
                            check=True, timeout=30)
    elapsed = time.perf_counter_ns() - start
    if list(map(json.loads, result.stdout.splitlines())) != FRAMES * copies:
        raise ValueError("round trip mismatch")
    return elapsed


def persistence():
    with tempfile.TemporaryDirectory() as root:
        store = EventStore(root)
        start = dict(connector_id=1, id_tag="TEST", meter_start=100,
                     timestamp="2026-01-01T00:00:00Z")
        tx = store.commit_start("TEST", start)
        if EventStore(root).commit_start("TEST", start) != tx:
            raise ValueError("retry allocated a different transaction")
        sample = FRAMES[4][3]["meterValue"][0]
        payload = dict(connector_id=1, transaction_id=tx, meter_value=[
            dict(timestamp=sample["timestamp"], sampled_value=sample["sampledValue"])])
        times = []
        for _ in range(51):
            before = time.perf_counter_ns()
            store.commit_transaction_evidence("TEST", "MeterValues", payload)
            times.append(time.perf_counter_ns() - before)
        with sqlite3.connect(store.path) as db:
            count, = db.execute("SELECT count(*) FROM events WHERE action='MeterValues' "
                                "AND transaction_id=?", (tx,)).fetchone()
            if count != len(times) or db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise ValueError("reference evidence mismatch")
        return times[1:]


def main():
    executable = Path(sys.argv[1]).resolve()
    commands = {"blood": [str(executable)], "python_json": [sys.executable, "-c", PYTHON]}
    for cmd in commands.values():
        replay(cmd, 1)
        if not subprocess.run(cmd, input=b'[2,\n', capture_output=True, timeout=5).returncode:
            raise ValueError("accepted truncated JSON")
    samples = {}
    for copies in (1, 1000):
        for trial in range(7):
            for name in list(commands)[::1 if trial % 2 == 0 else -1]:
                key = f"{name}_{copies * len(FRAMES)}_frames_ns"
                samples.setdefault(key, []).append(replay(commands[name], copies))
    samples["csms_meter_commit_ns"] = persistence()
    report = dict(arch=platform.machine(), python=platform.python_version(),
                  sqlite=sqlite3.sqlite_version, revision=os.getenv("GITHUB_SHA"),
                  reference=os.environ["REFERENCE"], kernel=platform.release(),
                  runner=os.getenv("ImageVersion"), binary_bytes=executable.stat().st_size,
                  binary_sha256=hashlib.sha256(executable.read_bytes()).hexdigest(),
                  corpus_sha256=hashlib.sha256(CORPUS).hexdigest(), samples=samples,
                  median={k: statistics.median(v) for k, v in samples.items()})
    Path("results.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["median"]))


if __name__ == "__main__":
    main()
