# ocpp-blood

Experimental OCPP 1.6J research for [epic #1](https://github.com/arthexis/ocpp-blood/issues/1).
P0 is an offline JSON replay program and a separate Python evidence benchmark.
P2 adds a separate loopback-only test server. There is no deployment path.

## Reproduce

On Linux x86-64 or ARM64 with Bash, curl, GNU tar/coreutils, Clang 18,
G++ with C++20 support, Boost 1.83 headers, SQLite 3.38+ development files with JSON, binutils and CPython 3.12 with venv, run `bash ci.sh` from this directory.
The script downloads checksum-pinned Blood 0.0.22 and ocpp-csms source,
builds twice in independent directories, requires identical ELF bytes and
checks the native architecture. The two hosted Ubuntu 24.04 jobs record
toolchain versions and upload all three binaries, OCPP-LICENSE, differential.json, results.json, versions.txt and
SHA256SUMS for seven days. Verify with `sha256sum -c SHA256SUMS`.
Hosted runner updates can change the linker, libc and Python. The equality
check covers repeat builds on the same runner. Timing is never a CI gate.

## Read the results

* Feed six synthetic OCPP CALLs or 1,000 copies of that sequence to fresh
  processes. Compare parsed output with the full ordered input. Both programs
  must reject truncated JSON. Seven alternating trials after warmup measure
  spawn through exit, including pipes and serialization. Medians are in ns.
  Python uses the same standard JSON module as the reference evidence layer.
* Separately import the pinned ocpp-csms EventStore, retry StartTransaction
  after reopening, then measure 50 individual MeterValues commits after one
  warmup. Keep the store's own durability settings. Check the persisted count
  and database integrity before discarding the temporary database.
* These numbers cannot predict service startup, idle RSS, SD performance or
  full OCPP throughput. Blood has no persistence path yet. P1 adds validation
  and differential protocol replay. See the epic for subsequent gates.

## P1 · Offline OCPP 1.6J codec

Run `bash ci.sh` first. The schema generator takes the 78 request and response
schemas from the checksum-locked ocpp 0.26.0 wheel, checks their aggregate
digest, resolves local references and emits a Blood table in the temporary
build directory. Keep OCPP-LICENSE with the codec. The standalone binary
uses no Python or network services.

```sh
./ocpp-codec < frames.jsonl
printf '%s\n' '[3,"02",{"currentTime":"2026-01-01T00:00:00Z"}]' | ./ocpp-codec Heartbeat
printf '%s\n' '[2,"01","Heartbeat",{"unexpected":1}]' | ./ocpp-codec
```

Supply one UTF-8 JSON frame per line. CALLRESULT lacks an action on the wire,
so pass the original action as the only argument for a batch of replies.
The codec re-encodes accepted CALL, CALLRESULT and CALLERROR frames. Invalid
lines produce a diagnostic token and replay continues. Tokens are local
diagnostics, never wire responses. The batch is read into memory before the
256 KiB per-line check. Use bounded offline fixtures only.

Validation covers envelope arity, string IDs up to 36 Unicode code points,
CALLERROR codes and details, required and allowed fields, types, enum values,
lengths, array minima, nested items and decimal charging limits. Date-time and
URI formats follow the reference Draft4Validator with no format checker.
Schema validity says nothing about which direction a charger may send an action.

### Differential gate

`differential.py` uses the same pinned source as P0 and dependency versions
from its CI. It compares the Blood output with Python unpack/validate_payload,
then checks a complete synthetic session against ChargePointSession.route_message
using a memory transport, fixed response clock and fresh temporary storage.
All ten registered inbound actions, a duplicate start, an invalid payload and
an unknown action are replayed. The Python service generates the replies.
Blood validates both sides. Session behavior and request correlation are P2 work.

Both passes must agree byte for byte. The checked-in expected.json pins the
ordered input/output digest, counts and the five explicitly stricter decisions:
missing CALLERROR details, non-string or overlong IDs, duplicate schema fields
and unknown error codes. Review the individual cases before changing that file.
These fixtures exercise every schema, without claiming exhaustive conformance.

## P2 · Native loopback session lab

After `bash ci.sh`, run `./ocpp-server`. The first stdout line reports the
ephemeral port. Connect a test client to `ws://127.0.0.1:PORT/LAB` offering
the exact `ocpp1.6` subprotocol. Use a single 1–100 character station ID
(ASCII letters, digits, hyphen, underscore or dot). The native executable
has no Python runtime dependency. It has no authentication, TLS listener,
default database or remote bind option. Keep stdout drained during tests.

The C++20 adapter uses Boost.Beast for the HTTP upgrade, WebSocket accept
key, masking, continuation frames, UTF-8 checks, ping/pong and close.
This avoids using Blood's pre-alpha cryptography for the handshake. TLS
termination remains external and out of scope for this local lab. The adapter
admits up to eight simultaneous connections, limits headers to 8 KiB and
reassembled text to 256 KiB, and sets a five-second upgrade deadline and
30-second receive idle timeout. Binary data closes with 1003.

The statically linked Blood module shares the P1 validator. It returns
BootNotification (Accepted, 60 seconds and UTC), Heartbeat (UTC), and
StatusNotification (empty acknowledgement). Status observations appear on
stdout with the connection number, station, connector, status and error code.
They are ephemeral. Acknowledgement does not prove physical execution.
Unknown actions receive NotSupported and unimplemented valid requests
receive NotImplemented. Malformed calls with a usable ID receive a bounded
error. Uncorrelatable input produces a local diagnostic. Invalid payloads
use FormationViolation. Python can report more specific error subtypes.

### Exercise correlation

By default the server only answers inbound messages. With `--probe`, the
first accepted boot on each connection triggers two read-only requests,
GetConfiguration and GetLocalListVersion. This deliberately creates two
outstanding IDs to exercise reversed replies in the lab. Pending IDs are
connection-scoped and independent of inbound CALL IDs. Blood checks each
CALLRESULT against its original action and checks CALLERROR shape before
the adapter consumes an entry. Invalid replies leave the request pending.
The pair expires after three seconds. Duplicate, late and foreign replies
produce no wire response. Disconnect discards the connection's state.

`server_test.py` drives both modes over real loopback sockets and compares
the three successful handlers with pinned Python session replies, allowing
for the live UTC clock. CI rebuilds the server twice per architecture and
checks byte equality before running these tests. This phase does not test
field hardware, load capacity, production safety or transaction durability.

## P3 · Transaction lab

Give the native server an absolute path to a **dedicated lab database**.
Use synthetic IDs and samples. The ledger stores original inbound frames,
including RFID identifiers, in clear text. No database is selected by default.

```sh
lab=$(mktemp -d)
./ocpp-server --db "$lab/transactions.sqlite3"
```

Reconnect to the new ephemeral port after restarting with the same path.
Only StartTransaction, MeterValues and StopTransaction use this ledger.
Without a ledger these calls return InternalError. The lab follows the
permissive reference configuration with no RFID allowlist. P4 owns policy.
Boot, heartbeat and status behavior stays as described above.

* Blood validates the CALL and generates a stable identity from the five
  start fields in fixed order. The key includes the station in SQLite.
  Changing the CALL ID or JSON member order keeps the same transaction ID.
  Every arrival still produces its own event.
* A narrow native binding uses system libsqlite3 with WAL, synchronous FULL
  and BEGIN IMMEDIATE. The projection and evidence are committed together
  before Blood constructs a successful reply. The server performs writes on
  its single event loop with a 250 ms SQLite busy timeout. Lock contention
  and storage latency can delay other clients.
* Orphan meter and stop frames remain evidence without allocating or reserving
  IDs. A matching charger can close its open transaction after restart.
  Repeated stops retain the first closing values. Disconnect never implies stop.
* Schema version 1 is private to this experiment. Opening a foreign schema,
  unsupported version or symlink fails. Never point it at a Python deployment.
  Reports cursor compatibility is P5 work.

`ledger_test.py` compares committed transaction fields, inbound event IDs
and wire replies with the pinned Python session. The native ledger keeps the
raw incoming frames. Python's separate outbound diagnostic rows are excluded
from the ledger comparison. Two server processes also race identical starts
and distinct starts. A separate CI-only binary exits immediately before or
after COMMIT for each action. Recovery must preserve all committed evidence,
roll back incomplete writes and handle a lost acknowledgement. These are
process-crash tests and do not simulate physical power loss. Neither the
fault executable nor any lab database is uploaded.
