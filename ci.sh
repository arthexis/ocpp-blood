#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C.UTF-8 TZ=UTC SOURCE_DATE_EPOCH=1767225600 PYTHONHASHSEED=0
export REFERENCE=f2adfc2796522078faed182f77b809ff04808d62
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
case "$(uname -m)" in
  x86_64) arch=x86_64; machine='Advanced Micro Devices X86-64'
    digest=f2189452575967f00d754e8a9c67dc6a915f9d8e8110b65514dcf52547e20b7b ;;
  aarch64) arch=arm64; machine=AArch64
    digest=2a40114ff137097ea3910351f8859762712af567d5d4387ccf92ed15071da468 ;;
  *) exit 2 ;;
esac
test "$arch" = "${1:-$arch}"
curl -fsSL --retry 3 "https://github.com/anomalyco/blood/releases/download/v0.0.22/blood-0.0.22-linux-$arch.tar.gz" -o "$work/compiler"
echo "$digest  $work/compiler" | sha256sum -c -
tar xzf "$work/compiler" -C "$work"
curl -fsSL --retry 3 "https://codeload.github.com/arthexis/ocpp-csms/tar.gz/$REFERENCE" -o "$work/source"
echo "8084269858d553c69b8e52e620f75cd820b21e7773f8fcc960be1506364025bb  $work/source" | sha256sum -c -
mkdir "$work/ref"
tar xzf "$work/source" -C "$work/ref" --strip-components=1
export PATH="$work:$PATH"
{ blood --version; clang --version; ld --version; sha256sum "$work/compiler" "$work/source"; } | tee versions.txt
for pass in a b; do
  mkdir "$work/$pass"
  cp *.blood "$work/$pass/"
  (cd "$work/$pass" && HOME="$PWD" blood build --release -o "$PWD/replay")
done
cmp "$work/a/replay" "$work/b/replay"
readelf -h "$work/a/replay" | grep -F "$machine"
cp "$work/a/replay" replay
PYTHONPATH="$work/ref/src" python3 bench.py ./replay

# Keep the schema generator and Python oracle isolated from the P0 baseline.
python3 -m venv "$work/venv"
py="$work/venv/bin/python"
"$py" -m pip install --disable-pip-version-check --only-binary=:all: \
  --no-deps --require-hashes -r requirements.txt
"$py" -m pip check
for pass in a b; do
  dir="$work/$pass/codec"
  mkdir "$dir"
  cp codec/{main,package,protocol}.blood "$dir/"
  "$py" generate.py > "$dir/table.blood"
  (cd "$dir" && HOME="$PWD" blood build --release -o "$PWD/ocpp-codec")
done
cmp "$work/a/codec/table.blood" "$work/b/codec/table.blood"
cmp "$work/a/codec/ocpp-codec" "$work/b/codec/ocpp-codec"
cp "$work/a/codec/ocpp-codec" .
readelf -h ocpp-codec | grep -F "$machine"
PYTHONPATH="$work/ref/src" "$py" differential.py ./ocpp-codec
cmp expected.json differential.json

# P2 links the same protocol validator to the loopback transport.
g++ --version >> versions.txt
for pass in a b; do
  bash server/build.sh "$work/$pass/server" "$work/$pass/codec/table.blood"
done
cmp "$work/a/server/ocpp-server" "$work/b/server/ocpp-server"
cmp "$work/a/server/ocpp-shadow" "$work/b/server/ocpp-shadow"
cp "$work/a/server/ocpp-shadow" .
if [[ $arch == arm64 ]]; then
  # Reconstruct the old default-targeted archive separately for the negative control.
  mkdir "$work/default"
  cp "$work/a/server/"*.blood "$work/default/"
  (cd "$work/default" && unset BLOOD_CPU && HOME="$PWD" blood build codec --release --emit staticlib --emit-header server.h -o server.a)
  bash shadow/bookworm.sh "$work"
fi
readelf -h ocpp-shadow | grep -F "$machine"
cp "$work/a/server/ocpp-server" .
readelf -h ocpp-server | grep -F "$machine"
PYTHONPATH="$work/ref/src" "$py" server_test.py ./ocpp-server
# Fault injection exists only in this separate, unpublished test executable.
g++ -std=c++20 -O1 -pthread -DOCPP_FAULT_TESTS "$work/a/server/websocket.o" server/ledger.cpp server/rfid.cpp \
    "$work/a/server/server.a" -ldl -lsqlite3 -o "$work/crash-test"
PYTHONPATH="$work/ref/src" "$py" ledger_test.py ./ocpp-server "$work/crash-test"
PYTHONPATH="$work/ref/src" "$py" policy_test.py ./ocpp-server
reports=69677688501060148ae785dd80e66af04f44be7f
mkdir "$work/reports"
curl -fsSL --retry 3 "https://codeload.github.com/arthexis/ocpp-reports/tar.gz/$reports" -o "$work/reports.tar.gz"
tar xzf "$work/reports.tar.gz" -C "$work/reports" --strip-components=1
PYTHONPATH="$work/ref/src:$work/reports/src" "$py" integration_test.py ./ocpp-server
if [[ ${GITHUB_ACTIONS:-} == true ]]; then
  "$py" simulation_failure_test.py ./ocpp-server failure-lab
  PYTHONPATH="$work/ref/src" bash p6-lab.sh rehearsal "$py" "$PWD/simulation.json"
  "$py" - <<'PY'
import json, os
from pathlib import Path
out = Path("simulation.json")
r = json.loads(out.read_text())
assert r["status"] == "passed" and r["recovered_acknowledged_meter"]
assert 65 <= r["soak"]["continuous_seconds"] and not r["soak"]["endurance_168h"]
assert len(r["trials"]) == 4 and r["soak"]["chargers"] == 4
assert out.samefile("simulation.json.run/receipt.json") and not out.stat().st_mode & 0o077
print("PASS private success receipt and 65 s rehearsal")
PY
else
  PYTHONPATH="$work/ref/src" "$py" simulation.py ./ocpp-server --compare --seconds 12 --output simulation.json
fi
PYTHONPATH="$work/ref/src" "$py" shadow_test.py ./ocpp-shadow
sha256sum replay results.json versions.txt ocpp-codec differential.json OCPP-LICENSE ocpp-server ocpp-shadow simulation.json > SHA256SUMS
if [[ $arch == arm64 ]]; then
  PYTHONPATH="$work/ref/src" "$py" shadow_test.py ./ocpp-shadow-bookworm
  sha256sum ocpp-shadow-bookworm bookworm.txt >> SHA256SUMS
fi
publisher=b913b9cef637a2c5f6974f560b7b65c8542c6a29
mkdir "$work/classic"
curl -fsSL --retry 3 "https://codeload.github.com/arthexis/ocpp-csms/tar.gz/$publisher" -o "$work/classic.tgz"
tar xzf "$work/classic.tgz" -C "$work/classic" --strip-components=1
shadow=./ocpp-shadow
if [[ $arch == arm64 ]]; then shadow=./ocpp-shadow-bookworm; fi
PYTHONPATH="$work/classic/src" "$py" paired_test.py "$shadow"
extra=()
if [[ $arch == x86_64 ]]; then
  baseline=49c01da7e0f05bd3e017e7e1f6d726861a0e2905
  observer=ed1097bdc1dfbba423096bb77f7d4f5ab9fc0507
  for rev in "$baseline" "$observer"; do
    mkdir "$work/$rev"
    curl -fsSL --retry 3 "https://codeload.github.com/arthexis/ocpp-csms/tar.gz/$rev" -o "$work/$rev.tgz"
    tar xzf "$work/$rev.tgz" -C "$work/$rev" --strip-components=1
  done
  PYTHONPATH="$work/$baseline/src" "$py" absent_test.py baseline
  PYTHONPATH="$work/$observer/src" "$py" absent_test.py drift
  extra+=("$work/$observer/src")
fi
if [[ ${GITHUB_ACTIONS:-} == true ]]; then
  bash shadow/isolation.sh "$shadow" "$py" "$work/classic/src" "${extra[@]}" | tee windows.txt
fi
if [[ $arch == arm64 && ${GITHUB_ACTIONS:-} == true ]]; then
  {
    echo "source=${SOURCE_HEAD} checkout=$(git rev-parse HEAD) classic=$publisher run=$GITHUB_RUN_ID attempt=$GITHUB_RUN_ATTEMPT"
    sha256sum ocpp-shadow-bookworm bookworm.txt windows.txt "$work/classic.tgz"
    readelf -d ocpp-shadow-bookworm | grep NEEDED
  } | tee provenance.txt
  openssl cms -encrypt -binary -aes-256-gcm -in ocpp-shadow-bookworm -outform DER \
    -out shadow.cms shadow/window.crt
  sha256sum shadow.cms | tee -a provenance.txt
fi

if [[ $arch == x86_64 && ${GITHUB_ACTIONS:-} == true ]]; then
  sudo apt-get update -qq
  sudo apt-get install -y --no-install-recommends qemu-user
  printf '%s\n' '[1,"LAB",[2,"h","Heartbeat",{}],[3,"h",{"currentTime":"2026-12-25T12:00:00Z"}]]' |
    qemu-x86_64 -cpu qemu64 ./ocpp-shadow | grep -F '"matched":1'
  {
    echo "source=$SOURCE_HEAD checkout=$(git rev-parse HEAD) run=$GITHUB_RUN_ID attempt=$GITHUB_RUN_ATTEMPT"
    echo "Blood generic C++ x86-64 baseline=$baseline observer=$observer classic=$publisher"
    sha256sum ocpp-shadow windows.txt simulation.json "$work/$baseline.tgz" "$work/$observer.tgz"
    echo "BLOOD_CPU=generic -march=x86-64 -mtune=generic -DOCPP_ABSENT_V1"
    cat /etc/os-release
    dpkg-query -W
    ldd ocpp-shadow
    readelf -n -V -d ocpp-shadow
  } > provenance.txt
  sha256sum ocpp-shadow
  "$py" - <<'PY'
import re, subprocess
v = subprocess.check_output(["readelf","-V","ocpp-shadow"],text=True)
for k, cap in [("GLIBC",(2,39)),("GLIBCXX",(3,4,33)),("OPENSSL",(3,0,0))]:
    high = max(tuple(map(int,t.split("."))) for t in re.findall(k+r"_([0-9.]+)",v))
    print(k,high)
    assert high <= cap
PY
  openssl cms -encrypt -binary -aes-256-gcm -in ocpp-shadow -outform DER \
    -out shadow.cms shadow/window.crt
  sha256sum shadow.cms | tee -a provenance.txt
fi

# Only a temporary localhost fixture. Never supply an inventory or deployment credentials.
if [[ ${GITHUB_ACTIONS:-} == true ]]; then
  python3 -m venv "$work/ansible"
  "$work/ansible/bin/pip" install --disable-pip-version-check --only-binary=:all: ansible-core==2.19.4
  (
    cd ansible
    python3 -B test_release.py
    export ANSIBLE_CONFIG="$PWD/ansible.cfg"
    "$work/ansible/bin/ansible-playbook" -i 'gway-002,' --syntax-check shadow.yml
    "$work/ansible/bin/ansible-playbook" -i 'ocpp-abb-1,' --syntax-check abb.yml
    "$work/ansible/bin/ansible-playbook" -i 'localhost,' fixture.yml -e "lab_build=$PWD/../$shadow" | tee "$work/fixture.log"
    grep '^SHADOW_PHASES ' "$work/fixture.log"
    python3 -B test_guard.py "$work/ansible/bin/ansible-playbook" "$arch"
  )
fi
