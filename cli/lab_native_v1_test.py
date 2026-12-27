"""Executable design examples only. No production imports from this module."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import subprocess

from ocpp_csms import controller_diagnostics as cd
from ocpp_csms.rfid.authorization import load_rfid_authorization


def check():
    # Logical clock, fixed synthetic reader scope. Authentication is a test
    # precondition, never a boolean read from an untrusted document.
    scope = ("lab", "SIM", "s1")
    grants = {("controller", "reservation"), ("policy-owner", "policy"),
              ("observer", "cache"), ("collector", "receipt")}
    seen = {}

    def admit(actor, kind, origin, seq, captured, deadline, now):
        key = (origin, kind)
        if ((actor, kind) not in grants or origin != scope or
                not captured <= now < deadline <= captured + 60 or
                seq <= seen.get(key, 0)):
            return False
        seen[key] = seq
        return True

    for kind, actor in (("policy", "policy-owner"), ("cache", "observer"),
                        ("reservation", "controller"), ("receipt", "collector")):
        for bad in (("other", actor, 9, 21), ("SIM", "other", 9, 21),
                    ("SIM", actor, 22, 23), ("SIM", actor, 9, 20),
                    ("SIM", actor, 9, 70)):
            cp, who, start, end = bad
            assert not admit(who, kind, ("lab", cp, "s1"), 1, start, end, 20)
        assert admit(actor, kind, scope, 2, 9, 21, 20)
        assert not admit(actor, kind, scope, 2, 9, 21, 20)
        assert not admit(actor, kind, scope, 1, 9, 21, 20)

    # Two concurrent requests can only be resolved by exact message identity.
    pending = {(*scope, "ReserveNow", "a"): 1, (*scope, "ReserveNow", "b"): 2}
    for wrong in (("lab", "SIM", "old", "ReserveNow", "a"),
                  (*scope, "CancelReservation", "a"), (*scope, "ReserveNow", "")):
        assert pending.pop(wrong, None) is None
    key = (*scope, "ReserveNow", "b")
    assert pending.pop(key) == 2 and pending.pop(key, None) is None
    assert list(pending.values()) == [1]
    # Deadline removes pending state without inventing a rejection or retry.
    deadlines = {1: 30}
    pending = {k: v for k, v in pending.items() if deadlines[v] > 30}
    assert not pending

    with TemporaryDirectory() as root:
        folder = Path(root)
        file = folder / "rfid.csv"
        for body, expected in ((None, "Accepted"), ("", "Invalid"),
                               ("SIM,,false\n", "Blocked"), ("SIM,,true\n", "Accepted"),
                               ("SIM,,true\nSIM,,false\n", "Blocked")):
            if body is not None:
                file.write_text("rfid,name,enabled\n" + body)
                file.chmod(0o600)
            policy = load_rfid_authorization(folder)
            assert policy.status("SIM") == expected
        assert not policy.valid
        file.unlink()
        # No RFID summary CLI invocation. Its resolver can call live control.
        def cache(observed, accepted):
            if type(observed) is not int or observed < 0:
                return "unavailable"
            return "matched" if accepted == [observed] else "unknown"
        assert cache(None, [3]) == "unavailable"
        assert cache(3, [3]) == "matched"
        for versions in ([], [2], [3, 3]):
            assert cache(3, versions) == "unknown"

        rid = "a" * 32
        record = dict(id=rid, source_id="lab", charger="SIM", origin="lab.invalid",
                      destination="collector", controller_state="uncertain")
        reply = dict(schema="ocpp-reports/diagnostic-status/v1", source_id="lab",
                     cp="SIM", request_id=rid, state="received", bytes=8,
                     sha256="b" * 64, token="CANARY")
        with patch.object(cd.central, "settings", return_value=("lab", None, "lab.invalid")), \
             patch.object(cd.central, "read", return_value=record), \
             patch.object(cd.central, "exchange") as exchange:
            def receipt():
                result = cd.receipt(folder, "lab", "SIM", rid)
                assert result["submission_state"] == "uncertain"
                assert "CANARY" not in json.dumps(result)
                return result
            exchange.return_value = reply
            assert receipt()["collector_state"] == "received"
            for delta in (dict(cp="other"), dict(source_id="other"), dict(request_id="c"*32),
                          dict(bytes=True), dict(bytes=0), dict(bytes=104857601),
                          dict(sha256="bad"), dict(state="Uploaded")):
                exchange.return_value = dict(reply, **delta)
                result = receipt()
                assert result["collector_state"] == "unavailable"
                assert result["bytes"] is result["sha256"] is None
            exchange.side_effect = OSError()
            assert receipt()["collector_state"] == "unavailable"

        # Run only the local empty list. No requests, file uploads or sockets.
        import sys
        for exe, code in ((Path(sys.executable).parent / "ocpp-csms", 0),
                          (Path(__file__).parent / "ocpp-csms", 2)):
            proc = subprocess.run([str(exe), "--data-dir", root, "diagnose", "list",
                                   "--destination", "local", "--json"],
                                  capture_output=True, text=True, timeout=10)
            assert proc.returncode == code, (exe, proc.returncode)
            if code == 0:
                assert json.loads(proc.stdout) == {"requests": []}
            else:
                assert not proc.stdout
    assert not folder.exists()
    print("Native evidence design v1: isolated synthetic examples passed")
