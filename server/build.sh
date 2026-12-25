#!/usr/bin/env bash
set -euo pipefail
# Run at the repository root after generating the P1 table.
dir=$1
mkdir -p "$dir"
cp server/{package,session}.blood codec/protocol.blood "$dir/"
cp "$2" "$dir/table.blood"
(cd "$dir" && HOME="$PWD" blood build codec --release --emit staticlib --emit-header server.h -o server.a)
g++ -std=c++20 -O1 -pthread -Wall -Wextra -I"$dir" server/websocket.cpp "$dir/server.a" -ldl -o "$dir/ocpp-server"
