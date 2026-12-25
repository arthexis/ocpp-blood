# ocpp-blood

Experimental OCPP 1.6J research for [epic #1](https://github.com/arthexis/ocpp-blood/issues/1).
P0 is an offline JSON replay program and a separate Python evidence benchmark.
It opens no listeners and has no deployment path.

## Reproduce

On Linux x86-64 or ARM64 with Bash, curl, GNU tar/coreutils, Clang 18,
binutils and Python 3.12, run `bash ci.sh` from this directory.
The script downloads checksum-pinned Blood 0.0.22 and ocpp-csms source,
builds twice in independent directories, requires identical ELF bytes and
checks the native architecture. The two hosted Ubuntu 24.04 jobs record
toolchain versions and upload replay, results.json, versions.txt and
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
