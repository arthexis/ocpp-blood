"""Offline replay against the pinned CSMS and its unmodified OCPP validator."""

import asyncio
import hashlib
import json
import logging
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from unittest.mock import patch

from ocpp.exceptions import OCPPError
from ocpp.messages import CallResult, unpack, validate_payload
from ocpp_csms.evidence.store import EventStore
from ocpp_csms.session import ChargePointSession
from ocpp_csms.transactions.archive import TransactionArchive

from generate import FILES

NOW = "2026-01-01T00:00:00Z"


def example(s, root):
    if "$ref" in s:
        return example(root["definitions"][s["$ref"].split("/")[-1]], root)
    if "enum" in s:
        return s["enum"][0]
    if s["type"] == "object":
        return {k: example(v, root) for k, v in s.get("properties", {}).items()}
    if s["type"] == "array":
        return [example(s["items"], root)]
    return {
        "boolean": True,
        "integer": 1,
        "number": 21.4,
        "string": NOW if s.get("format") == "date-time" else "test",
    }[s["type"]]


def reference(raw, context):
    try:
        msg = unpack(raw)
        if isinstance(msg, CallResult):
            msg.action = context
        if msg.message_type_id in (2, 3):
            validate_payload(msg, "1.6")
        return True
    except OCPPError:
        return False


def cases():
    for path in FILES:
        schema = json.loads(path.read_text(encoding="utf-8-sig"))
        result = path.stem.endswith("Response")
        action = path.stem.removesuffix("Response")
        prefix = [3, "id"] if result else [2, "id", action]
        payload = example(schema, schema)
        context = action if result else ""
        yield context, prefix + [payload], True
        yield context, prefix + [{**payload, "unexpected": 1}], False
        for field in schema.get("required", []):
            yield (
                context,
                prefix + [{k: v for k, v in payload.items() if k != field}],
                False,
            )
        for field, value in payload.items():
            yield context, prefix + [{**payload, field: None}], False
            if isinstance(value, list):
                yield context, prefix + [{**payload, field: [None]}], False
            if isinstance(value, dict):
                yield (
                    context,
                    prefix + [{**payload, field: {**value, "extra": True}}],
                    False,
                )
    for tag in ("é" * 20, "😀" * 21):
        yield "", [2, "tag", "Authorize", {"idTag": tag}], len(tag) <= 20
    yield (
        "",
        [
            2,
            "s",
            "StatusNotification",
            {"connectorId": 1, "status": "Bogus", "errorCode": "NoError"},
        ],
        False,
    )
    yield "", [2, "s", "MeterValues", {"connectorId": True, "meterValue": []}], False
    yield "", [2, "s", "MeterValues", {"connectorId": 1, "meterValue": []}], False
    yield "", [2, "x", "NoSuchAction", {}], False
    yield "", [4, "id", "InternalError", 'quoted "text"', {"trace": [1, True]}], True
    for limit in (0.1, 21.4, 2.01, 1e-2, 1e2):
        profile = {
            "chargingProfileId": 1,
            "stackLevel": 0,
            "chargingProfilePurpose": "TxProfile",
            "chargingProfileKind": "Absolute",
            "chargingSchedule": {
                "chargingRateUnit": "W",
                "chargingSchedulePeriod": [{"startPeriod": 0, "limit": limit}],
            },
        }
        yield (
            "",
            [
                2,
                "x",
                "SetChargingProfile",
                {"connectorId": 1, "csChargingProfiles": profile},
            ],
            limit in (0.1, 21.4, 1e2),
        )


class Wire:
    async def send(self, raw):
        self.responses.append(raw)


async def session():
    frames = list(map(json.loads, Path("frames.jsonl").read_text().splitlines()))
    frames.extend(
        [
            [2, "a", "Authorize", {"idTag": "TEST"}],
            [2, "d", "DiagnosticsStatusNotification", {"status": "Idle"}],
            [2, "f", "FirmwareStatusNotification", {"status": "Idle"}],
            [2, "v", "DataTransfer", {"vendorId": "TEST"}],
        ]
    )
    frames.insert(4, frames[3])
    invalid = [[2, "bad", "Authorize", {}], [2, "unknown", "NoSuchAction", {}]]
    wire = Wire()
    wire.responses = []
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch("ocpp_csms.session.handlers.utc_now_iso", return_value=NOW),
    ):
        cp = ChargePointSession("TEST", wire, TransactionArchive(tmp), EventStore(tmp))
        assert {f[2] for f in frames} == set(cp.route_map)
        for frame in frames + invalid:
            await cp.route_message(json.dumps(frame))
        assert len(wire.responses) == len(frames) + len(invalid)
        replies = list(map(json.loads, wire.responses))
        assert replies[3][2]["transactionId"] == replies[4][2]["transactionId"] == 1
        pairs = []
        for i, (f, r) in enumerate(zip(frames + invalid, replies, strict=True)):
            ok = i < len(frames)
            assert r[0] == (3 if ok else 4) and r[1] == f[1], (f, r)
            pairs.extend([("", f, ok), (f[2] if ok else "", r, True)])
        return pairs


def main():
    if not __debug__:
        raise RuntimeError("validation requires Python assertions")
    logging.disable(logging.CRITICAL)
    groups = defaultdict(list)
    trace = asyncio.run(session())
    assert trace == asyncio.run(session())
    for context, frame, expected in [*cases(), *trace]:
        raw = json.dumps(frame, ensure_ascii=False, separators=(",", ":"))
        assert reference(raw, context) == expected, (context, raw, expected)
        groups[context].append((raw, expected))
    # Extra envelope restrictions that the permissive Python unpacker can miss.
    malformed = {
        "[2,": "json",
        "[]": "envelope",
        "{}": "envelope",
        '[1,"x",{}]': "envelope",
        '[3,"x",{}]': "missing_action",
        '[4,"x","InternalError","bad"]': "envelope",
        '[2,2,"Heartbeat",{}]': "envelope",
        '[2,"x","Heartbeat",{},0]': "envelope",
        '[2,"x","Authorize",{"idTag":"a","idTag":"b"}]': "payload",
        json.dumps([2, "x" * 37, "Heartbeat", {}]): "envelope",
        " " * 262145: "oversize",
    }
    malformed['[4,"x","Bogus","bad",{}]'] = "error_code"
    # Track the exact places where Python accepts a noncanonical envelope.
    permissive = []
    for raw, expected in malformed.items():
        if expected in ("oversize", "missing_action"):
            continue
        if reference(raw, ""):
            permissive.append(raw)
    assert permissive == [list(malformed)[i] for i in (5, 6, 8, 9, 11)]
    groups[""].extend((raw, False) for raw in malformed)
    counts = Counter()
    digest = hashlib.sha256()
    for context, batch in sorted(groups.items()):
        data = "".join(raw + "\n" for raw, _ in batch).encode()
        cmd = [sys.argv[1]] + ([context] if context else [])

        def run(cmd=cmd, data=data):
            return subprocess.check_output(cmd, input=data, timeout=20)

        output = run()
        assert output == run()
        digest.update(context.encode() + b"\0" + data + b"\0" + output)
        for (raw, ok), line in zip(batch, output.decode().splitlines(), strict=True):
            if ok:
                assert line.startswith("[") and json.dumps(
                    json.loads(line), sort_keys=True
                ) == json.dumps(json.loads(raw), sort_keys=True), (
                    raw[:300],
                    line[:300],
                )
                counts["accepted"] += 1
            else:
                assert line == malformed.get(
                    raw, "unknown_action" if "NoSuchAction" in raw else "payload"
                ), (raw[:300], line[:300])
                counts[line] += 1
    report = {
        "schemas": len(FILES),
        "session_pairs": len(trace) // 2,
        "frames": sum(counts.values()),
        "outcomes": counts,
        "strict_cases": len(malformed),
        "python_permissive": permissive,
        "sha256": digest.hexdigest(),
    }
    print(json.dumps(report, sort_keys=True))
    Path("differential.json").write_text(
        json.dumps(report, sort_keys=True, indent=2) + "\n"
    )


if __name__ == "__main__":
    main()
