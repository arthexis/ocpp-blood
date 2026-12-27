"""Test-only SIM operation contracts. No I/O, sockets, callbacks or production imports."""
from dataclasses import dataclass, field


class Denied(ValueError):
    pass


@dataclass
class Lab:
    # Synthetic evidence and grants, not authentication of a real caller.
    enabled: bool = False
    grant: tuple = ()
    owners: dict = field(default_factory=dict)
    admitted: list = field(default_factory=list)

    def attempt(self, operation, args, reply):
        if self.enabled is not True:
            raise Denied("execute_disabled")
        if type(args) is not dict or args.get("charge_point_id") != "SIM":
            raise Denied("invalid_arguments")
        if self.grant != ("SIM", operation):
            raise Denied("not_authorized")
        request = build(operation, args)
        if operation == "remote_stop" and self.owners.get(request["transaction"]) != "SIM":
            raise Denied("transaction_target_mismatch")
        self.admitted.append(request)
        return interpret(operation, reply)


def positive(value):
    return type(value) is int and 1 <= value <= 2147483647


def build(name, args):
    fields = set(args) - {"charge_point_id"}
    request = {"charger": "SIM"}
    if name == "reset" and fields == {"reset_type"} and args["reset_type"] in ("Soft", "Hard"):
        return dict(request, command="reset", type=args["reset_type"])
    if name == "remote_stop" and fields == {"transaction_id"} and positive(args["transaction_id"]):
        return dict(request, command="stop", transaction=args["transaction_id"])
    if name == "unlock_connector" and fields == {"connector_id"} and positive(args["connector_id"]):
        return dict(request, command="unlock", connector=args["connector_id"])
    if (name == "change_availability" and fields == {"connector_id", "availability"}
            and type(args["connector_id"]) is int and 0 <= args["connector_id"] <= 2147483647
            and args["availability"] in ("Operative", "Inoperative")):
        return dict(request, command="availability", connector=args["connector_id"], type=args["availability"])
    if (name == "change_configuration" and fields == {"key", "value"}
            and args["key"] == "HeartbeatInterval" and isinstance(args["value"], str)
            and 1 <= len(args["value"]) <= 256 and args["value"].isascii() and args["value"].isdecimal()):
        return dict(request, command="config_set", key=args["key"], value=args["value"])
    raise Denied("invalid_arguments")


def interpret(name, reply):
    result = dict(outcome="delivery_unknown", ocpp_status=None, physical_outcome="not_verified",
                  automatic_retry=False)
    if not isinstance(reply, dict):
        return result
    error = reply.get("error")
    if error in ("charger_not_connected", "no_charger_connected", "charger_required"):
        return dict(result, outcome="not_dispatched", reason="charger_not_connected")
    if error == "missing_ocpp_response":
        return dict(result, reason=error)
    body = reply.get("response")
    if error or reply.get("ok") is not True or not isinstance(body, dict):
        return result
    action = body.get("change") if name == "change_configuration" else body
    status = action.get("status") if isinstance(action, dict) else None
    recognized = {"Accepted": "acknowledged", "Rejected": "rejected"}
    if name == "unlock_connector":
        recognized = {"Unlocked": "acknowledged", "NotSupported": "rejected", "UnlockFailed": "rejected"}
    if name == "change_availability":
        recognized["Scheduled"] = "scheduled"
    if name == "change_configuration":
        recognized.update(RebootRequired="reboot_required", NotSupported="rejected")
    if type(status) is not str or status not in recognized:
        return result
    result.update(outcome=recognized[status], ocpp_status=status)
    if name == "change_configuration":
        readback = body.get("readback")
        rows = readback.get("configuration_key") if isinstance(readback, dict) else None
        safe = []
        if isinstance(rows, list) and len(rows) <= 64:
            for entry in rows:
                if not isinstance(entry, dict) or entry.get("key") != "HeartbeatInterval":
                    continue
                value = entry.get("value")
                if not (isinstance(value, str) and value.isascii() and value.isdecimal()
                        and len(value) <= 256 and type(entry.get("readonly")) is bool):
                    safe = []
                    break
                safe.append(dict(key="HeartbeatInterval", value=value, readonly=entry["readonly"]))
        if safe:
            result["readback"] = dict(charger="SIM", configuration=safe, unknown=[])
        else:
            result["readback"] = None
            result["readback_error"] = ("missing_ocpp_response" if body.get("readback_error") ==
                                        "missing_ocpp_response" else "readback_unavailable")
    return result
