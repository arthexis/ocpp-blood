#!/usr/bin/env bash
# Disposable hosted runner only. No persistent unit or account installation.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted ]]
work=$(mktemp -d)
executable=$(sudo mktemp /opt/ci-shadow.XXXXXXXX)
cleanup() {
  if [[ -n ${child:-} ]]; then sudo systemctl stop "$unit" 2>/dev/null || true; fi
  sudo rm -f "$executable"
  rm -rf "$work"
}
trap cleanup EXIT

sudo install -m755 "$1" "$executable"
test -x "$executable"
findmnt -no TARGET,OPTIONS -T "$executable" | cut -c1-120
printf 'TEST,example,true\n' > "$work/policy"
chmod 600 "$work/policy"
sudo groupadd ocpp-shadow-feed
sudo useradd -r -M -g ocpp-shadow-feed -s /usr/sbin/nologin ocpp-shadow
sudo usermod -aG ocpp-shadow-feed "$(id -un)"
run_trial() {
  sudo runuser -u "$(id -un)" -- env PYTHONPATH="$3" "$2" live_trial.py "$1" "${pid:-0}"
}
run_trial off "$2" "$3"
run_trial absent "$2" "$3"
for mode in on on full lost; do
unit=ocpp-shadow-ci-$RANDOM
props=()
while IFS= read -r setting; do
  case "$setting" in
    User=*|Group=*|ExecStart=*|LoadCredential=*|Type=*|''|'['*) continue ;;
    *) props+=("--property=$setting") ;;
  esac
done < shadow/ocpp-blood-shadow.service
sudo systemd-run --unit="$unit" --wait --collect --pipe --quiet --property=User=ocpp-shadow --property=Group=ocpp-shadow-feed \
  --property="LoadCredential=rfid.csv:$work/policy" "${props[@]}" \
  "$executable" --live > "$work/summary" &
child=$!
fifo=/run/ocpp-blood-shadow/in
for i in {1..100}; do
  if sudo test -p "$fifo"; then break; fi
  kill -0 "$child" || exit 1
  sleep .1
done
sudo test -p "$fifo"
set -x
cg=/sys/fs/cgroup$(systemctl show "$unit" -p ControlGroup --value)
test "$(cat "$cg/memory.high")" = 16777216
test "$(cat "$cg/memory.max")" = 33554432
test "$(cat "$cg/memory.swap.max")" = 0
test "$(cat "$cg/pids.max")" = 8
read -r quota period < "$cg/cpu.max"
(( quota * 20 == period ))
pid=$(systemctl show "$unit" -p MainPID --value)
test "$pid" -gt 1
test "$(sudo readlink /proc/$pid/ns/net)" != "$(readlink /proc/self/ns/net)"
grep -Eq '^NoNewPrivs:[[:space:]]+1' /proc/"$pid"/status
set +x
test "$(sudo stat -c %U:%G:%a "$fifo")" = ocpp-shadow:ocpp-shadow-feed:620
if sudo runuser -u nobody -- test -w "$fifo"; then exit 1; fi
if sudo runuser -u ocpp-shadow -- test -r "$work/policy"; then exit 1; fi
run_trial "$mode" "$2" "$3"
if [[ $mode == full ]]; then sudo kill -CONT "$pid"; fi
if [[ $mode == on ]]; then
  wait "$child"
  grep -F '"matched":162' "$work/summary"
else
  if wait "$child"; then exit 1; fi
  test ! -s "$work/summary"
fi
unset child
sudo test ! -e "$fifo"
done
run_trial off "$2" "$3"

# Only the separate x86-64 build has the explicit absence contract.
if [[ $# == 4 ]]; then
  for mode in direct wrong; do
    unit=ocpp-shadow-ci-$RANDOM
    sudo systemd-run --unit="$unit" --wait --collect --pipe --quiet \
      --property=User=ocpp-shadow --property=Group=ocpp-shadow-feed "${props[@]}" \
      "$executable" --live-absent-v1 > "$work/summary" &
    child=$!
    for i in {1..100}; do
      if sudo test -p "$fifo"; then break; fi
      kill -0 "$child" || exit 1
      sleep .1
    done
    sudo test -p "$fifo"
    sudo runuser -u "$(id -un)" -- env PYTHONPATH="$4" "$2" absent_test.py "$mode"
    if [[ $mode == direct ]]; then
      wait "$child"
      grep -F '"matched":3' "$work/summary"
      grep -F '"meter_checks":1' "$work/summary"
    else
      rc=0
      wait "$child" || rc=$?
      test "$rc" = 2
      test ! -s "$work/summary"
      echo "PASS absent reader rejects digest header"
    fi
    unset child
  done
fi
