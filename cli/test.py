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
    if isinstance(obj, list):
        return obj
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
    for args in ("config --cp SIM HeartbeatInterval", "reset --cp SIM", "serve", "inspect --deep",
                 "events -n 1001", "export --config-history", "rfid clear"):
        run(blood, args, 2)
    assert file.read_bytes() == original and list(paths[blood].iterdir()) == [file]
    for exe in (classic, blood):
        times[exe].clear()
        for _ in range(5):
            run(exe, "events -j")
        print("classic" if exe == classic else "Blood", "events n=5 median ms",
              round(statistics.median(times[exe]), 2))
    # Real follow entry points, synchronized by flushed lines rather than sleeps.
    import select
    import signal
    import shutil

    def line(proc):
        assert select.select([proc.stdout], [], [], 12)[0], "follow timeout"
        value = proc.stdout.readline()
        assert value, proc.stderr.read()
        return json.loads(value)

    for raw in (False, True):
        flags = ["events", "--follow", "-j", "--only", "Heartbeat", "-n", "1"]
        if raw:
            flags += ["--raw"]
        processes = []
        try:
            for exe in (classic, blood):
                processes.append(subprocess.Popen([exe, "--data-dir", str(paths[exe]), *flags],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
            left, right = processes
            assert line(left) == line(right)
            temp = file.with_suffix(".next")
            shutil.copyfile(file, temp)
            temp.chmod(0o600)
            copy = sqlite3.connect(temp)
            source = sqlite3.connect(store.path)
            for action in ("BootNotification", "Heartbeat"):
                store.record_ocpp("SIM", action, {})
                n, at = source.execute("SELECT id,received_at FROM events ORDER BY id DESC LIMIT 1").fetchone()
                copy.execute("INSERT INTO events VALUES(?,?,'SIM','session',?,?,0,'{}','[]')",
                             (n, at, action, str(n)))
            source.close()
            copy.commit()
            copy.close()
            os.replace(temp, file)
            observed = line(left)
            assert observed == line(right) and observed["id"] == n
            for proc in processes:
                proc.send_signal(signal.SIGINT)
                assert proc.wait(timeout=8) == 0
        finally:
            for proc in processes:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

    watcher = subprocess.Popen([blood, "--data-dir", str(paths[blood]), "events", "-f", "-j", "-n", "1"],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        line(watcher)
        shutil.copyfile(file, temp)
        temp.chmod(0o600)
        copy = sqlite3.connect(temp)
        copy.execute("UPDATE identity SET source=lower(hex(randomblob(16)))")
        copy.commit()
        copy.close()
        saved = root / "saved.db"
        shutil.copyfile(file, saved)
        saved.chmod(0o600)
        os.replace(temp, file)
        assert watcher.wait(timeout=8) == 2 and "identity changed" in watcher.stderr.read()
        os.replace(saved, file)
    finally:
        if watcher.poll() is None:
            watcher.kill()
            watcher.wait()

    db = sqlite3.connect(file)
    source = sqlite3.connect(store.path)

    def append(action, payload, native, tx=None):
        store.record_ocpp("SIM", action, payload, transaction_id=tx)
        if action == "StatusNotification":
            store.record_connector_status("SIM", payload)
        n, at = source.execute("SELECT id,received_at FROM events ORDER BY id DESC LIMIT 1").fetchone()
        db.execute("INSERT INTO events VALUES(?,?,'SIM','session',?,?,?,?,'[]')",
                   (n, at, action, str(n), tx, json.dumps(native)))
        db.commit()

    def compare(args):
        left, right = run(classic, args), run(blood, args)
        if "-j" in args:
            left, right = normalize(left), normalize(right)
        assert left == right, (args, left, right)

    for args in ("cp SIM", "cp SIM -j", "cp missing", "cps", "cps --charging", "energy", "energy -j"):
        compare(args)
    for _ in range(2):
        append("Heartbeat", {}, {})
    compare("events -n 2")
    for connector, state, second in [(1, "Charging", 5), (1, "Available", 4),
                                     (0, "Available", 6), (2, "Faulted", 7)]:
        fields = dict(status=state, timestamp=f"2026-01-01T00:00:0{second}Z")
        error = "NoError"
        if state == "Faulted":
            error = "InternalError"
            fields["info"] = "EmergencyStop"
        append("StatusNotification", dict(fields, connector_id=connector, error_code=error),
               dict(fields, connectorId=connector, errorCode=error))
        compare("status --cp SIM -j")
    for args in ("faults -j", "faults", "faults --cp other", "alerts -j", "alerts",
                 "alerts --limit 1d -j", "alerts --transaction 9 -j", "alerts -L",
                 "events --detail", "events --verbose", "events --local-time",
                 "explain --cp SIM --since 2000-01-01 --until 2099-01-01",
                 "explain --cp SIM --at 2000-01-01", "events --only status", "events --only status -j", "status --charging -j",
                 "inspect --offline --all -j", "inspect --offline", "export --after 2 -j"):
        compare(args)
    for tx in (17, 18, 19):
        append("MeterValues", {"connector_id": 1, "transaction_id": tx},
               {"connectorId": 1, "transactionId": tx}, tx)
    for args in ("events --txn 17,19,17 -j", "events --tx 18 -j", "events --txn 18,19 -n 1 -j"):
        compare(args)
    for args in ("events --tx 1 --txn 2", "events -n invalid", "events --only x,",
                 "events --tx -1", "events --detail -j"):
        assert run(classic, args, 2).splitlines()[-1] == run(blood, args, 2).splitlines()[-1], args
    run(blood, "close-idle-session --cp SIM --session-id " + "a" * 32, 2)
    for args in ("events --since 2000-01-01 -j", "events --until 2000-01-01 -j",
                 "events --limit 1d -j", "events --limit 2h --until 2000-01-01 -j",
                 "events --raw -j", "txn --active -j", "txn", "reconcile -j"):
        compare(args)

    def mirror(action, tx, payload):
        n, at = source.execute("SELECT id,received_at FROM events ORDER BY id DESC LIMIT 1").fetchone()
        db.execute("INSERT INTO events VALUES(?,?,'SIM','session',?,?,?,?, '[]')",
                   (n, at, action, str(n), tx, json.dumps(payload)))
        return at

    for connector in (3, 4):
        when = f"2026-01-0{connector}T12:00:00Z"
        tx = store.commit_start("SIM", dict(connector_id=connector, id_tag="SYNTH",
                                            meter_start=1500, timestamp=when))
        at = mirror("StartTransaction", tx, dict(connectorId=connector, idTag="SYNTH",
                                                meterStart=1500, timestamp=when))
        db.execute("""INSERT INTO transactions(transaction_id, charger_id, start_identity,
            connector_id,id_tag,meter_start,started_at,start_received_at,state,last_activity_at)
            VALUES(?,'SIM',?,?,'SYNTH',1500,?,?,'open',?)""", (tx, str(tx), connector, when, at, at))
        db.commit()
    for args in ("txn --active -j", "txn --active", "txn --last -j", "txn -c 3 -j",
                 "txn --between 2026-01-01 2026-01-04 -j", "txn --at 2026-01-04 -j",
                 "txn -T -j", "txn --today -j", "txn --since 1d -j", "txn -n 1 -j",
                 f"txn {tx} -j", "txn 99999 -j", "txn --cp none -j", "status -j",
                 "reconcile -j", "reconcile -c 4", "inspect --offline -j", "events --raw -j"):
        compare(args)
    stop = "2026-01-04T12:10:00Z"
    store.commit_transaction_evidence("SIM", "StopTransaction",
                                      dict(transaction_id=tx, meter_stop=2540, timestamp=stop))
    at = mirror("StopTransaction", tx, dict(transactionId=tx, meterStop=2540, timestamp=stop))
    db.execute("""UPDATE transactions SET meter_stop=2540,stopped_at=?,stop_received_at=?,
                  state='stopped',last_activity_at=? WHERE transaction_id=?""", (stop, at, at, tx))
    db.commit()
    for args in ("txn", "txn -j", "txn --active -j", "status --charging -j",
                 "reconcile -j", "inspect --offline -j", "events --raw -j"):
        compare(args)
    # An open ledger row is not evidence of present charging.
    clear = dict(status="Available", timestamp="2026-01-05T12:00:00Z")
    append("StatusNotification", dict(clear, connector_id=1, error_code="NoError"),
           dict(clear, connectorId=1, errorCode="NoError"))
    compare("status --charging -j")
    assert not json.loads(run(blood, "status --charging -j"))["data"]["chargers"]
    open_id, = [item["id"] for item in json.loads(run(blood, "txn --active -j"))["data"]["transactions"]]
    def compare_soc(identifier, expected):
        args = f"transaction-soc --cp SIM --transaction {identifier}"
        left, right = [json.loads(run(exe, args)) for exe in (classic, blood)]
        assert left.pop("source_id") and right.pop("source_id") == db.execute("SELECT source FROM identity").fetchone()[0]
        assert left == right and (right["soc_start"], right["soc_end"]) == expected
        assert "SYNTH" not in json.dumps(right)

    compare_soc(open_id, (None, None))
    stamp = "2026-01-06T01:00:00+01:00"
    samples = [{"value": "20", "measurand": "SoC", "unit": "Percent"}]
    store.commit_transaction_evidence("SIM", "MeterValues", dict(transaction_id=open_id,
        connector_id=3, meter_value=[dict(timestamp=stamp, sampled_value=samples)]))
    received = mirror("MeterValues", open_id, dict(transactionId=open_id, connectorId=3,
                      meterValue=[dict(timestamp=stamp, sampledValue=samples)]))
    db.execute("UPDATE transactions SET last_activity_at=? WHERE transaction_id=?", (received, open_id))
    db.commit()
    for args in ("txn --last -j", "txn --active -T -j", "txn --at 2026-01-06 -j",
                 "events --raw -j --tx " + str(open_id), "events --since " + received + " -j"):
        compare(args)
    assert json.loads(run(blood, "txn --last -j"))["data"]["transactions"][0]["id"] == open_id
    compare_soc(open_id, (None, 20))
    extra = [{"measurand": "SoC", "value": value, "unit": unit}
             for value, unit in (("101", "Percent"), ("75.6", "Percent"), ("0", "Wh"), ("NaN", "Percent"))]
    append("MeterValues",
           dict(transaction_id=open_id, connector_id=3, meter_value=[dict(timestamp=stamp, sampled_value=extra)]),
           dict(transactionId=open_id, connectorId=3, meterValue=[dict(timestamp=stamp, sampledValue=extra)]),
           open_id)
    compare_soc(open_id, (20, 76))
    compare("events --verbose")
    compare("events --only Transaction --detail")
    for args in ("transaction-soc --cp OTHER --transaction " + str(open_id),
                 "transaction-soc --cp SIM --transaction 0", "explain --cp SIM"):
        assert run(classic, args, 2).splitlines()[-1] == run(blood, args, 2).splitlines()[-1], args
    compare("txn --active")
    for args in ("txn --events -j", "txn 1 --active -j", "txn -c -1 -j", "txn -n 0 -j",
                 "txn --today --since 1d -j", "txn --between 2026-01-02 2026-01-01 -j",
                 "events --since invalid -j", "events --since 2026-01-02 --until 2026-01-01 -j",
                 "reconcile -c 0"):
        assert run(classic, args, 2).splitlines()[-1] == run(blood, args, 2).splitlines()[-1], args
    run(blood, "txn start --cp SIM", 2)
    run(blood, "txn stop 1", 2)
    samples = [{"measurand": "Energy.Active.Import.Register", "unit": "kWh", "value": "2.7"},
               {"measurand": "Power.Active.Import", "unit": "kW", "phase": "L1", "value": "1.3"},
               {"measurand": "Power.Active.Import", "unit": "W", "phase": "L2", "value": "350"},
               {"measurand": "Voltage", "unit": "V", "phase": "L1", "value": "230"}]
    stamp = "2026-01-07T00:00:00Z"
    append("MeterValues",
           dict(transaction_id=open_id, connector_id=3, meter_value=[dict(timestamp=stamp, sampled_value=samples)]),
           dict(transactionId=open_id, connectorId=3, meterValue=[dict(timestamp=stamp, sampledValue=samples)]),
           open_id)
    first = db.execute("SELECT min(id) FROM events WHERE transaction_id=?", (open_id,)).fetchone()[0]
    for args in ("export -j", f"export --after {first-1} --limit 1 -j", "export --after 999 -j"):
        compare(args)
    one = json.loads(run(blood, f"export --after {first-1} --limit 1 -j"))["data"]
    assert one["energy"] == [] and one["transactions"][0]["live_energy_wh"] == 1200
    for args in ("txn", "txn -T", "txn --active", "events --only MeterValues",
                 "status --cp SIM", "status --cp missing", "status --charging --cp SIM"):
        compare(args)
    for target in (open_id, tx):
        for flags in ("", " -T", " --events", " -L"):
            args = f"txn {target}" + flags
            actual = run(blood, args)
            expected = run(classic, args)
            assert f"Archive:      {file}" in actual
            def without_archive(report):
                return [line for line in report.splitlines() if not line.startswith("Archive:      ")]
            assert without_archive(actual) == without_archive(expected), (args, actual, expected)
    for args in ("status", "status --charging"):
        def observed_table(exe):
            return run(exe, args).split("Data dir: ", 1)[1].splitlines()[1:]
        assert observed_table(classic) == observed_table(blood)
    for args in ("cp SIM", "cp SIM -j", "cp missing -j", "cps", "cps -j", "cps --charging -j",
                 "energy", "energy -L", "energy --cp SIM -j", "energy --cp none", "energy -c 3 -j",
                 "energy --since 2026-01-07 --until 2026-01-07 -j", "energy -c 4 -j"):
        compare(args)
    # Independent integer expectations, not just agreement between renderers.
    for exe in (classic, blood):
        energy_data = json.loads(run(exe, "energy --cp SIM -j"))["data"]
        assert energy_data["summary"]["energy_wh"] == 1040  # 2540 - 1500
        assert any(row["energy_wh"] == 2700 and row["power_w"] == 1650
                   for row in energy_data["series"])  # 2.7 kWh and 1.3 kW + 350 W
    for args in ("energy -c -1", "energy --since invalid", "energy --since 2026-01-02 --until 2026-01-01", "cp"):
        assert run(classic, args, 2).splitlines()[-1] == run(blood, args, 2).splitlines()[-1], args
    for args in (f"txn explain {tx}", f"txn explain {open_id} -j",
                 f"txn explain {open_id} --context 5 --verbose", f"txn explain {tx} --context 5 -j",
                 "rating list", "rating list --json", "rating show --cp SIM"):
        compare(args)
    for args in ("txn explain 99999", "txn explain -1", "txn explain 1 --context 1441",
                 "rating show --connector 0", "report --since 2026-01-02 --until 2026-01-01"):
        assert run(classic, args, 2).splitlines()[-1] == run(blood, args, 2).splitlines()[-1], args
    for directory in paths.values():
        metadata = directory / "charger-ratings.json"
        metadata.write_text(json.dumps({"SIM": {"default_w": 22000, "connectors": {"1": 7400}}}))
        metadata.chmod(0o600)
    for args in ("rating show --cp SIM --connector all", "rating show --json", "rating list",
                 "rating show --cp missing --json", "rating list --json", "export -j"):
        compare(args)
    for directory in paths.values():
        (directory / "charger-ratings.json").unlink()
    for operation in ("rating clear --cp SIM", "rating set --power-kw 9 --cp SIM", "capabilities"):
        run(blood, operation, 2)
    metadata = paths[blood] / "charger-ratings.json"
    metadata.symlink_to(file)
    run(blood, "rating list", 2)
    metadata.unlink()

    for selection in ("legacy", "start", "completion", "activity"):
        args = f"report --since 2000-01-01 --until 2099-01-01 --selection {selection} --cp SIM"
        reports = []
        for exe in (classic, blood):
            report = json.loads(run(exe, args + " -j"))
            health = report["data"]["current_health"]
            assert health.pop("as_of")
            reports.append(report)
        assert reports[0] == reports[1], reports
        def report_lines(exe):
            return [line for line in run(exe, args).splitlines() if not line.startswith("Current charger health (as of ")]
        assert report_lines(classic) == report_lines(blood)
    # Compare actual stdio transcripts. Neither process is given any execute option.
    def rpc(method, params=None):
        return dict(jsonrpc="2.0", method=method, params=params or {}, id=1)

    calls = [rpc("initialize"), {"jsonrpc": "2.0", "method": "notifications/initialized"},
             rpc("tools/list"), rpc("missing"), dict(jsonrpc="2.0", method="initialize", id=False)]
    for name, args in [("charger_list", {}), ("charger_status", {"charge_point_id": "SIM"}),
                       ("connector_list", {"charge_point_id": "SIM"}),
                       ("transaction_list", {"charge_point_id": "SIM", "limit": 1}),
                       ("event_list", {"charge_point_id": "SIM", "limit": 4, "before_id": 5}),
                       ("event_list", {"charge_point_id": "SIM"}),
                       ("event_list", {"charge_point_id": "none"}),
                       ("charger_status", {"charge_point_id": " "}),
                       ("event_list", {"charge_point_id": "SIM", "limit": True}),
                       ("transaction_list", {"charge_point_id": "SIM", "before_id": 0}),
                       ("charger_list", {"extra": 1}), ("unknown", {}), ("remote_start", {})]:
        calls.append(rpc("tools/call", dict(name=name, arguments=args)))
    wire = "".join(json.dumps(r) + "\n" for r in calls)

    def transcript(exe):
        proc = subprocess.run([exe + "-mcp", "--data-dir", str(paths[exe])], input=wire,
                              capture_output=True, text=True, timeout=12, check=True)
        assert "SYNTH" not in proc.stdout and "payload_json" not in proc.stdout
        replies = [json.loads(line) for line in proc.stdout.splitlines()]
        for reply in replies:
            for item in reply.get("result", {}).get("content", []):
                item["text"] = json.loads(item["text"])
        assert len(replies) == len(calls) - 1
        return replies
    for expected, actual in zip(transcript(classic), transcript(blood), strict=True):
        assert expected == actual, (expected, actual)
    command = [blood + "-mcp", "--data-dir", str(paths[blood])]
    assert subprocess.run(command + ["--enable-execute"], input=b"", capture_output=True).returncode == 2
    assert subprocess.run(command, input=b"x" * 131073, capture_output=True).returncode == 1

    for group in ("auth", "data", "data-transfer", "firmware", "rating", "rfid cache", "tls"):
        assert run(classic, group, 2) == run(blood, group, 2), group
    compare("rfid report SYNTH")
    compare("rfid report ABSENT")
    policy = paths[blood] / "rfid.csv"
    policy.write_text("rfid,name,enabled\nABSENT,CANARY,false\n")
    policy.chmod(0o600)
    assert "CANARY" not in run(blood, "rfid report", 2)
    compare("rfid report ABSENT")
    policy.unlink()
    run(blood, "rfid report " + "X" * 21, 2)
    assert run(classic, "rfid").replace(str(Path.home()) + "/ocpp-csms-data", "~/ocpp-csms-data") == run(blood, "rfid")
    for args in ("profile", "profile templates", "profile help max-power"):
        compare(args)
    for exe in (classic, blood):
        result = subprocess.run([exe, "--data-dir", str(paths[exe]), "profile", "help", "missing"],
                                capture_output=True, text=True, timeout=6)
        assert result.returncode == 1 and result.stdout == "error: unknown profile template: missing\n"
    for args in ("profile supported", "profile templates extra", "profile help",
                 "diagnose --location invalid", "firmware history", "diagnose --list"):
        run(blood, args, 2)
    for action, state in (("FirmwareStatusNotification", "DownloadFailed"),
                          ("DiagnosticsStatusNotification", "UploadFailed")):
        append(action, {"status": state}, {"status": state})
    for args in ("firmware history -n 1", "firmware status --cp SIM", "diagnose --list --cp SIM"):
        compare(args)
        compare(args + " -j")
    for args in ("firmware history -n 0", "diagnose --list -n 0"):
        assert run(classic, args, 2).splitlines()[-1] == run(blood, args, 2).splitlines()[-1]
    for args in ("firmware history -n 1001", "diagnose --cp absent", "firmware status --since 2099-01-01"):
        run(blood, args, 2)
    compare("alerts -n 2 -j")
    compare("alerts")
    # Equal receive times across a page boundary. Use the same source IDs
    # and microsecond UTC timestamps on both disposable copies.
    tie = "2026-01-09T12:00:00.123456Z"
    tied = []
    for state in ("Downloaded", "DownloadFailed", "InstallationFailed", "DownloadFailed"):
        append("FirmwareStatusNotification", {"status": state}, {"status": state})
        ident = source.execute("SELECT max(id) FROM events").fetchone()[0]
        for conn in (source, db):
            conn.execute("UPDATE events SET received_at=? WHERE id=?", (tie, ident))
            conn.commit()
        tied.append(ident)
    args = f"alerts --since 2026-01-09T13:00:00.123456+01:00 --until {tie} -n 2 -j"
    compare(args)
    assert [r["source_event_id"] for r in json.loads(run(blood, args))["data"]["alerts"]] == tied[-2:]
    compare(f"alerts --since {tie} --until {tie} -N")
    # Classic defaults differ: 200 events, 100 classified alerts.
    for _ in range(201):
        append("Heartbeat", {}, {})
    for _ in range(101):
        append("FirmwareStatusNotification", {"status": "DownloadFailed"},
               {"status": "DownloadFailed"})
    for args in ("events --only Heartbeat -j", "events -N --only Heartbeat -j",
                 "events --no-limit --only Heartbeat --raw -j", "events -N --only Heartbeat",
                 "events -N --cp absent -j", "events --no-limit --only Heartbeat --exclude beat -j",
                 "alerts -j", "alerts -N -j", "alerts --no-limit --cp SIM",
                 "alerts -N --raw -j", "alerts -N --cp absent -j"):
        compare(args)
    for name, extra, cap in (("events", "--only Heartbeat", 200), ("alerts", "", 100)):
        def count(flag):
            return len(json.loads(run(blood, f"{name} {flag} {extra} -j"))["data"][name])
        assert count("") == cap and count("-N") > cap
        for exe in (classic, blood):
            run(exe, f"{name} -N -n 1", 2)
            run(exe, f"{name} --no-limit --raw", 2)
    # Supplement only the private disposable copy. A normal v2 ledger cannot
    # recover historical GetConfiguration replies from the capability flag.
    db.execute("""CREATE TABLE lab_config_v1(id INTEGER PRIMARY KEY, charger_id TEXT NOT NULL,
                  received_at TEXT NOT NULL, coverage TEXT NOT NULL, body TEXT NOT NULL) STRICT""")
    def capture(request, response, scope):
        if request is not None:
            store.record_ocpp("SIM", "GetConfiguration", request, direction="out")
        store.record_ocpp("SIM", "GetConfiguration", response)
        n, at = source.execute("SELECT id,received_at FROM events ORDER BY id DESC LIMIT 1").fetchone()
        wire = {"configurationKey": response.get("configuration_key"),
                "unknownKey": response.get("unknown_key")}
        db.execute("INSERT INTO lab_config_v1 VALUES(?, 'SIM', ?, ?, ?)",
                   (n, at, scope, json.dumps(wire)))
        db.commit()
        return n

    secret = "SYNTHETIC-NEVER-OUTPUT"
    first = capture({}, {"configuration_key": [
        dict(key="HeartbeatInterval", readonly=False, value="60"),
        dict(key="API-Key", readonly=True, value=secret),
        dict(key="SimPin", readonly=False, value=secret),
        dict(key="Key23", readonly=False, value=secret)]}, "full")
    bad = capture(None, {"configuration_key": [{"key": "bad", "readonly": "false", "value": secret}]}, "unknown")
    last = capture({"key": ["Missing"]}, {"unknown_key": ["Missing"]}, "partial")
    capture(None, {"configuration_key": [dict(key="Model", readonly=True)]}, "unknown")
    for extra in ("", "--limit 1", f"--limit 1 --after {first}", f"--after {bad}",
                  f"--after {last}", "--after 999"):
        args = "export --config-history -j " + extra
        left, right = run(classic, args), run(blood, args)
        assert secret not in right
        a, b = json.loads(left), json.loads(right)
        assert a["data"].pop("source_id") and b["data"].pop("source_id") == db.execute(
            "SELECT source FROM identity").fetchone()[0]
        assert a == b, (a, b)
    args = "export --limit 2"
    assert run(classic, args).splitlines()[1:] == run(blood, args).splitlines()[1:]
    args = "export --config-history --limit 2"
    assert run(classic, args).splitlines()[1:] == run(blood, args).splitlines()[1:]
    for extra in ("--limit 0", "--limit 501", "--after -1"):
        args = "export --config-history " + extra
        assert run(classic, args, 2).splitlines()[-1] == run(blood, args, 2).splitlines()[-1]
    # Exercise both real CLI parsers above the classic default page size.
    for connector in range(10, 31):
        when = f"2026-02-01T12:{connector}:00Z"
        ident = store.commit_start("SIM", dict(connector_id=connector, id_tag="BATCH",
                                                meter_start=1500, timestamp=when))
        at = mirror("StartTransaction", ident, dict(connectorId=connector, idTag="BATCH",
                                                   meterStart=1500, timestamp=when))
        db.execute("""INSERT INTO transactions(transaction_id, charger_id, start_identity,
            connector_id,id_tag,meter_start,started_at,start_received_at,state,last_activity_at)
            VALUES(?,'SIM',?,?,'BATCH',1500,?,?,'open',?)""", (ident, str(ident), connector, when, at, at))
    db.commit()
    for args in ("txn --rfid BATCH -j", "txn -N --rfid BATCH -j", "txn --no-limit --rfid BATCH",
                 "txn -N --last -j", "txn -N --cp SIM -T -j", "txn -N -c 30 -j",
                 "txn --no-limit --rfid ABSENT -j", "txn -N --at 2026-02-01 -j"):
        compare(args)
    for flag, count in (("", 20), ("-N", 21)):
        payload = json.loads(run(blood, f"txn {flag} --rfid BATCH -j"))
        assert len(payload["data"]["transactions"]) == count
    for exe in (classic, blood):
        run(exe, "txn -N -n 5", 2)
        run(exe, f"txn {ident} -N", 2)

    # Overflow only one synthetic transaction in the disposable native copy.
    # The full timeline must fail before any partial detail reaches stdout.
    def overflow(action, batch=0, count=1000):
        db.executemany("""INSERT INTO events VALUES(NULL,?,'SIM','session',?,?,?,?,'[]')""",
                       ((at, action, f"extra-{action}-{batch}-{i}", ident, '{}') for i in range(count)))
        db.commit()

    def refused(args, message="exceeds 1000 rows"):
        result = subprocess.run([blood, "--data-dir", str(paths[blood]), *args.split()],
                                capture_output=True, text=True, timeout=10)
        assert result.returncode == 2 and not result.stdout and message in result.stderr

    # More than seven internal pages, with equal activities spanning pages.
    for index in range(1001):
        port = 100 + index
        when = ("2026-03-02T00:00:00Z" if index == 1000 else
                "2026-03-01T23:59:59Z" if index == 0 else "2026-03-01T00:00:00Z")
        key = store.commit_start("SIM", dict(connector_id=port, id_tag="WINDOW",
                                            meter_start=1500, timestamp=when))
        received_at = mirror("StartTransaction", key, dict(connectorId=port, idTag="WINDOW",
                                                           meterStart=1500, timestamp=when))
        db.execute("""INSERT INTO transactions(transaction_id, charger_id, start_identity,
            connector_id,id_tag,meter_start,started_at,start_received_at,state,last_activity_at)
            VALUES(?,'SIM',?,?,'WINDOW',1500,?,?,'open',?)""",
            (key, str(key), port, when, received_at, received_at))
    db.commit()
    for args in ("txn --at 2026-03-01 -n 7 -j", "txn --at 2026-03-02 -N",
                 "txn --at 2026-03-01 --last -j", "txn --at 2026-01-06 -N -j",
                 "txn --since 2026-03-01 --until 2026-03-01 -n 2 -j",
                 "txn --between 2026-03-02T01:00:00+01:00 2026-03-02T00:00:00Z -N -j",
                 "txn --rfid WINDOW --until 2025-01-01 -N -j",
                 "txn --since 2000-01-01 -T --last -j"):
        compare(args)
    assert len(json.loads(run(blood, "txn --at 2026-03-01 -N -j"))["data"]["transactions"]) == 1000
    refused("txn --rfid WINDOW --since 2026-03-01 -N -j")
    refused("txn --rfid WINDOW -n 1 -j")

    # End-to-end startup and query medians, not server throughput.
    for label, args in (("sparse", "txn -c 1100 --at 2026-03-02 -j"),
                        ("dense", "txn --at 2026-03-01 -n 7 -j")):
        for _ in range(5):
            compare(args)
        print("window-ms", label, "n=5 classic/blood",
              *(round(statistics.median(times[exe][-5:]), 2) for exe in (classic, blood)))

    overflow("Heartbeat")
    refused(f"txn {ident} --events")
    overflow("MeterValues")
    compare("txn -c 3 -N -j")
    compare("txn -c 30 -N -j")
    overflow("MeterValues", 1, 1)
    refused("txn -c 30 -N -j")
    compare("txn -c 3 -N -j")
    compare(f"txn {open_id} -j")
    # Native-only scan budgets, including an empty time window. Even -n 1
    # must not return a provisional result before all pages are inspected.
    overflow("MeterValues", 2, 8999)
    compare("txn -c 30 --at 2026-02-01 -n 1 -j")
    overflow("MeterValues", 3, 1)
    refused("txn -c 30 --at 2026-02-01 -n 1 -j", "exceeds 10000 rows")
    db.executemany("""INSERT INTO transactions(charger_id,start_identity,connector_id,
        id_tag,meter_start,started_at,start_received_at,state,last_activity_at)
        VALUES('SIM',?,?,'WINDOW',1500,?,?,'open',?)""",
        ((f"budget-{i}", 2000+i, when, at, at) for i in range(9000)))
    db.commit()
    refused("txn --rfid WINDOW --at 2025-01-01 -n 1 -j", "exceeds 10000 rows")
    for _ in range(5):
        out = run(blood, "txn -c 1100 --at 2026-03-02 -j")
        assert len(json.loads(out)["data"]["transactions"]) == 1
    print("window-ms native sparse n=5 rows", db.execute("SELECT count(*) FROM transactions").fetchone()[0],
          "median", round(statistics.median(times[blood][-5:]), 2))
    refused("alerts --cp SPARSE -N -j", "10000 candidates")
    # New matches above a long uninteresting tail, tied down to microseconds.
    db.execute("UPDATE events SET received_at='2025-01-01T00:00:00.000Z' WHERE charger_id='SPARSE'")
    for stamp in ("2026-01-01T12:00:00.125Z", "2026-01-01T13:00:00.125000+01:00"):
        db.execute("""INSERT INTO events VALUES(NULL,?,'SPARSE','session',
            'StatusNotification',?,NULL,?,'[]')""",
            (stamp, stamp, json.dumps(dict(status="Faulted", connectorId=1, errorCode="InternalError"))))
    newest = db.execute("SELECT max(id) FROM events").fetchone()[0]
    db.commit()
    def sparse_ids(flags):
        obj = json.loads(run(blood, "alerts --cp SPARSE -j " + flags))
        return [r["source_event_id"] for r in obj["data"]["alerts"]]
    assert sparse_ids("-n 1") == [newest]
    assert sparse_ids("-N --since 2026-01-01T07:00:00.125-05:00 --until 2026-01-01T12:00:00.125Z") == [newest-1, newest]
    assert sparse_ids("-N --since 2026-01-01T12:00:00.125001Z") == []
    refused("alerts --cp SPARSE -N -j", "10000 candidates")
    # Exactly 1000 classified rows fit. One more must fail without a prefix.
    def add_failures(start, end):
        db.executemany("""INSERT INTO events VALUES(NULL,?,'LIMIT','session',
            'FirmwareStatusNotification',?,NULL,?,'[]')""",
            ((at, str(i), '{"status":"DownloadFailed"}') for i in range(start, end)))
        db.commit()

    add_failures(0, 1000)
    for name in ("events", "alerts"):
        data = json.loads(run(blood, f"{name} -N --cp LIMIT -j"))["data"]
        assert len(data[name]) == 1000
    add_failures(1000, 1001)
    refused("events -N --cp LIMIT -j")
    refused("alerts -N --cp LIMIT -j", "Blood page limit exceeded")
    def sparse(start, end):
        db.executemany("""INSERT INTO events VALUES(NULL,?,'SPARSE','session',
            'FirmwareStatusNotification',?,NULL,?,'[]')""",
            ((at, str(i), json.dumps({"status": "DownloadFailed" if i == 0 else "Downloaded"}))
             for i in range(start, end)))
        db.commit()
    sparse(0, 10000)
    for _ in range(5):
        result = run(blood, "alerts --cp SPARSE -j -n 1")
        assert len(json.loads(result)["data"]["alerts"]) == 1
    print("sparse-alert-ms n=5 rows=10000", round(statistics.median(times[blood][-5:]), 2))
    sparse(10000, 10001)
    refused("alerts --cp SPARSE -j -n 1", "10000 candidates")
    source.close()
    db.close()
    # Design gate for a future native reservation projection. Only classic
    # has direction on events. Synthetic evidence is written after all
    # comparisons so its extra records cannot affect unrelated queries.
    def reserve_request(number, year):
        store.record_ocpp("SIM", "ReserveNow", dict(reservation_id=number,
            connector_id=1, id_tag="SYNTH", expiry_date=f"{year}-01-01T00:00:00Z"),
            direction="out")
    reserve_request(1, 2000)
    store.record_ocpp("SIM", "ReserveNow", {"status": "Accepted"})
    reserve_request(2, 2099)
    reserve_request(3, 2099)
    store.record_ocpp("SIM", "ReserveNow", {"status": "Accepted"})
    evidence = json.loads(run(classic, "reserve --all -j"))
    assert {r["id"]: r["status"] for r in evidence} == {1: "Expired", 2: "Requested", 3: "Requested"}
    assert all(r["response"] is None for r in evidence if r["id"] != 1)
    run(blood, "reserve --all -j", 2)
    run(blood, "reserve 1 -j", 2)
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

# Exercise classic peer checks in memory. Never bind or connect a socket.
import asyncio
import struct
from unittest.mock import AsyncMock, patch
from ocpp_csms.control.transport import ControlServer


async def peer_case(uid, session, closed):
    words = ["close-idle-session", "--cp", "SIM", "--session-id", session]
    request = control_request(parser.parse_args(words))
    result = {"ok": True, "response": {"closed": closed}}
    registry = Mock()
    registry.close_idle_session = AsyncMock(return_value=result)
    reader = asyncio.StreamReader()
    reader.feed_data(json.dumps(request).encode() + b"\n")
    writer = Mock(drain=AsyncMock(), wait_closed=AsyncMock())
    peer = writer.get_extra_info.return_value
    if uid is None:
        peer.getsockopt.side_effect = OSError()
    else:
        peer.getsockopt.return_value = struct.pack("3i", 50, uid, 100)
    with patch("ocpp_csms.control.transport.os.geteuid", return_value=500):
        await ControlServer(registry, "unused")._handle(reader, writer)
    expected = json.loads(writer.write.call_args.args[0])
    fixture = Mock(peer_uid=uid, owner_uid=500)
    fixture.exchange.return_value = result
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = entry(words, fixture=fixture)
    assert json.loads(buf.getvalue()) == expected
    assert code == (0 if expected.get("response", {}).get("closed") is True else 1)
    assert fixture.exchange.call_count == registry.close_idle_session.await_count
    if fixture.exchange.called:
        fixture.exchange.assert_called_once_with(request)


for uid in (0, 500, 501, None):
    for closed in (False, True):
        asyncio.run(peer_case(uid, "a" * 32, closed))
asyncio.run(peer_case(500, "invalid", True))

# Exercise the installed Blood parser independently of the classic parser snapshot.
# No unsupported route may fall through to a successful operation.
matrix = json.loads((here / "matrix.json").read_text())
assert len(matrix) == 79
for path, spec in matrix.items():
    args = path.split()
    result = subprocess.run([blood, *args, "--help"], capture_output=True, text=True, timeout=6)
    assert result.returncode == 0 and result.stdout == spec["help"], (path, result.stderr)
    if spec["support"] in ("help only", "simulation only"):
        result = subprocess.run([blood, *args], capture_output=True, text=True, timeout=6)
        assert result.returncode == 2 and not result.stdout, (path, result)
print("79 CLI help routes and unsupported operation exits checked")

from lab_contract_test import check_contracts
check_contracts()
print("SIM-only operation contracts checked")

from lab_capture_test import check_capture
check_capture(classic, blood)

with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    left, right = folder / "left.json", folder / "right.json"
    def save_snapshot(path, values):
        path.write_text(json.dumps(dict(charger="SIM", configuration=[
            dict(key=k, value=v, readonly=False) for k, v in values])))
        path.chmod(0o600)
    save_snapshot(left, [("API-Key", "CANARY-A"), ("HeartbeatInterval", "60"), ("Model", "A")])
    save_snapshot(right, [("API-Key", "CANARY-B"), ("HeartbeatInterval", "60"), ("Model", "A")])

    def diff_pair(code):
        for flags in ([], ["-j"]):
            outputs = []
            for exe in (classic, blood):
                proc = subprocess.run([exe, "--data-dir", tmp, "config", "diff", str(left), str(right), *flags],
                                      capture_output=True, text=True, timeout=10)
                assert "CANARY" not in proc.stdout + proc.stderr
                assert proc.returncode == code, (exe, proc.returncode)
                outputs.append(proc.stderr.splitlines()[-1] if code == 2 else proc.stdout)
            assert outputs[0] == outputs[1], outputs

    diff_pair(0)
    save_snapshot(right, [("API-Key", "CANARY-B"), ("HeartbeatInterval", "90"), ("New", "one")])
    diff_pair(1)
    save_snapshot(right, [("Model", "A"), ("Model", "B")])
    diff_pair(2)
    for argv in ([], [str(left)], ["--show-sensitive", str(left), str(right)]):
        assert subprocess.run([blood, "config", "diff", *argv], capture_output=True, timeout=6).returncode == 2
    right.unlink()
    right.symlink_to(left)
    assert subprocess.run([blood, "config", "diff", str(left), str(right)],
                          capture_output=True, timeout=6).returncode == 2
print("Saved-only configuration comparison checked")

from lab_native_v1_test import check as check_native_design
check_native_design()

from lab_projection_test import check as check_projection
check_projection()
