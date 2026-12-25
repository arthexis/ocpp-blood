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
chmod 755 "$work"
sudo install -m755 "$1" "$executable"
test -x "$executable"
findmnt -no TARGET,OPTIONS -T "$executable" | cut -c1-120
printf 'TEST,example,true\n' > "$work/policy"
unit=ocpp-shadow-ci-$RANDOM
props=()
while IFS= read -r setting; do
  case "$setting" in
    User=*|Group=*|ExecStart=*|LoadCredential=*|Type=*|''|'['*) continue ;;
    *) props+=("--property=$setting") ;;
  esac
done < shadow/ocpp-blood-shadow.service
sudo systemd-run --unit="$unit" --wait --collect --pipe --quiet --property=DynamicUser=yes \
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
{
  printf 'RFID %s\n' "$(sha256sum "$work/policy" | cut -d' ' -f1)"
  echo '[1,"LAB",[2,"a","Authorize",{"idTag":"TEST"}],[3,"a",{"idTagInfo":{"status":"Accepted"}}]]'
  echo 'END 1'
} | sudo timeout 8 tee "$fifo" >/dev/null
wait "$child"
unset child
grep -F '"matched":1' "$work/summary"
echo "PASS transient unit CPU, memory, swap, tasks, network isolation and credential"
