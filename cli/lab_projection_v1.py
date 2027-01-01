"""Lab-only native projection v1. No file, socket, ledger or service adapter."""
import argparse
from datetime import datetime, timezone
import json
import re

SCOPE = ("lab", "SIM", "s1")
# Capabilities supplied by the harness, never parsed from argv or a document.
READER, CONTROLLER, COLLECTOR, POLICY, OBSERVER, LOCAL = (object() for _ in range(6))
SUBMISSION = object()
LIST_VERSION = object()
RID = "a" * 32
UTC = timezone.utc


def require(ok):
    if not ok:
        raise ValueError("projection unavailable")


class ProjectionV1:
    def __init__(self, clock):
        self.clock = clock
        self.watermark = {}
        self.data = {}
        self.last = clock()

    def tick(self):
        now = self.clock()
        require(now >= self.last)
        self.last = now
        self.data = {k: v for k, v in self.data.items() if now < v[0]}
        return now

    def publish(self, actor, scope, seq, at, rows):
        # Complete, immutable snapshots for one synthetic scope only.
        now = self.tick()
        require(scope == SCOPE and type(seq) is int and seq > self.watermark.get(actor, 0))
        require(type(at) is int and at <= now < at + 60)
        require(type(rows) is tuple and len(rows) <= 100)
        if actor is CONTROLLER:
            ids, messages = set(), set()
            for row in rows:
                require(type(row) is tuple and len(row) == 5)
                number, msg, requested, expiry, response = row
                require(type(number) is int and number > 0 and number not in ids)
                require(type(msg) is str and re.fullmatch("m[0-9]{1,4}", msg) and msg not in messages)
                require(type(requested) is int and type(expiry) is int and 0 <= requested <= at)
                require(0 <= expiry <= 253402300799)
                require(response in (None, "Accepted", "Rejected"))
                ids.add(number)
                messages.add(msg)
        elif actor is SUBMISSION:
            require(len(rows) == 2 and rows[0] == RID and rows[1] in ("uncertain", "accepted", "rejected"))
        elif actor is COLLECTOR:
            request, digest, size = rows
            require(request == RID and type(digest) is str and re.fullmatch("[a-f0-9]{64}", digest))
            require(type(size) is int and 0 < size <= 104857600)
        elif actor is POLICY:
            require(rows in (("absent",), ("invalid",), ("enabled",), ("disabled",)))
            if rows == ("absent",) and actor in self.watermark:
                require(self.data.get(actor, (None, None))[1] == rows)
        elif actor is OBSERVER:
            require(len(rows) == 2 and all(type(v) is int and v >= 0 for v in rows))
        elif actor is LIST_VERSION:
            # Only a synthetic controller reply, independent of policy and transactions.
            require(len(rows) == 2)
            outcome, version = rows
            require(type(outcome) is str)
            if outcome == "version":
                require(type(version) is int and -1 <= version <= 2147483647)
            else:
                require(outcome in ("missing", "invalid", "offline") and version is None)
        elif actor is LOCAL:
            # No filenames, request tokens, notifications or archive contents.
            for row in rows:
                require(type(row) is tuple and len(row) == 5)
                t, state, suggested, files, notifications = row
                require(type(t) is int and 0 <= t <= at and type(state) is str)
                require(state in ("requested", "acknowledged", "response_unconfirmed"))
                require(suggested is None and files == () and notifications == ())
            require(len({r[0] for r in rows}) == len(rows))
        else:
            require(False)
        self.watermark[actor] = seq
        self.data[actor] = (at + 60, rows)

    def read(self, reader, actor):
        self.tick()
        require(reader is READER and actor in self.data)
        return self.data[actor][1]

    def policy_view(self, reader):
        state, = self.read(reader, POLICY)
        observed, accepted = self.read(reader, OBSERVER)
        return state, "matched" if observed == accepted else "unknown"


def stamp(value):
    return datetime.fromtimestamp(value, UTC).isoformat()


def query(view, reader, argv):
    require(reader is READER)
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--cp", choices=["SIM"])
    if argv[:2] == ["rfid", "version"]:
        require(argv[2:] in ([], ["--cp", "SIM"]))
        outcome, version = view.read(reader, LIST_VERSION)
        if outcome == "version":
            return f"RFID charger local list version: {version}\n\nRFID configuration:\n  unavailable: unavailable"
        raise VersionFailure(outcome)
    if argv[:1] == ["reserve"]:
        parser.add_argument("number", nargs="?", type=int)
        parser.add_argument("--all", action="store_true")
        parser.add_argument("-j", "--json", action="store_true", required=True)
        a = parser.parse_args(argv[1:])
        require(a.number is None or a.number > 0)
        items = []
        for number, _, requested, expiry, response in view.read(reader, CONTROLLER):
            if a.number is not None and number != a.number:
                continue
            expired = expiry <= view.last
            status = response or "Requested"
            if expired and status in ("Accepted", "Requested"):
                status = "Expired"
            if a.all or a.number or status in ("Accepted", "Requested"):
                items.append(dict(id=number, cp="SIM", connector=1, rfid=None,
                                  requested=stamp(requested), expires=stamp(expiry),
                                  status=status, response=response, expired=expired))
        return sorted(items, key=lambda r: (r["requested"], r["id"]), reverse=True)
    require(argv[:1] == ["diagnose"] and len(argv) >= 2)
    if argv[1] == "receipt":
        parser.add_argument("--source-id", required=True)
        parser.add_argument("--request-id", required=True)
        a = parser.parse_args(argv[2:])
        require(a.cp == "SIM" and a.source_id == "lab" and a.request_id == RID)
        rid, digest, size = view.read(reader, COLLECTOR)
        request, state = view.read(reader, SUBMISSION)
        require(request == rid)
        return dict(schema="ocpp-csms/diagnostic-receipt/v1", request_id=rid,
                    source_id="lab", charger_id="SIM", submission_state=state,
                    collector_state="received", sha256=digest, bytes=size)
    require(argv[1] in ("list", "status", "show"))
    parser.add_argument("--destination", choices=["local"], default="local")
    parser.add_argument("--json", action="store_true")
    opts = parser.parse_args(argv[2:])
    rows = sorted(view.read(reader, LOCAL), reverse=True)
    records = [dict(charger="SIM", created_at=stamp(t), suggested_file=suggested,
                    result=state, files=list(files), notifications=list(notifications))
               for t, state, suggested, files, notifications in
               (rows if argv[1] == "list" else rows[:1])]
    if opts.json:
        return {"requests": records}
    return "\n".join(f"{r['created_at']} SIM {r['result']} files=0 suggested=-"
                     for r in records) or "No local HTTPS diagnostic requests."


class VersionFailure(Exception):
    messages = {"offline": "offline", "invalid": "invalid control response",
                "missing": "charger returned no local-list version"}


def main(view, reader, argv):
    try:
        result = query(view, reader, argv)
    except VersionFailure as error:
        print("RFID version failed: " + error.messages[error.args[0]])
        return 1
    except ValueError:
        return 2
    print(result if isinstance(result, str) else json.dumps(result))
    return 0
