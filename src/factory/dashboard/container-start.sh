#!/bin/sh
set -eu
socat TCP-LISTEN:8766,bind=0.0.0.0,reuseaddr,fork TCP:127.0.0.1:8765 &
proxy=$!
python3 src/factory/dashboard/server.py --relay-port 8768 --relay-host factory-relay &
server=$!
trap 'kill "$proxy" "$server" 2>/dev/null || true' EXIT TERM INT
wait "$server"
