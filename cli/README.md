# Offline command compatibility v17 (partial, #14)

Reference [classic #451](https://github.com/arthexis/ocpp-csms/tree/6e327d8d8cfa8a7b9b6ac7adf26d180aafcda56d/src/ocpp_csms/cli).
[matrix.json](matrix.json) inventories 79 parser paths including root,
aliases and the detached txn parser. Each entry lists support, help, usage,
defaults, types, flags, groups and choices. Run inventory.py with only
the pinned reference installed in an isolated build environment. Home is
normalized to ~. Help describes the **reference**, including unavailable
operations. It does not imply operational support. Help-only entries exit
2 on execution. Runtime outcomes for those classic commands remain unaudited.

Use `cli/ocpp-csms --data-dir DIR events -j` in this checkout with Python
3.11+ and SQLite 3.40+. No classic imports at runtime. Use only a trusted,
sealed standalone Blood v2 snapshot named blood.db with private directory
0700 and file 0600. Never point this at a live database. Immutable reads
require an immutable inode. For follow, publish a complete replacement via atomic rename. Classic normally discovers
the installed systemd data path then ~/ocpp-csms-data. Blood deliberately
requires explicit input. Runtime reads no service configuration and has
no control socket, installation, or automatic Discover.

|Path|Observed reference and coverage|Remaining differences|
|---|---|---|
|help, -h, --help|0, reference text, width 80|Static help, normalized home, no general option abbreviation|
|--version|2, unrecognized. Package version 0.1.0|No invented version verb|
|cp, cps|Human charger detail/list, status/v1 JSON and charging filter|Same offline storage and policy differences as status|
|energy|Completed meter deltas, power freshness and normalized series, text or energy/v1|Up to 1000 scoped meter events, completed rows and returned samples each. No live query|
|txn explain|Observed transaction evidence, findings, context, verbose and JSON|No inferred physical outcome, no runtime event table|
|report|Legacy, start, completion and activity periods, text and report/v1|Health is a stopped snapshot, never live. Only stored inbound alerts|
|rating list, rating show|Owner-only charger-ratings.json in the snapshot directory, text and JSON|No edit operations. Metadata must be supplied explicitly|
|status -j|0, ocpp-csms/status/v1, cp and charging filters|Offline snapshot only. Native schema 2 vs 8. No live or transaction inference. Latest accepted connector notifications only. Human table and per-charger detail, with private snapshot path and explicit unknown policy|
|inspect --offline|0, text or inspections JSON, cp/all, timeout (0,120], default 8|Offline transaction evidence. Live/deep and warnings unverified|
|events -j|0, ocpp-csms/events/v1, latest 200 chronological, cp, tx, txn (100 distinct IDs), only/exclude, count|Inbound only. Human boot, adjacent heartbeats and simple connector status. ISO and relative windows, duration counts and --raw -j for six inbound actions. Verbose, detail and local timestamps. Compact adjacent meter requests show no inferred responses. -N removes the default within the snapshot cap|
|transaction-soc|Bounded historical SoC for one exact charger and transaction, ocpp-csms/transaction-soc/v1|Native source ID. A single valid reading gives only an end value|
|explain|Read-only text around an instant or inside an explicit interval|Latest 1000 records, inbound only|
|events --follow|Initial history and ordered batches, JSONL, raw JSONL or text. Ctrl+C exits 0|Lab copies only. No runtime event table|
|alerts, faults|Inbound fault, emergency, diagnostic and firmware evidence. Text and JSON|No runtime connectivity or outbound authorization observations|
|txn|ocpp-csms/transactions/v1, ID, active, last, cp, connector, receive time, UTC days, intervals, text list|Text detail, meter summaries and bounded --events timeline. -N removes the default 20 within the snapshot safety limits|
|reconcile|Physical connector text and JSON with open IDs|Overlapping active sessions on a connector rejected|
|export|0, text or ocpp-csms/export/v1, after 0, limit 500|Native source/time. Transaction projections, energy, telemetry, fingerprints. Separate --config-history only on lab evidence|
|reset|Public CLI exits 2. In-process fixture compares Soft/Hard request, Accepted 0, rejection, timeout, denied or unconfirmed 1|No production authorization or transport. No retry. No MCP parity claim|
|config|diff FILE FILE, JSON or text. Equal 0, differences 1, errors 2. Fixture-only HeartbeatInterval check|Owner-only regular files up to 256 KiB each, classic redaction rules. No live comparison, sensitive override or writes|
|close-idle-session|In-memory SIM only. Compare root, owner, foreign and unreadable peer credentials against classic handler, plus malformed session and unconfirmed result|No OS identity or live server integration|
|All others including service verbs|Help only|Need independent fixtures for each output, authorization and failure path|

Read commands reject invalid arguments with code 2. Blood caps pages at
1000 and filters at 32 fragments. Unsupported projections fail explicitly.
Status and inspection accept boot, heartbeat, connector, meter and transaction events. Export resolves transaction revisions against the whole sealed snapshot and emits only page-local meter samples. Ambiguous charger ownership is rejected. Stopped and disconnected refer to the offline copy.
An unobserved policy is marked invalid (offline-unknown), because classic renders null as Allow All. Do not use results to authorize charging.
Host management stays external. Discover remains manual only.

Bookworm CI compares actual executables on separate synthetic databases.
Source ID, export time, unobserved policy and schema version differ by design in the
tested JSON. Error checks compare the final diagnostic line. The n=5 median
includes process startup and two rows. It cannot establish sustained performance,
field parity or P6 acceptance. No hardware, production service or tests of
real control are involved.

Connector summaries use device timestamps to discard stale observations and
ledger order for accepted updates. EmergencyStop on a physical connector
takes precedence over charging, then the latest other report. The charging
filter uses observations only. Offline inspection marks connector evidence
uncertain. Adjacent identical status compression remains unverified.
The control fixture is inaccessible through the command line. It cannot
connect to any charger or select arbitrary targets.

Transaction filtering uses device activity unless -T selects receipt time.
Active means an open ledger row. Only observed busy states qualify for
status --charging. Evidence scans and output pages fail above 1000 rows.
Raw event output is opt-in and can include sensitive identifiers. Use private
synthetic copies only. No command reads a classic ledger or creates a socket.

Pinned classic export/v1 returns null last_activity_at because its UTC converter accepts strings but receives a datetime. This field participates in revision_fingerprint. The standalone txn/v1 projection keeps its ISO timestamp.

Follow requires trusted append-only snapshots with the same source and stable
IDs. It reopens the sealed file every 500 ms, drains at most 500 rows per batch
and rejects a source change or cursor rollback. It cannot detect a rewritten
prefix with unchanged source and IDs. No snapshot publisher runs here.

## Read-only MCP over private stdio

Run `cli/ocpp-csms-mcp --data-dir /absolute/private/snapshot` separately.
Five read tools expose charger_list, charger_status, connector_list,
transaction_list and event_list. No listener, enable-execute option, service
discovery, live configuration reads or forwarded operator requests exist.
Treat access to stdin and stdout as sensitive. Only run under the snapshot
owner. Caller authentication and process isolation remain the operator's
responsibility. No field or gateway integration is implied.

The provider limits messages to 131072 bytes, pages to 100 items (default 20),
SQLite values to 65536 bytes and address space to 256 MiB or a lower inherited
limit. SQLite operations have a three-second progress deadline. A status
request over 1000 historical notifications fails explicitly. Classic can
instead use precomputed connector state. Results omit tags and raw payloads.
CI compares stdio JSON-RPC messages with the pinned provider in default
read-only mode, including invalid requests and rejected execution. The
79 CLI parser paths remain separate from this protocol.

## Configuration history

Blood v2 tracks an in-memory capability after GetConfiguration. It does not
persist correlated command replies. An unaugmented snapshot fails explicitly.
The differential lab adds a private lab_config_v1 table to a disposable copy
only. Each simulated reply includes an independent increasing ID, charger,
receipt time, matched request coverage and wire body. Coverage must come from
the fixture, never from response key counts. Malformed replies advance the
cursor even when omitted. Redaction follows the pinned classic key policy.
No live capture, import command or ordinary export backfill is implied.
Production would require a separately reviewed correlation and retention
design with secrets removed before persistence.

Text transaction detail names the real Blood archive path. Differential tests
compare the remainder with classic and check the native path separately.
The default status table identifies local schema and policy state rather than
claiming classic storage or authorizations. The terminal formatter rejects
non-printable evidence. Live estimates use register deltas, never power.

## Simulated operator contracts

The laboratory modules are test-only. Neither public entry point imports
them. They have no transport or real authentication. CI compares the
pinned provider with its transport replaced by an in-memory mock. Tests
check the exact generated request, response interpretation, physical
outcome marked unverified and a single attempt even after timeout.

|Contract|Test boundary|
|---|---|
|reset|Soft and hard request vocabulary, typed responses|
|remote_stop|Exact simulated transaction owner, positive integer only|
|unlock_connector|Physical connector only, unlocked vs failed or unsupported|
|change_availability|Connector zero allowed, scheduled remains distinct|
|change_configuration|Numeric HeartbeatInterval only, readback filtered to that key, missing readback never triggers another write|

The simulated caller needs a synthetic grant for that exact SIM target and
operation. This extra fixture restriction cannot prove gateway authentication
or real OS peer identity. Live identity, grants, audit and correlation would
need a separate production decision. No advertised MCP tools were added.

All 79 Blood help paths are executed in CI. Usage and help text are compared
with the regenerated reference after whitespace normalization. Help-only and
simulation-only commands must fail closed through the public CLI.

## Coverage calculation

18/79 paths provide bounded offline reads (17 ledger or metadata, one saved-file comparison), 2/79 support simulation only,
2/79 are help entry points, 57/79 offer help only. Each path counts once.
These counts measure route availability, not flag coverage or field acceptance.
Capabilities requires live GetConfiguration in classic and remains unavailable.
Ratings must be a private regular file of at most 64 KiB. A missing file means
no nominal rating configured in this copy. No rated power is derived from meter
samples. Report timestamps identify when the snapshot was evaluated. Disconnected
describes the offline copy only. Explicit report selections use UTC half-open
receipt intervals and full-session totals. Each report scan is capped at 1000
scoped events and 1000 transactions. Historical context is inbound only.

## Audit of the 57 help-only paths at v13

Grouped by the first dependency to resolve. Mixed paths retain restrictions.

* Local syntax and catalog (11) — `auth`, `data`, `data-transfer`, `firmware`, `rating`, `rfid cache`, `tls`, `profile`, `rfid`, `profile help`, `profile templates`
* Recorded evidence or native projection (5) — `diagnose`, `firmware history`, `firmware status`, `reserve`, `rfid report`
* Private files, receipts or policy (7) — `auth status`, `diagnose receipt`, `diagnose list`, `diagnose show`, `diagnose status`, `firmware check`, `tls check`
* Live authority or mutation (34) — `auth basic`, `avail`, `availability`, `capabilities`, `data reset`, `data-transfer send`, `diagnose request`, `diagnose submit`, `firmware update`, `init`, `profile clear`, `profile composite`, `profile send`, `profile supported`, `rating clear`, `rating set`, `reserve cancel`, `reserve create`, `rfid cache clear`, `rfid clear`, `rfid edit`, `rfid export`, `rfid version`, `serve`, `start`, `tls config`, `tls disable`, `tls enable`, `tls reload`, `tls status`, `trigger`, `txn start`, `txn stop`, `unlock`

At v14 bare profile and rfid display help. The two profile catalog commands
read pinned text offline. No charging profile is constructed or sent.
The other seven syntax groups require subcommands. Their missing-selector
errors are compared verbatim and remain counted as help only.

Firmware history/status and diagnose (history only) require matching
inbound notifications on a sealed snapshot, capped at 1000 matching
action/charger rows before time filtering. Tests inject synthetic rows.
This does not establish server ingestion, outgoing request history, file
collection, installation success or charger support. Missing evidence exits
2 even where classic would print an empty list.

Reserve needs correlated reservation outcomes and expiry. Untagged RFID
report needs an authoritative policy and cache snapshot. No such inference
from past transactions is safe. Future private inputs need an owner-only,
versioned, read-only adapter with explicit source, freshness, redaction and
tests for absent, stale, malformed and linked files. Keep offline preflight
separate from live checks. No controller fallback.

Tagged rfid report reads only transactions matching one explicit printable
tag (1 to 20 characters). Totals exclude missing and negative deltas.
Tests use synthetic identifiers. No policy or cache file is opened.

### Reservation design gate

A future offline projection needs direction, charger, session, OCPP message
ID, reservation ID, connector, request/response times, expiry and outcome.
Keep correlation metadata separate from policy. Do not store a raw command
or credential. Reject unmatched sessions and duplicate IDs. With legacy
evidence, never guess between outstanding requests. Handle expiry as of a
declared snapshot clock and distinguish cancellation and use from expiry.
The fixture checks expired and ambiguous outcomes on classic and refusal
on Blood v2, whose inbound events cannot establish the originating request.
No reservation writer or new table is included.

## v15 transaction evidence

The [public matrix](matrix.json) retains 79 routes. There are 24 partial
offline reads or catalog paths, 2 simulation only, 4 help and 49 help only.
The [lab overlay](lab-matrix-v1.json) counts 24/7/4/44. No new route.

txn -N and --no-limit preserve the classic default override, including
filters and --last. Without time bounds the CLI refuses results it cannot fully evaluate within
1000 candidate transactions and 1000 matching MeterValues events before
time filtering. Charger, transaction, connector, tag and active filters apply
before the meter cap. Detail --events refuses timelines over 1000 rows
instead of silently returning a prefix. These reads use sealed Blood
snapshots. Historical configuration still requires separate lab evidence.

## v16 time windows

For txn with an explicit time window, the sealed snapshot reader processes
128 candidates at a time in transaction ID order. It computes activity
before applying inclusive bounds, then keeps the requested newest results
by activity and descending ID. Receive-time mode uses recorded arrival
times. No new public cursor or default limit. A window may inspect up to
10,000 scoped transactions and 10,000 scoped meter events. Across both
modes the meter JSON budget is 16 MiB and output is capped at 1,000.
Incomplete all-results requests and exhausted budgets fail before output.

Of 79 public paths, 22 are partial offline reads, 2 static catalog,
2 simulation only, 4 functional help and 49 help only. No new path.

## v17 complete event and alert reads

events and alerts accept -N / --no-limit. This removes the classic defaults
of 200 events and 100 alerts after filtering. Alerts are counted after
classification. More than 1000 results fail before any output. Existing
inbound-only, raw action, and sealed-copy follow restrictions still apply.
Tests use synthetic snapshots and compare the installed classic CLI.
The public route count is unchanged (22 partial reads, 2 catalog,
2 simulation, 4 functional help, 49 help-only out of 79).

### Window cost sample from #35

[Bookworm CI](https://github.com/arthexis/ocpp-blood/actions/runs/52595682637)
measured five full CLI invocations per case, including process startup.
Median milliseconds on the synthetic fixture after adding 1,001 transactions:

| Runner | Single connector classic / Blood | Seven newest in UTC day classic / Blood | Single connector Blood only, 10,024 rows |
|---|---:|---:|---:|
| x86-64 | 212.02 / 42.70 | 235.96 / 61.46 | 43.81 |
| ARM64 | 205.04 / 41.77 | 225.95 / 60.52 | 44.08 |

The larger copy had extra native-only evidence. No classic timing is
available for that case. These are individual CI samples, with no claim
about service latency, production throughput or hardware equivalence.

### Sparse diagnostic reads

Alerts and faults normalize receipt times to UTC microseconds for inclusive
SQL filtering and order by instant then integer ID descending. This supports
mixed precision and offsets. The reference stores canonical UTC text.
The v2 ledger lacks a time index. SQLite may inspect more rows to rank keys
but never sorts payloads. A five-million-instruction VM budget bounds this
work. At most 10,000 scoped, in-window candidates are classified with 64 KiB
per payload and 16 MiB total. A count stops once the newest matching set is
complete. -N fails rather than returning a partial list on exhaustion.
The sparse benchmark includes CLI startup. No route count change.

The disposable reservation store authenticates clock, watermark and body
together, even after expiry. An attacker restoring an entire earlier valid
database can roll back all three. The HMAC does not detect that rollback.
Production needs an independent trusted high-water mark or equivalent.
The native observer verifies each accepted start register in start_meter_checks
and each stop in meter_checks. Neither counter compares classic stored energy.

## Laboratory overlay after v17

The public matrix remains 79 paths with 22 partial reads, two static catalog
paths, two simulations, four functional help entries and 49 help-only paths.
The separate lab-matrix-v1.json now counts 24/8/4/43. The six extra lab
simulations include rfid version. None adds operational coverage.

The harness issues no control commands. It compares the pinned classic CLI
with its control transport replaced in memory against the isolated projection.
Only synthetic SIM list versions (-1 through 2147483647), unavailable
configuration and three fixed failure shapes are supported. Missing or expired
evidence, other scopes and malformed snapshots fail closed. A version says
nothing about entries, authorization cache, policy or access. No card IDs,
labels or configuration payloads enter the snapshot.

Local diagnose list/status/show now compare acknowledged and
response_unconfirmed metadata as well as requested rows. Acknowledgment
does not establish receipt. Files, names, tokens, notifications and Collector
correlation are outside this local subset. Lab snapshots expire in 60 seconds.
