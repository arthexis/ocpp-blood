#!/usr/bin/env bash
# Inside the same Bookworm container, after both builds.
set -euo pipefail
ulimit -c 0
qemu-aarch64 --version
sha256sum /output/default /output/env-only /output/a
echo "Blood archive BLOOD_CPU=generic | C++ -march=armv8-a -mno-outline-atomics"
objdump -d /output/default | grep -E '[[:space:]]88e8fc02[[:space:]]' | head -5 || true
run() {
  local status=0
  qemu-aarch64 -cpu cortex-a72 -d in_asm -D /tmp/trace "$1" < /tmp/frame || status=$?
  echo "$1 status=$status"
  if ((status)); then
    tail -18 /tmp/trace
    return "$status"
  fi
}
old=0
run /output/default || old=$?
if echo "28814410d8cb6ab4c78fb827c26b225c25aa63fb32ee26a89f7df81cfe5f3231  /output/default" | sha256sum -c -; then
  echo "Exact historical negative control"
else
  echo "Default build differs from historical binary"
fi
test "$old" = 132
run /output/env-only
run /output/a
mkdir -p /run/ocpp-blood-shadow
export CREDENTIALS_DIRECTORY=/tmp/credential
mkdir -m700 "$CREDENTIALS_DIRECTORY"
policy=$CREDENTIALS_DIRECTORY/rfid.csv
printf 'TEST,example,true\n' > "$policy"
chmod 400 "$policy"
fifo=/run/ocpp-blood-shadow/in
timeout 20 qemu-aarch64 -cpu cortex-a72 /output/a --live > /tmp/result &
child=$!
for i in {1..100}; do
  if [[ -p $fifo ]]; then break; fi
  kill -0 "$child"
  sleep .05
done
test -p "$fifo"
{
  printf 'RFID %s\n' "$(sha256sum "$policy" | cut -d' ' -f1)"
  echo '[1,"LAB",[2,"a","Authorize",{"idTag":"TEST"}],[3,"a",{"idTagInfo":{"status":"Accepted"}}]]'
  echo 'END 1'
} | timeout 5 tee "$fifo" >/dev/null
wait "$child"
grep -F '"matched":1' /tmp/result
