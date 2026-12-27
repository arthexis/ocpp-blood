"""Exercise both installed entry points. No service, ports, credentials or charger."""
import json
import os
from pathlib import Path
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time

from ocpp_csms.evidence.store import EventStore

here = Path(__file__).resolve().parent
classic = str(Path(sys.executable).parent / "ocpp-csms")
blood = str(here / "ocpp-csms")
os.environ["COLUMNS"] = "80"


def run(exe, args, code=0):
    start = time.perf_counter()
    p = subprocess.run([exe, "--data-dir", str(paths[exe]), *args.split()],
                       capture_output=True, text=True, timeout=15)
    times[exe].append(1000 * (time.perf_counter() - start))
    assert p.returncode == code, (exe, args, p.returncode, p.stderr)
    return p.stderr if code else p.stdout


def normalize(out):
    obj = json.loads(out)
    data = obj.get("data", {})
    if "cursor" in data:
        assert data.pop("source_id") and data.pop("exported_at")
    report = data.get("status", data)
    if "rfid_authorization" in report:
        policy = report.pop("rfid_authorization")
        assert policy == (None if report["storage"]["schema_compiled"] == 8 else
                          {"source": "offline-unknown", "valid": False})
    storage = data.get("status", data).get("storage")
    if storage:
        assert storage["schema_database"] == storage["schema_compiled"] in (2, 8)
        del storage["schema_database"], storage["schema_compiled"]
    return obj


with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    paths = {classic: root / "classic", blood: root / "snapshot"}
    times = {classic: [], blood: []}
    store = EventStore(paths[classic])
    paths[blood].mkdir(mode=0o700)
    file = paths[blood] / "blood.db"
    file.touch(mode=0o600)
    db = sqlite3.connect(file)
    schema = (here.parent / "server/ledger.cpp").read_text().split('schema = R"SQL(')[1].split(')SQL"')[0]
    db.executescript(schema + """
        CREATE TABLE identity(source TEXT PRIMARY KEY) STRICT;
        INSERT INTO identity VALUES(lower(hex(randomblob(16))));
        PRAGMA user_version=2;""")
    for action in ("Heartbeat", "BootNotification"):
        store.record_ocpp("SIM", action, {})
    source = sqlite3.connect(store.path)
    for n, at, action in source.execute("SELECT id, received_at, action FROM events ORDER BY id"):
        db.execute("INSERT INTO events VALUES(?,?,'SIM','session',?,?,0,'{}','[]')",
                   (n, at, action, str(n)))
    source.close()
    db.commit()
    db.close()
    original = file.read_bytes()
    for args in ("help events", "status --help", "inspect --offline --cp SIM",
                 "events", "events --only none", "events -j", "events --cp SIM -n 1 -j",
                 "events --exclude boot -j", "status -j", "status --charging -j",
                 "inspect --all --offline -j", "export --limit 1 -j", "export --after 1 -j"):
        left, right = run(classic, args), run(blood, args)
        if "-j" in args:
            left, right = normalize(left), normalize(right)
        assert left == right, (args, left, right)
    for args in ("--version", "events --raw", "events -n 0", "export --after -1",
                 "inspect --offline --timeout 121", "inspect --cp SIM --all --offline"):
        assert run(classic, args, 2).splitlines()[-1] == run(blood, args, 2).splitlines()[-1], args
    for args in ("config --cp SIM HeartbeatInterval", "events --follow", "reset --cp SIM", "serve", "inspect --deep",
                 "events -n 1001", "export --config-history", "rfid clear"):
        run(blood, args, 2)
    assert file.read_bytes() == original and list(paths[blood].iterdir()) == [file]
    for exe in (classic, blood):
        times[exe].clear()
        for _ in range(5):
            run(exe, "events -j")
        print("classic" if exe == classic else "Blood", "events n=5 median ms",
              round(statistics.median(times[exe]), 2))
    file.chmod(0o644)
    run(blood, "events -j", 2)
    file.unlink()
    file.symlink_to(store.path)
    run(blood, "events -j", 2)

# No environment variable or command line switch can enable the fixture.
import runpy
from unittest.mock import Mock
from ocpp_csms.cli import build_parser
from ocpp_csms.cli.control import control_request

entry = runpy.run_path(str(blood))["main"]
parser, _ = build_parser()
for hard in ([], ["--hard"]):
    words = ["reset", "--cp", "SIM", *hard]
    for result, code in [({"ok": True, "response": {"status": "Accepted"}}, 0),
                         ({"ok": True, "response": {"status": "Rejected"}}, 1),
                         ({"ok": True}, 1), ({"error": "offline"}, 1), (TimeoutError(), 1)]:
        fixture = Mock(authorized=True)
        fixture.exchange.side_effect = [result]
        assert entry(words, fixture=fixture) == code
        fixture.exchange.assert_called_once_with(control_request(parser.parse_args(words)))
    denied = Mock(authorized=False)
    assert entry(words, fixture=denied) == 1
    denied.exchange.assert_not_called()

from ocpp_csms.cli.config import configuration_request, _format_configuration
import io
from contextlib import redirect_stdout

words = ["config", "--cp", "SIM", "HeartbeatInterval"]
payload = {"configuration_key": [{"key": words[-1], "readonly": False, "value": "60"}]}
fixture = Mock(authorized=True)
fixture.exchange.return_value = {"ok": True, "response": payload}
out = io.StringIO()
with redirect_stdout(out):
    assert entry(words, fixture=fixture) == 0
assert out.getvalue() == _format_configuration(payload) + "\n"
fixture.exchange.assert_called_once_with(configuration_request(parser.parse_args(words)))
fixture.authorized = False
assert entry(words, fixture=fixture) == 1
assert fixture.exchange.call_count == 1
