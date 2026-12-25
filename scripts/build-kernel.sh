#!/usr/bin/env bash
# Build ChromeOS-ready Linux 7.4 kernel + modules + MT6631 Wi-Fi/BT modules for Fire HD 8 (onyx)
set -euo pipefail

ROOT=/home/spring/onyx-chromeos
SRC=/home/spring/onyx-mainline/linux
PMOS_CFG=/home/spring/onyx-linux/mainline/onyx-pmos.config
DTS_SRC=/home/spring/onyx-linux/mainline/mt8168-amazon-onyx-2g.dts
CROS_CFG="$ROOT/onyx-cros.config"
KOUT="$ROOT/kout-cros"
CONN_OUT="$ROOT/conn-cros"

mkdir -p "$KOUT" "$CONN_OUT"

# Install the onyx device tree into the kernel tree (like onyx-linux mainline/build.sh)
DTS_DIR="$SRC/arch/arm64/boot/dts/mediatek"
cp "$DTS_SRC" "$DTS_DIR/"
grep -q 'mt8168-amazon-onyx-2g' "$DTS_DIR/Makefile" || \
  echo 'dtb-$(CONFIG_ARCH_MEDIATEK) += mt8168-amazon-onyx-2g.dtb' >> "$DTS_DIR/Makefile"

# Enter the exact tested kernel build nix-shell from onyx-mainline!
nix-shell /home/spring/onyx-mainline/kernel/onyx/kernel-shell.nix --run "
set -euo pipefail
mk() { make -C '$SRC' O='$KOUT' ARCH=arm64 CROSS_COMPILE=\"\${CROSS_COMPILE}\" LOCALVERSION= \"\$@\"; }
mk defconfig
others=\$(grep -E '^config ARCH_' '$SRC/arch/arm64/Kconfig.platforms' | awk '{print \$2}' | grep -vx ARCH_MEDIATEK)
args=()
for a in \$others; do args+=(--disable \"\$a\"); done
'$SRC/scripts/config' --file '$KOUT/.config' \"\${args[@]}\"
'$SRC/scripts/kconfig/merge_config.sh' -m -O '$KOUT' '$KOUT/.config' '$PMOS_CFG' '$CROS_CFG'
mk olddefconfig
echo '=== Building Image + modules + mt8168-amazon-onyx-2g.dtb ==='
mk -j\"\$(nproc)\" Image modules mediatek/mt8168-amazon-onyx-2g.dtb
rm -rf '$KOUT/modinst'
mk INSTALL_MOD_PATH='$KOUT/modinst' INSTALL_MOD_STRIP=1 modules_install >/dev/null
echo '=== Building MT6631 Wi-Fi/BT connectivity modules ==='
'$SRC/onyx/build-conn.sh' '$KOUT' '$CONN_OUT' || true
"

# Copy stripped connectivity .ko modules into modinst/lib/modules/*/extra/
MOD_DIR=$(echo "$KOUT"/modinst/lib/modules/*)
mkdir -p "$MOD_DIR/extra"
STRIP=$(ls /nix/store/*aarch64-unknown-linux-gnu-gcc-wrapper*/bin/aarch64-unknown-linux-gnu-strip 2>/dev/null | head -n 1 || true)
[ -n "$STRIP" ] || STRIP=/tmp/onyx-cross-bin/aarch64-unknown-linux-gnu-strip
for m in onyx-plat/onyx_conn_plat onyx-btif/btif_drv onyx-connadp/connadp common/wmt_drv \
         wlan/adaptor/wmt_chrdev_wifi wlan/core/gen4m/wlan_drv_gen4m bt/mt66xx/wmt/bt_drv; do
  ko="$CONN_OUT/mtk_connectivity_module/$m.ko"
  [ -f "$ko" ] || { echo "ERROR: missing $ko" >&2; exit 1; }
  "$STRIP" --strip-debug -o "$MOD_DIR/extra/${m##*/}.ko" "$ko"
done
# Regenerate modules.dep so modprobe finds extra/*.ko cleanly!
KVER=$(basename "$MOD_DIR")
nix-shell -p kmod --run "depmod -b '$KOUT/modinst' '$KVER'" || depmod -b "$KOUT/modinst" "$KVER"
ls -lh "$KOUT/arch/arm64/boot/Image" "$KOUT/arch/arm64/boot/dts/mediatek/mt8168-amazon-onyx-2g.dtb" "$MOD_DIR/extra/"
