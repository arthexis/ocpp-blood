#!/usr/bin/env bash
# Single-use isolated lab host only. Never install or enable a service.
set -euo pipefail
umask 077
mode=${1:?choose rehearsal or week}
py=${2:?absolute venv python}
out=${3:?absolute unused receipt path}
[[ "$py" = /* && "$out" = /* && -x "$py" && -x ./ocpp-server ]]
[[ ! -e "$out" && ! -e "$out.run" && $(id -u) != 0 ]]
flags=()
case "$mode" in
  rehearsal) duration=65; limit=300; flags=(--compare) ;;
  week)
    [[ -z ${CI:-} && -z ${GITHUB_ACTIONS:-} ]] || exit 2
    duration=604800; limit=608400 ;;
  *) exit 2 ;;
esac
unit=p6-lab-$(date +%s)-$$
echo "unit=$unit duration=$duration"
sudo systemd-run --wait --pipe --collect --unit="$unit" --uid="$(id -u)" \
  --working-directory="$PWD" --property=PrivateNetwork=yes --property=NoNewPrivileges=yes \
  --property=MemoryMax=1G --property=TasksMax=64 --property=CPUQuota=100% \
  --property=RuntimeMaxSec="$limit" --property=Restart=no --property=UMask=0077 \
  --property=LimitCORE=0 --property=KillMode=mixed --property=TimeoutStopSec=30 \
  --setenv="SOURCE_HEAD=${SOURCE_HEAD:-$(git rev-parse HEAD)}" \
  --setenv="GITHUB_ACTIONS=${GITHUB_ACTIONS:-}" --setenv="REFERENCE=${REFERENCE:-}" \
  --setenv="PYTHONPATH=${PYTHONPATH:-}" \
  "$py" -u simulation.py ./ocpp-server "${flags[@]}" --seconds "$duration" --output "$out"
