# Live fixes and bring-up notes (Dec 24–25, 2026)

This document records every live change made to the microSD ChromeOS install
after the initial flash. The kernel `Image` and the ChromeOS rootfs base were
not rebuilt. The SD card boots the **2 GB DTB** (`mt8168-amazon-onyx-2g.dtb`);
internal eMMC (`/dev/mmcblk0`) was never written.

## Current working state

- ChromeOS 150 (`staryu`) boots from microSD (`/dev/mmcblk1p3` = `ROOT-A`,
  `/dev/mmcblk1p12` = `pmos_root` holding `/boot`).
- Panel: `amazon,onyx-jd9365d-kd-hsd`, mode `800x1280`, connector
  `card1-DSI-1` is `connected`, `enabled=enabled`, `dpms=On`, backlight on.
- Chrome logs `Test-modeset succeeded` and `Modeset succeeded` on `card1`.
- Wi-Fi is connected (home network); the interface and IP can change across
  boots (observed `wlan1` at `192.168.5.188` and `wlan0` at `192.168.5.148`),
  gateway `192.168.4.1`, DNS `75.75.75.75` / `75.75.76.76`.
- Wi-Fi SSH works at `root@<tablet-ip>` with key `out/onyx_key`.
- USB Ethernet (`usb0`, `172.16.42.1`) is stopped, and the debug boot service
  (`/etc/init/onyx-debug.conf`) is removed. Wi-Fi internet and SSH work.
- Kernel version `7.4.0-onyx-cros`; kernel `Image` remains the original
  `28215808`-byte file dated Dec 24 19:04.

## 1. Display fix (JD9365D KD/HSD panel support)

### Root cause

The onyx panel compatible is `amazon,onyx-jd9365d-kd-hsd`, but the original
2 GB DTB advertised `amazon,onyx-jd9365d-tah-tg-boe` and the ChromeOS panel
module had no KD/HSD init sequence or timing support. DRM modeset succeeded
but the panel stayed dark.

### Kernel source changes (VM `/home/spring/linux`)

Cherry-picked only the KD/HSD support from
`/Users/shashwath/onyx-linux/mainline-7.4/0069-drm-panel-jadard-jd9365da-h3-add-onyx-kd-hsd.patch`
(copied here as `patches/0069-drm-panel-jadard-jd9365da-h3-add-onyx-kd-hsd.patch`):

- `drivers/gpu/drm/panel/panel-jadard-jd9365da-h3.c`
  - Added `onyx_kd_hsd_init_cmds` and `onyx_kd_hsd_desc`.
  - Added of_match entry for `amazon,onyx-jd9365d-kd-hsd`.
- `drivers/gpu/drm/mediatek/mtk_dsi.c`
  - Extended the `dsi->onyx_tah_tg_boe` condition to also match
    `amazon,onyx-jd9365d-kd-hsd`.

Only the affected modules were rebuilt (not the kernel `Image` or rootfs):

```sh
make -C /home/spring/linux O=/home/spring/onyx-chromeos/kout-cros \
  ARCH=arm64 CROSS_COMPILE="$CROSS_COMPILE" LOCALVERSION= -j"$(nproc)" \
  modules mediatek/mt8168-amazon-onyx-3g.dtb
```

Built artifacts:

- `kout-cros/drivers/gpu/drm/panel/panel-jadard-jd9365da-h3.ko`
  (595456 bytes, md5 `778a8c4833f3e0500397b253af8faaa9`)
- `kout-cros/drivers/gpu/drm/mediatek/mediatek-drm.ko`
  (1055992 bytes, md5 `e0b71e5297d1aaa4cd7858987a235812`)
- Vermagic of both: `7.4.0-onyx-cros SMP preempt mod_unload aarch64`

### Deployed on SD card

- `/run/media/tablet/ROOT-A/lib/modules/7.4.0-onyx-cros/kernel/drivers/gpu/drm/panel/panel-jadard-jd9365da-h3.ko`
  - Old module saved as `panel-jadard-jd9365da-h3.ko.bak-2g`
- `/run/media/tablet/ROOT-A/lib/modules/7.4.0-onyx-cros/kernel/drivers/gpu/drm/mediatek/mediatek-drm.ko`
  - Old module saved as `mediatek-drm.ko.bak-2g`
  - (Note: file name is `mediatek-drm.ko` with a hyphen, not underscore.)
- `/run/media/tablet/pmos_root/boot/mt8168-amazon-onyx-2g.dtb`
  - Panel compatible patched in place from
    `amazon,onyx-jd9365d-tah-tg-boe` to `amazon,onyx-jd9365d-kd-hsd`,
    keeping all 2 GB memory/framebuffer addresses unchanged.
    New md5 `22412efa0e7855a4b65b6704c77c4838`.
  - Original 2 GB DTB saved as `mt8168-amazon-onyx-2g.dtb.bak-tah`
    (md5 `2f8272fed581b463865a7e9c01d9f326`).
- `/run/media/tablet/pmos_root/boot/extlinux/extlinux.conf`
  - Restored to the 2 GB DTB; backup `.bak-2g`.
  - Current content:

    ```
    default onyx-cros
    timeout 1
    label onyx-cros
        kernel /boot/Image
        fdt /boot/mt8168-amazon-onyx-2g.dtb
        append console=tty0 root=/dev/mmcblk1p3 rootwait rw cros_debug enforcing=0 lsm=selinux audit=0 loglevel=7 net.ifnames=0 thp_anon=64K:always panic=10
    ```

### 3 GB DTB note

A 3 GB DTB (`mt8168-amazon-onyx-3g.dtb`, md5
`e2d84d1f36023938923215082a2396bd`, identical to Omarchy's 3 GB DTB) was
built and tested once. With it, the boot showed the Tux penguins and boot log
but then went black and the USB network never came up. It is **not used**.
The file remains on the SD card but `extlinux.conf` points to the 2 GB DTB.
**Keep the 2 GB DTB.**

### Display verification

```sh
for f in status enabled dpms; do echo "$f=$(cat /sys/class/drm/card1-DSI-1/$f)"; done
cat /sys/class/drm/card1-DSI-1/modes
cat /sys/class/backlight/mt6370-backlight/brightness
tr '\0' ' ' < /sys/firmware/devicetree/base/soc/dsi@14014000/panel@0/compatible
grep -E 'DRM testing|Test-modeset|DRM configuring|Modeset succeeded' /var/log/chrome/chrome_*
```

Observed: `status=connected`, `enabled=enabled`, `dpms=On`, mode `800x1280`,
backlight `1092` of `1365`, panel compatible `amazon,onyx-jd9365d-kd-hsd`,
Chrome `Modeset succeeded`.

Note: DRM card numbering is `card0=simpledrm`, `card1=mediatek-drm`,
`card2=panfrost`; the DSI connector is `/sys/class/drm/card1-DSI-1`.

## 2. Wi-Fi internet fix

### Root cause

The kernel has `CONFIG_IP_ADVANCED_ROUTER` unset (`# CONFIG_IP_ADVANCED_ROUTER
is not set` in `kout-cros/.config`), so IPv4 policy routing is not available.
ChromeOS `patchpaneld` fails to install rules/routes:

```
Add IPv4 Rule: ... received error 97 (Address family not supported by protocol)
Add IPv4 Route: dst 0.0.0.0/0 via 192.168.4.1 if wlan1[5] table 1005 ... received error 101 (Network is unreachable)
```

Also `/usr/sbin/onyx-usb-setup` had an earlier `ONYX_WIFI_ROUTE` block that
used the first DNS server as the gateway and added a `/24` route
(`192.168.5.0/24`) instead of the real `/22` subnet, leaving the real gateway
`192.168.4.1` unreachable. `shill` therefore reported
`no-connectivity` even though Wi-Fi was associated.

### Fix

Manual route test (works immediately):

```sh
ip route replace 192.168.4.0/22 dev wlan1 src 192.168.5.188
ip route replace default via 192.168.4.1 dev wlan1 src 192.168.5.188
```

After this, `shill` reported `State=online`, `ping 8.8.8.8` worked, and
`http://connectivitycheck.gstatic.com/generate_204` returned `204`.

Runtime watcher installed on the SD rootfs (persists across reboot):

- `/usr/local/bin/onyx-wifi-route` (copy in this repo:
  `scripts/onyx-wifi-route.sh`) — polls `/var/log/net.log` for
  `OnIPConfigUpdatedFromDHCP: DHCP lease acquired`, parses the DHCP gateway
  and address, finds the interface that owns that address (`wlan0` or
  `wlan1`), then runs:
  - `ip route replace "$gw/32" dev "$dev"`
  - `ip route replace default via "$gw" dev "$dev" src "$wip"`
  - Logs to `/var/log/onyx-wifi-route.log`.
- `/etc/init/onyx-wifi-route.conf` (copy in this repo:
  `scripts/onyx-wifi-route.conf`) — Upstart job starting on `started shill`,
  stopping on `starting pre-shutdown`, with `respawn`.

To start it without reboot:

```sh
initctl start onyx-wifi-route
```

Important: do not hard-code `wlan1`. After a reboot shill may use `wlan0`
(seen at `192.168.5.148`), while `wlan1` still exists but is DOWN. The
watcher selects the interface that owns the DHCP IP.

## 3. USB Ethernet stopped and debug service removed

The original USB gadget service `onyx-debug` runs `/usr/sbin/onyx-usb-setup`
in a loop; it creates a NCM+ACM gadget and `usb0` with `172.16.42.1/24`,
starts a DHCP server (`udhcpd /etc/udhcpd-usb0.conf`), and starts `sshd`.

To stop all USB Ethernet activity (done live while in ChromeOS):

```sh
initctl stop onyx-debug
pkill -9 -x udhcpd
ip link set usb0 down
ip addr flush dev usb0
ip route del 172.16.42.0/24 dev usb0
printf '' > /sys/kernel/config/usb_gadget/onyx/UDC   # unbinds gadget; state becomes "not attached"
rm -f /etc/init/onyx-debug.conf
```

Result: `usb0` has no IP and is DOWN; UDC state is `not attached`; no
`onyx-usb-setup` or `udhcpd` running. SSH now uses Wi-Fi only
(`root@<tablet-ip>`).

Because `/etc/init/onyx-debug.conf` was deleted, USB Ethernet should not
return after reboot. `onyx-usb-setup` also started `sshd`, so a small
SSH-only boot job was added instead:

- `/etc/init/onyx-sshd.conf` (copy in this repo: `scripts/onyx-sshd.conf`)
  — creates the host keys if missing and starts `/usr/sbin/sshd` on port 22
  without creating any USB gadget or Ethernet interface.

When adding a new Upstart job while the system is already running, run
`initctl reload-configuration` before `initctl start <job>`.

Caveats:

- `/usr/sbin/onyx-usb-setup` itself is still on disk but is no longer called
  at boot. It contains a buggy `ONYX_WIFI_ROUTE` block (uses DNS as the
  gateway); the `onyx-wifi-route` watcher handles the route instead.
- USB NCM SSH (`172.16.42.1`) and the ttyGS0 serial shell are gone. Recovery
  access is Wi-Fi SSH or U-Boot fastboot/Omarchy.
- Killing patterns with `pkill -f` over SSH can match the SSH command line
  itself; use `pkill -x udhcpd` or the bracket trick instead.

## 4. Other image/script fixes already in this repo

These changes are in the working tree / repository scripts:

- `scripts/build-cros-images.py`: copy `swtpm/libswtpm_libtpms.so.0.0.0` into
  `/usr/lib64` and create `libswtpm_libtpms.so.0` symlink so `swtpm` starts
  on ChromeOS.
- `scripts/fetch-debs.py`: add Debian arm64 `libwayland-client0`,
  `libwayland-server0`, `libelf1t64` (needed by Chrome/Ozone/userland;
  copied into rootfs overlay during image build).
- `scripts/build-kernel.sh`: use `build-conn.sh`, fallback strip path, install
  the 2 GB DTS into the kernel tree.
- `scripts/flash-cros-to-sd.sh`: 32 GB card safe GPT (`STATE` 24 GiB =
  24000 MiB), macOS/Linux `timeout` support, fastboot detection without
  sysfs, repo-relative `ROOT`.
- `scripts/cros-ssh.sh`: repo-relative SSH key via `ONYX_SSH_KEY` or
  `out/onyx_key`.
- `scripts/onyx-sshd.conf`: SSH-only Upstart job replacing the removed
  `onyx-debug` service.
- `shim/libgbm_cros.c`: ChromeOS `minigbm` ABI shim delegating to Mesa
  `libgbm_mesa.so.1` (SONAME `libgbm.so.1`).

## 5. Backups and recovery

On the SD card (`/run/media/tablet/...` from Omarchy):

- `pmos_root/boot/extlinux/extlinux.conf.bak-2g` — original 2 GB boot config.
- `pmos_root/boot/extlinux/extlinux.conf.bak-3g` — 3 GB boot config trial.
- `pmos_root/boot/mt8168-amazon-onyx-2g.dtb.bak-tah` — original 2 GB DTB
  with `tah-tg-boe` panel compatible.
- `pmos_root/boot/mt8168-amazon-onyx-3g.dtb` — 3 GB DTB trial (unused).
- `ROOT-A/lib/modules/7.4.0-onyx-cros/kernel/drivers/gpu/drm/panel/panel-jadard-jd9365da-h3.ko.bak-2g`
- `ROOT-A/lib/modules/7.4.0-onyx-cros/kernel/drivers/gpu/drm/mediatek/mediatek-drm.ko.bak-2g`

U-Boot menu entries: **Start Linux** (eMMC Omarchy), **Boot from SD card**
(ChromeOS), **U-Boot fastboot**, **LK fastboot**. Never flash `mmc 0`.

To revert display modules and boot config from Omarchy (optional):

```sh
R=/run/media/tablet/ROOT-A/lib/modules/7.4.0-onyx-cros/kernel/drivers/gpu/drm
P=/run/media/tablet/pmos_root/boot
sudo cp "$R/panel/panel-jadard-jd9365da-h3.ko.bak-2g" "$R/panel/panel-jadard-jd9365da-h3.ko"
sudo cp "$R/mediatek/mediatek-drm.ko.bak-2g" "$R/mediatek/mediatek-drm.ko"
sudo cp "$P/mt8168-amazon-onyx-2g.dtb.bak-tah" "$P/mt8168-amazon-onyx-2g.dtb"
sudo cp "$P/extlinux/extlinux.conf.bak-2g" "$P/extlinux/extlinux.conf"
sync
```

## 6. Hard-won cautions

- Do **not** read `/sys/kernel/debug/regulator/regulator_summary` or
  `/sys/kernel/debug/regmap/0-0034/registers` on ChromeOS 7.4: they lock up
  the regulator core. A clean reboot then needs `echo b > /proc/sysrq-trigger`
  if normal reboot hangs.
- `/tmp` on ChromeOS is `noexec`; run helper binaries from `/usr/local/`.
- `initctl stop ui` can hang; use `initctl stop --no-wait ui`.
- After adding a new Upstart job live, run `initctl reload-configuration`
  before starting it.
- ChromeOS rootfs is ext2 mounted rw on this install; changes under
  `/usr/local`, `/etc/init`, `/var/log` persist on the SD card.
- Use `ssh -i out/onyx_key root@<tablet-ip>` for ChromeOS; Omarchy uses
  `tablet@<tablet-ip>` with its default SSH key.
