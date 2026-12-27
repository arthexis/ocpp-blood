# Native evidence v1 — decision draft for #14

Lab only. No new runtime, database, command, export, authorization or migration.
Coverage stays at v14. The [classic reference](https://github.com/arthexis/ocpp-csms/tree/6e327d8d8cfa8a7b9b6ac7adf26d180aafcda56d/src/ocpp_csms)
and [Blood ledger](../server/ledger.cpp) are different sources of truth.
Blood v2 has a source identity, inbound events with charger, session,
unique_id, action, payload and wire, and transaction projections. It lacks
a direction column, authoritative outgoing request stream, policy/cache
snapshot and collector receipt. Never derive those from inbound silence.

## Common boundary proposed for review

Each producer owns one typed record stream. An independent reader gets
read-only access to an explicitly selected sealed generation. Bind schema,
producer, source, charger, session or policy generation, sequence, observed
UTC, expiry and coverage to authenticated provenance. Resolve the producer
from a verified local peer or authenticated import channel outside the
payload. A source ID alone grants nothing. Check a reader grant for the
specific source, charger and purpose. Reject unknown versions, extra
fields, missing coverage, replay, changed content at the same sequence,
future dates, mixed generations and expired samples. A verified identical
retry may return its prior outcome without applying it again. After loss of
the high-water mark require a fresh authenticated baseline.

If files are approved, require a dedicated owner, directory 0700, files
0600, bounded sizes and counts, no links, descriptor-based checks and
atomic publication. No implicit discovery in the classic data directory.
Exclude wire data, raw payloads, credentials, URLs, private paths, labels,
bearer IDs and unfiltered errors from new records, output and logs.
Opaque references remain sensitive. Never copy a production identifier
into a test. Missing or unauthorized evidence must yield an explicit
unavailable error without partial output or a controller fallback.

## Reservation history

Classic reservations.py uses direction and pairs a response only when
one candidate exists for a charger and action. Its reserve CLI renders
requested, accepted, rejected, canceled, used and expired evidence.
Blood would need the controller to attest request and response direction,
session, message ID, action, reservation ID, connector, request time,
expiry and outcome. Match by source, charger, session, action and message
ID. Bind the reservation to its request generation. Never match another
session or infer acceptance from time proximity. A timeout stays unknown.
No resend. An accepted cancellation or linked start can close the
corresponding generation. Quarantine conflicting terminal events.
Evaluate expiry at snapshot time. Preserve response independently of
expiry. Omitting the classic RFID column requires a distinct redacted
view unless an authorized join is approved.

## Policy and cache

Classic rfid/authorization.py accepts absent rfid.csv, differentiates a
configured empty file and blocks invalid input. cli/rfid.py reports
Unregistered for missing entries in valid configured policy. Its cache
resolver needs a live local-list version and accepted history. Blood
transaction tags cannot establish either state.

Require the policy owner to attest absent-allow-all, configured or invalid
explicitly, plus revision and completeness. Missing evidence means unknown.
Unexpected absence after configured policy invalidates the view. Never
change classic enforcement. For any authorized per-tag join require a
scoped opaque reference and enabled bit. Without an approved mapping
support aggregates only. Keep cache evidence independent, from an
authorized observer with charger, session, observation time and version.
Join only to one matching accepted list generation. Distinguish unavailable,
unknown and known. Do not infer current authorization from past transactions
or call the classic resolver. A dated snapshot cannot claim live freshness.

## Diagnostics

Classic diagnostic_upload.py combines local request files, upload presence
and time-correlated notifications. Local IDs are capabilities. Classic
controller_diagnostics.receipt independently verifies source, origin,
charger, request ID and Collector status. Blood diagnose history can
only display notifications.

Separate submission state (controller) from delivery state (authenticated
collector). Require a non-capability request reference, pinned origin and
matching scope. Keep accepted/rejected/uncertain separate from pending,
received, revoked, expired or unavailable. Only a verified received receipt
can carry a 64-hex SHA-256 and positive integer length up to 100 MiB.
Never fetch content. Uploaded or a timeout proves no receipt. Reject
mismatched evidence, clear stale digest/length and never resubmit.
A local list needs its own sanitized manifest. No archive scanning.

## Lifecycle and owner decisions

Default today is zero durable retention. The lab's 60 ticks are arbitrary.
If approved, discard superseded cache and policy generations at replacement
or expiry, whichever comes first. Bound pending correlations by their
deadline and quarantine late replies. Keep terminal history only for an
approved per-class window. Expire indexes, exports and backups with their
source. Test purge, restart and rollback before enabling any writer.
Do not claim secure erasure from a logical delete.

1. Owner must name trusted producers, readers, authentication channel,
   grant revocation and replay recovery policy.
2. Decide whether to authorize a separate sealed projection or a native
   schema revision, and who may emit directional controller evidence.
3. Approve identity joins, permitted output fields, TTLs, clock skew,
   retention and audit obligations. Decide whether dated, redacted views
   need separate command names or schema versions.
4. Choose local versus Collector evidence and the trusted origin for each
   source. No production wiring follows from this draft.

Prefer a parallel versioned projection with a new source generation.
Start empty with explicit coverage start. No historical backfill from v2
or classic. Validate synthetic fixtures first, then require separate approval
for any writer, migration, reconciliation or rollout. On rollback detach the
projection and retain unchanged v2 refusal semantics.

## Safe work now

Run cli/test.py in the existing pinned Bookworm CI. The v14 reserve fixture
covers ambiguous and expired records. lab_native_v1_test.py checks toy
scope, replay, expiry, message correlation, classic policy parsing, mocked
Collector replies and both local list entry points. Only disposable
synthetic inputs are used. The cache example models a join, not a version
probe. These tests do not establish real authentication, durable deletion,
migration or operational parity. More malformed input and clock fixtures
can be added independently of the owner decisions.

## Approved laboratory implementation and v14 overlay

The independent ProjectionV1 starts empty and expires on access at 60
logical seconds. Only synthetic lab/SIM/s1 snapshots are admitted. In-process
object grants separate producer roles and a single lab reader. These are
test capabilities, not a security boundary. No external input adapter,
durable replay protection, background purge, live writer or production
reader exists. Restart discards all state. The fixture producer supplies
already correlated reservation outcomes for connector 1 without tags.
No cancellation or use projection. Controller submission and received
Collector evidence must both match the fixed synthetic request. Local
metadata is limited to requested records with no uploads or notifications.
Policy/cache comparisons are internal only and cannot grant authorization.

The 79 public matrix entries remain unchanged. For lab accounting only,
move reserve and diagnose list/status/show/receipt from help only to
simulation. That gives 24 partial offline/catalog, 7 simulation, 4 help
and 44 help-only. Public counts remain 24/2/4/49. Invoke through cli/test.py,
which passes argv and explicit object capabilities to lab_projection_v1.main.
The real classic CLI checks reservation JSON and empty local lists.
Nonempty local ordering is a model test. Receipt comparison uses the
classic function with a mocked Collector. No production parity is implied.
