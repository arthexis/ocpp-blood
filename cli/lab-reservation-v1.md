# Reservation projection v1 laboratory boundary

Only cli/test.py reaches this experiment via lab_projection_test.py.
The private temporary SQLite file starts empty. It stores one complete
synthetic snapshot, never a classic database or RFID data. Reopening uses
the same test keys held outside SQLite. A producer MAC binds schema, role,
source, charger, session, TTL, sequence, capture time and ordered rows.
A separate reader MAC covers exact arguments and a one-use five-second
challenge. The trusted verifier knows both random keys. This models
principal separation within one process, not isolation from that process.

Higher sequences may resolve pending outcomes. Missing prior rows, changed
identity and conflicting terminal outcomes fail while the generation is
live. Identical retries never extend expiry. At 60 logical seconds the next
open or sweep clears snapshot and MAC, retaining sequence and clock only.
After expiry a higher sequence starts fresh without historical assertions.
No guarantee of physical erasure, idle cleanup or protection against a
privileged file rollback. No durable key management or cross-process API.

The lab matrix records 79 routes (24 partial/catalog, 7 simulated, 4 help,
44 help-only). Public support remains 24/2/4/49. Reserve stays simulated.
The four JSON comparisons use the existing synthetic classic fixture.
No new evidence permits additional public routes.

Before production decide producer attestation and key rotation, reader
grants, independent anti-rollback storage, expiration and backup policy,
session rollover and correlated cancel/use events. Do not use this adapter
for production data or as authority for charging.
