"""Synthetic only. Compare the two console scripts and inspect the disposable files."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile

from ocpp_csms.evidence.store import EventStore
from lab_capture import Experiment, MASK
from lab_contract import Lab


def rejected(fn, *args, **kw):
    try:
        fn(*args, **kw)
    except ValueError as exc:
        assert "CANARY" not in str(exc)
        return
    raise AssertionError("unexpected admission")


def check_capture(classic, blood):
    lab = Experiment()
    directory = lab.path.parent
    try:
        with tempfile.TemporaryDirectory() as reference:
            store = EventStore(reference)
            for i, keys in enumerate(((), ("HeartbeatInterval",), ("NumberOfConnectors",)), 1):
                token = lab.request(i, keys)
                row = dict(key="HeartbeatInterval", readonly=False, value="34567891")
                missing = i == 3
                store.record_ocpp("SIM", "GetConfiguration", {"key": list(keys)}, direction="out")
                store.record_ocpp("SIM", "GetConfiguration", {"unknown_key": list(keys)} if missing
                                  else {"configuration_key": [row]})
                db = sqlite3.connect(store.path)
                event, stamp = db.execute("SELECT id,received_at FROM events ORDER BY id DESC LIMIT 1").fetchone()
                db.close()
                lab.reply(token, event, datetime.fromisoformat(stamp),
                          {"unknownKey": list(keys)} if missing else {"configurationKey": [row]})
            for more in ([], ["--limit", "1"], ["--after", "2"], ["--after", "6"]):
                pages = []
                for exe, root in ((classic, reference), (blood, directory)):
                    run = subprocess.run([exe, "--data-dir", str(root), "export", "--config-history",
                                          "-j", *more], capture_output=True, timeout=10, check=True)
                    page = json.loads(run.stdout)
                    assert page["data"].pop("source_id")
                    pages.append(page)
                assert pages[0] == pages[1]

        now = datetime.now(timezone.utc)
        def body(key, value):
            return {"configurationKey": [dict(key=key, readonly=False, value=value)]}
        canary = "CANARY-SYNTHETIC-ONLY"
        first = lab.request(4)
        second = lab.request(5, ("HeartbeatInterval",))
        rejected(lab.reply, ("OTHER", *second[1:]), 7, now, {})
        rejected(lab.reply, ("SIM", False, "5"), 7, now, {})
        lab.reply(second, 7, now, body("HeartbeatInterval", canary))
        raw = body("NumberOfConnectors", "2")
        raw["configurationKey"].extend([dict(key=k, value=canary, readonly=True)
                                        for k in ("API-Key", "VendorField", canary)])
        lab.reply(first, 8, now, raw)
        rejected(lab.reply, first, 9, now, raw)
        rejected(lab.request, 4)
        rejected(lab.reply, lab.request(6), 9, now, body("Password", canary))
        rejected(lab.reply, lab.request(7, ("HeartbeatInterval",)), 9, now, raw)
        failed = lab.request(8)
        rejected(lab.reply, failed, 9, now, {}, error=True)
        rejected(lab.reply, failed, 10, now, raw)
        rejected(lab.reply, lab.request(9), 10, now, {"configurationKey": [None]})
        lost = lab.request(10)
        lab.reconnect()
        rejected(lab.reply, lost, 11, now, raw)
        late = lab.request(11)
        lab.advance(6)
        rejected(lab.reply, late, 12, now, raw)
        with lab.connection() as db:
            saved = db.execute("SELECT coverage,body FROM lab_config_v1 WHERE id>6 ORDER BY id").fetchall()
        assert [item[0] for item in saved] == ["partial", "full"]
        assert MASK in saved[0][1] and len(json.loads(saved[1][1])["configurationKey"]) == 1
        assert canary not in repr(lab.__dict__)
        for file in directory.iterdir():
            assert canary.encode() not in file.read_bytes() and b"VendorField" not in file.read_bytes()
        assert b"34567891" in lab.path.read_bytes()
        assert lab.advance(59) == 0 and lab.advance(60) == 5
        assert b"34567891" not in lab.path.read_bytes()
        with lab.connection() as db:
            assert db.execute("SELECT count(*) FROM lab_config_v1").fetchone()[0] == 0
        rejected(lab.advance, 1)
        rejected(lab.reply, lab.request(12), 8, now, raw)
    finally:
        lab.close()
    assert not directory.exists()

    # No dispatcher. Revoke the simulated grant and recheck ownership at each admission.
    lab = Lab(True, ("SIM", "remote_stop"), {42: "SIM"})
    args = dict(charge_point_id="SIM", transaction_id=42)
    assert lab.attempt("remote_stop", args, TimeoutError())["outcome"] == "delivery_unknown"
    lab.grant = ()
    rejected(lab.attempt, "remote_stop", args, {})
    lab.grant = ("SIM", "remote_stop")
    lab.owners[42] = "OTHER"
    rejected(lab.attempt, "remote_stop", args, {})
    lab.enabled = False
    rejected(lab.attempt, "remote_stop", args, {})
    assert len(lab.admitted) == 1
    print("SIM correlation, minimization, expiry, deletion and grant revocation checked")
