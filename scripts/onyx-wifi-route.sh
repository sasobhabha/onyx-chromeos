#!/bin/sh
# Add the main-table IPv4 default route for Wi-Fi on ChromeOS.
# The onyx kernel has CONFIG_IP_ADVANCED_ROUTER unset, so patchpaneld
# cannot install IPv4 policy-routing rules/tables. This watcher reads the
# DHCP gateway from shill's log and installs a host route + default route.
LOG=/var/log/onyx-wifi-route.log
echo "watcher started $(date -u)" > "$LOG"
last=""
while true; do
  line=$(grep -a "OnIPConfigUpdatedFromDHCP: DHCP lease acquired" /var/log/net.log 2>/dev/null | tail -1)
  if [ -n "$line" ] && [ "$line" != "$last" ]; then
    wip=$(printf "%s\n" "$line" | sed -n "s/.*IPv4 address: \([0-9.]*\)\/.*/\1/p")
    gw=$(printf "%s\n" "$line" | sed -n "s/.*IPv4 gateway: \([0-9.]*\).*/\1/p")
    dev=wlan1
    ip link show "$dev" >/dev/null 2>&1 || dev=wlan0
    if [ -n "$wip" ] && [ -n "$gw" ] && [ "$gw" != "0.0.0.0" ] && ip link show "$dev" >/dev/null 2>&1; then
      if ip route replace "$gw/32" dev "$dev" && ip route replace default via "$gw" dev "$dev" src "$wip"; then
        last="$line"
        echo "$(date -u) added default via $gw dev $dev src $wip" >> "$LOG"
      fi
    fi
  fi
  sleep 3
done
