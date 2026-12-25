"""Inject an invalid final projection through SQLite during a short real CLI run."""
import json
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path


def test(root):
    output = root / "short.json"
    db = root / "short.json.run/soak/lab.db"
    cmd = [sys.executable, "simulation.py", sys.argv[1], "--seconds", "4",
           "--output", str(output)]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            deadline = time.monotonic() + 25
            while proc.poll() is None and time.monotonic() < deadline:
                if db.exists():
                    with closing(sqlite3.connect(db)) as conn:
                        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='events'").fetchone():
                            # Corrupt a synthetic meter action only after a stop is recorded.
                            conn.execute("""CREATE TRIGGER spoil AFTER INSERT ON events
                                WHEN NEW.action='StopTransaction' BEGIN
                                UPDATE events SET action='Heartbeat'
                                WHERE action='MeterValues' AND charger_id=NEW.charger_id;
                                END""")
                            conn.commit()
                            break
                time.sleep(.02)
            stdout, stderr = proc.communicate(timeout=15)
        finally:
            if proc.poll() is None:
                proc.kill()
    assert proc.returncode != 0 and b"PASS simulation" not in stdout, stderr
    result = json.loads(output.read_text())
    assert result["status"] == "failed" and result["phase"] == "soak", result
    assert result["error"] == "missing or duplicate meter IDs", (result, stderr)
    assert "soak" not in result
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert conn.execute("SELECT count(*) FROM transactions WHERE state='stopped'").fetchone() == (4,)
    assert subprocess.run(cmd, capture_output=True, timeout=5).returncode != 0
    assert json.loads(output.read_text()) == result


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("assertions required")
    with tempfile.TemporaryDirectory() as directory:
        test(Path(directory))
    print("PASS late failure, retained ledger, terminal receipt and reuse rejection")
