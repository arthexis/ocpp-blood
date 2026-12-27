# Synthetic GetConfiguration evidence

Only the test suite imports lab_capture. The experiment always creates its
own temporary database, never a copy of field data. No wire client, daemon,
credential, production migration or control callback is present.

* Scope is one fictitious SIM peer. A simulated connection generation and
  monotonic unique request sequence bind one pending GetConfiguration to
  one reply. At most eight outstanding requests. Six simulated seconds to
  answer. A correlated error or malformed response consumes that slot.
* Coverage describes the request, not completeness of stored keys. Only
  HeartbeatInterval, MeterValueSampleInterval and NumberOfConnectors with
  short unsigned decimal values survive. Other names disappear, invalid
  values on permitted keys become [REDACTED]. Reject empty safe projections.
  The caller owns transient Python objects. No memory zeroization guarantee.
* advance() simulates an explicit cleanup tick. Retention is 60 simulated
  seconds from receipt, not a production policy. SQLite secure_delete and
  file scans verify removal of test markers in this filesystem. Cleanup
  removes the entire private directory. This does not establish physical
  erasure on flash, backups, snapshots or crash recovery. No automatic timer.
* Classic comparisons cover the allowed subset. Stronger omission of vendor
  fields, exact correlation, replay rejection and deletion are tested
  independently. No unfiltered body is submitted to SQLite by this experiment.
  Earlier parser fixtures exercise redaction at read time separately.

Before field work, approve the trusted correlation source, real session and
request ID lifecycle, retention period, quotas, crash-safe purge and cursor
gap behavior, backup policy and reviewed key list. Define authenticated
identity, target-scoped grants, revocation and audit before any dispatch.
The lab only models decisions, including timeout without retries.
