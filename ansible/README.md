# Review candidate · existing ARM64 Shadow reader only

No inventory, secrets, release download, boot enablement or arming is shipped.
This play has no task that starts an executable or changes a unit. It cannot
create a new observation after a one-shot claim. Do not clear claimed or
restart Python. A fresh session requires separately approved orchestration.

Run from a clean trusted checkout on an isolated controller with pinned
ansible-core 2.19.4, verified SSH host keys and one reviewed inventory alias
gway-002. No other inventory target is supported. Verify current eligibility,
idle state, one operator, available storage, exact unit files and policy
before invocation. Keep the original signed-off artifact available for
rollback. Obtain the encrypted ARM64 Bookworm artifact from the exact
approved private CI run. Verify provenance, run, tree and decrypted SHA-256
out of band. Never extract a key from the node. Reject missing evidence.

Review a private operator manifest with only shadow_run (successful current main push run ID), shadow_commit (full checkout
SHA), shadow_machine_sha (approved machine-id file SHA-256), previous_sha,
candidate_sha (decrypted executable SHA-256) and candidate_file (absolute
controller path). No untrusted extra variables or task skipping. Use the
approved checkout containing both the playbook and reader source.

    cd ansible
    ANSIBLE_CONFIG="$PWD/ansible.cfg" ansible-playbook -i "$PRIVATE_INVENTORY" shadow.yml --limit gway-002 -e "@$PRIVATE_MANIFEST"

The upgrade requires terminal DISARMED_SENT for the same live controller
PID, claimed marker, no arm or ready file, inactive reader and waiting path.
Admission is deliberately stricter than merely checking the service name.
Ansible stages into an exclusive directory, verifies both digests and
atomically renames the executable. It checks the incumbent PID and effective
limits again. On post-change failure, guarded restore is attempted only if
safe. A failed run retains the lock and requires inspection. Never retry
blindly. After success the private stage becomes .previous-<digest> in one rename.
A later rollback needs separate review. Never pass an old binary as a new release. A controller outage or changed watcher blocks rollout.

SHADOW_PHASES measures monotonic controller time from playbook start to
stats including phase orchestration. Transfer covers staged artifact copy
and verification, with a separate nested download_verify_us for GitHub verification. Record fetch/verification and
CI build independently from their own monotonic receipts. Configuration
and activation are verification only. No restart or stop-to-health interval.
SHADOW_ARTIFACT gives logical bytes, not physical writes. Record actual cache,
host, mode, network and any wait for natural activity separately. Never add
overlapping phases. Compare only against a matching Python OCPP_TOTAL and
OCPP_PHASES pair with equivalent scope. The documented Python x86-64 warm
release-preparation experiment is not such a pair.

CI syntax checks the canary play and runs only fixture.yml with temporary
inert files, successful upgrade, rollback and digest rejection. It does not
exercise the real machine guard, SSH, systemd or production credentials.

## Release binding and uncertain state

The trusted controller needs authenticated read-only gh access. verify_release.py
rejects a dirty checkout, stale main, PR build, wrong workflow, attempt,
source or checkout. It independently downloads the private replay-arm64 ZIP,
checks the GitHub digest, provenance and encrypted member, then binds the
operator-supplied decrypted bytes to that run. Ansible verifies staged bytes
again. Decryption remains outside this play. Keep the artifact and manifest
outside the checkout. Never supply an unreviewed inventory or extra variables.

A command failure enters rescue only when the Ansible connection survives.
The installed file is checked before recovery even without an mv result.
Only a confirmed candidate plus healthy guards permits verified restore.
If unreachable or killed, the lock and previous bytes remain. Cleanup uses
a single no-clobber directory rename. An interruption leaves either .upgrade
or the retained .previous directory. After a lost acknowledgement, inspect
the observed live digest, backup and both directories. The play refuses
re-entry on either marker or an unexpected incumbent. Unknown bytes require
manual review. Do not infer success or rollback from task status. No task
removes a production lock or backup automatically after a failure.

## One-shot observation and rearm boundary

The [classic #447 server](https://github.com/arthexis/ocpp-csms/blob/ed1097bdc1dfbba423096bb77f7d4f5ab9fc0507/src/ocpp_csms/server.py#L94-L98)
creates the trial during server construction. Its [worker](https://github.com/arthexis/ocpp-csms/blob/ed1097bdc1dfbba423096bb77f7d4f5ab9fc0507/src/ocpp_csms/transaction_shadow.py#L74-L122)
claims the ticket exclusively, sends once, returns at DISARMED_SENT and
sets finished. Restarting the reader, touching arm or reconnecting a charger
cannot create another worker in that process. Preserve claimed and all receipts.
To observe a future transaction on that revision, obtain separate approval
for an idle controller maintenance window, fresh trial directory and one
new ticket after PID and watcher checks. Require no open charge, recovery
and rollback readiness, unchanged authorization policy and healthy classic
before any arming. A no-restart alternative needs a separately reviewed
controller design for authenticated trial creation. This play does neither.

## Historical comparison boundary

[Python #440](https://github.com/arthexis/ocpp-csms/issues/440) reports
two earlier 003 field samples. Stage 114.5 / 124.2 s, activation
171.5 / 196.6 s, verified stop-to-recovery 12.220 / 10.243 s.
Handoff overlaps activation. These are different operations on another
host. Do not treat them as #443 or #444 receipts. Neither a three-byte
localhost Ansible fixture nor a dormant reader upgrade measures a controller
handoff. A valid comparison needs run identifiers, matching operation and
cache/network conditions, monotonic phase receipts and actual artifact sizes.
