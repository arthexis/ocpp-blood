"""Synthetic differential tests for the isolated v1 projection."""
from contextlib import redirect_stdout, closing
from io import StringIO
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from unittest.mock import patch

from ocpp_csms.evidence.store import EventStore
from ocpp_csms import controller_diagnostics as cd
import lab_projection_v1 as p


def check():
    from collections import Counter
    matrix = json.loads(Path(__file__).with_name("matrix.json").read_text())
    lab = {k: v["support"] for k, v in matrix.items()}
    for route in ("rfid version", "reserve", "diagnose list", "diagnose status", "diagnose show", "diagnose receipt"):
        assert lab[route] == "help only"
        lab[route] = "simulation only"
    assert lab == json.loads(Path(__file__).with_name("lab-matrix-v1.json").read_text())
    assert len(lab) == 79
    counts = Counter(lab.values())
    assert (counts["simulation only"], counts["help"], counts["help only"]) == (8, 4, 43)
    from lab_version_test import check_version
    check_version()
    clock = 1800000000
    v = p.ProjectionV1(lambda: clock)

    def read(args, code=0, reader=p.READER):
        out = StringIO()
        with redirect_stdout(out):
            assert p.main(v, reader, args.split()) == code
        if code:
            assert not out.getvalue()
            return
        return json.loads(out.getvalue())

    def reject(fn, *args):
        try:
            fn(*args)
        except ValueError:
            return
        raise AssertionError("unexpected admission")

    def put(actor, rows, seq=1):
        v.publish(actor, p.SCOPE, seq, clock, rows)

    read("reserve -j", 2)
    read("diagnose list --json", 2)
    reject(put, p.READER, ())
    reject(v.publish, p.LOCAL, ("other", "SIM", "s1"), 1, clock, ())
    reject(put, p.LOCAL, ("CANARY",))
    reject(put, p.COLLECTOR, (p.RID, "b"*64, True))
    put(p.POLICY, ("enabled",))
    reject(put, p.POLICY, ("absent",), 2)
    reject(v.policy_view, p.READER)
    put(p.OBSERVER, (2, 1))
    assert v.policy_view(p.READER) == ("enabled", "unknown")
    put(p.OBSERVER, (2, 2), 2)
    assert v.policy_view(p.READER) == ("enabled", "matched")

    with tempfile.TemporaryDirectory() as root:
        def classic(args):
            exe = Path(sys.executable).parent / "ocpp-csms"
            return json.loads(subprocess.check_output(
                [str(exe), "--data-dir", root, *args.split()], timeout=10))

        store = EventStore(Path(root))
        rows = ((1, "m1", clock-5, 946684800, "Accepted"),
                (2, "m2", clock-3, 4070908800, None))
        for n, msg, requested, expiry, response in rows:
            store.record_ocpp("SIM", "ReserveNow", dict(reservation_id=n,
                connector_id=1, expiry_date=p.stamp(expiry)), direction="out")
            with closing(sqlite3.connect(store.path)) as db:
                db.execute("UPDATE events SET received_at=? WHERE id=(SELECT max(id) FROM events)",
                           (p.stamp(requested),))
                db.commit()
            if response:
                store.record_ocpp("SIM", "ReserveNow", dict(status=response))
        reject(put, p.CONTROLLER, rows + rows)
        put(p.CONTROLLER, rows)
        read("reserve -j", 2, object())
        for args in ("reserve -j", "reserve --all -j", "reserve 1 -j", "reserve --cp SIM -j"):
            assert read(args) == classic(args), args
        from lab_reservation_test import check as check_store
        check_store(rows, classic, reject)
        put(p.LOCAL, ())
        for op in ("list", "status", "show"):
            args = f"diagnose {op} --destination local --json"
            assert read(args) == classic(args)
        from lab_local_test import compare_local
        compare_local(v, clock, reject)
        assert len(read("diagnose list --json")["requests"]) == 2
        assert read("diagnose status --json")["requests"][0]["created_at"] == p.stamp(clock-2)
        rid = p.RID
        args = f"diagnose receipt --cp SIM --source-id lab --request-id {rid}"
        read(args, 2)
        put(p.COLLECTOR, (rid, "b"*64, 8))
        read(args, 2)
        put(p.SUBMISSION, (rid, "uncertain"))
        record = dict(id=rid, source_id="lab", charger="SIM", origin="lab.invalid",
                      destination="collector", controller_state="uncertain")
        reply = dict(schema="ocpp-reports/diagnostic-status/v1", source_id="lab",
                     cp="SIM", request_id=rid, state="received", bytes=8, sha256="b"*64)
        with patch.object(cd.central, "settings", return_value=("lab", None, "lab.invalid")), \
             patch.object(cd.central, "read", return_value=record), \
             patch.object(cd.central, "exchange", return_value=reply):
            assert read(args) == cd.receipt(root, "lab", "SIM", rid)
        read(args.replace(rid, "c"*32), 2)
    clock += 30
    put(p.COLLECTOR, (rid, "b"*64, 8), 2)
    clock += 30
    read(args, 2)  # fresh Collector, expired submission
    assert set(v.data) == {p.COLLECTOR}
    clock += 30
    read(args, 2)
    assert not v.data
    reject(put, p.LOCAL, (), 2)
    reject(v.policy_view, p.READER)
    print("Projection v1 lab differential checks passed")
