#!/usr/bin/env bash
# Flash ChromeOS 150 (staryu) adapted for Amazon Fire HD 8 (2020 / onyx)
# onto the 32 GB microSD (mmc 1 ONLY — NEVER touches internal eMMC mmc 0!)
# via U-Boot fastboot, then optionally boot straight into ChromeOS via `run boot_sd`!
set -euo pipefail
[ -d /home/spring/.nix-profile/bin ] && export PATH="/home/spring/.nix-profile/bin:$PATH"

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
FLASH="$ROOT/out/flash"
BOOT_NOW=0
UPDATE_ROOTA_ONLY=0
UPDATE_BOOT_ONLY=0

for arg in "$@"; do
  case "$arg" in
    --boot) BOOT_NOW=1 ;;
    --roota) UPDATE_ROOTA_ONLY=1 ;;
    --boot-only) UPDATE_BOOT_ONLY=1 ;;
    *) echo "Usage: $0 [--boot] [--roota] [--boot-only]" >&2; exit 1 ;;
  esac
done

for f in "$FLASH/roota.simg" "$FLASH/boot.simg" "$FLASH/state.simg" "$FLASH/oem.simg"; do
  [ -f "$f" ] || { echo "ERROR: missing $f (run build-cros-images.py first)" >&2; exit 1; }
done

echo "=== [1/4] Waiting for onyx U-Boot fastboot (18d1:4ee0) ==="
command -v fastboot >/dev/null 2>&1 || { echo "ERROR: fastboot not found in PATH" >&2; exit 1; }
s=$(date +%s)
if [ -d /sys/bus/usb/devices ]; then
  until grep -lq 4ee0 /sys/bus/usb/devices/*/idProduct 2>/dev/null; do
    [ $(($(date +%s) - s)) -lt 300 ] || { echo "Timed out waiting for U-Boot fastboot" >&2; exit 1; }
    sleep 1
  done
else
  until [ -n "$(fastboot devices 2>/dev/null | grep -w fastboot)" ]; do
    [ $(($(date +%s) - s)) -lt 300 ] || { echo "Timed out waiting for U-Boot fastboot" >&2; exit 1; }
    sleep 1
  done
fi
sleep 1
echo "Found U-Boot fastboot!"

# Use timeout/gtimeout when present (Linux/macOS with coreutils)
to() {
  local secs=$1; shift
  if command -v timeout >/dev/null 2>&1; then timeout "$secs" "$@"
  elif command -v gtimeout >/dev/null 2>&1; then gtimeout "$secs" "$@"
  else "$@"; fi
}

run_uboot() {
  echo "> $1"
  to 60 fastboot oem run:"$1"
}

echo "=== [2/4] Initializing microSD (mmc 1 ONLY — eMMC mmc 0 untouched) ==="
run_uboot "mmc dev 1"
run_uboot "mmc info"

if [ "$UPDATE_ROOTA_ONLY" = 0 ] && [ "$UPDATE_BOOT_ONLY" = 0 ]; then
  echo "=== [3/4] Writing 12-partition ChromeOS GPT (p1=STATE, p3=ROOT-A, p8=OEM, p12=pmos_root) to mmc 1 ==="
  # Standard ChromeOS partition numbers + p12 named pmos_root so U-Boot `boot_sd` boots ChromeOS natively!
  G1='uuid_disk=c0050510-0000-4000-8000-000000000001;name=STATE,start=1MiB,size=24000MiB;name=KERN-A,size=32MiB;name=ROOT-A,size=4096MiB'
  G2='name=KERN-B,size=1MiB;name=ROOT-B,size=1MiB;name=KERN-C,size=1MiB;name=ROOT-C,size=1MiB;name=OEM,size=8MiB'
  G3='name=MINIOS-A,size=1MiB;name=MINIOS-B,size=1MiB;name=RWFW,size=1MiB;name=pmos_root,size=128MiB'
  run_uboot "setenv g1 \"$G1\""
  run_uboot "setenv g2 \"$G2\""
  run_uboot "setenv g3 \"$G3\""
  run_uboot 'setenv cros_gpt "${g1};${g2};${g3}"'
  run_uboot 'mmc dev 1 && gpt write mmc 1 ${cros_gpt}'
  run_uboot "mmc dev 1 && part list mmc 1"

  echo "=== [4/4] Flashing ChromeOS partitions to microSD (mmc 1) ==="
  echo "  [1/4] STATE (initial 512 MiB sparse -> auto-expands to fill STATE on first boot)..."
  fastboot flash STATE "$FLASH/state.simg"
  echo "  [2/4] OEM..."
  fastboot flash OEM "$FLASH/oem.simg"
  echo "  [3/4] pmos_root (Linux 7.4 ChromeOS kernel + DTB + extlinux.conf)..."
  fastboot flash pmos_root "$FLASH/boot.simg"
  echo "  [4/4] ROOT-A (ChromeOS 150 staryu + Panfrost + swtpm + MT6631 Wi-Fi, -S 200M)..."
  fastboot -S 200M flash ROOT-A "$FLASH/roota.simg"
elif [ "$UPDATE_BOOT_ONLY" = 1 ]; then
  echo "=== Flashing pmos_root (kernel + DTB + extlinux.conf) only ==="
  fastboot flash pmos_root "$FLASH/boot.simg"
else
  echo "=== Flashing pmos_root + ROOT-A only (keeping STATE intact) ==="
  fastboot flash pmos_root "$FLASH/boot.simg"
  fastboot -S 200M flash ROOT-A "$FLASH/roota.simg"
fi

echo ""
echo "=============================================================="
echo "  ChromeOS 150 microSD flash complete! (eMMC mmc 0 untouched)"
echo "=============================================================="

if [ "$BOOT_NOW" = 1 ]; then
  echo "Booting ChromeOS directly via U-Boot boot_sd..."
  to 10 fastboot oem run:"run boot_sd" || true
  echo "ChromeOS is booting! USB SSH should come up at 172.16.42.1 in ~15 seconds."
else
  echo "Next: select 'SD card' in U-Boot menu or run: fastboot oem run:\"run boot_sd\""
fi
