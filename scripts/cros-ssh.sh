#!/bin/sh
# Root shell on Fire HD 8 running ChromeOS over USB NCM (172.16.42.1)
exec ssh -i /home/spring/onyx-mainline/onyx_key \
  -o IdentitiesOnly=yes \
  -o StrictHostKeyChecking=no \
  -o UserKnownHostsFile=/dev/null \
  -o LogLevel=ERROR \
  -o ConnectTimeout=10 \
  root@172.16.42.1 "$@"
