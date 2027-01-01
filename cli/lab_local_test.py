"""Compare local metadata only. Redirect both classic archive roots before main."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import lab_projection_v1 as p
from lab_diagnostics_v1 import LocalDiagnostics


CLASSIC = """
import sys
from pathlib import Path
from ocpp_csms import diagnostic_upload as local
from ocpp_csms.cli import main
local.ROOT = Path(sys.argv[2]) / "empty"
local.RETAINED = local.ROOT / "retained"
sys.exit(main())
"""


def compare_local(view, now, reject):
    with tempfile.TemporaryDirectory() as root:
        folder = Path(root) / "diagnostics-requests"
        folder.mkdir(mode=0o700)
        tokens = ["a" * 40, "b" * 40]

        clock = now
        native = LocalDiagnostics(lambda: clock)
        publish = native.publish
        reject(native.read, p.READER, p.LOCAL)
        reject(publish, p.COLLECTOR, p.SCOPE, 1, now, ())
        reject(publish, p.LOCAL, ("lab", "SIM", "other"), 1, now, ())
        assert publish(p.LOCAL, p.SCOPE, 1, now, ()) == "applied"

        def compare():
            for op in ("list", "status", "show"):
                for flags in ([], ["--cp", "SIM", "--json"]):
                    argv = ["diagnose", op, "--destination", "local", *flags]
                    expected = subprocess.check_output(
                        [sys.executable, "-c", CLASSIC, "--data-dir", root, *argv],
                        text=True, timeout=10)
                    out = StringIO()
                    with redirect_stdout(out):
                        assert p.main(view, p.READER, argv) == 0
                    actual = out.getvalue()
                    original = native.raw
                    native_out = StringIO()
                    with redirect_stdout(native_out):
                        assert p.main(native, p.READER, argv) == 0
                    assert native_out.getvalue() == actual and native.raw == original
                    assert not any(t in actual + expected for t in tokens + [root])
                    if flags:
                        assert json.loads(actual) == json.loads(expected)
                    else:
                        assert actual == expected

        compare()
        dates = (now - 4, now - 2)
        rows = tuple((t, "requested", None, (), ()) for t in dates)
        for token, t in zip(tokens, dates):
            record = dict(id=token, charger="SIM", created_at=p.stamp(t),
                          suggested_file=None, result="requested")
            (folder / (token + ".json")).write_text(json.dumps(record))
        for invalid in ((now,), (now, "received", None, (), ()),
                        (now, "requested", "private", (), ()),
                        (now, "requested", None, ("file",), ()),
                        (now, "requested", None, (), ("Uploaded",))):
            reject(view.publish, p.LOCAL, p.SCOPE, 2, now, (invalid,))
            reject(publish, p.LOCAL, p.SCOPE, 2, now, (invalid,))
        reject(view.publish, p.LOCAL, p.SCOPE, 2, now, rows + rows)
        reject(publish, p.LOCAL, p.SCOPE, 2, now, rows + rows)
        reject(publish, p.LOCAL, p.SCOPE, 2, now + 1, rows)
        view.publish(p.LOCAL, p.SCOPE, 2, now, rows)
        assert publish(p.LOCAL, p.SCOPE, 2, now, rows) == "applied"
        assert publish(p.LOCAL, p.SCOPE, 2, now, rows) == "duplicate"
        reject(publish, p.LOCAL, p.SCOPE, 2, now, ())
        reject(publish, p.LOCAL, p.SCOPE, 3, now, rows[:1])
        compare()
        from ocpp_csms import diagnostic_upload as local
        local.record_response(root, tokens[0], {})
        local.mark_timeout(root, tokens[1])
        updated = ((dates[0], "acknowledged", None, (), ()),
                   (dates[1], "response_unconfirmed", None, (), ()))
        view.publish(p.LOCAL, p.SCOPE, 3, now, updated)
        assert publish(p.LOCAL, p.SCOPE, 3, now, updated) == "applied"
        reject(publish, p.LOCAL, p.SCOPE, 4, now, rows)
        reject(native.read, p.LOCAL, p.LOCAL)
        reject(native.read, p.READER, p.COLLECTOR)
        assert all(t.encode() not in native.raw for t in tokens + [root])
        compare()
        reject(view.publish, p.LOCAL, p.SCOPE, 4, now,
               ((now, "acknowledged", "private", (), ()),))
        reject(view.publish, p.LOCAL, p.SCOPE, 4, now,
               ((now, "response_unconfirmed", None, ("file",), ()),))
        check_image(native, reject)
        clock += 59
        assert publish(p.LOCAL, p.SCOPE, 3, now, updated) == "duplicate"
        assert native.read(p.READER, p.LOCAL) == updated[::-1]
        clock += 1
        reject(native.read, p.READER, p.LOCAL)
        assert native.raw is native.digest is None
        reject(publish, p.LOCAL, p.SCOPE, 3, clock, ())
        assert publish(p.LOCAL, p.SCOPE, 4, clock, ()) == "applied"
        clock -= 1
        reject(native.read, p.READER, p.LOCAL)
        print("Local diagnostic metadata: 18 classic/Blood/native comparisons passed")


def check_image(native, reject):
    import hashlib
    import sqlite3
    from contextlib import closing

    raw, digest = native.raw, native.digest
    native.raw = raw[:-1]
    reject(native.read, p.READER, p.LOCAL)
    for sql in ("PRAGMA user_version=2", "UPDATE generation SET session='other'",
                "UPDATE generation SET total=0", "UPDATE generation SET coverage='partial'",
                "UPDATE generation SET seq=0", "DELETE FROM requests"):
        with closing(sqlite3.connect(":memory:")) as db:
            db.deserialize(raw)
            db.execute(sql)
            db.commit()
            native.raw = db.serialize()
        # Exercise semantic checks independently from byte integrity.
        native.digest = hashlib.sha256(native.raw).digest()
        reject(native.read, p.READER, p.LOCAL)
    native.raw, native.digest = raw, digest
