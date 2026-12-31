# Review candidate · existing dormant Shadow readers

No inventory, secrets, release download, boot enablement or arming is shipped.
This play has no task that starts an executable or changes a unit. It cannot
create a new observation after a one-shot claim. Do not clear claimed or
restart Python. A fresh session requires separately approved orchestration.

Run from a clean trusted checkout on an isolated controller with pinned
ansible-core 2.19.4, verified SSH host keys and one reviewed inventory alias
gway-002 or ocpp-abb-1. Only one play and one host per invocation. Verify current eligibility,
idle state, one operator, available storage, exact unit files and policy
before invocation. Keep the original signed-off artifact available for
rollback. Obtain the encrypted platform artifact from the exact
approved private CI run. Verify provenance, run, tree and decrypted SHA-256
out of band. Never extract a key from the node. Reject missing evidence.

Review a private operator manifest with only shadow_run (successful manual OCPP replay run ID on current main), shadow_commit (full checkout
SHA), shadow_machine_sha (approved machine-id file SHA-256), previous_sha,
candidate_sha (decrypted executable SHA-256) approval_signature (absolute detached signature path) and candidate_file (absolute
controller path). No untrusted extra variables or task skipping. Use the
approved checkout containing both the playbook and reader source.

Both plays require independent approval. On the private controller, use
umask 077 and run the following in ansible/ with the seven reviewed values.
Keep the request outside git. The last three values bind the node and rollback.

    python3 -B verify_release.py "$COMMIT" "$RUN" "$SHA" "$FILE" "$ALIAS" "$MACHINE_SHA" "$PREVIOUS_SHA" > "$REQUEST"

Have the operator independently check the resulting exact JSON bytes against
the private receipt, current main, reviewed inventory and run before signing
with OpenSSL dgst -sha256 -sign on their own signing system. The controller
requires the independently enrolled root-owned /etc/ocpp-blood/reviewer.pem
public key. CMS protects confidentiality. Only the detached signature approves
this transition. No private signing material goes to the controller or node.
This approval binds bytes and scope, and does not reserve an idle window.
Do not run if the release, window, reviewer or host key cannot be confirmed.

| Play | Inventory | Platform | Artifact | Mode |
|---|---|---|---|---|
| shadow.yml | gway-002 | Debian Bookworm aarch64 glibc 2.36 | replay-arm64 / ocpp-shadow-bookworm | --live |
| abb.yml | ocpp-abb-1 | Ubuntu Noble x86_64 glibc 2.39 | replay-x86_64 / ocpp-shadow | --live-absent-v1 |

Both require ocpp-shadow:ocpp-shadow-feed with 5% CPU, 16/32 MiB high/max,
zero swap, eight tasks and private networking. ABB additionally snapshots
four Reports PIDs. Confirm Reports application health and absence of competing
maintenance externally. Do not change policy files. Run only the applicable
line from ansible/ for the first idle host. Close and review its receipt,
retained backup, controller health and service continuity before admitting
a second host with separate signed inputs. Never run concurrently.

    ANSIBLE_CONFIG="$PWD/ansible.cfg" ansible-playbook -i "$PRIVATE_INVENTORY" abb.yml --limit ocpp-abb-1 -e "@$PRIVATE_MANIFEST"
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

CI syntax checks the canary play and runs fixture.yml with temporary
native CI candidate bytes and an inert incumbent, successful upgrade, rollback and digest rejection. It does not
exercise a real machine identity, SSH, systemd or production credentials.

test_guard.py runs guard.yml with local synthetic systemctl responses and
temporary paths. Check both modes and reject swapped modes and ABB PID drift.

## Release binding and uncertain state

After integration, select **OCPP replay** (.github/workflows/p0.yml,
workflow 468341348) manually on the main branch for the reviewed commit.
Record the successful run ID and attempt. This builds evidence only.
The verifier accepts workflow_dispatch only. A PR build can check out a
synthetic merge commit. Neither PR evidence nor a historical push is eligible,
even when the executable digest matches. Offline CLI is a different workflow.
Both source and checkout in provenance.txt must equal the run head, the
reviewed checkout and current main. If main has moved, review the new
revision and obtain a fresh manual replay before preparing its manifest.
The separate per-host approval, signature verification, operator custody
and idle checks remain unchanged.

The trusted controller needs authenticated read-only gh access. verify_release.py
rejects a dirty checkout, stale main, PR build, wrong workflow, attempt,
source or checkout. It independently downloads the private platform ZIP,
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

[Historical ABB Python activation](https://github.com/arthexis/ocpp-csms/issues/382#issuecomment-7227940998)
recorded 5.583 s critical handoff, without a matching total. A later
[002 Python run](https://github.com/arthexis/ocpp-csms/issues/428#issuecomment-7980601429)
recorded 90 s stage on retry, 130 s activation including 8.960 s recovery.
The first dependency resolution timed out. Neither establishes how long
a standalone reader swap should take. Compare controller handoff only if
it occurred. Record idle waiting and natural traffic separately.
