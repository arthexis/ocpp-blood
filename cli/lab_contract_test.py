"""No transport is available to the subject or to the reference in this suite."""
import tempfile
from pathlib import Path
from unittest.mock import patch

from ocpp_csms import mcp_commands, mcp_provider
from ocpp_csms.evidence.store import EventStore

from lab_contract import Lab, Denied


def check_contracts():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        tx = EventStore(root).commit_start("SIM", dict(connector_id=1, id_tag="LAB",
            meter_start=0, timestamp="2026-01-01T00:00:00Z"))
        scenarios = [
            ("reset", dict(reset_type="Hard"), ["Accepted", "Rejected"]),
            ("reset", dict(reset_type="Soft"), ["Accepted", "Rejected"]),
            ("remote_stop", dict(transaction_id=tx), ["Accepted", "Rejected"]),
            ("unlock_connector", dict(connector_id=1), ["Unlocked", "UnlockFailed", "NotSupported"]),
            ("change_availability", dict(connector_id=0, availability="Operative"), ["Scheduled"]),
            ("change_configuration", dict(key="HeartbeatInterval", value="60"),
             ["Accepted", "Rejected", "RebootRequired", "NotSupported"]),
        ]
        for name, fields, statuses in scenarios:
            args = dict(charge_point_id="SIM", **fields)
            replies = [None, TimeoutError(), {"ok": True}, {"error": "missing_ocpp_response"},
                       {"error": "charger_not_connected"}, {"ok": True, "response": {"status": "Unknown"}}]
            for status in statuses:
                payload = dict(status=status)
                if name == "change_configuration":
                    replies.append(dict(ok=True, response=dict(change=payload, readback=None,
                                                                readback_error="missing_ocpp_response")))
                    payload = dict(change=payload, readback=dict(configuration_key=[
                        dict(key="HeartbeatInterval", readonly=False, value="60"),
                        dict(key="AuthorizationKey", readonly=False, value="SECRET")]))
                replies.append(dict(ok=True, response=payload))
            for reply in replies:
                lab = Lab(True, ("SIM", name), {tx: "SIM"})
                result = lab.attempt(name, args, reply)
                with patch.object(mcp_commands, "send_control", side_effect=[reply]) as fake:
                    expected = mcp_provider.invoke(root, name, args, enable_execute=True)
                    fake.assert_awaited_once_with(root, lab.admitted[0])
                assert result == expected and len(lab.admitted) == 1, (name, result, expected)
                assert "SECRET" not in repr(result) and result["automatic_retry"] is False
                assert result["physical_outcome"] == "not_verified"

            def denied(lab, values, reason, shared=True):
                try:
                    lab.attempt(name, values, {})
                except Denied as exc:
                    assert str(exc) == reason
                else:
                    raise AssertionError("unauthorized simulation admitted")
                assert not lab.admitted
                if shared:
                    with patch.object(mcp_commands, "execute", side_effect=AssertionError) as blocked:
                        try:
                            mcp_provider.invoke(root, name, values, enable_execute=lab.enabled)
                        except mcp_provider.ToolError as exc:
                            assert str(exc) == reason
                        else:
                            raise AssertionError("reference admitted unexpectedly")
                        blocked.assert_not_called()

            denied(Lab(), args, "execute_disabled")
            denied(Lab(True, ("OTHER", name)), args, "not_authorized", False)
            denied(Lab(True, ("SIM", name)), dict(args, extra=1), "invalid_arguments")
            denied(Lab(True, ("SIM", name)), dict(args, charge_point_id=""), "invalid_arguments")
            if name == "remote_stop":
                denied(Lab(True, ("SIM", name)), dict(args, transaction_id=tx+1), "transaction_target_mismatch")
                denied(Lab(True, ("SIM", name)), dict(args, transaction_id=True), "invalid_arguments")
            if name == "change_configuration":
                denied(Lab(True, ("SIM", name)), dict(args, key="Password"), "invalid_arguments")
                denied(Lab(True, ("SIM", name)), dict(args, value="text"), "invalid_arguments", False)
