set -euo pipefail
ulimit -c 0
uname -m
lscpu | grep -E 'Model name|Flags|Architecture'
grep -qw atomics /proc/cpuinfo
grep -qw asimddp /proc/cpuinfo
sudo apt-get update -qq
sudo apt-get install -y --no-install-recommends qemu-user
qemu-aarch64 --version
work=$(mktemp -d)
curl -fsSL --retry 3 https://github.com/anomalyco/blood/releases/download/v0.0.22/blood-0.0.22-linux-arm64.tar.gz -o "$work/compiler"
echo "2a40114ff137097ea3910351f8859762712af567d5d4387ccf92ed15071da468  $work/compiler" | sha256sum -c -
tar xzf "$work/compiler" -C "$work"
export PATH="$work:$PATH" SOURCE_DATE_EPOCH=1767225600
blood --version
unset BLOOD_CPU
for name in hello json; do
  for mode in default generic; do
    out=$PWD/$name-$mode
    mkdir "$work/$name-$mode"
    cp package.blood "$work/$name-$mode/"
    if [[ $name == hello ]]; then cp lab/hello.blood "$work/$name-$mode/main.blood"; else cp main.blood "$work/$name-$mode/"; fi
    (cd "$work/$name-$mode"
     if [[ $mode == generic ]]; then export BLOOD_CPU=generic; fi
     HOME="$PWD" blood build --release -o "$out")
    stat -c 'FILE %n %s' "$out"
    size "$out"
    sha256sum "$out"
    strip -o "$out.stripped" "$out"
    stat -c 'FILE %n %s' "$out.stripped"
    rc=0
    qemu-aarch64 -cpu cortex-a72 -d in_asm -D "$work/trace" "$out" < frames.jsonl > "$work/output" || rc=$?
    echo "A72 $name $mode $rc"
    if ((rc)); then
      tail -16 "$work/trace"
      objdump -d "$out" | grep -m2 -E '08e8fe93|88e8fc02' || true
    fi
    if [[ $mode == generic ]]; then test "$rc" = 0; fi
    if [[ $name-$mode == hello-generic ]]; then grep -Fx ok "$work/output"; fi
  done
done
sha256sum frames.jsonl
wc -l frames.jsonl
python3 lab/compare.py
bash lab/check-a72.sh
