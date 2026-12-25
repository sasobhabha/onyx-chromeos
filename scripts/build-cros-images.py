#!/usr/bin/env python3
"""
Build ChromeOS 150 (staryu) images adapted for Amazon Fire HD 8 (2020 / MT8168 / onyx):
  1. out/onyx-root-a.img  (4096 MiB ext4, patched ROOT-A preserving original UIDs/xattrs/caps)
  2. out/onyx-boot.img    (128 MiB ext4, label pmos_root for U-Boot boot_sd)
  3. out/onyx-state.img   (512 MiB ext4, auto-expands to full STATE partition on first boot)
  4. out/flash/{roota,boot,state,oem}.simg (Android sparse images for U-Boot fastboot mmc 1)
"""
import os, sys, shutil, subprocess, stat, tempfile

ROOT = "/home/spring/onyx-chromeos"
STARYU = f"{ROOT}/out/staryu"
KOUT = f"{ROOT}/kout-cros"
DEB_EXT = f"{ROOT}/deb/extracted"
MAINLINE_FW = "/home/spring/onyx-mainline/firmware"
MAINLINE_REF = "/home/spring/onyx-linux/mainline"
SSH_PUBKEY = "/home/spring/onyx-mainline/onyx_key.pub"

OUT = f"{ROOT}/out"
OVERLAY = f"{OUT}/overlay"
FLASH = f"{OUT}/flash"

def run(cmd, **kw):
    print("+", cmd if isinstance(cmd, str) else " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, **kw)

def write_text(path, content, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    os.chmod(path, mode)

def copy_file(src, dst, mode=None):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.lexists(dst):
        os.unlink(dst)
    if os.path.islink(src):
        os.symlink(os.readlink(src), dst)
    else:
        shutil.copy2(src, dst)
        if mode is not None:
            os.chmod(dst, mode)

def copy_tree(src, dst, file_mode=None):
    for dirpath, dirnames, filenames in os.walk(src):
        rel = os.path.relpath(dirpath, src)
        target_dir = dst if rel == "." else os.path.join(dst, rel)
        os.makedirs(target_dir, exist_ok=True)
        for fn in filenames:
            src_f = os.path.join(dirpath, fn)
            copy_file(src_f, os.path.join(target_dir, fn), None if os.path.islink(src_f) else file_mode)

def main():
    # Verify kernel build outputs exist
    img_path = f"{KOUT}/arch/arm64/boot/Image"
    dtb_path = f"{KOUT}/arch/arm64/boot/dts/mediatek/mt8168-amazon-onyx-2g.dtb"
    mod_root = f"{KOUT}/modinst/lib/modules"
    assert os.path.exists(img_path), f"Missing kernel Image: {img_path}"
    assert os.path.exists(dtb_path), f"Missing DTB: {dtb_path}"
    kvers = os.listdir(mod_root)
    assert len(kvers) == 1, f"Expected 1 kernel version dir in {mod_root}, got {kvers}"
    kver = kvers[0]
    print(f"=== Kernel version: {kver} ===", flush=True)

    # Locate host tools from PATH (run under nix-shell with e2fsprogs, android-tools, openssh)
    os.makedirs(FLASH, exist_ok=True)

    # 1. Prepare clean ROOT-A working copy (4096 MiB)
    roota = f"{OUT}/onyx-root-a.img"
    print("=== [1/5] Preparing writable 4096 MiB ROOT-A image ===", flush=True)
    shutil.copyfile(f"{STARYU}/ROOT-A.img", roota)
    # Clear ChromeOS RO-compat dm-verity lock bits (byte 0x467 = 0xFF -> 0x00)
    with open(roota, "r+b") as f:
        f.seek(0x467)
        orig = f.read(1)
        print(f"  Superblock RO-compat byte 0x467: 0x{orig[0]:02x} -> 0x00")
        f.seek(0x467)
        f.write(b"\x00")
    # e2fsck + resize2fs to full 4096 MiB (~1.5 GiB free space!)
    subprocess.run(["e2fsck", "-fy", roota], check=False)
    run(["resize2fs", roota])

    # Query existing /usr/lib64 files in ROOT-A so we don't accidentally clobber staryu system libs
    res = subprocess.run(["debugfs", "-R", "ls -p /usr/lib64", roota],
                         capture_output=True, text=True, check=True)
    staryu_lib64 = set()
    for line in res.stdout.splitlines():
        parts = line.strip().split("/")
        if len(parts) >= 6 and parts[5]:
            staryu_lib64.add(parts[5])
    print(f"  Indexed {len(staryu_lib64)} entries in staryu /usr/lib64")

    # 2. Build overlay staging tree
    print("=== [2/5] Staging onyx ChromeOS overlay ===", flush=True)
    if os.path.exists(OVERLAY):
        shutil.rmtree(OVERLAY)
    os.makedirs(OVERLAY, exist_ok=True)

    # 2a. Kernel modules + MT6631/Goodix firmware + wmtboot/stpbt-bridge/onyx-idme/busybox
    copy_tree(f"{KOUT}/modinst/lib/modules/{kver}", f"{OVERLAY}/lib/modules/{kver}")
    # Overwrite stock mc3416.ko with our ChromeOS iioservice + SW_TABLET_MODE upgraded driver
    mc3416_ko = f"{ROOT}/drivers/mc3416/mc3416.stripped.ko"
    if os.path.exists(mc3416_ko):
        copy_file(mc3416_ko, f"{OVERLAY}/lib/modules/{kver}/kernel/drivers/iio/accel/mc3416.ko", 0o644)
    fw_dst = f"{OVERLAY}/lib/firmware"
    os.makedirs(fw_dst, exist_ok=True)
    for fn in os.listdir(MAINLINE_FW):
        copy_file(os.path.join(MAINLINE_FW, fn), os.path.join(fw_dst, fn), 0o644)
    # Extra firmware aliases requested by MT6631 gen4m driver
    copy_file(f"{MAINLINE_FW}/WIFI_RAM_CODE_soc1_0_1a_1.bin", f"{fw_dst}/WIFI_RAM_CODE_soc1_0_1a_1", 0o644)
    copy_file(f"{MAINLINE_FW}/soc1_0_patch_mcu_1a_1_hdr.bin", f"{fw_dst}/mtsoc1_0_patch_e1_hdr.bin", 0o644)
    write_text(f"{fw_dst}/wifi.cfg", "# gen4m driver defaults\n", 0o644)
    write_text(f"{fw_dst}/txpowerctrl.cfg", "# gen4m driver defaults\n", 0o644)

    copy_file("/home/spring/onyx-mainline/wmtboot", f"{OVERLAY}/usr/sbin/wmtboot", 0o755)
    copy_file("/home/spring/onyx-mainline/stpbt-bridge", f"{OVERLAY}/usr/sbin/stpbt-bridge", 0o755)
    copy_file(f"{MAINLINE_REF}/rootfs/onyx-idme", f"{OVERLAY}/usr/bin/onyx-idme", 0o755)
    bb = f"{DEB_EXT}/usr/bin/busybox" if os.path.exists(f"{DEB_EXT}/usr/bin/busybox") else f"{DEB_EXT}/bin/busybox"
    copy_file(bb, f"{OVERLAY}/usr/sbin/busybox-onyx", 0o755)
    copy_file(f"{MAINLINE_REF}/rootfs/udhcpd-usb0.conf", f"{OVERLAY}/etc/udhcpd-usb0.conf", 0o644)

    # Audio UCM2 + ChromeOS CRAS UCM1 (amazon-onyx + staryu's .2mic.wugtrio alias)
    copy_tree(f"{MAINLINE_REF}/ucm2/amazon-onyx", f"{OVERLAY}/usr/share/alsa/ucm2/conf.d/amazon-onyx")
    write_text(f"{OVERLAY}/usr/share/alsa/ucm/amazon-onyx/amazon-onyx.conf", """Comment "Amazon Fire HD 8 (onyx)"
SectionUseCase."HiFi" {
\tFile "HiFi.conf"
\tComment "Default"
}
""", 0o644)
    write_text(f"{OVERLAY}/usr/share/alsa/ucm/amazon-onyx/HiFi.conf", """SectionVerb {
\tValue {
\t\tFullySpecifiedUCM "1"
\t}
\tEnableSequence [
\t\tcdev "hw:amazononyx"
\t\tcset "name='INT ADDA O03_O04 Switch' on"
\t\tcset "name='O03 I05 Switch' on"
\t\tcset "name='O04 I06 Switch' on"
\t\tcset "name='AIN Mux' 'INT ADC'"
\t\tcset "name='O09 I03 Switch' on"
\t\tcset "name='O10 I04 Switch' on"
\t\tcset "name='Line Out Source' Open"
\t\tcset "name='Handset Source' Open"
\t\tcset "name='Headphone Left Source' DAC"
\t\tcset "name='Headphone Right Source' DAC"
\t\tcset "name='Headphone Volume' 10,10"
\t\tcset "name='Mic Type Mux' ACC"
\t\tcset "name='Mic Volume' 3,3"
\t\tcset "name='Headphone Switch' off"
\t\tcset "name='Speaker Switch' on"
\t]
\tDisableSequence [
\t]
}
SectionDevice."Speaker".0 {
\tValue {
\t\tPlaybackPCM "hw:amazononyx,0"
\t}
\tEnableSequence [
\t\tcdev "hw:amazononyx"
\t\tcset "name='Headphone Switch' off"
\t\tcset "name='Speaker Switch' on"
\t]
\tDisableSequence [
\t\tcdev "hw:amazononyx"
\t\tcset "name='Speaker Switch' off"
\t]
}
SectionDevice."Headphone".0 {
\tValue {
\t\tPlaybackPCM "hw:amazononyx,0"
\t\tJackDev "amazon-onyx Headphone Jack"
\t}
\tEnableSequence [
\t\tcdev "hw:amazononyx"
\t\tcset "name='Speaker Switch' off"
\t\tcset "name='Headphone Switch' on"
\t]
\tDisableSequence [
\t\tcdev "hw:amazononyx"
\t\tcset "name='Headphone Switch' off"
\t]
}
""", 0o644)
    ucm_alias = f"{OVERLAY}/usr/share/alsa/ucm/amazon-onyx.2mic.wugtrio"
    if os.path.lexists(ucm_alias):
        os.unlink(ucm_alias)
    os.symlink("amazon-onyx", ucm_alias)

    # 2b. swtpm + Mesa 25.0.7 Panfrost (keeping staryu's libminigbm.so / libgbm.so.1 untouched!)
    copy_file(f"{DEB_EXT}/usr/bin/swtpm", f"{OVERLAY}/usr/bin/swtpm", 0o755)
    deb_lib = f"{DEB_EXT}/usr/lib/aarch64-linux-gnu"

    # Explicit replacements in /usr/lib64 (swap proprietary libmali EGL/GLESv2 -> Mesa GLVND Panfrost,
    # upgrade libwayland 1.22 -> 1.23 and libelf 0.185 -> 0.192 for Mesa 25.0.7 ABI)
    force_replace_prefixes = (
        "libEGL.so",
        "libEGL_mesa.so",
        "libGLESv2.so",
        "libGLdispatch.so",
        "libgallium-",
        "libwayland-client.so",
        "libwayland-server.so",
        "libelf.so",
        "libelf-",
    )
    skip_prefixes = (
        "libgbm.so",  # NEVER overwrite ChromeOS libminigbm.so!
        "libdrm.so",  # staryu already has libdrm.so.2.124.0
    )

    def install_deb_libs(src_dir):
        if not os.path.isdir(src_dir):
            return
        for fn in os.listdir(src_dir):
            full = os.path.join(src_dir, fn)
            if os.path.isdir(full):
                continue
            if any(fn.startswith(p) for p in skip_prefixes):
                continue
            force = any(fn.startswith(p) for p in force_replace_prefixes)
            if force or (fn not in staryu_lib64):
                copy_file(full, f"{OVERLAY}/usr/lib64/{fn}", None if os.path.islink(full) else 0o755)

    install_deb_libs(deb_lib)
    # swtpm looks for libswtpm_libtpms.so.0; Debian keeps it in a subdirectory
    swtpm_lib = os.path.join(deb_lib, "swtpm", "libswtpm_libtpms.so.0.0.0")
    if os.path.exists(swtpm_lib):
        copy_file(swtpm_lib, f"{OVERLAY}/usr/lib64/libswtpm_libtpms.so.0.0.0", 0o755)
        swtpm_link = f"{OVERLAY}/usr/lib64/libswtpm_libtpms.so.0"
        if os.path.lexists(swtpm_link):
            os.unlink(swtpm_link)
        os.symlink("libswtpm_libtpms.so.0.0.0", swtpm_link)
    # Install our ChromeOS-to-Mesa 25.0.7 Panfrost libgbm shim + libgbm_mesa.so.1
    copy_file(f"{ROOT}/shim/out/libgbm_mesa.so.1", f"{OVERLAY}/usr/lib64/libgbm_mesa.so.1", 0o755)
    copy_file(f"{ROOT}/shim/out/libgbm.so.1.0.0", f"{OVERLAY}/usr/lib64/libgbm.so.1.0.0", 0o755)
    for ln in ["libgbm.so.1", "libgbm.so"]:
        p = f"{OVERLAY}/usr/lib64/{ln}"
        if os.path.lexists(p):
            os.unlink(p)
        os.symlink("libgbm.so.1.0.0", p)

    # DRI & GBM drivers (install in BOTH /usr/lib/aarch64-linux-gnu and /usr/lib64!)
    copy_tree(f"{deb_lib}/dri", f"{OVERLAY}/usr/lib/aarch64-linux-gnu/dri", 0o755)
    copy_tree(f"{deb_lib}/dri", f"{OVERLAY}/usr/lib64/dri", 0o755)
    copy_tree(f"{deb_lib}/gbm", f"{OVERLAY}/usr/lib/aarch64-linux-gnu/gbm", 0o755)
    copy_tree(f"{deb_lib}/gbm", f"{OVERLAY}/usr/lib64/gbm", 0o755)
    # GLVND EGL vendor JSON
    copy_tree(f"{DEB_EXT}/usr/share/glvnd/egl_vendor.d", f"{OVERLAY}/usr/share/glvnd/egl_vendor.d")
    # Mesa drirc defaults
    if os.path.isdir(f"{DEB_EXT}/usr/share/drirc.d"):
        copy_tree(f"{DEB_EXT}/usr/share/drirc.d", f"{OVERLAY}/usr/share/drirc.d")

    # 2c. Disable Chromebook firmware flashing / GSC / EC updaters
    for tool in ["chromeos-firmwareupdate", "chromeos-setgoodfirmware",
                 "chromeos-setgoodkernel", "flashrom", "gsctool"]:
        write_text(f"{OVERLAY}/usr/sbin/{tool}", "#!/bin/bash\nexit 0\n", 0o755)

    # 2d. cros_config_setup (always bind-mount config 0 = staryu tablet profile)
    write_text(f"{OVERLAY}/usr/sbin/cros_config_setup", """#!/bin/bash
set -e
: "${SQUASHFS_IMAGE:=/usr/share/chromeos-config/configfs.img}"
: "${MOUNTPOINT:=/run/chromeos-config}"
CONFIG_INDEX=0
mkdir -p "${MOUNTPOINT}/private" "${MOUNTPOINT}/v1"
mountpoint -q "${MOUNTPOINT}/private" || mount -n -oro,nodev,noexec,nosuid "${SQUASHFS_IMAGE}" "${MOUNTPOINT}/private"
mountpoint -q "${MOUNTPOINT}/v1" || mount -n -obind,ro,nodev,noexec,nosuid "${MOUNTPOINT}/private/v1/chromeos/configs/${CONFIG_INDEX}" "${MOUNTPOINT}/v1"
""", 0o755)

    # 2e. USB debug helper script (called early by chromeos_startup AND kept alive by onyx-debug.conf)
    with open(SSH_PUBKEY, "r") as f:
        pubkey = f.read().strip()
    write_text(f"{OVERLAY}/usr/share/chromeos-ssh-config/keys/authorized_keys", pubkey + "\n", 0o644)

    write_text(f"{OVERLAY}/usr/sbin/onyx-usb-setup", """#!/bin/bash
# Bring up USB gadget NCM (172.16.42.1) + ACM (/dev/ttyGS0) + sshd for live debugging
set +e
g=/sys/kernel/config/usb_gadget/onyx
mount -t configfs none /sys/kernel/config 2>/dev/null || true
if [ ! -d "$g" ]; then
    mkdir -p "$g/strings/0x409" "$g/configs/c.1/strings/0x409"
    echo 0x1d6b > "$g/idVendor"
    echo 0x0104 > "$g/idProduct"
    echo onyx-cros > "$g/strings/0x409/serialnumber"
    echo "Amazon Onyx" > "$g/strings/0x409/manufacturer"
    echo "Fire HD 8 ChromeOS" > "$g/strings/0x409/product"
    echo "NCM+ACM" > "$g/configs/c.1/strings/0x409/configuration"
    mkdir -p "$g/functions/ncm.usb0" "$g/functions/acm.usb0"
    ln -sf "$g/functions/ncm.usb0" "$g/configs/c.1/"
    ln -sf "$g/functions/acm.usb0" "$g/configs/c.1/"
    udc="$(ls /sys/class/udc 2>/dev/null | head -1)"
    [ -n "$udc" ] && echo "$udc" > "$g/UDC"
    sleep 1
fi
ip link set usb0 up 2>/dev/null || true
ip addr show dev usb0 2>/dev/null | grep -q '172.16.42.1/24' || ip addr add 172.16.42.1/24 dev usb0 2>/dev/null || true
pgrep -f 'udhcpd /etc/udhcpd-usb0.conf' >/dev/null 2>&1 || /usr/sbin/busybox-onyx udhcpd /etc/udhcpd-usb0.conf 2>/dev/null || true
iptables -C INPUT -i usb0 -j ACCEPT -w 2>/dev/null || iptables -I INPUT -i usb0 -j ACCEPT -w 2>/dev/null || true
iptables -C OUTPUT -o usb0 -j ACCEPT -w 2>/dev/null || iptables -I OUTPUT -o usb0 -j ACCEPT -w 2>/dev/null || true
mkdir -p /run/sshd /mnt/stateful_partition/etc/ssh
chmod 0755 /run/sshd
if [ ! -f /mnt/stateful_partition/etc/ssh/ssh_host_ed25519_key ]; then
    ssh-keygen -f /mnt/stateful_partition/etc/ssh/ssh_host_ed25519_key -N '' -t ed25519 >/dev/null 2>&1 || true
    ssh-keygen -f /mnt/stateful_partition/etc/ssh/ssh_host_rsa_key -N '' -t rsa >/dev/null 2>&1 || true
fi
if ! pgrep -x sshd >/dev/null 2>&1; then
    /usr/sbin/sshd \
        -h /mnt/stateful_partition/etc/ssh/ssh_host_ed25519_key \
        -h /mnt/stateful_partition/etc/ssh/ssh_host_rsa_key \
        -o AuthorizedKeysFile=/usr/share/chromeos-ssh-config/keys/authorized_keys \
        -o PermitRootLogin=prohibit-password \
        -o StrictModes=no \
        -o UsePAM=no \
        -o Port=22 2>/dev/null || true
fi
# ONYX_WIFI_ROUTE: keep IPv4 default route in main table when shill connects wlan0/wlan1
for wif in wlan1 wlan0; do
    wip=$(ip -4 -o addr show dev "$wif" 2>/dev/null | awk '{print $4}' | head -1)
    if [ -n "$wip" ]; then
        ipaddr="${wip%/*}"
        gw=$(awk '/^nameserver [0-9]/{print $2; exit}' /etc/resolv.conf 2>/dev/null)
        [ -z "$gw" ] && gw="${ipaddr%.*}.1"
        net="${ipaddr%.*}.0/24"
        ip route replace "$net" dev "$wif" src "$ipaddr" 2>/dev/null || true
        ip route replace default via "$gw" dev "$wif" 2>/dev/null || true
        break
    fi
done
""", 0o755)

    # 2f. Brunch-style /sbin/chromeos_startup tailored for Fire HD 8 (mmcblk1)
    write_text(f"{OVERLAY}/sbin/chromeos_startup", r"""#!/bin/bash
set +e
exec 1>>/run/onyx_startup.log 2>&1
echo "=== onyx ChromeOS startup ($(date)) ==="
ldconfig 2>/dev/null || true

mount_or_log() {
    echo "mount $*"
    mount "$@"
}

systemd-tmpfiles --create --remove --boot --prefix /dev --prefix /proc --prefix /run

debugfs_gid=$(grep '^debugfs-access:' /etc/group | cut -d':' -f3)
bpf_gid=$(grep '^bpf-access:' /etc/group | cut -d':' -f3)
mount_or_log -t debugfs -o "nosuid,nodev,noexec,mode=0750,uid=0,gid=${debugfs_gid:-0}" debugfs /sys/kernel/debug
mount_or_log -t tracefs -o nosuid,nodev,noexec,mode=0755 tracefs /sys/kernel/tracing
mount_or_log -t configfs -o nosuid,nodev,noexec configfs /sys/kernel/config
mount_or_log -t bpf -o "nosuid,nodev,noexec,mode=0770,gid=${bpf_gid:-0}" bpf /sys/fs/bpf
mount_or_log -t securityfs -o nosuid,nodev,noexec securityfs /sys/kernel/security
sysctl -q --system || true
mkdir -p /run/namespaces
mount_or_log -o bind /run/namespaces /run/namespaces
mount_or_log --make-private /run/namespaces

# Load onyx hardware kernel modules early so display/GPU/touch/backlight/charging are up before frecon/ui
for mod in mt6370 mt6370-regulator mt6370-backlight mt6370-charger mt6370-adc mt6357-battery \
           tcpci_mt6370 phy-mtk-mipi-dsi-drv panel-jadard-jd9365da-h3 mediatek-drm panfrost \
           goodix_ts mt6779-keypad mt6357-accdet mc3416 ltr501 \
           snd-soc-mt6357 snd-soc-mt8365-pcm mt8365-mt6357; do
    modprobe "$mod" 2>/dev/null || true
done

# Ensure backlight is turned up and visible
for bl in /sys/class/backlight/*; do
    [ -d "$bl" ] || continue
    max=$(cat "$bl/max_brightness" 2>/dev/null || echo 255)
    echo "$((max * 80 / 100))" > "$bl/brightness" 2>/dev/null || true
done

# Detect root disk (e.g. /dev/mmcblk1p3 -> base /dev/mmcblk1p)
root_src=$(findmnt -n -o SOURCE / || echo "/dev/mmcblk1p3")
base_dev="${root_src%?}"
data_partition="${base_dev}1"
oem_partition="${base_dev}8"
echo "root_src=$root_src data_partition=$data_partition oem_partition=$oem_partition"

# Auto-expand STATE partition to full SD partition size on first boot
if [ -b "$data_partition" ]; then
    e2fsck -p "$data_partition" 2>/dev/null || true
    resize2fs "$data_partition" 2>/dev/null || true
    tune2fs -g 20119 -O encrypt "$data_partition" 2>/dev/null || true
    mount -o nosuid,nodev,noexec,noatime,commit=600,discard "$data_partition" /mnt/stateful_partition || \
        mount -o nosuid,nodev,noexec,noatime "$data_partition" /mnt/stateful_partition
fi

if [ -f /mnt/stateful_partition/factory_install_reset ]; then
    echo "Powerwash requested!"
    rm -rf /mnt/stateful_partition/{*,.[!.]*,..?*} 2>/dev/null || true
fi

# Bring up USB debug NCM + ACM + sshd EARLY so we always have live access!
/usr/sbin/onyx-usb-setup || true

if [ -b "$oem_partition" ]; then
    mount_or_log -o ro,nosuid,nodev,noexec "$oem_partition" /usr/share/oem
fi

mkdir -p /mnt/stateful_partition/home /mnt/stateful_partition/encrypted/chronos \
         /mnt/stateful_partition/encrypted/var /mnt/stateful_partition/dev_image \
         /mnt/stateful_partition/onyx/swtpm /mnt/stateful_partition/etc/ssh
chmod 0755 /mnt/stateful_partition/home /mnt/stateful_partition/encrypted \
           /mnt/stateful_partition/encrypted/chronos /mnt/stateful_partition/encrypted/var \
           /mnt/stateful_partition/dev_image /mnt/stateful_partition/onyx/swtpm

systemd-tmpfiles --create --remove --boot --prefix /mnt/stateful_partition || true

mount_or_log -o bind /mnt/stateful_partition/home /home
mount_or_log -o remount,nosuid,nodev,noexec,nosymfollow /home

# Start software TPM 2.0 (swtpm + tpm_vtpm_proxy -> /dev/tpm0 + /dev/tpmrm0)
if [ -f /etc/init/tpm2-simulator.conf ]; then
    initctl start tpm2-simulator || true
fi

mount_or_log -o bind /mnt/stateful_partition/encrypted /mnt/stateful_partition/encrypted
mount_or_log -o bind /mnt/stateful_partition/encrypted/chronos /home/chronos
mount_or_log -o bind /mnt/stateful_partition/encrypted/var /var
rm -rf /var/log
systemd-tmpfiles --create --remove --boot --prefix /home --prefix /var || true
mkdir -p /var/run /var/lock /var/log/ui /var/log/asan
chmod 1777 /var/log/asan
mount_or_log -o bind /run /var/run
mount_or_log -o bind /run/lock /var/lock

for d in /etc/daemon-store/*/; do
    [ -d "$d" ] || continue
    bn=$(basename "$d")
    mkdir -p "/run/daemon-store/$bn" "/run/daemon-store-cache/$bn"
    chmod 0755 "/run/daemon-store/$bn" "/run/daemon-store-cache/$bn"
    mount_or_log -o bind "/run/daemon-store/$bn" "/run/daemon-store/$bn"
    mount_or_log --make-shared "/run/daemon-store/$bn"
    mount_or_log -o bind "/run/daemon-store-cache/$bn" "/run/daemon-store-cache/$bn"
    mount_or_log --make-shared "/run/daemon-store-cache/$bn"
done

mount_or_log -t tmpfs -o nosuid,nodev,noexec media /media
mount_or_log --make-shared /media
systemd-tmpfiles --create --remove --boot --prefix /media || true

mount_or_log -o bind /mnt/stateful_partition/dev_image /usr/local
mount_or_log -o remount,suid,dev,exec /usr/local

# Setup 2 GiB zram swap (crucial on 2 GiB RAM Fire HD 8!)
if [ -e /sys/block/zram0/disksize ] && [ "$(cat /sys/block/zram0/disksize)" = "0" ]; then
    echo zstd > /sys/block/zram0/comp_algorithm 2>/dev/null || echo lz4 > /sys/block/zram0/comp_algorithm 2>/dev/null || true
    echo 2147483648 > /sys/block/zram0/disksize 2>/dev/null || true
    mkswap /dev/zram0 2>/dev/null && swapon -p 100 /dev/zram0 2>/dev/null || true
fi
sysctl -w vm.swappiness=100 2>/dev/null || true

# Copy startup log to /var/log for easy inspection
cp /run/onyx_startup.log /var/log/onyx_startup.log 2>/dev/null || true
echo "=== onyx ChromeOS startup done ==="
exit 0
""", 0o755)

    # 2g. Upstart jobs: tpm2-simulator, cr50 no-ops, onyx-wifi, onyx-debug, disable console-ttyS0
    write_text(f"{OVERLAY}/etc/init/tpm2-simulator.conf", """description "Software TPM 2.0 (swtpm + tpm_vtpm_proxy) for onyx"
stop on stopping boot-services and stopped trunksd
oom score -100
respawn

pre-start script
  mkdir -p -m 755 /mnt/stateful_partition/onyx/swtpm
end script

expect fork

script
  /usr/bin/swtpm chardev --daemon --vtpm-proxy --tpm2 \
    --tpmstate dir=/mnt/stateful_partition/onyx/swtpm \
    --ctrl type=tcp,port=10001 --flags startup-clear
  for i in 1 2 3 4 5 6 7 8 9 10; do
    [ -c /dev/tpm0 ] && break
    sleep 1
  done
end script

post-stop script
  pkill -x swtpm || true
  sync
end script
""", 0o644)

    write_text(f"{OVERLAY}/etc/init/cr50-update.conf", """description "No-op cr50-update on onyx (using swtpm)"
start on started boot-services
task
script
  exit 0
end script
""", 0o644)

    write_text(f"{OVERLAY}/etc/init/cr50-result.conf", """description "No-op cr50-result on onyx (using swtpm)"
start on stopped cr50-update
task
script
  exit 0
end script
""", 0o644)

    write_text(f"{OVERLAY}/etc/init/console-ttyS0.conf", "# Disabled on onyx\n", 0o644)

    write_text(f"{OVERLAY}/etc/init/onyx-wifi.conf", """description "MediaTek MT6631 internal Wi-Fi bringup on Fire HD 8 (onyx)"
start on started boot-services
task
script
  exec >/var/log/onyx-wifi.log 2>&1
  echo "=== Starting MT6631 Wi-Fi ==="
  modprobe wmt_drv || true
  WMTBOOT_SKIP_CLEANUP=1 timeout 60 /usr/sbin/wmtboot init 0x23 || true
  modprobe wmt_chrdev_wifi || true
  modprobe wlan_drv_gen4m || true
  timeout 60 /usr/sbin/wmtboot on || true
  # Set hardware MAC from Amazon IDME if wlan0 appeared
  mac=$(/usr/bin/onyx-idme mac_addr 2>/dev/null | sed -n 's/^\\([0-9A-Fa-f]\\{12\\}\\)$/\\1/p' | sed 's/../&:/g; s/:$//')
  if [ -n "$mac" ] && ip link show wlan0 >/dev/null 2>&1; then
    ip link set wlan0 down 2>/dev/null || true
    ip link set wlan0 address "$mac" 2>/dev/null || true
    ip link set wlan0 up 2>/dev/null || true
  fi
  ip link show
end script
""", 0o644)

    write_text(f"{OVERLAY}/etc/init/onyx-debug.conf", """description "Keep USB gadget NCM SSH (172.16.42.1) and ACM serial shell alive"
start on started boot-services
respawn
script
  # Spawn root shell on /dev/ttyGS0 if present
  if [ -c /dev/ttyGS0 ]; then
    (while true; do /sbin/agetty -n -l /bin/bash 115200 ttyGS0 linux 2>/dev/null || sleep 2; done) &
  fi
  while true; do
    /usr/sbin/onyx-usb-setup
    sleep 5
  done
end script
""", 0o644)

    # 2h. Patch /etc/init/iptables.conf, /usr/share/cros/init/ui-pre-start, and /usr/share/cros/init/cras.sh
    ipt_orig = subprocess.run(["debugfs", "-R", "cat /etc/init/iptables.conf", roota],
                              capture_output=True, text=True, check=True).stdout
    ipt_patched = ipt_orig.replace(
        "iptables -I OUTPUT -o lo -j ACCEPT -w",
        "iptables -I OUTPUT -o lo -j ACCEPT -w\n"
        "  iptables -I INPUT -i usb0 -j ACCEPT -w\n"
        "  iptables -I OUTPUT -o usb0 -j ACCEPT -w"
    )
    write_text(f"{OVERLAY}/etc/init/iptables.conf", ipt_patched, 0o644)

    uip_orig = subprocess.run(["debugfs", "-R", "cat /usr/share/cros/init/ui-pre-start", roota],
                              capture_output=True, text=True, check=True).stdout
    uip_patched = uip_orig.replace(
        'echo "-1" > "${CONTAINER_CGROUP_DIR}/cpu.cfs_quota_us"',
        'echo "-1" > "${CONTAINER_CGROUP_DIR}/cpu.cfs_quota_us" 2>/dev/null || true'
    )
    write_text(f"{OVERLAY}/usr/share/cros/init/ui-pre-start", uip_patched, 0o755)

    cras_orig = subprocess.run(["debugfs", "-R", "cat /usr/share/cros/init/cras.sh", roota],
                               capture_output=True, text=True, check=True).stdout
    cras_lines = [l for l in cras_orig.splitlines() if "cpuset/user_space/media/tasks" not in l]
    cras_init = """# ONYX_AUDIO_INIT: enable MT8365 DPCM + MT6357 speaker/mic path before cras opens hw:0,0
amixer -c 0 cset "name=INT ADDA O03_O04 Switch" on >/dev/null 2>&1 || true
amixer -c 0 cset "name=O03 I05 Switch" on >/dev/null 2>&1 || true
amixer -c 0 cset "name=O04 I06 Switch" on >/dev/null 2>&1 || true
amixer -c 0 cset "name=AIN Mux" "INT ADC" >/dev/null 2>&1 || true
amixer -c 0 cset "name=O09 I03 Switch" on >/dev/null 2>&1 || true
amixer -c 0 cset "name=O10 I04 Switch" on >/dev/null 2>&1 || true
amixer -c 0 cset "name=Line Out Source" Open >/dev/null 2>&1 || true
amixer -c 0 cset "name=Handset Source" Open >/dev/null 2>&1 || true
amixer -c 0 cset "name=Headphone Left Source" DAC >/dev/null 2>&1 || true
amixer -c 0 cset "name=Headphone Right Source" DAC >/dev/null 2>&1 || true
amixer -c 0 cset "name=Headphone Volume" 10,10 >/dev/null 2>&1 || true
amixer -c 0 cset "name=Mic Type Mux" ACC >/dev/null 2>&1 || true
amixer -c 0 cset "name=Mic Volume" 3,3 >/dev/null 2>&1 || true
amixer -c 0 cset "name=Headphone Switch" off >/dev/null 2>&1 || true
amixer -c 0 cset "name=Speaker Switch" on >/dev/null 2>&1 || true
"""
    write_text(f"{OVERLAY}/usr/share/cros/init/cras.sh", cras_init + "\n".join(cras_lines) + "\n", 0o755)

    # Patch /etc/init/iioservice.conf + udev rule for mc3416 accelerometer & ltr559 ALS
    write_text(f"{OVERLAY}/etc/udev/rules.d/99-onyx-iio.rules", """SUBSYSTEM=="iio", ATTR{name}=="mc3416", GROUP="iioservice", MODE="0660", RUN+="/bin/sh -c 'chown -R iioservice:iioservice /sys%p/buffer /sys%p/scan_elements /sys%p/trigger /sys%p/sampling_frequency 2>/dev/null || true; chmod -R g+rwX /sys%p/buffer /sys%p/scan_elements /sys%p/trigger /sys%p/sampling_frequency 2>/dev/null || true; echo boottime > /sys%p/current_timestamp_clock 2>/dev/null || true'"
SUBSYSTEM=="iio", ATTR{name}=="iioservice-*", RUN+="/bin/sh -c 'chown -R iioservice:iioservice /sys%p/sampling_frequency 2>/dev/null || true; chmod g+rw /sys%p/sampling_frequency 2>/dev/null || true'"
""", 0o644)

    iio_orig = subprocess.run(["debugfs", "-R", "cat /etc/init/iioservice.conf", roota],
                              capture_output=True, text=True, check=True).stdout
    iio_pre = """
# ONYX_IIO_PERMS: grant iioservice ownership and boottime clock on mc3416 & ltr559 before launch
pre-start script
  for d in /sys/bus/iio/devices/iio:device*; do
    [ -f "$d/name" ] || continue
    n=$(cat "$d/name" 2>/dev/null)
    if [ "$n" = "mc3416" ] || [ "$n" = "ltr559" ]; then
      bn=$(basename "$d")
      chown iioservice:iioservice "/dev/$bn" 2>/dev/null || true
      chmod 0660 "/dev/$bn" 2>/dev/null || true
      echo boottime > "$d/current_timestamp_clock" 2>/dev/null || true
      chown -R iioservice:iioservice "$d/buffer" "$d/scan_elements" "$d/trigger" "$d/events" "$d/sampling_frequency" 2>/dev/null || true
      chmod -R g+rwX "$d/buffer" "$d/scan_elements" "$d/trigger" "$d/events" "$d/sampling_frequency" 2>/dev/null || true
    fi
  done
  for t in /sys/bus/iio/devices/trigger*; do
    [ -f "$t/name" ] || continue
    case "$(cat "$t/name" 2>/dev/null)" in
      iioservice-*)
        chown iioservice:iioservice "$t/sampling_frequency" 2>/dev/null || true
        chmod 0664 "$t/sampling_frequency" 2>/dev/null || true
        ;;
    esac
  done
end script
"""
    iio_patched = iio_orig.replace("exec minijail0", iio_pre + "\nexec minijail0", 1)
    write_text(f"{OVERLAY}/etc/init/iioservice.conf", iio_patched, 0o644)

    # Disable heavy/unused daemons on 2 GiB Wi-Fi-only Fire HD 8
    for svc in [
        "modemmanager", "modemfwd", "hermes",
        "arc-manager", "arc-keymintd", "vtpmd",
        "update-engine", "dlcservice", "ml-service",
        "secagentd", "secanomalyd", "anomaly-detector",
        "crash-sender", "crash-reporter", "traced", "traced_probes",
    ]:
        write_text(f"{OVERLAY}/etc/init/{svc}.override", "manual\n", 0o644)

    # 2i. /etc/chrome_dev.conf for Panfrost GPU rasterization + 2 GiB RAM tune + tablet UI
    write_text(f"{OVERLAY}/etc/chrome_dev.conf", """# Amazon Fire HD 8 (onyx) ChromeOS flags — Panfrost GPU rasterization + 2GiB RAM tune
EGL_PLATFORM=surfaceless
LIBGL_DRIVERS_PATH=/usr/lib64/dri
GBM_BACKENDS_PATH=/usr/lib64/gbm
MESA_SHADER_CACHE_DISABLE=true
!--gpu-sandbox-start-early
!--enable-arcvm
!--arc-availability=officially-supported
!--ml_service=enabled
!--ondevice_handwriting=use_rootfs
!--ondevice_document_scanner=use_rootfs
--arc-availability=none
--ignore-gpu-blocklist
--enable-gpu-rasterization
--enable-oop-rasterization
--ash-debug-shortcuts
--gpu-sandbox-failures-fatal=no
--disable-gpu-sandbox
--force-tablet-power-button
--enable-virtual-keyboard
--disable-features=FederatedService,SmartDim,ArcAdbSideloading
""", 0o644)

    # 3. Inject entire overlay into onyx-root-a.img via debugfs -w (preserving all existing files/UIDs/xattrs!)
    print("=== [3/5] Injecting overlay into onyx-root-a.img via debugfs ===", flush=True)
    cmds = []
    # Collect directories first (sorted shallow to deep)
    dirs = []
    files = []
    symlinks = []
    for dirpath, dirnames, filenames in os.walk(OVERLAY):
        rel_dir = os.path.relpath(dirpath, OVERLAY)
        if rel_dir != ".":
            dirs.append("/" + rel_dir)
        for dn in list(dirnames):
            src = os.path.join(dirpath, dn)
            if os.path.islink(src):
                dst = "/" + (dn if rel_dir == "." else f"{rel_dir}/{dn}")
                symlinks.append((os.readlink(src), dst))
                dirnames.remove(dn)
        for fn in filenames:
            src = os.path.join(dirpath, fn)
            dst = "/" + (fn if rel_dir == "." else f"{rel_dir}/{fn}")
            if os.path.islink(src):
                symlinks.append((os.readlink(src), dst))
            else:
                files.append((src, dst, os.stat(src).st_mode & 0o7777))

    # Query which dirs/files already exist in ROOT-A in one read-only debugfs pass
    # so we NEVER issue redundant mkdir (which triggers an e2fsprogs debugfs orphan-inode bug!)
    # or unnecessary rm commands.
    old_libs = [
        "/usr/lib64/libEGL.so.1.4.0", "/usr/lib64/libEGL.so.1", "/usr/lib64/libEGL.so",
        "/usr/lib64/libGLESv2.so.2.1.0", "/usr/lib64/libGLESv2.so.2", "/usr/lib64/libGLESv2.so",
        "/usr/lib64/libwayland-client.so.0.22.0", "/usr/lib64/libwayland-client.so.0",
        "/usr/lib64/libwayland-server.so.0.22.0", "/usr/lib64/libwayland-server.so.0",
        "/usr/lib64/libelf-0.185.so", "/usr/lib64/libelf.so.1",
        "/usr/lib64/libminigbm.so.1.0.0", "/usr/lib64/libgbm.so.1.0.0", "/usr/lib64/libgbm.so.1", "/usr/lib64/libgbm.so",
        "/usr/share/vulkan/icd.d/mali_icd.json",
    ]
    probe_paths = sorted(set(dirs + [dst for _, dst, _ in files] + [dst for _, dst in symlinks] + old_libs))
    probe_file = f"{OUT}/debugfs-probe.txt"
    write_text(probe_file, "\n".join(f'stat "{p}"' for p in probe_paths) + "\n")
    pr = subprocess.run(["debugfs", "-f", probe_file, roota], capture_output=True, text=True)
    # Parse stdout/stderr: debugfs prints "debugfs: stat ..." or error to stderr for missing paths
    missing_paths = set()
    for line in pr.stderr.splitlines():
        if "File not found" in line:
            # Format: "/path/here: File not found by ext2_lookup"
            p = line.split(":", 1)[0].strip()
            if p.startswith("/"):
                missing_paths.add(p)
    existing_paths = set(probe_paths) - missing_paths
    print(f"  Pre-check: {len(existing_paths)} paths already exist, {len(missing_paths)} new paths")

    for d in sorted(dirs):
        if d not in existing_paths:
            cmds.append(f'mkdir "{d}"')
            cmds.append(f'set_inode_field "{d}" uid 0')
            cmds.append(f'set_inode_field "{d}" gid 0')

    # Remove old colliding libEGL / libGLESv2 / libwayland / libelf files before writing replacements
    for old_lib in old_libs:
        if old_lib in existing_paths:
            cmds.append(f'rm "{old_lib}"')
            existing_paths.discard(old_lib)

    for src, dst, mode in files:
        if dst in existing_paths:
            cmds.append(f'rm "{dst}"')
        cmds.append(f'write "{src}" "{dst}"')
        cmds.append(f'set_inode_field "{dst}" uid 0')
        cmds.append(f'set_inode_field "{dst}" gid 0')
        cmds.append(f'set_inode_field "{dst}" mode 0{0o100000 | mode:o}')

    for target, dst in symlinks:
        if dst in existing_paths:
            cmds.append(f'rm "{dst}"')
        cmds.append(f'symlink "{dst}" "{target}"')
        cmds.append(f'set_inode_field "{dst}" uid 0')
        cmds.append(f'set_inode_field "{dst}" gid 0')

    cmd_file = f"{OUT}/debugfs-cmds.txt"
    write_text(cmd_file, "\n".join(cmds) + "\n")
    print(f"  Executing {len(files)} file writes + {len(symlinks)} symlinks + {sum(1 for d in dirs if d not in existing_paths)} new dirs...")
    r = subprocess.run(["debugfs", "-w", "-f", cmd_file, roota], capture_output=True, text=True)
    errs = [l for l in r.stderr.splitlines() if l.strip() and not l.startswith("debugfs ")]
    if errs:
        print("  debugfs stderr (first 20):")
        for e in errs[:20]:
            print("   ", e)
    run(["e2fsck", "-fn", roota])

    # 4. Build onyx-boot.img (128 MiB ext4, label pmos_root -> U-Boot boot_sd!)
    print("=== [4/5] Building onyx-boot.img (pmos_root) and onyx-state.img (STATE) ===", flush=True)
    boot_dir = f"{OUT}/boot-tree"
    if os.path.exists(boot_dir):
        shutil.rmtree(boot_dir)
    os.makedirs(f"{boot_dir}/boot/extlinux", exist_ok=True)
    copy_file(img_path, f"{boot_dir}/boot/Image", 0o644)
    copy_file(dtb_path, f"{boot_dir}/boot/mt8168-amazon-onyx-2g.dtb", 0o644)
    write_text(f"{boot_dir}/boot/extlinux/extlinux.conf", """default onyx-cros
timeout 1
label onyx-cros
\tkernel /boot/Image
\tfdt /boot/mt8168-amazon-onyx-2g.dtb
\tappend console=tty0 root=/dev/mmcblk1p3 rootwait rw cros_debug enforcing=0 lsm=selinux audit=0 loglevel=7 net.ifnames=0 thp_anon=64K:always panic=10
""", 0o644)

    boot_img = f"{OUT}/onyx-boot.img"
    if os.path.exists(boot_img):
        os.unlink(boot_img)
    run(["unshare", "--map-auto", "--map-root-user", "--",
         "mke2fs", "-q", "-t", "ext4", "-O", "^metadata_csum,^orphan_file",
         "-L", "pmos_root", "-d", boot_dir, boot_img, "128M"])

    # Build initial STATE ext4 image (256 MiB, auto-resized to 48 GiB on first boot!)
    state_dir = f"{OUT}/state-tree"
    if os.path.exists(state_dir):
        shutil.rmtree(state_dir)
    for sub in ["home", "encrypted/chronos", "encrypted/var", "dev_image", "onyx/swtpm", "etc/ssh"]:
        os.makedirs(f"{state_dir}/{sub}", exist_ok=True)
    # Pre-generate SSH host keys so sshd starts instantaneously on first boot!
    run(["ssh-keygen", "-q", "-f", f"{state_dir}/etc/ssh/ssh_host_ed25519_key", "-N", "", "-t", "ed25519"])
    run(["ssh-keygen", "-q", "-f", f"{state_dir}/etc/ssh/ssh_host_rsa_key", "-N", "", "-t", "rsa"])

    state_img = f"{OUT}/onyx-state.img"
    if os.path.exists(state_img):
        os.unlink(state_img)
    run(["unshare", "--map-auto", "--map-root-user", "--",
         "mke2fs", "-q", "-t", "ext4", "-b", "4096", "-O", "encrypt,^metadata_csum,^orphan_file",
         "-L", "H-STATE", "-d", state_dir, state_img, "512M"])

    # 5. Convert images to Android sparse format for fast U-Boot fastboot flashing
    print("=== [5/5] Converting images to Android sparse (.simg) for fastboot ===", flush=True)
    run(["img2simg", roota, f"{FLASH}/roota.simg"])
    run(["img2simg", boot_img, f"{FLASH}/boot.simg"])
    run(["img2simg", state_img, f"{FLASH}/state.simg"])
    run(["img2simg", f"{STARYU}/OEM.img", f"{FLASH}/oem.simg"])

    print("\n=== DONE! Ready to flash to microSD (mmc 1) ===")
    for fn in ["roota.simg", "boot.simg", "state.simg", "oem.simg"]:
        sz = os.path.getsize(f"{FLASH}/{fn}") / (1024 * 1024)
        print(f"  {FLASH}/{fn}: {sz:.1f} MiB")

if __name__ == "__main__":
    main()
