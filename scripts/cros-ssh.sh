#!/bin/sh
# Root shell on Fire HD 8 running ChromeOS over USB NCM (172.16.42.1)
ROOT=$(cd "$(dirname "$0")/.." && pwd)
KEY="${ONYX_SSH_KEY:-$ROOT/out/onyx_key}"
exec ssh -i "$KEY" \
  -o IdentitiesOnly=yes \
  -o StrictHostKeyChecking=no \
  -o UserKnownHostsFile=/dev/null \
  -o LogLevel=ERROR \
  -o ConnectTimeout=10 \
  root@172.16.42.1 "$@"
