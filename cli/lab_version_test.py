"""Synthetic controller replies only. No socket or policy source."""
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
from unittest.mock import patch
import sys
import tempfile

from ocpp_csms.cli import main as classic
import lab_projection_v1 as p


def check_version():
    clock = 1800000000
    view = p.ProjectionV1(lambda: clock)
    args = ["rfid", "version"]

    def run(call):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = call()
        return code, out.getvalue(), err.getvalue()

    def refused(argv, reader=p.READER):
        assert run(lambda: p.main(view, reader, argv)) == (2, "", "")

    view.publish(p.POLICY, p.SCOPE, 1, clock, ("enabled",))
    view.publish(p.OBSERVER, p.SCOPE, 1, clock, (1, 1))
    refused(args)
    for row in (("version", True), ("version", -2), ("version", 2**31),
                ("version", "private"), ("offline", 1), ("private", None)):
        try:
            view.publish(p.LIST_VERSION, p.SCOPE, 1, clock, row)
            raise AssertionError("unsafe reply")
        except ValueError:
            pass

    cases = [(("version", n), {"response": {"charger": "SIM", "list_version": n}})
             for n in (-1, 0, 17)]
    cases.extend([(("missing", None), {"response": {}}),
                  (("invalid", None), {"response": None}),
                  (("offline", None), {"error": "offline"})])
    with tempfile.TemporaryDirectory() as root:
        for seq, (row, reply) in enumerate(cases, 1):
            view.publish(p.LIST_VERSION, p.SCOPE, seq, clock, row)
            for suffix in ([], ["--cp", "SIM"]):
                argv = args + suffix
                calls = []

                async def fixture(directory, request):
                    calls.append(request)
                    return reply

                with patch("ocpp_csms.cli.rfid.send_control", fixture), patch.object(
                        sys, "argv", ["ocpp-csms", "--data-dir", root, *argv]):
                    expected = run(classic)
                assert calls == [dict(command="rfid_version", **({"charger": "SIM"} if suffix else {}))]
                assert expected[0] == (0 if row[0] == "version" else 1)
                assert run(lambda: p.main(view, p.READER, argv)) == expected
    refused(args, p.OBSERVER)
    refused(args + ["--cp", "other"])
    refused(["rfid", "clear"])
    refused(["rfid", "export"])
    clock += 60
    refused(args)
    assert not view.data
    print("12 synthetic RFID list version comparisons passed")
