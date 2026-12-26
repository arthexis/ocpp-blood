"""Exercise the real opt-in classic publisher and native credential check."""
import asyncio
import hashlib
import json
import logging
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import websockets
from ocpp_csms import shadow
from ocpp_csms.evidence.store import EventStore
from ocpp_csms.server import CSMSServer
from ocpp_csms.transactions.archive import TransactionArchive
from server_test import BOOT, connect, exchange
from ledger_test import START, METER, STOP, change


async def check(root):
    policy = root / "rfid.csv"
    policy.write_text("rfid,name,enabled\nTEST,Test,true\nDENY,Other,false\n")
    read, write = os.pipe()
    os.set_blocking(write, False)
    server = CSMSServer("127.0.0.1", 0, TransactionArchive(root), EventStore(root))
    with patch.dict(os.environ, OCPP_SHADOW_STATION="LAB"), patch.object(
            shadow, "_open", return_value=write) as opened:
        async with websockets.serve(server.accept, "127.0.0.1", 0,
                                    subprotocols=["ocpp1.6"]) as listener:
            url = f"ws://127.0.0.1:{listener.sockets[0].getsockname()[1]}"
            async with connect(url+"/OTHER") as ws:
                assert (await exchange(ws, BOOT))[0] == 3
                opened.assert_not_called()
            async with connect(url+"/LAB") as ws:
                assert (await exchange(ws, BOOT))[0] == 3
                for tag, status in [("TEST","Accepted"), ("DENY","Blocked"), ("X","Invalid")]:
                    reply = await exchange(ws, [2,tag,"Authorize",{"idTag":tag}])
                    assert reply[2]["idTagInfo"]["status"] == status
                assert (await exchange(ws, change(START,idTag="DENY")))[2]["transactionId"] == 0
                for frame in (START,METER,STOP):
                    assert (await exchange(ws,frame))[0] == 3
            opened.assert_called_once()
    os.set_blocking(read,False)
    data = os.read(read,65536)
    os.close(read)
    assert data.endswith(b"END 8\n")
    def replay(payload, expected):
        result = subprocess.run([sys.argv[1],"--paired",policy],input=payload,
                                capture_output=True,timeout=8)
        assert result.returncode == expected, (result.stdout,result.stderr)
        if not expected:
            assert json.loads(result.stdout)["matched"] == 8
        else:
            assert not result.stdout
    replay(data,0)
    replay(data.split(b"\n",1)[1],2)
    policy.write_text("TEST,Changed,false\n")
    replay(data,2)
    policy.write_text("TEST,x,invalid\n")
    replay(b"RFID "+hashlib.sha256(policy.read_bytes()).hexdigest().encode()+b"\n"+
           data.split(b"\n",1)[1],2)
    policy.unlink()
    replay(data,2)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError
    logging.getLogger("websockets.server").setLevel(logging.CRITICAL)
    with tempfile.TemporaryDirectory() as directory:
        asyncio.run(asyncio.wait_for(check(Path(directory)), 25))
    print("PASS classic publisher, charger selection, matched RFID and policy rejection")
