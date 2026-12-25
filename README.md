# ocpp-blood

Experimental OCPP 1.6J research for [epic #1](https://github.com/arthexis/ocpp-blood/issues/1).
P0 is an offline JSON replay program and a separate Python evidence benchmark.
It opens no listeners and has no deployment path.

## Reproduce

On Linux x86-64 or ARM64 with Bash, curl, GNU tar/coreutils, Clang 18,
binutils and CPython 3.12 with venv, run `bash ci.sh` from this directory.
The script downloads checksum-pinned Blood 0.0.22 and ocpp-csms source,
builds twice in independent directories, requires identical ELF bytes and
checks the native architecture. The two hosted Ubuntu 24.04 jobs record
toolchain versions and upload both binaries, OCPP-LICENSE, differential.json, results.json, versions.txt and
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
