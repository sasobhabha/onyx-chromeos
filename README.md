# onyx-chromeos — ChromeOS 150 (`staryu`) on Amazon Fire HD 8 (2020 / `onyx`)

Native bare-metal port of **ChromeOS 150 (`staryu`, MediaTek MT8186 ARM64 recovery image)** to the **Amazon Fire HD 8 (10th Gen / 2020, `KFONWI` / `amazon-onyx`, MediaTek MT8168, Mali-G52 MC1, 2 GiB LPDDR4)** running on a **mainline Linux 7.4 kernel** from microSD (`mmc 1`) with **zero internal eMMC modifications**.

> **Disclaimer**: This repository contains **only** our original kernel configs, out-of-tree drivers (`mc3416`), `libgbm` Panfrost ABI shim, and image/flash scripts. No copyrighted Google ChromeOS recovery images or vendor firmware binaries are included.

## Status (Verified on Real Hardware)

- **Boots official ChromeOS 150 (`staryu`) recovery image** to full **ChromeOS Desktop / Shelf / Chrome browser** on real Fire HD 8 hardware
- **Hardware-accelerated Mali-G52 GPU (Panfrost)** via custom `libgbm` ChromeOS `minigbm` ABI shim (`shim/libgbm_cros.c`) — full OpenGL ES / Wayland / Chrome UI & rasterization
- **Speaker & headphone audio (CRAS)** via ALSA UCM1 profile + MT8168 AFE/MT6357 mixer bring-up
- **4-way automatic screen rotation** via custom `mc3416` IIO driver (`drivers/mc3416/mc3416.c`) with `iioservice` hrtimer trigger (`location="lid"`, `label="accel-display"`, `boottime` clock) + virtual `SW_TABLET_MODE=1` evdev switch (`onyx-tablet-mode-switch`)
- **MT6631 Wi-Fi & Bluetooth**, **Goodix GT9110 multi-touch**, **backlight**, **software TPM (`swtpm`)**, and **USB NCM SSH (`172.16.42.1`)** working
- **Working display on the KD/HSD panel** (`amazon,onyx-jd9365d-kd-hsd`): JD9365D KD/HSD support cherry-picked from `onyx-linux` patch 0069 into the panel and MediaTek DRM modules, with the **2 GB DTB kept** (panel compatible patched to KD/HSD, original saved as backup). 3 GB DTB test broke boot and is not used.
- **Wi-Fi internet**: boot watcher adds the main-table IPv4 default route because this kernel has `CONFIG_IP_ADVANCED_ROUTER` unset (no IPv4 policy routing); `shill` reports `online`.
- **USB Ethernet stopped and debug service removed**: `onyx-debug` removed, `usb0` down, `udhcpd` killed, gadget unbound; Wi-Fi SSH starts from a small `onyx-sshd` job. See [`docs/LIVE-FIXES.md`](docs/LIVE-FIXES.md).
- **2 GiB RAM optimization**: 16 non-essential telemetry/crash/debug daemons disabled (~1 GiB RAM free on desktop) + ZRAM swap
- **100% eMMC-safe**: Flashes strictly to microSD (`mmc 1`) with 12-partition ChromeOS GPT (`p1=STATE`, `p3=ROOT-A`, `p8=OEM`, `p12=pmos_root` for native U-Boot `boot_sd`)

## Key Components & Root Causes Solved

| # | Component | Problem on Fire HD 8 (`onyx`) | Solution |
|---|---|---|---|
| 1 | **Panfrost GPU (`minigbm` ABI)** | ChromeOS `staryu` links Chrome against `minigbm` symbols (`gbm_bo_create_with_modifiers`, `gbm_bo_get_plane_fd`, `GBM_BO_USE_TEXTURING`, etc.) incompatible with upstream Mesa `libgbm` | Custom wrapper `shim/libgbm_cros.c` (`libgbm.so.1.0.0`) delegating to Mesa `libgbm_mesa.so.1` while translating ChromeOS `minigbm` flags & APIs |
| 2 | **Speaker Audio (CRAS)** | ChromeOS `cras` expects MT8186 `staryu` ALSA UCM configs and leaves MT6357 speaker amp / AFE routing muted | Custom MT8168 UCM1 profile + `cras.sh` mixer initialization for `mt8168-onyx` speaker path |
| 3 | **4-Way Auto-Rotation (`iioservice`)** | ChromeOS `iioservice` requires `sysfs` `location="lid"`, `label="accel-display"`, `boottime` timestamp clock, and an active `hrtimer` trigger; additionally `--force-tablet-mode=touch_view` breaks rotation lock / auto-rotate UI | Custom `drivers/mc3416/mc3416.c` exposing ChromeOS `iioservice`-compliant IIO attributes + virtual `SW_TABLET_MODE=1` input device (`onyx-tablet-mode-switch`) |
| 4 | **Software TPM (`swtpm`) & Verified Root** | `cryptohome`/`chaps`/`attestationd` require a TPM 2.0 (`/dev/tpm0`), and `ROOT-A` ext4 has RO-compat dm-verity lock byte (`0x467 = 0xFF`) | Clear ext4 RO-compat byte `0x467`, resize `ROOT-A` to 4 GiB, and start `swtpm` + `tpm_vtpm_proxy` in early boot |
| 5 | **2 GiB LPDDR4 Pressure** | Stock ChromeOS spawns ~20 background telemetry/tracing daemons (`traced`, `resourced`, `metrics_daemon`, `u2fd`, etc.) that crash-loop or OOM in 2 GiB RAM | Disable 16 non-essential Upstart jobs in `build-cros-images.py` + enable ZRAM |
| 6 | **Display (JD9365D KD/HSD panel)** | Onyx panel is `amazon,onyx-jd9365d-kd-hsd`; 2 GB DTB advertised `tah-tg-boe` and the old panel module had no KD/HSD init sequence/timing, so the screen stayed dark | Cherry-pick `onyx-linux` patch 0069 (`patches/0069-drm-panel-jadard-jd9365da-h3-add-onyx-kd-hsd.patch`): add `onyx_kd_hsd_init_cmds`/`onyx_kd_hsd_desc` and of_match entry, extend `mtk_dsi` timing check; rebuild only the panel and MediaTek DRM modules. Patch the 2 GB DTB panel compatible to `kd-hsd` (memory layout unchanged) |
| 7 | **Wi-Fi default route** | Kernel has `CONFIG_IP_ADVANCED_ROUTER` unset, so `patchpaneld` cannot add IPv4 policy rules (`error 97`) or its table 1005 default route (`error 101`); an old `onyx-usb-setup` snippet also used DNS as gateway | `onyx-wifi-route` Upstart watcher (`scripts/onyx-wifi-route.sh` + `.conf`) reads the DHCP gateway from `/var/log/net.log` and installs a host route + main-table default route; `shill` becomes `online` |

## Repository Layout

- `onyx-cros.config` — Mainline Linux 7.4 kernel config fragment for ChromeOS (cgroups, namespaces, `vtpm_proxy`, `iio-trig-hrtimer`, ZRAM, Panfrost, USB NCM)
- `drivers/mc3416/mc3416.c` — Out-of-tree MC3416 3-axis accelerometer driver with ChromeOS `iioservice` attributes & virtual `SW_TABLET_MODE` switch
- `shim/libgbm_cros.c` — Mesa Panfrost → ChromeOS `minigbm` ABI compatibility shim
- `patches/0069-drm-panel-jadard-jd9365da-h3-add-onyx-kd-hsd.patch` — KD/HSD panel support cherry-picked from `onyx-linux`
- `docs/LIVE-FIXES.md` — full record of live display, Wi-Fi, USB Ethernet, backup and recovery changes
- `scripts/build-kernel.sh` — Builds Linux 7.4 `Image`, `mt8168-amazon-onyx-2g.dtb`, kernel modules, and MT6631 Wi-Fi/BT connectivity modules
- `scripts/fetch-debs.py` — Downloads Debian arm64 Mesa Panfrost, `swtpm`, and runtime dependencies into `deb/`
- `scripts/build-cros-images.py` — Patches ChromeOS 150 `staryu` `ROOT-A`/`STATE`/`OEM`/`boot` images and outputs Android Sparse Images (`out/flash/*.simg`)
- `scripts/flash-cros-to-sd.sh` — Writes the 12-partition ChromeOS GPT and flashes `STATE`/`OEM`/`pmos_root`/`ROOT-A` to microSD (`mmc 1`) via U-Boot fastboot
- `scripts/cros-ssh.sh` — Convenience SSH wrapper over USB NCM (`root@172.16.42.1`), with `ONYX_SSH_KEY` override for Wi-Fi SSH
- `scripts/onyx-wifi-route.sh` / `scripts/onyx-wifi-route.conf` — ChromeOS Wi-Fi default-route watcher and Upstart job
- `scripts/onyx-sshd.conf` — SSH-only Upstart job (replaces the removed `onyx-debug` service)

## Installation Guide

> **Safety**: `flash-cros-to-sd.sh` writes **only** to `mmc 1` (microSD). Internal eMMC (`mmc 0`) is never modified.

### 1. Prerequisites

- Fire HD 8 (2020 / `onyx`) with **[mainline U-Boot for `onyx`](https://github.com/frost-1256/onyx-linux/tree/mainline-7.4/uboot)** (`2027.01-rc4-onyx`, microSD fastboot + `boot_sd`)
- A **32 GB+ microSD card** (the GPT uses a 24 GB `STATE` partition so it fits a 32 GB card)
- Host Linux tools: `python3`, `fastboot`, `e2fsprogs` (`debugfs`, `e2fsck`, `resize2fs`, `mke2fs`), `img2simg` (`android-tools`), `unzip`
- An official **ChromeOS 150 `staryu` recovery image** (`chromeos_*_staryu_recovery_*.bin`)

### 2. Prebuilt Kernel, DTB, `mc3416.ko` & `libgbm` Shim

Prebuilt binaries (`boot.simg`, `Image`, `mt8168-amazon-onyx-2g.dtb`, `mc3416.ko`, `libgbm.so.1.0.0`) are available in **[Releases (`v0.1.0`)](https://github.com/frost-1256/onyx-chromeos/releases/latest)** so you can skip building the Linux kernel and shims from source if desired.

### 3. Build Images from a `staryu` Recovery Image

```bash
git clone https://github.com/frost-1256/onyx-chromeos.git
cd onyx-chromeos

# 1) Build the mainline Linux 7.4 ChromeOS kernel + MT6631 modules (or use Releases)
./scripts/build-kernel.sh

# 2) Fetch Mesa Panfrost & swtpm arm64 packages
python3 scripts/fetch-debs.py

# 3) Extract ROOT-A.img, STATE.img, OEM.img from your official ChromeOS 150 staryu recovery .bin into out/staryu/
# 4) Patch ChromeOS images & generate sparse flash images in out/flash/
python3 scripts/build-cros-images.py
```

### 4. Flash to microSD & Boot via U-Boot Fastboot

1. Boot the Fire HD 8 into U-Boot fastboot (`18d1:4ee0`).
2. Flash all partitions to microSD (`mmc 1`) and boot immediately:
   ```bash
   ./scripts/flash-cros-to-sd.sh --boot
   ```
   *(Pass `--roota --boot` to update `pmos_root` + `ROOT-A` while preserving your `STATE` data, or `--boot-only --boot` to update only the kernel/DTB.)*
3. On subsequent boots, simply choose **SD card** in the U-Boot boot menu (or run `fastboot oem run:"run boot_sd"`).
4. Optional debugging shell over USB NCM (`172.16.42.1`):
   ```bash
   ./scripts/cros-ssh.sh
   ```

## Live Fixes After Flash

See [`docs/LIVE-FIXES.md`](docs/LIVE-FIXES.md) for the exact post-flash changes: KD/HSD panel cherry-pick and module deployment, the 2 GB DTB panel-compatible patch and backups, the Wi-Fi default-route watcher (`/usr/local/bin/onyx-wifi-route` + `/etc/init/onyx-wifi-route.conf`), the USB Ethernet stop and debug-service removal, and recovery steps.

## Related Projects

- [`onyx-linux`](https://github.com/frost-1256/onyx-linux) — Mainline Linux 7.4 / postmarketOS & mainline U-Boot for Amazon Fire HD 8 (`onyx`)
- [`onyx-woa`](https://github.com/frost-1256/onyx-woa) — Windows 10 IoT Enterprise LTSC 2021 ARM64 + EL2 Hardware-Overlay OSK on Amazon Fire HD 8
- [`onyx-w10m`](https://github.com/frost-1256/onyx-w10m) — Windows 10 Mobile ARM32 on Amazon Fire HD 8
- [`onyx-winrt`](https://github.com/frost-1256/onyx-winrt) — Windows RT 8.1 ARM32 on Amazon Fire HD 8
- [`onyx-unixnu`](https://github.com/frost-1256/onyx-unixnu) — iOS 16.7.16 (UniXNU) on Amazon Fire HD 8
