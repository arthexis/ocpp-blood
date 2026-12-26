"""Exercise the real opt-in classic publisher and native credential check."""
import asyncio
import time
import math
import json
import logging
import os
import subprocess
import sys
import tempfile
from pathlib import Path


import websockets
from ocpp_csms import shadow
from ocpp_csms.evidence.store import EventStore
from ocpp_csms.server import CSMSServer
from ocpp_csms.transactions.archive import TransactionArchive
from server_test import BOOT, connect, exchange




def summary(values):
    values.sort()
    return [len(values), *(round(values[math.ceil(q*len(values))-1]*1000, 3)
                           for q in (.5, .95, 1))]


async def trial(root, mode):
    if mode != "off":
        os.environ["OCPP_SHADOW_STATION"] = "LAB"
    policy = root / "rfid.csv"
    policy.write_text("TEST,example,true\n")
    policy.chmod(0o600)
    server = CSMSServer("127.0.0.1", 0, TransactionArchive(root), EventStore(root))
    records = []

    class Receipt(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    shadow.LOG.setLevel(logging.INFO)
    shadow.LOG.addHandler(Receipt())
    latency, lag = [], []
    clock = time.monotonic

    async def sample():
        while True:
            start = clock()
            await asyncio.sleep(.002)
            lag.append(max(0, clock()-start-.002))

    async with websockets.serve(server.accept, "127.0.0.1", 0,
                                subprotocols=["ocpp1.6"]) as listener:
        url = f"ws://127.0.0.1:{listener.sockets[0].getsockname()[1]}"
        async with connect(url+"/OTHER") as ws:
            assert (await exchange(ws, BOOT))[0] == 3
        if mode in ("on", "full", "lost"):
            assert Path(shadow.FIFO).is_fifo()
        async with connect(url+"/LAB") as ws:
            assert (await exchange(ws, BOOT))[0] == 3
            if mode in ("full", "lost"):
                subprocess.run(["sudo", "kill", "-STOP" if mode=="full" else "-KILL",
                                sys.argv[2]], check=True)
            reply = await exchange(ws, [2,"auth","Authorize",{"idTag":"TEST"}])
            assert reply[2]["idTagInfo"]["status"] == "Accepted"
            task = asyncio.create_task(sample())
            for i in range(800 if mode == "full" else 160):
                await asyncio.sleep(.005 if mode in ("off","on") else 0)
                start = clock()
                assert (await exchange(ws,[2,str(i),"Heartbeat",{}]))[0] == 3
                latency.append(clock()-start)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    print("WINDOW", mode, summary(latency), summary(lag) if lag else [], records, flush=True)
    if mode == "on":
        assert records == ["Shadow producer complete=True pairs=162"]
    elif mode in ("full","lost"):
        assert len(records)==1 and "complete=False" in records[0]
    elif mode == "absent":
        assert any("unavailable" in m for m in records)
    else:
        assert not records


if __name__ == "__main__":
    assert not os.getenv("OCPP_SHADOW_STATION")
    with tempfile.TemporaryDirectory() as directory:
        asyncio.run(asyncio.wait_for(trial(Path(directory), sys.argv[1]), 35))
