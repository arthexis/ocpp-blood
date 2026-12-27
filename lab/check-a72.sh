#!/usr/bin/env bash
# Linux ARM64 runner with Blood and qemu-user installed.
# Default to the documented portable profile. Set PROFILE=default only
# when testing a compiler that promises an ARMv8-A default.
set -euo pipefail
ulimit -c 0
test "$(uname -m)" = aarch64
compiler=$(command -v blood)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"
cat >package.blood <<'EOF'
Package {
    name: "replay"
    version: "0.1.0"
    entry: "replay.main"
}
EOF
cat >main.blood <<'EOF'
namespace replay

pub fn main() needs { std.sys.Stdio } fails { std.sys.IoError } {
    std.sys.Stdio.write_out("ok\n")?
}
EOF
unset BLOOD_CPU
case "${PROFILE:-generic}" in
  generic) export BLOOD_CPU=generic ;;
  default) ;;
  *) exit 2 ;;
esac
HOME="$work" "$compiler" build --release -o "$work/hello"
printf 'ok\n' > expected
timeout 15 qemu-aarch64 -cpu cortex-a72 ./hello > actual
cmp expected actual
