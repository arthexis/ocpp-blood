#!/usr/bin/env bash
set -euo pipefail
# Run at the repository root after generating the P1 table.
dir=$1
mkdir -p "$dir"
cp server/{package,session,commands}.blood codec/protocol.blood "$dir/"
cp "$2" "$dir/table.blood"
export BLOOD_CPU=generic
(cd "$dir" && HOME="$PWD" blood build codec --release --emit staticlib --emit-header server.h -o server.a)
flags=(-std=c++20 -O1 -pthread -Wall -Wextra)
if [[ $(uname -m) == aarch64 ]]; then flags+=(-march=armv8-a -mno-outline-atomics); fi
shadow_flags=()
if [[ $(uname -m) == x86_64 ]]; then
  flags+=(-march=x86-64 -mtune=generic)
  shadow_flags+=(-DOCPP_ABSENT_V1)
fi
g++ "${flags[@]}" -I"$dir" -c server/websocket.cpp -o "$dir/websocket.o"
g++ "${flags[@]}" "$dir/websocket.o" server/ledger.cpp server/rfid.cpp "$dir/server.a" -ldl -lsqlite3 -o "$dir/ocpp-server"
g++ "${flags[@]}" "${shadow_flags[@]}" -DOCPP_SHADOW -I"$dir" server/ledger.cpp server/rfid.cpp "$dir/server.a" -ldl -lsqlite3 -lcrypto -o "$dir/ocpp-shadow"
