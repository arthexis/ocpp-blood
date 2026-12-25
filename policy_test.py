"""Exercise the local controller through pipes and synthetic loopback sessions."""

import asyncio
import copy
import json
import sys
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

from ocpp_csms.profile_templates import build_profile
from ocpp_csms.rfid.authorization import load_rfid_authorization

from differential import reference
from ledger_test import START, change, snapshot
from server_test import BOOT, HEART, connect, exchange, receive, server

ENABLED = (
    '\ufeff# lab only\r\nname,rfid,enabled\r\n"Test, One",001,Yes\r\nTwo,002,0\r\n'
)


async def rfid(root):
    db = root / "auth.db"
    policy = root / "rfid.csv"
    async with server("--db", str(db)) as (url, _), connect(url + "/LAB") as ws:
        for contents in (
            None,
            ENABLED,
            "",
            "001,one,true\n002,two,false",
            "001\n001",
            "001,test,maybe",
            "rfid,extra\n001,x",
            ENABLED,
        ):
            if contents is not None:
                policy.write_text(contents)
            for tag in (" 001 ", "002", "003"):
                oracle = load_rfid_authorization(root).status(tag)
                msg = [2, "id", "Authorize", {"idTag": tag}]
                assert await exchange(ws, msg) == [
                    3,
                    "id",
                    {"idTagInfo": {"status": oracle}},
                ], (contents, tag, oracle)
        for tag, status in (
            ("002", "Blocked"),
            ("003", "Invalid"),
            ("001", "Accepted"),
        ):
            reply = await exchange(ws, change(START, idTag=tag))
            assert reply[2] == {
                "transactionId": int(status == "Accepted"),
                "idTagInfo": {"status": status},
            }
        policy.unlink()
        assert (await exchange(ws, change(START, idTag="001")))[2]["transactionId"] == 0
        rows, events = snapshot(db)
        assert len(rows) == 1 and [event[-1] for event in events] == [0, 0, 1, 0]
    async with server("--rfid", str(policy)) as (url, _), connect(url + "/LAB") as ws:
        for data in (None, b"\xff", b'001,"unterminated', b"A" * 262145):
            if data is not None:
                policy.write_bytes(data)
            assert (await exchange(ws, [2, "a", "Authorize", {"idTag": "001"}]))[2][
                "idTagInfo"
            ]["status"] == "Blocked"


@asynccontextmanager
async def controlled(root):
    (root / "rfid.csv").write_text(ENABLED)
    p = await asyncio.create_subprocess_exec(
        sys.argv[1],
        "--control",
        "--db",
        str(root / "control.db"),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        port = int((await p.stdout.readline()).split()[1])
        yield p, f"ws://127.0.0.1:{port}"
    finally:
        if p.returncode is None:
            p.terminate()
        await p.wait()


async def line(p):
    raw = await asyncio.wait_for(p.stdout.readline(), 4)
    assert raw and b"001" not in raw and b"002" not in raw, raw
    return raw.decode().strip()


async def send(p, action, payload, number=1):
    p.stdin.write(f"{number} {action} {json.dumps(payload)}\n".encode())
    await p.stdin.drain()
    return await line(p)


async def command(p, ws, action, payload):
    notice = await send(p, action, payload)
    assert notice.startswith("1 LAB sent "), notice
    request = await receive(ws)
    assert request == [2, notice.split()[3], action, payload], request
    assert reference(json.dumps(request), "")
    return request[1]


async def finish(p, ws, uid, payload):
    await ws.send(json.dumps([3, uid, payload]))
    event = await line(p)
    assert event.startswith(f"1 LAB result {uid} "), event
    return event.split(" ", 4)[4]


async def commands(root):
    connector, template = build_profile("max-power", watts=60000)
    profile = {"connectorId": connector, "csChargingProfiles": template}
    feature = {"key": ["SupportedFeatureProfiles"]}
    smart = {
        "configurationKey": [
            {
                "key": "SupportedFeatureProfiles",
                "readonly": True,
                "value": "Core, SmartCharging",
            }
        ]
    }
    db = root / "control.db"
    async with controlled(root) as (p, url), connect(url + "/LAB") as ws:
        assert (await line(p)) == "1 LAB connected"
        assert (await send(p, "Reset", {"type": "Soft"})).endswith("refused not_ready")
        assert (await exchange(ws, BOOT))[0] == 3
        assert (await line(p)) == "1 LAB boot"
        assert (
            await send(p, "Reset", {"type": "Soft"}, 99)
        ) == "control refused target"
        assert (await send(p, "SetChargingProfile", profile)).endswith(
            "smart_unconfirmed"
        )
        uid = await command(p, ws, "GetConfiguration", feature)
        assert await finish(p, ws, uid, {"configurationKey": []}) == "unsupported"
        assert (await send(p, "ClearChargingProfile", {"id": 1})).endswith(
            "smart_unconfirmed"
        )
        uid = await command(p, ws, "GetConfiguration", feature)
        assert await finish(p, ws, uid, smart) == "smart"
        invalid = copy.deepcopy(profile)
        periods = invalid["csChargingProfiles"]["chargingSchedule"][
            "chargingSchedulePeriod"
        ]
        negative = copy.deepcopy(profile)
        negative["csChargingProfiles"]["chargingSchedule"]["minChargingRate"] = -1
        periods.append({"startPeriod": 0, "limit": 123})
        for action, payload in [
            ("SetChargingProfile", invalid),
            ("SetChargingProfile", negative),
            ("SetChargingProfile", {**profile, "connectorId": 1}),
            ("ClearChargingProfile", {}),
            ("GetCompositeSchedule", {"connectorId": 0, "duration": 0}),
            ("RemoteStartTransaction", {"idTag": "002"}),
            ("RemoteStartTransaction", {"idTag": "unknown"}),
            ("RemoteStartTransaction", {"idTag": "001", "chargingProfile": template}),
            ("RemoteStopTransaction", {"transactionId": 0}),
            ("UnlockConnector", {"connectorId": 0}),
            ("Reset", {"type": "Bogus"}),
            ("Heartbeat", {}),
        ]:
            assert (await send(p, action, payload)).endswith("refused invalid"), action
        uid = await command(p, ws, "SetChargingProfile", profile)
        assert (await send(p, "Reset", {"type": "Soft"})).endswith("refused busy")
        await ws.send(json.dumps([3, uid, {"status": "bogus"}]))
        assert (await line(p)).endswith("bad_reply")
        assert json.loads(await finish(p, ws, uid, {"status": "Rejected"})) == {
            "status": "Rejected"
        }
        for action, payload in [
            ("SetChargingProfile", profile),
            (
                "GetCompositeSchedule",
                {"connectorId": 0, "duration": 86400, "chargingRateUnit": "W"},
            ),
            ("ClearChargingProfile", {"id": 1}),
            ("RemoteStartTransaction", {"idTag": "001", "connectorId": 1}),
            ("RemoteStopTransaction", {"transactionId": 55}),
            ("ChangeAvailability", {"connectorId": 1, "type": "Operative"}),
            ("Reset", {"type": "Soft"}),
            ("TriggerMessage", {"requestedMessage": "Heartbeat"}),
            ("UnlockConnector", {"connectorId": 1}),
            ("GetLocalListVersion", {}),
            ("ClearCache", {}),
        ]:
            uid = await command(p, ws, action, payload)
            result = {"status": "Accepted"}
            if action == "GetCompositeSchedule":
                result.update(
                    connectorId=0,
                    chargingSchedule={
                        **template["chargingSchedule"],
                        "chargingSchedulePeriod": [
                            {"startPeriod": i * 60, "limit": 60000} for i in range(100)
                        ],
                    },
                )
            if action == "GetLocalListVersion":
                result = {"listVersion": 4}
            if action == "UnlockConnector":
                result = {"status": "Unlocked"}
            assert json.loads(await finish(p, ws, uid, result)) == result
            assert snapshot(db) == ([], [])
        uid = await command(p, ws, "RemoteStopTransaction", {"transactionId": 55})
        await ws.send(json.dumps([4, uid, "InternalError", "private", {}]))
        assert (await line(p)) == f"1 LAB error {uid} InternalError"
        uid = await command(p, ws, "Reset", {"type": "Soft"})
        assert (await line(p)) == f"1 LAB timeout {uid}"
        await ws.send(json.dumps([3, uid, {"status": "Accepted"}]))
        assert (await line(p)).endswith("unmatched")
        assert (await exchange(ws, BOOT))[0] == 3
        assert (await line(p)).endswith("boot")
        assert (await send(p, "SetChargingProfile", profile)).endswith(
            "smart_unconfirmed"
        )
        assert (await exchange(ws, HEART))[0] == 3


async def main():
    if not __debug__:
        raise RuntimeError("tests require assertions")
    with tempfile.TemporaryDirectory() as tmp:
        async with asyncio.timeout(35):
            await rfid(Path(tmp))
            await commands(Path(tmp))
    print(
        "PASS RFID policy, denied start evidence, Smart Charging and operator commands"
    )


if __name__ == "__main__":
    asyncio.run(main())
