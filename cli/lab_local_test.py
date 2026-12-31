"""Compare local metadata only. Redirect both classic archive roots before main."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import lab_projection_v1 as p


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
        reject(view.publish, p.LOCAL, p.SCOPE, 2, now, rows + rows)
        view.publish(p.LOCAL, p.SCOPE, 2, now, rows)
        compare()
        from ocpp_csms import diagnostic_upload as local
        local.record_response(root, tokens[0], {})
        local.mark_timeout(root, tokens[1])
        updated = ((dates[0], "acknowledged", None, (), ()),
                   (dates[1], "response_unconfirmed", None, (), ()))
        view.publish(p.LOCAL, p.SCOPE, 3, now, updated)
        compare()
        reject(view.publish, p.LOCAL, p.SCOPE, 4, now,
               ((now, "acknowledged", "private", (), ()),))
        reject(view.publish, p.LOCAL, p.SCOPE, 4, now,
               ((now, "response_unconfirmed", None, ("file",), ()),))
        print("Local diagnostic metadata: 18 classic/Blood comparisons passed")
