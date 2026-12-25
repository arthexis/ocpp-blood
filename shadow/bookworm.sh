#!/usr/bin/env bash
# Native ARM64 final link against Debian 12. Each pass uses its own Blood archive.
set -euo pipefail
work=$1
image=debian:bookworm-slim
docker pull "$image"
docker image inspect --format '{{index .RepoDigests 0}}' "$image" | tee bookworm.txt
mkdir "$work/out"
docker run --rm -v "$PWD:/src:ro" -v "$work:/build:ro" -v "$work/out:/output" "$image" bash -euc '
  test "$(dpkg --print-architecture)" = arm64
  apt-get -qq update
  apt-get -qq install --no-install-recommends -y g++ libsqlite3-dev libboost-dev libssl-dev > /dev/null
  dpkg-query -W > /output/packages.txt
  cd /src
  for pass in a b; do
    d=/build/$pass/server
    g++ -std=c++20 -O1 -pthread -DOCPP_SHADOW -I"$d" server/ledger.cpp server/rfid.cpp "$d/server.a" -ldl -lsqlite3 -lcrypto -o /output/$pass
  done
  cmp /output/a /output/b
  ldd /output/a
  printf "%s\n" "[1,\"SIM\",[2,\"h\",\"Heartbeat\",{}],[3,\"h\",{\"currentTime\":\"2026-12-25T12:00:00Z\"}]]" | /output/a
'
cp "$work/out/a" ocpp-shadow-bookworm
cat "$work/out/packages.txt" >> bookworm.txt
readelf -V ocpp-shadow-bookworm >> bookworm.txt
python3 - <<'PY'
import re
import subprocess
versions = subprocess.check_output(["readelf", "-V", "ocpp-shadow-bookworm"], text=True)
for name, ceiling in [("GLIBC", (2,36)), ("GLIBCXX", (3,4,30)), ("OPENSSL", (3,0,0))]:
    required = [tuple(map(int, x.split("."))) for x in re.findall(name+r"_([0-9.]+)", versions)]
    print(name, max(required))
    assert max(required) <= ceiling
PY
