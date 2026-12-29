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

Review a private operator manifest with only shadow_commit (full checkout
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
blindly. After success a protected .previous-<digest> remains. A later
authorized rollback uses the same play with reversed digests and separately
verified old artifact. A controller outage or changed watcher blocks rollout.

SHADOW_PHASES measures monotonic controller time from playbook start to
stats including phase orchestration. Transfer covers staged artifact copy
and verification, not the earlier CI fetch. Record fetch/verification and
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
