"""Exercise the native server on ephemeral loopback sockets only."""

import asyncio
import json
import logging
import sys
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import websockets
from websockets.exceptions import ConnectionClosed, InvalidStatusCode
from websockets.frames import OP_CONT, OP_TEXT, Frame

from differential import reference, session

BOOT, HEART, STATUS = [
    json.loads(line) for line in Path("frames.jsonl").read_text().splitlines()[:3]
]


@asynccontextmanager
async def server(*flags):
    p = await asyncio.create_subprocess_exec(
        sys.argv[1], *flags, stdout=asyncio.subprocess.PIPE
    )
    try:
        banner = (await p.stdout.readline()).decode().split()
        assert banner[0] == "port"
        yield f"ws://127.0.0.1:{int(banner[1])}", p.stdout
        assert p.returncode is None
    finally:
        if p.returncode is None:
            p.terminate()
        await p.wait()


def connect(url, protocols=("ocpp1.6",)):
    return websockets.connect(
        url, subprotocols=list(protocols), open_timeout=3, close_timeout=1
    )


async def expect_event(pipe, suffix):
    async with asyncio.timeout(6):
        while data := await pipe.readline():
            if data.decode().strip().endswith(" " + suffix):
                return
    raise AssertionError(suffix)


async def receive(ws):
    return json.loads(await asyncio.wait_for(ws.recv(), 3))


async def exchange(ws, request):
    await ws.send(json.dumps(request))
    response = await receive(ws)
    assert response[1] == request[1]
    return response


async def parity(url, events):
    # Run the unmodified pinned handlers with a fresh DB and compare each reply.
    logging.disable(logging.CRITICAL)
    try:
        trace = await session()
    finally:
        logging.disable(logging.NOTSET)
    async with connect(url + "/LAB", ("ocpp2.0.1", "ocpp1.6")) as ws:
        assert ws.subprotocol == "ocpp1.6"
        for index, frame in enumerate([BOOT, HEART, STATUS]):
            response = await exchange(ws, frame)
            expected = trace[2 * index + 1][1]
            assert reference(json.dumps(response), frame[2])
            if "currentTime" in expected[2]:
                now = datetime.fromisoformat(response[2]["currentTime"])
                assert now.utcoffset().total_seconds() == 0
                assert abs((datetime.now(UTC) - now).total_seconds()) < 10
                response[2]["currentTime"] = expected[2]["currentTime"]
            assert response == expected, (response, expected)
        await expect_event(events, "LAB status 1 Available NoError")
        fault = [
            2,
            "station",
            "StatusNotification",
            {"connectorId": 0, "status": "Faulted", "errorCode": "ReaderFailure"},
        ]
        assert await exchange(ws, fault) == [3, "station", {}]
        await expect_event(events, "LAB status 0 Faulted ReaderFailure")
        for action, payload, code in [
            ("StatusNotification", {}, "FormationViolation"),
            (
                "StatusNotification",
                {**STATUS[3], "connectorId": -1},
                "PropertyConstraintViolation",
            ),
            ("BootNotification", {"chargePointVendor": True}, "FormationViolation"),
            ("Heartbeat", {"extra": 1}, "FormationViolation"),
            ("Authorize", {"idTag": "TEST"}, "NotImplemented"),
            ("Unknown", {}, "NotSupported"),
        ]:
            assert (await exchange(ws, [2, "a", action, payload]))[:3] == [4, "a", code]
        await ws.send("[2,")
        await expect_event(events, "LAB invalid")
        # A quoted Unicode ID must survive a fragmented CALL unaltered.
        uid = 'A"\n☃'
        raw = json.dumps([2, uid, "Heartbeat", {}], ensure_ascii=False)
        await ws.send([raw[:7], raw[7:]])
        assert (await receive(ws))[:2] == [3, uid]
        pong = await ws.ping(b"alive")
        await asyncio.wait_for(pong, 2)
        # No implicit probes. The next response belongs to this request.
        assert (await exchange(ws, HEART))[:2] == [3, HEART[1]]


async def transport(url):
    for path, protocols in [
        ("/", ("ocpp1.6",)),
        ("/LAB", ()),
        ("/LAB", ("ocpp2.0.1",)),
        ("/a/b", ("ocpp1.6",)),
    ]:
        try:
            async with connect(url + path, protocols):
                raise AssertionError("invalid negotiation succeeded")
        except InvalidStatusCode as exc:
            assert exc.status_code == 400

    for expected in (1003, 1009, 1002, 1007):
        async with connect(url + "/LAB") as ws:
            try:
                if expected == 1002:
                    # Client frames must be masked.
                    ws.transport.write(bytes([0x81, 2]) + b"{}")
                elif expected == 1009:
                    # Synchronize at the exact message limit. One continuation
                    # byte must trigger 1009 without racing an unfinished send.
                    ws.transport.write(
                        Frame(OP_TEXT, b"a" * 262144, fin=False).serialize(mask=True)
                    )
                    await asyncio.wait_for(await ws.ping(), 2)
                    ws.transport.write(Frame(OP_CONT, b"x").serialize(mask=True))
                elif expected == 1007:
                    ws.transport.write(
                        Frame(OP_TEXT, bytes([255])).serialize(mask=True)
                    )
                else:
                    await ws.send(b"bytes")
                await asyncio.wait_for(ws.recv(), 3)
                raise AssertionError("invalid frame accepted")
            except ConnectionClosed as exc:
                assert exc.code == expected, exc


async def probe(ws):
    assert (await exchange(ws, BOOT))[0] == 3
    first, second = await receive(ws), await receive(ws)
    assert [first[2], second[2]] == ["GetConfiguration", "GetLocalListVersion"]
    assert first[1] != second[1]
    assert all(reference(json.dumps(f), "") for f in [first, second])
    return first[1], second[1]


async def correlation(url, events):
    async with connect(url + "/A") as a, connect(url + "/B") as b:
        x, y = await probe(a)
        other, _ = await probe(b)
        assert other != x
        await b.send(json.dumps([3, x, {}]))
        await expect_event(events, "B unmatched")
        # Invalid reply cannot consume a pending entry. CALL IDs are directional.
        await a.send(json.dumps([3, y, {}]))
        await expect_event(events, "A bad_reply")
        assert (await exchange(a, [2, y, "Heartbeat", {}]))[:2] == [3, y]
        await a.send(json.dumps([3, y, {"listVersion": 2}]))
        await expect_event(events, "A result " + y)
        await a.send(json.dumps([4, x, "NotSupported", "", {}]))
        await expect_event(events, "A error " + x)
        await a.send(json.dumps([3, x, {}]))
        await expect_event(events, "A unmatched")
        await expect_event(events, "B timeout " + other)
        await b.send(json.dumps([3, other, {}]))
        await expect_event(events, "B unmatched")
    async with connect(url + "/C") as old:
        stale, _ = await probe(old)
    async with connect(url + "/C") as fresh:
        await fresh.send(json.dumps([3, stale, {}]))
        await expect_event(events, "C unmatched")
        assert (await exchange(fresh, HEART))[0] == 3


async def main():
    async with asyncio.timeout(40):
        async with server() as (url, events):
            await transport(url)
            await parity(url, events)
        async with server("--probe") as (url, events):
            await correlation(url, events)
    print("PASS loopback WebSocket, CSMS parity, correlation, timeout and reconnect")


if __name__ == "__main__":
    asyncio.run(main())
