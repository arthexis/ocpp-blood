#!/usr/bin/env bash
# Install or repair a private lab binary. Never manage services or mutable data.
set -euo pipefail
[[ $# == 3 && $2 == /* && $3 =~ ^[a-f0-9]{64}$ ]] || exit 2
umask 077
mkdir -p -- "$2"
[[ ! -L $2 && $(stat -c '%u:%a' -- "$2") == "$EUID:700" ]] || exit 2
target=$2/ocpp-server
[[ ! -L $target && ( ! -e $target || -f $target ) ]] || exit 2
digest() { sha256sum < "$1" | cut -d' ' -f1; }
[[ $(digest "$1") == "$3" ]] || exit 1
if [[ -f $target && $(digest "$target") == "$3" && $(stat -c '%u:%a' "$target") == "$EUID:700" ]]; then
    exit 0
fi
stage=$(mktemp "$2/.stage.XXXXXXXX")
trap 'rm -f -- "$stage"' EXIT
cp -- "$1" "$stage"
[[ $(digest "$stage") == "$3" ]]
chmod 700 "$stage"
sync "$stage"
mv -fT -- "$stage" "$target"
sync "$2"
