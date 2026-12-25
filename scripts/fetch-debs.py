#!/usr/bin/env python3
import urllib.request, gzip, os, subprocess, sys

mirror = "http://deb.debian.org/debian"
idx_path = "/home/spring/onyx-chromeos/deb/Packages.gz"
deb_dir = "/home/spring/onyx-chromeos/deb/pkgs"
ext_dir = "/home/spring/onyx-chromeos/deb/extracted"
os.makedirs(deb_dir, exist_ok=True)
os.makedirs(ext_dir, exist_ok=True)

pkgs = {}
cur = {}
with gzip.open(idx_path, "rt", encoding="utf-8", errors="replace") as f:
    for line in f:
        line = line.rstrip("\n")
        if not line:
            if "Package" in cur:
                pkgs[cur["Package"]] = cur
            cur = {}
        elif ": " in line:
            k, v = line.split(": ", 1)
            cur[k] = v

want = [
    "swtpm", "swtpm-libs", "libtpms0", "libseccomp2", "busybox-static",
    "libegl-mesa0", "libegl1", "libgles2", "libglvnd0", "libgl1-mesa-dri",
    "mesa-libgallium", "libgbm1",
]
# Check their Depends and also print any extra shared libs we might need
for n in want:
    deps = pkgs[n].get("Depends", "")
    print(f"{n:20s}: {deps}")

# Also include likely missing runtime libs for mesa-libgallium
extras = [
    "libdrm-amdgpu1", "libdrm-radeon1", "libdrm-nouveau2",
    "libsensors5", "libllvm19", "libz3-4", "libedit2", "libstdc++6",
    "libxcb-dri3-0", "libxcb-present0", "libxcb-sync1", "libxcb-xfixes0",
    "libxshmfence1", "libxcb-randr0", "libxcb-shm0", "libx11-xcb1",
    "libxcb1", "libx11-6", "libxcb-glx0", "libxext6", "libxfixes3",
    "libxxf86vm1", "libxau6", "libxdmcp6", "libffi8",
    "libwayland-client0", "libwayland-server0", "libelf1t64",
]

to_dl = list(want)
for e in extras:
    if e in pkgs:
        to_dl.append(e)
    else:
        print(f"  (skip optional {e}: not in index)")

for n in to_dl:
    fn = pkgs[n]["Filename"]
    out = os.path.join(deb_dir, os.path.basename(fn))
    if not os.path.exists(out):
        sz = int(pkgs[n].get("Size", 0)) // 1024
        print(f"Downloading {n} ({sz} KB)...")
        urllib.request.urlretrieve(f"{mirror}/{fn}", out)

print("All .debs downloaded!")
