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
Without a ledger these calls return InternalError. See P4 for the
RFID policy applied to incoming starts.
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

## P4 · Authorization and remote commands

Use synthetic tags and a simulated charger on loopback. For a mandatory
allowlist across restarts, pass an absolute path explicitly.

```sh
lab=$(mktemp -d)
printf 'rfid,name,enabled\n001,Example,true\n002,Disabled,false\n' > "$lab/rfid.csv"
./ocpp-server --db "$lab/lab.sqlite3" --rfid "$lab/rfid.csv" --control
```

Blood checks Authorize, StartTransaction and outgoing RemoteStartTransaction
against the current file on each decision. Enabled tags are Accepted,
disabled tags Blocked and unknown tags Invalid. A denied incoming start
records evidence with ID zero without allocating a transaction. The native
reader accepts regular UTF-8 CSV files up to 256 KiB. Duplicate tags,
malformed policy and unreadable explicit paths block authorization.
Without `--rfid`, the server looks for rfid.csv beside the ledger. Missing
policy is permissive until observed in that process, including when neither
path is configured. Removing an observed file blocks access until restored.

### Operator pipe

Only `--control` reads stdin. It cannot be combined with `--probe`.
Use a trusted local pipe and drain stdout continuously. Each line contains
the connection number from the boot event, action and compact JSON object
(64 KiB including newline). Wait for each result before sending the next.
For example, after `1 LAB boot`, request the feature list.

```text
1 GetConfiguration {"key":["SupportedFeatureProfiles"]}
```

Only a correlated `smart` result permits these three commands. The lab
requires confirmed SmartCharging support even when the reference permits
unknown capability. Reboot, reconnect or another configuration request
resets confirmation. Clear requires a selector.

```text
1 SetChargingProfile {"connectorId":0,"csChargingProfiles":{"chargingProfileId":1,"stackLevel":0,"chargingProfilePurpose":"ChargePointMaxProfile","chargingProfileKind":"Absolute","chargingSchedule":{"startSchedule":"2000-01-01T00:00:00Z","chargingRateUnit":"W","chargingSchedulePeriod":[{"startPeriod":0,"limit":60000}]}}}
1 GetCompositeSchedule {"connectorId":0,"duration":86400,"chargingRateUnit":"W"}
1 ClearChargingProfile {"id":1}
```

Also supported are RemoteStartTransaction (without embedded profile),
RemoteStopTransaction, UnlockConnector, ChangeAvailability, Reset,
ClearCache, TriggerMessage and GetLocalListVersion. Blood validates the
action and payload before transmission. Profile checks include purpose,
connector, recurrence, phase count and up to 256 ordered periods from zero.

One request per booted connection may be outstanding. The server reports
the command ID and result or error, expires it after three seconds and
never retries automatically. Acceptance does not change the transaction
ledger or establish charger state. Only inbound transaction events update
the ledger. Command results are ephemeral. No additional listener is opened.

CI runs `policy_test.py` against the pinned Python RFID loader, uses its
60 kW template and exercises the command pipe with a simulated charger.

## P5 · Isolated integration

Install or repair a lab copy using a trusted build digest from SHA256SUMS.
The destination must be an absolute, private directory owned by the caller.
Use a fresh runtime directory for each invocation.

```sh
lab=$(mktemp -d)
bash install.sh ./ocpp-server "$lab/bin" "$(awk '$2=="ocpp-server"{print $1}' SHA256SUMS)"
runtime=$(mktemp -d "$lab/run.XXXXXXXX")
"$lab/bin/ocpp-server" --db "$lab/events.db" --socket "$runtime/control.sock"
```

The installer verifies a staged file before atomic replacement, skips an
identical installation and never starts a service. To repair, repeat with
a known good build compatible with the current ledger. Server startup
upgrades v1 to v2 in a transaction, adding a random source ID while
preserving events and transaction numbers. Future versions are refused.
Keep independent ledgers for independent sources. Clones retain identity.

The optional Linux socket accepts one P4 command line per connection
from the same effective UID, with a two-second I/O deadline. Replies are
`sent cmd-N` or `refused REASON`. Drain stdout for final results. This
is a session-number lab protocol, separate from Python's JSON RPC.
Socket mode excludes stdin and probe mode. Existing paths are never
removed. Use a private directory (0700) and a new path after restart.

### Reports

```sh
"$lab/bin/ocpp-server" --export "$lab/events.db" 0 50 > page.json
```

Arguments are the database, exclusive event cursor and limit (1–100).
Pass cursor.next back only after Reports commits the page. The native
read-only command emits ocpp-csms/export/v1 from one SQLite snapshot.
CI exercises the pinned Reports warehouse importer, including repeated
pages and an empty tail. Compatibility is at the export boundary.
Never open a Python CSMS database with this server.

Scope is P3 inbound transaction events, their current transaction
projections and raw unphased import registers and power (Wh, kWh, W,
kW, JSON numeric strings). Per timestamp entry the maximum matching
reading per channel wins. Other telemetry, configuration and live
status are omitted. Raw frames and tag fields remain in the ledger.
Use synthetic data only. The installer manages one binary, with no
service registration, host provisioning or deployment.

## P6 · Simulation and endurance

Run from this directory with Linux, Python 3.12 and the pinned requirements.
Use a dedicated isolated machine with persistent local disk space.
No external endpoints, credentials or real charger data are needed.

```sh
# Separate approval and a dedicated disposable host required for a week.
# Run under a persistent terminal on the host, as a non-root lab account.
umask 077
mkdir -m700 /path/to/new-run
bash p6-lab.sh week /absolute/venv/bin/python /path/to/new-run/week.json \
  > /path/to/new-run/progress.log 2>&1
```

The harness first aborts a connection after an independently verified commit
without consuming its ACK, kills the process, retries after restart and checks
allocation and evidence. The timed test then runs one new server continuously
with four loopback chargers and one meter reading per station roughly every
five seconds. A missed reply, 15-second traffic gap, disconnect, unexpected
process exit or final integrity, projection or evidence count failure fails
the run. Progress records sample RSS, CPU, file descriptors and writes.
Use a fresh output name. Only a successful uninterrupted week counts.
CI runs a 65-second rehearsal and separate short CLI fault tests. Never
add runs. A week cannot run in Actions. Local ci.sh retains the 12 s smoke.

Use a spare, non-production Linux systemd host with cgroup v2, stable
power, suspend disabled, no charger access and a dedicated filesystem.
Use the reviewed checkout, pinned venv and its verified ocpp-server.
Record source, host, versions and SHA-256. Budget for about 484,000
meter rows plus indexes, WAL, SQLite temporary space and logs. Measure
growth on the target filesystem during rehearsal and allow headroom.
Check space and the minute progress log from outside the unit. Stop the
printed unit on low space, stalled traffic or memory pressure. The transient
unit has private loopback, one core quota, 1 GiB memory, 64 tasks, no
restart and a 169-hour hard limit including setup and verification.
Use an existing machine with no recurring allocation. A remote terminal
disconnect must not break the log pipes (use tmux). Keep host uptime
and systemd journal evidence. No unattended cloud provisioning.

The private sibling week.json.run retains each DB and SQLite sidecars.
After the process stops, archive the directory intact with logs and
hashes under owner-only access, including on failure. Terminal JSON is
hard-linked from receipt.json without replacement. Require passed,
requested_seconds=604800 and soak.endurance_168h=true, plus clean unit
exit and external review. SIGTERM attempts orderly failure publication.
Host loss, SIGKILL or full disk can leave an incomplete directory without
a receipt. Missing or failed receipts cannot count. Never resume or reuse.
CI seals synthetic ledgers with the existing window certificate for seven
days. Keep its private key separate. Weekly retention is host-local.

CI also passes `--compare` with the pinned CSMS source on PYTHONPATH.
Two trials per engine in ABBA order each use a new ledger, one charger,
10 warmup and 1,200 sequential MeterValues requests. The Python adapter
uses real ChargePointSession handlers and EventStore over WebSockets.
Compare response digests after removing boot time and the allocated
transaction ID. Check ownership and transaction counts separately.
Recover an acknowledged meter reading after a forced SIGKILL. Verify the
soak's per-station ordered meter payload digests against the sent stream.
The simulator is outside measured server processes. Each trial verifies
the final transaction and inbound evidence after process termination.

See simulation.json for readiness, warm RSS, one-second idle counters,
process CPU ticks per workload converted to microseconds per message,
Linux write accounting and round-trip percentiles. CPU resolution is
one scheduler tick and write counters include filesystem effects.
Python records additional evidence. These measurements describe the
tested paths on shared CI runners. They cannot establish equivalent
service cost, fleet capacity, field reliability or idle CPU targets.

## P6.1 · Side-by-side shadow windows

Classic remains the sole WebSocket endpoint, evidence writer and command
authority. A separate `ocpp-shadow` executable runs the Blood handlers
with a fresh in-memory SQLite ledger. It never opens the classic database,
a WebSocket or a control listener. Only aggregate counters go to stdout.
No installed CSMS, node, service or registry setting changes in this PR.

### Offline replay

Feed newline-delimited JSON arrays of sequence number (starting at one),
station, inbound CALL and classic response. For example:

```sh
echo '[1,"SIM",[2,"h","Heartbeat",{}],[3,"h",{"currentTime":"2026-12-25T12:00:00Z"}]]' | ./ocpp-shadow
```

Exit 0 means all supplied pairs matched. Exit 1 signals divergence,
unsupported actions or missing transaction context. Exit 2 invalidates
the window (including malformed input, sequence gaps and resource bounds).
Use synthetic fixtures. Captures may contain credentials and personal
information. Never commit or log raw frames. Offline `--rfid /absolute/path`
can use an isolated policy copy. Without one the shadow is permissive.
A match against permissive policy cannot establish RFID equivalence.

Compare JSON fields independently of key order. Normalize valid response
clocks on boot and heartbeat and map accepted transaction IDs per charger.
Start with a complete transaction. Missing starts are counted as unmapped.
Meter checks verify the stop register in the shadow projection. This does
not compare Reports calculations or prove a charger executed a command.

### Optional live adapter (uninstalled)

`shadow/tap.py` is a synthetic pipe fixture. The integration example in
`shadow_test.py` wraps a classic connection and routes inbound calls through
Mirror. Actual replies go to the charger before copying. The mirror is
best effort and uses nonblocking atomic pipe writes of at most 4096 bytes.
A failed write or oversized frame invalidates the window. The host must
continue normally if the reader is absent, call finish once at the end
and check both producer counters and consumer exit. Only successful
paired traffic is observed. No inference about unobserved traffic.
`--pipe` requires a final END record with the exact producer count.
Offline stdin accepts EOF. Both paths cap windows at 4096 pairs and 2 MiB.

`shadow/ocpp-blood-shadow.service` is a manual, one-shot Linux service
template with no enable target or restart. It expects an unprivileged
ocpp-shadow account and a dedicated ocpp-shadow-feed group shared with
the approved writer. The service creates a private one-writer FIFO and
unlinks the name on connection. It needs no production database access.
A 15-minute timeout, 5% CPU quota, 16 MiB memory high watermark, 32 MiB
hard cap, no swap and low scheduling priority bound the consumer. Live
mode requires a verified RFID credential. The limits do not cover classic-side
copy overhead. The unit and adapter are not installed by install.sh.

Before considering a production host, validate these controls on staging,
measure baseline and paired CPU, memory pressure, charger latency,
storage writes, missed traffic and Reports lag, and verify that disabling
the tap and stopping the shadow leaves classic unaffected. Stop on lost
evidence, pressure, lag, new errors or latency regression. Production
requires separate approval. Shadow windows do not count as the P6 soak.

CI also runs 4096 heartbeats and a separate 4096-pair start/meter/stop
window. For the latter it checks the process RSS high-water mark from
Linux /proc/self/status against 32 MiB. CPU time includes initialization.
The independent publisher microbenchmark drains the pipe between writes.
Neither test applies the systemd cgroup or measures production latency.

## P6.2 · Bookworm and classic integration

Use the decrypted ARM64 executable `ocpp-shadow-bookworm` for Debian 12. The
regular Ubuntu binary targets different system libraries. The workflow
generates the Blood static library twice on native ARM64 with the pinned
compiler, then compiles the adapter and links each pass in Debian 12.
It pins the container digest, compares the installed package inventory
with `shadow/bookworm-arm64.lock`, checks byte equality, runs a smoke
test in Bookworm, checks GLIBC, GLIBCXX and OpenSSL symbol requirements
and publishes package and ABI evidence in bookworm.txt. The build uses
Debian mirrors. If package versions change, review the lock and rebuild
both passes before accepting an update. Required runtime libraries include
libsqlite3-0, libstdc++6 and libssl3. The compiler and Python are CI tools.

Live input uses the optional publisher in arthexis/ocpp-csms#446.
The one selected connection writes a SHA-256 header for the exact bytes
of its validated rfid.csv. The shadow loads an independent systemd
credential from /etc/ocpp-blood-shadow/rfid.csv, verifies the digest
and parses that snapshot once. Never put real policy files in Git.
Absent, malformed or mismatched policy invalidates live capture. Classic
stops copying on policy identity changes. A missing allowlist cannot
enable implicit allow-all in live mode. The producer stops after ten
minutes, on disconnect or at its pair limit. Check both sides' outcomes.
The offline `--paired /absolute/path` mode exercises this same format.
The legacy fixture and `--pipe` are limited to synthetic tests.

Hosted CI tests the paired repositories on loopback. In a separate
transient unit it uses a temporary dynamic account and synthetic
credential, checks effective cgroup v2 limits and a private network
namespace, then submits an authorization through the live FIFO.
The service template remains uninstalled. No field accounts, group
membership, service overrides or customer data are managed by these tests.

The hosted lab uses disposable local identities and the real classic FIFO
opener. WINDOW lists heartbeat RTT and 2 ms timer overshoot in milliseconds
as [count, median, p95, max]. These shared-runner loopback observations
include the client and do not measure field latency. Only the on windows
require 162 matches (boot, authorization and 160 heartbeats). Stalled and
lost readers must yield incomplete captures while classic keeps responding.
The public CI bundle contains CMS ciphertext only for the executable.
The window certificate is public. Keep the private key outside Git and
check the plaintext SHA-256 against provenance.txt before any later use.
