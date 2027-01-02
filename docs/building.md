# Building TECHO5 Dot yourself

Most installs don't need any of this: `tools/install-dot.py` and Home Assistant's update card use the
signed releases. **The Echo Dot 5th gen needs one step of it.** `tools/install-cannoli.py` builds the unit's
slot-B image on your computer, and that takes the inputs of [step 2](#2-fetch-the-inputs). The patched
`wpa_supplicant` and `cannoli_hwfixup.ko` come from the release's root filesystem. To build those yourself, see
[The Echo Dot 5th gen's slot-B image](#the-echo-dot-5th-gens-slot-b-image). Otherwise this page is for changing the daemon, the kernel or the root filesystem.

## 1. Set up your computer

Everything is Go, Python 3 and bash. The kernel and bluez-alsa build on Linux.

**Linux** (Ubuntu 24.04 or Debian; other distributions have the same packages under similar names):

```
sudo apt install git python3 build-essential bc bison flex libssl-dev curl xz-utils bzip2 pkgconf
```

`pkgconf` gives `/usr/bin/pkg-config`, which `build-wpa-supplicant.sh` runs by full path. Ubuntu
26.04 works too (Python 3.14, Rust coreutils; the scripts here sort and compare in the C locale, and
need no Python 2).

and Go 1.26 or later from [go.dev/dl](https://go.dev/dl/) (distribution packages are often older).

**Fedora 44:** For the Echo Dot 5th gen kernel modules, install `openssl-devel-engine` alongside
`openssl-devel` (`sudo dnf install openssl-devel openssl-devel-engine`). Fedora packages the
[ENGINE headers](https://packages.fedoraproject.org/pkgs/openssl/openssl-devel-engine/) separately.
Without them the kernel build stops at `scripts/extract-cert.c` with
`fatal error: openssl/engine.h: No such file or directory`.

**Windows:** install [Git for Windows](https://git-scm.com/download/win) (Git Bash runs the `.sh`
scripts), [Go](https://go.dev/dl/) and [Python 3](https://www.python.org/downloads/). For the kernel
and bluez-alsa, install WSL with Ubuntu (`wsl --install -d Ubuntu`) and the Linux packages above inside
it. On Windows, type `python` where this page says `python3`.

**macOS:** `xcode-select --install` (git, bash, Python 3), then `brew install go`. Everything but the
kernel and bluez-alsa builds on macOS; for those two, use a Linux machine or virtual machine, or the
release's kernel and root filesystem.

Get the code. The Dot's daemon lives in TECHO5, so both repositories go side by side:

```
git clone https://github.com/HuskerMinion/techo5
git clone https://github.com/HuskerMinion/techo5-dot
cd techo5-dot
```

## 2. Fetch the inputs

```
python3 ../techo5/tools/fetch-inputs.py --device dot --dot . --out inputs
```

That fills `inputs/` (git-ignored) with Alpine's base image, `busybox.static`, the wake word models, and
the packages in [tools/linux/packages-rescue.txt](../tools/linux/packages-rescue.txt) (`apks-dot/`: the
rescue environment's Wi-Fi, SSH and firewall), [tools/linux/packages-bt.txt](../tools/linux/packages-bt.txt)
(`apks-bt-dot/`: BlueZ, bluez-alsa's libraries and codecs) and
[tools/linux/packages-rootfs.txt](../tools/linux/packages-rootfs.txt) (`apks-rootfs-dot/`: what only the
running system needs, which the rescue initramfs is too small to carry), and
[tools/linux/packages-hotspot.txt](../tools/linux/packages-hotspot.txt) (`apks-hotspot-dot/`: the sign-in
hotspot's dnsmasq, on the images of the Dots that open one, all but the Echo Dot 5th gen's) and
[tools/linux/packages-donut.txt](../tools/linux/packages-donut.txt) (`apks-donut-dot/`: what only the Echo
Dot 3rd gen's and the Echo Input's image carries, the sign-in hotspot's hostapd).

No firmware is an input: each Dot adopts its own from its Fire OS system partition into the slot store
on first boot (`tools/linux/rootfs/etc/techo5/boot.sh`).

## 3. The daemon and tools

In bash (Linux, macOS, or Git Bash on Windows):

```
export GOOS=linux GOARCH=arm GOARM=7 CGO_ENABLED=0
(cd ../techo5/echod && go build -tags dot -o ../../techo5-dot/bin/echod-dot ./cmd/echod)
(cd ../techo5/echod && go build -o ../../techo5-dot/build/btbridge/btbridge ./cmd/btbridge)   # for the Echo Dot 5th gen's rescue Bluetooth payload (read from build/btbridge/, not bin/)
go build -o bin/wmtup ./cmd/wmtup
go build -o bin/ubiblock ./cmd/ubiblock   # for install-cannoli.py from TWRP and cannoli-boot-default.py --ssh
unset GOOS GOARCH GOARM CGO_ENABLED
```

The root filesystems carry no `btbridge` or `ubiblock` of their own: echod is both (TECHO5's
`echod/cmd/internal/multicall`), and `build-dot-rootfs.py` makes `/usr/local/bin/btbridge` (every board but the
Echo Pop) and `/usr/local/bin/ubiblock` (the Echo Dot 5th gen) hard links to `/usr/local/bin/echod`, stopping when
the daemon does not carry them. It also leaves out what the packages bring that nothing on the board uses
(`DROP_UNUSED`: `eapol_test`, `btmon`, `apk`, `mke2fs`, the GObject introspection files and a few libraries no program
loads; `e2fsck` on the Echo Dot 5th gen and Echo Dot 4th gen, whose userdata is UBIFS; and spandsp with its image
libraries on the armv7 boards), makes
`/bin/busybox` a hard link to the static busybox, and reads the tarball back to check that every library a program
needs is in it (`tools/linux/elfdeps.py`).

The vendor-wake helpers (`pryon_stream` and `vendorwake-exec`, installed at
`/usr/local/lib/techo5/` in every Dot root filesystem) are built in TECHO5 with the Android NDK
(`NDK=/path/to/ndk bash ../techo5/tools/vendorwake/build.sh`), writing to
`../techo5/tools/vendorwake/out/`; `build-dot-rootfs.py` looks in `bin/` and there (and runs
`build.sh` on Linux when they are missing, failing if the NDK is absent).

`--board laser` builds three more small programs with the same NDK, from
[tools/linux/rcp](../tools/linux/rcp), for the [Echo 4th gen's radio](laser-details.md#zigbee-and-thread-radio).
It finds the NDK in `--ndk`, `$NDK`, `$ANDROID_NDK_HOME` or `~/Android/Sdk/ndk/28.2.13676358`.

AirPlay 2 comes from TECHO5's `tools/linux/build-shairport-sync.sh` (Linux or WSL, with zig), which writes
`bin/techo5-shairport-sync-arm` and `bin/techo5-nqptp-arm` there. Copy them into this repository's `bin/` as
`techo5-shairport-sync` and `techo5-nqptp`; without them the image has the classic AirPlay receiver only, and
`tools/release-dot.ps1` refuses to publish it.

## 4. The Bluetooth kernel (Linux)

The stock Fire OS kernel has no Bluetooth stack. [tools/linux/build-kernel.sh](../tools/linux/build-kernel.sh)
rebuilds it from Amazon's GPL source for Fire OS 6574.1 with Bluetooth added and the security backports
in [tools/linux/kernel-patches](../tools/linux/kernel-patches). It downloads the source, the upstream
Bluetooth files and the toolchain itself; the header explains each. On Linux, or inside WSL's Ubuntu:

```
bash tools/linux/build-kernel.sh          # -> build/kernel/zImage-dtb
```

`--board radar` builds the Echo 2nd gen's instead, into `build/kernel-radar/`
([hardware-radar.md](hardware-radar.md)). A release carries both.

The Echo 2nd gen's optional Linux 6.1 kernel (LibreEcho's) needs the Arm GNU Toolchain
(`arm-none-linux-gnueabihf`) on PATH:

```
bash tools/linux/build-kernel-61.sh       # -> build/kernel-61/techo5-dot-kernel-61-radar.zImage-dtb
bash tools/linux/build-kernel-61.sh --source-only --source-tarball build/kernel-61/techo5-dot-kernel-61-radar-source.tar.xz  # its source, which release-dot.ps1 ships beside it
```

A release carries it too (`release-dot.ps1 -KernelRadar61`).

## 5. bluez-alsa (Linux)

Alpine's `bluealsa` crashes at start-up on the Dot. [tools/linux/build-bluealsa.sh](../tools/linux/build-bluealsa.sh)
builds 4.3.1 the way Alpine does, plus the upstream fix, from checksummed downloads. It leaves out mSBC
(wideband speech on Bluetooth calls, which the Dot doesn't use), so it doesn't need spandsp:

```
bash tools/linux/build-bluealsa.sh        # -> build/bluealsa/bluealsa
```

Skipping steps 4 and 5? Take the release's kernel (the installer's default), and its bluez-alsa out of
the release's root filesystem (`usr/bin/bluealsa` in `techo5-dot-rootfs.tar.gz`).

### The Echo Dot 3rd gen's Bluetooth modules and wpa_supplicant (Linux)

The Echo Dot 3rd gen keeps its own kernel, so it needs no kernel from step 4. Its Bluetooth stack is
built as modules for that kernel instead, and its wpa_supplicant carries one fix
([hardware-donut.md](hardware-donut.md)):

```
bash tools/linux/build-bt-modules.sh --source-tarball build/techo5-donut-bt-modules-source.tar.xz
mkdir -p build/bt-modules && cp /tmp/techo5-donut-kernel/modules/*.ko build/bt-modules/
bash tools/linux/build-wpa-supplicant.sh  # -> build/wpa_supplicant/wpa_supplicant
```

The 2019 Echo Dot 3rd gen runs the same root filesystem on a 32-bit kernel, which needs the same modules built for it
([hardware-crumpet.md](hardware-crumpet.md#bluetooth)). They go in the image beside the others; without them that Dot
has no Bluetooth audio:

```
bash tools/linux/build-crumpet-bt-modules.sh --source-tarball build/techo5-crumpet-bt-modules-source.tar.xz
mkdir -p build/crumpet-bt-modules && cp /tmp/techo5-crumpet-kernel/modules/*.ko build/crumpet-bt-modules/
```

### The Echo Dot 4th gen's kernel modules (Linux)

The Echo Dot 4th gen keeps Amazon's 4.9 kernel too, and its Bluetooth stack is built the same way. You need a Dot 4's own
`boot.img` and stock modules, because every symbol the new modules use is compared with that kernel. The model with
clock has its own build of the kernel, so the script needs that `boot.img` too: `install-ganache.py --dry-run` leaves it
in `ganache-work/img/`. The Echo 4th gen takes the same modules, so its `boot.img` is compared as well:
`install-laser.py --dry-run` leaves it in `laser-work/img/`. The same run builds `t5_dsphold.ko`, the restart fix
for the model with clock and the Echo 4th gen
([tools/linux/dsphold](../tools/linux/dsphold)). The script's header says where the sources and the compiler come from:

```
AMZ_TARBALL=... MAINLINE=... STABLE=... TOOLCHAIN=... \
  bash tools/linux/build-brownie-bt-modules.sh --source-tarball build/techo5-brownie-bt-modules-source.tar.xz \
  --clock-boot <ganache boot.img> --laser-boot <laser boot.img> <stock boot.img> <stock module>...   # -> build/brownie-bt-modules
```

## 6. The root filesystem

```
python3 tools/linux/build-dot-rootfs.py --daemon bin/echod-dot --release v0.0.0-test --out build/rootfs.tar.gz
```

For the Echo 3rd gen, build the daemon with `-tags dot,donut,pascal` and add `--board pascal`. It's the Echo Dot 3rd gen's
image with its own daemon, and takes the same files, with the 2019 Dot's Bluetooth modules.

For the Echo Dot 3rd gen, build the daemon with `-tags dot,donut` and add `--board donut`; it takes
the modules and wpa_supplicant from `build/` and adds
[tools/linux/rootfs-donut](../tools/linux/rootfs-donut) over the Dot 2's files. The Echo Input runs
that same build and root filesystem.

[mkrootfs.py](../tools/linux/mkrootfs.py) unpacks the Alpine base and the packages, adds the binaries
and [tools/linux/rootfs](../tools/linux/rootfs), and writes the tarball with root ownership. It needs no
root, QEMU or Linux.

Spotify Connect and AirPlay 2 are in the image only if `bin/` has their programs: TECHO5's
`tools/linux/build-librespot.sh` output as `bin/techo5-librespot`, and the output of
`build-shairport-sync.sh` as `bin/techo5-shairport-sync` and `bin/techo5-nqptp`. Without them the script
says so and builds the image without that feature.

The 64-bit images on Linux 6.18 (`--board churro` for the Echo Pop, `--board brownie618` for the Echo Dot
4th gen) stop instead. They need `bin/techo5-librespot` and, for AirPlay 2, the output of
`build-shairport-sync.sh -a arm64` as `bin/techo5-shairport-sync-arm64` and `bin/techo5-nqptp-arm64`.
`release-dot.ps1` needs the same files to build the Echo Pop's image.

`release-dot.ps1` gives the Echo Dot 4th and 5th gen a smaller Spotify Connect program, because their update
must fit beside Fire OS. It takes it from `bin/techo5-librespot-small`. TECHO5's
`tools/linux/build-librespot.sh -o <that path>` writes it.

### The Echo Plus 2nd gen (Linux)

One script builds everything this Echo runs: U-Boot, Linux 7.3 with its modules, and the system image. You
need Docker or Podman and about 12 GB of space.

```
tools/linux/build-lidar.sh boot
python3 tools/linux/fetch-churro-inputs.py
tools/linux/build-lidar.sh system --daemon bin/echod-arm64-lidar --release v0.0.0-test
```

Build the daemon with `GOARCH=arm64` and `-tags dot,lidar`. `system` also needs
Spotify Connect and AirPlay 2 in `bin/`, as for the Echo Pop above, the vendor-wake helpers there too
(`pryon_stream`, `vendorwake-exec`, `vendorwake.wasm.gz` and `wasm_exec.js`), and the radio's Thread firmware as
`bin/lidar-ot-rcp.gbl` ([tools/linux/lidar-rcp](../tools/linux/lidar-rcp) builds it).

The files are in `build/lidar`. The ones a release publishes are in `build/lidar/release`.

Every source is pinned, and nothing is downloaded while it builds. Two builds of the same checkout make the same files.
The last step checks that every file in the image comes from a source the build names. It stops if one
doesn't, so nothing of Amazon's gets out by accident.

If `system` says your inputs don't match `inputs.sha256`, Alpine has moved to newer packages. Unpack
`techo5-lidar-inputs-<version>.tar` from a release into `inputs-churro` and build again.

## 7. Install your build

On a Dot in TWRP or rooted Fire OS, the installer takes your files in place of the release's:

```
python3 tools/install-dot.py --serial <serial> --rootfs build/rootfs.tar.gz --kernel build/kernel/zImage-dtb --dry-run
python3 tools/install-dot.py --serial <serial> --rootfs build/rootfs.tar.gz --kernel build/kernel/zImage-dtb
```

On a Dot already running TECHO5 (SSH switched on in Home Assistant, with a key):

- a new kernel: `python3 tools/update-boot.py --serial <serial> --address <address> --kernel build/kernel/zImage-dtb`;
- a new daemon, until the next reboot:
  `scp bin/echod-dot root@<address>:/run/echod-test` then
  `ssh root@<address> 'mount --bind /run/echod-test /usr/local/bin/echod && killall echod'`. It goes in
  `/run`, root's alone and not capped, rather than `/tmp`, which is bounded at 32 MB, less than a daemon,
  and which anyone on the device can write to.

## Your own builds from a custom update server

A daemon built with a custom update server asks that server for updates before this repository's
releases (TECHO5's `echod/internal/update/custom.go`): a fleet controller, for example, that hands your
units builds of your own. Its public key and address are stamped in at build time, and the server's
manifest is believed only with that key's signature, as a release's is with the release key's:

```
export GOOS=linux GOARCH=arm GOARM=7 CGO_ENABLED=0
U=github.com/HuskerMinion/techo5/echod/internal/update
L=github.com/HuskerMinion/techo5/echod/internal/layout
(cd ../techo5/echod && go build -tags dot -trimpath \
  -ldflags "-s -w -X '$U.customKey=<base64 ed25519 public key>' -X '$U.customURL=http://<server>:<port>' \
    -X '$L.Version=v1.0.112-custom.1'" \
  -o ../../techo5-dot/bin/echod-dot ./cmd/echod)
unset GOOS GOARCH GOARM CGO_ENABLED
```

Stamp the version, and stamp the same one as the manifest's `version` and in `--release` below. A
daemon built without it reports `v0.0.0-dev`, so the server's build always looks newer than the one
running: with automatic updates on, the unit installs the whole root filesystem again and reboots every
night.

Use the tags of the unit's board, as in [3](#3-the-daemon-and-tools). A unit that boots from slots installs a
whole root filesystem rather than a daemon, so put yours in the release's own one instead of building
the image:

```
python3 tools/repack-rootfs.py --base techo5-dot-rootfs-v1.0.111.tar.gz --echod bin/echod-dot \
  --release "techo5-dot v1.0.112-custom.1" --out build/techo5-dot-rootfs-v1.0.112-custom.1.tar.gz
```

Check the base against the release's signed `manifest.json` first. Everything but the daemon and
`/etc/techo5-release` stays as the release has it, and the hard links to the daemon run yours. The tool
refuses a base with a member name that has `..` in it or starts with `/`, and a daemon built for another
machine than the base's busybox.

The server serves `<customURL>/fetch/firmware/<arch>/manifest.json` and its `.sig`: base64 of the
ed25519 signature over `TECHO5 custom manifest v1` and a newline, then the manifest's bytes. The
manifest has the shape of a release's (`version`, `binaries`, `rootfs`, keyed by the unit's
architecture, e.g. `arm-dot`). Give the version the next patch number with a prerelease of your own
(`v1.0.112-custom.1` on top of v1.0.111), so it ranks above the release it was built on; it is the
version the daemon has stamped in. An unreachable server, or a manifest that is unsigned, signed by
another key or expired, fails the check, so a release does not replace your build while the server is
down. A 404 hands the check to the releases, though: if a newer release is out then, the unit installs
it, and a release's daemon has no custom server, so the unit stays on the releases until you install
your build again. Let the server answer 404 only for units that should go back to the releases.

Stamp an `expires` into the manifest (RFC 3339, e.g. `"expires": "2027-06-30T00:00:00Z"`, as
`mkmanifest -expires` does for a release's) and sign it again before then. Over plain http another
device on the network can replay an old signed manifest and so hold the unit's updates back; an expired
one is no longer believed.

Install the first such build the usual way ([7](#7-install-your-build)); after that the unit takes the
server's builds as updates.

## The Echo Dot 5th gen's slot-B image

The Echo Dot 5th gen (2022, `cannoli`) installs with `tools/install-cannoli.py`
([install-cannoli.md](install-cannoli.md)). Its Linux image goes in slot B, beside Fire OS in slot A. The
image's ramdisk boots a root filesystem from a store on userdata (see Root filesystem below). When there is
none, or it is broken, the ramdisk stays up as a rescue environment. The rescue has a root shell on the
UART (921600 8N1) and over USB (a COM port), a log on userdata, Wi-Fi on the network Fire OS saved, and SSH
with an `authorized_keys` on userdata.

The installer builds the image itself (`tools/linux/build-cannoli-image.py`) from its backup of the unit,
`backups/<serial>/m0/` in this checkout (`--backups`, or `TECHO5_BACKUPS`): the stock boot FIT from the
unit's own `boot_a` volume, its U-Boot from `uboot_b`, and the Wi-Fi driver and firmware from `modules/`
and `firmware/`. A `--dry-run` on a rooted unit takes that backup. On a stock unit the dry run stops after
the checks; the real run roots it with firebreak, then takes the backup. Nothing makes a
`../cannoli-<serial>` folder: the installer (`--unit`) only reads it, for a firebreak `bundle/`, an unpacked
8349 OTA in `stock-8349-parts/` (only for an older unit's BL2) or a `builds/cannoli_hwfixup.ko` put there.

It needs the inputs of step 2 (it stops without `inputs/busybox.static`) and a root filesystem. A release's
carries `wpa_supplicant` and `cannoli_hwfixup.ko` too, so with `--rootfs` there is nothing to build. To build
it all yourself, go in this order:

1. **The patched `wpa_supplicant`**, in Linux or WSL: `tools/linux/build-wpa-supplicant.sh`, to
   `build/wpa_supplicant/wpa_supplicant`. With `--rescue-only` and without it the image carries Alpine's, which
   does not join on this unit's Wi-Fi driver, so the rescue environment has no Wi-Fi. It also sets up the cross compiler
   (`~/wpa-build/toolchain`) that the module scripts below use unless `CROSS_COMPILE` is set.
2. **The unit's backup**: `python3 tools/install-cannoli.py --serial <serial> --dry-run` on a rooted unit
   (or the first real run on a stock one, which stops for step 3 once the backup is taken).
3. **`cannoli_hwfixup.ko`**, in Linux or WSL, built against the unit's own stock kernel (see Kernel modules
   below for the two source drops):

   ```
   FILL=<6.5.5.5 kernel tree> \
     tools/linux/build-cannoli-hwfixup.sh <6.5.7.1 drop>/platform.tar backups/<serial>/m0/u_<N>.bin backups/<serial>/m0/modules/*.ko
   ```

   - `<6.5.7.1 drop>/platform.tar`: the 6.5.7.1 drop's `platform.tar`. The script unpacks its
     `kernel/mediatek/5.4` into `WORK` (default `~/cannoli-kernel-6571`).
   - `FILL`: the 6.5.5.5 drop's kernel tree, the folder that holds the kernel's `Makefile` and
     `scripts/config` (the script checks for both). It is the drop's `kernel/mediatek/5.4`; where the drop
     keeps it inside a `platform.tar`, unpack that first and point `FILL` at the `kernel/mediatek/5.4`
     folder inside what it unpacked (for example `<folder>/platform/kernel/mediatek/5.4` when unpacked
     into a folder `platform/`).
   - `u_<N>.bin`: the backup of the unit's `boot_a` volume, its stock boot FIT. The script reads the
     kernel's configuration and symbol CRCs from it. `<N>` is the volume's number on that unit:
     `awk -F'\t' '$2 == "boot_a" {print $1}' backups/<serial>/m0/ubi-sha256.txt` prints the file's name
     without `.bin`. If it prints more than one, take the newest: a volume that changed between backups is
     kept beside the first copy, with a date in its name.
   - `modules/*.ko`: the unit's stock modules, which the CRC reader is checked against.

   The module goes to `build/cannoli-hwfixup/cannoli_hwfixup.ko`. The installer uses `--hwfixup <file>` first,
   then the one in the root filesystem, then this one, then `<unit>/builds/`. So give your own with `--hwfixup`
   when the root filesystem has one. Whichever it is, `tools/cannoli_module.py` checks its vermagic and every
   imported CRC against the unit's own kernel, and a run stops if they differ. A real run without a module stops once the backup is taken,
   before slot B is built: the image would boot with no speaker, microphones, wake word or LED ring
   ([#132](https://github.com/HuskerMinion/techo5-dot/issues/132)). `--no-hwfixup` installs without it
   anyway.
4. **The root filesystem**: the release's `techo5-cannoli-rootfs-<version>.tar.gz`, passed with
   `--rootfs`, or your own build of it to `build/techo5-cannoli-rootfs.tar.gz` (Root filesystem below),
   which is the default.

Then run the installer for real. What it runs for the image, by hand:

```
python3 tools/linux/build-cannoli-image.py --unit backups/<serial> \
  --boot backups/<serial>/m0/u_<N>.bin --uboot backups/<serial>/m0/u_<M>.bin
```

with `u_<M>.bin` the `uboot_b` row of `ubi-sha256.txt`. `--unit` is a folder with `m0/`; without
`--boot` and `--uboot` it takes `bundle/boot_a.img` and `bundle/uboot_b.img` from it. The module comes
from `build/cannoli-hwfixup/` unless `--hwfixup` names another, and the script only prints a note when
there is none.

U-Boot leaves the ring, the amplifier and the microphone converter disabled on a slot-B boot, and the
module creates their devices from the device tree.

The modules are built for 8349's kernel. Fire OS NS65751/8888's kernel has the same configuration and
exported-symbol CRCs, so the same modules load on an 8888 unit, and an 8888 unit's own `boot_a` backup
and `m0/modules/*.ko` serve in these commands as 8349's do: the checks accept either build's kernel
release.

The image is the unit's stock FIT with only the ramdisk replaced. The kernel and device tree are
signed and the ramdisk is not, so the signature still holds. The script checks that everything else is
the stock FIT byte for byte, and that the image fits within what the unit's U-Boot reads of `boot_b`.
It is the unit's own kernel and driver, so it is never redistributable. The script prints how to
write it to slot B and how to get TWRP back (`bundle/boot_b.img`). Holding Volume-Up at power-on boots
it; any other power-on boots Fire OS.

### Bluetooth

The stock kernel is built without a Bluetooth stack, and BlueZ does not fit in the ramdisk. So
Bluetooth is a payload on userdata, `/data/techo5-linux/bt.tar.gz`, that the init unpacks and starts
after Wi-Fi. Build the stack's modules in WSL, then the payload:

```
FILL=<6.5.5.5 kernel tree> \
  tools/linux/build-cannoli-bt-modules.sh [--source-tarball build/techo5-cannoli-bt-modules-source.tar.xz] <6.5.7.1 drop>/platform.tar backups/<serial>/m0/u_<N>.bin backups/<serial>/m0/modules/*.ko
GOOS=linux GOARCH=arm GOARM=7 CGO_ENABLED=0 go build -trimpath -o ../../techo5-dot/build/btbridge/btbridge ./cmd/btbridge   # in TECHO5's echod
python3 tools/linux/build-cannoli-bt-payload.py --unit backups/<serial>
```

A root filesystem that is passed on carries these GPL-2.0 modules, so it goes with their source:
`--source-tarball` writes it (NOTICE).

The radio driver stays the unit's own `btmtksdio.ko`: it makes `/dev/stpbt` without any stack, and
`btbridge` puts it behind `hci0` through `hci_vhci`, as on the Echo Dot 3rd gen.

### Kernel modules

The kernel has `MODVERSIONS` on: it refuses a module whose imported CRCs differ from its own. Both
module scripts share `tools/linux/cannoli-kernel.sh`, which builds the whole GPL tree once (about 8
minutes; the second script then takes seconds). It uses the shipped kernel's own config, read out of
the stock `boot.img`, and compares every CRC our modules import with the shipped kernel's, read by
`tools/linux/kcrc.py` (from echo-dot-assist, MIT; see NOTICE). A CRC that differs means a struct differs between the GPL tree and
the shipped kernel, and the build stops.

Use Amazon's 6.5.7.1 drop (`Echo_Dot_5th_Gen_src-6.5.7.1-20251027`). Amazon's source page may list it
only in English: in another language the Dot 5's list can stop at 6.5.6.4, so add `&language=en_US` to
the page's address if it isn't there. With it every CRC matches
(Bluetooth's 265, the hwfixup's 47), while the 6.5.5.5 tree differs in half of them. The 6.5.7.1 drop is
trimmed to what Amazon compiled and has no Bluetooth sources or `scripts/config`, so `FILL` adds the
files it lacks from the full 6.5.5.5 drop, never replacing one. Plain GCC works: the script hides the
attributes Amazon's GCC 4.9 didn't have, since genksyms hashes them too.

**Without Amazon's drops.** When the source page can't be reached, the release's
`techo5-cannoli-bt-modules-source.tar.xz` is the same tree, already filled from 6.5.5.5 (its folder is
`5.4/`). The scripts unpack `platform.tar` only when `WORK/kernel/mediatek/5.4/Makefile` is missing, and
use `FILL` only when it is set, so unpack the tarball there and leave `FILL` unset. The first argument is
then not read, but it is still required, so any word does:

```
mkdir -p ~/cannoli-kernel-6571/kernel/mediatek
tar xJf techo5-cannoli-bt-modules-source.tar.xz -C ~/cannoli-kernel-6571/kernel/mediatek
tools/linux/build-cannoli-hwfixup.sh none backups/<serial>/m0/u_<N>.bin backups/<serial>/m0/modules/*.ko
tools/linux/build-cannoli-bt-modules.sh none backups/<serial>/m0/u_<N>.bin backups/<serial>/m0/modules/*.ko
```

The config still comes from the unit's own `boot_a` and every imported CRC is still checked against it.
On an 8888 unit, with its own `boot_a` and `m0/modules/*.ko`, the hwfixup printed
`47 imports, every CRC the shipped kernel's` and the Bluetooth modules built too
([#135](https://github.com/HuskerMinion/techo5-dot/issues/135)). A tree already in `WORK` from the drops is
used as it is; unpack into another `WORK` to keep both.

**The release's `cannoli_hwfixup.ko`** is one checked file. `tools/linux/cannoli-hwfixup/SHA256SUMS` names it and
the source it was built from, and `release-dot.ps1` takes no other. A rebuild from the same source can differ in
its build ID, which depends on the folder it was built in. After a source change, build it again and check it
against each stock kernel, 8349's and 8888's of both models:

```
python3 tools/cannoli_module.py build/cannoli-hwfixup/cannoli_hwfixup.ko <boot.img> <stock modules>/*.ko
```

When all four say it fits, put the new sums in `SHA256SUMS` and write the source tarball again with
`build-cannoli-bt-modules.sh --source-tarball`. The module's source goes in it too.

Copy the payload over SSH from slot-B Linux and start it (or reboot into slot B):

```
cmd /c "ssh root@<address> ""cat > /data/techo5-linux/bt.tar.gz"" < techo5-cannoli-bt.tar.gz"
ssh root@<address> /sbin/techo5-bt-up
```

The payload is only for the rescue environment now: the root filesystem below carries BlueZ,
bluez-alsa, btbridge and the stack's modules itself.

### Root filesystem

The root filesystem is the Echo Dot 3rd gen's layout: a store on userdata,
`/data/techo5-store/techo5`, with slots `a` and `b` that `slotctl` manages
(`tools/linux/rootfs/usr/local/sbin/slotctl`). The slot-B ramdisk (`tools/linux/init-cannoli`) picks
the slot and `switch_root`s into it. Its `boot.sh` (`tools/linux/rootfs-cannoli`) brings up USB, Wi-Fi,
Bluetooth and the network, then echod starts. With `build/echod-cannoli` built in TECHO5
(`-tags dot,cannoli`, see TECHO5's building.md), and the Bluetooth modules, `cannoli_hwfixup.ko` and btbridge
from above:

```
python3 tools/linux/build-dot-rootfs.py --board cannoli --daemon build/echod-cannoli --release v0.0.0-cannoli --out build/techo5-cannoli-rootfs.tar.gz
python3 tools/linux/push-cannoli-rootfs.py --host <address> build/techo5-cannoli-rootfs.tar.gz
```

The push copies the tarball over SSH to a unit running slot-B Linux (rescue or a slot). It unpacks it
into the slot that isn't running, on trial, and makes that slot the next to boot. Then power on holding
Volume-Up. Without the patched wpa_supplicant (`build-wpa-supplicant.sh`) the build stops: Alpine's
does not join on this driver. bluez-alsa is `build-bluealsa.sh`'s.

Nothing of the unit's own is in the tarball. The Wi-Fi and Bluetooth driver and firmware are in the
slot-B ramdisk, built from the unit's backup. On every slot boot the ramdisk copies whatever differs
into the store's `modules/` and `firmware/`, where both slots find them. The Bluetooth stack's
modules are built from Amazon's GPL drop for the stock kernel, so they are in the tarball.

The ramdisk stays in rescue when:

- there is no store or no slot to boot, or the slot lacks `/sbin/init`, `boot.sh` or echod;
- `slotctl rescue` was run (for one boot);
- five slot boots in a row never became healthy (`boot.sh` counts a boot healthy once echod has stayed
  up, and resets the count in the store's `tries`). `/sbin/techo5-retry` in the rescue clears it.

A slot whose echod does not stay up starts dropbear itself, so it can still be looked at over SSH.
Its trial runs out after two boots, and `slotctl next` then falls back to the other slot if that one is
good. `to-fireos` reboots, which is Fire OS unless Volume-Up is held, or with it held on a unit set to
boot TECHO5 by default (`tools/cannoli-boot-default.py`). A plain `reboot` works in the rescue too: it
syncs and restarts at once, since the rescue's PID 1 is a script.

### Wi-Fi address

Linux in slot B has no MediaTek `nvram_daemon`, so the Wi-Fi driver makes up a new address at every
load, and DHCP hands out a new lease each boot. Before wpa_supplicant starts, the rescue (`wifi_mac` in
`init-cannoli`) and the root filesystem (`techo5-wlan-mac`) both set `wlan0` to a stable address. They
use the factory one from idme (`/proc/idme/mac_addr`) when the unit has it. Otherwise they make a
locally administered one once and keep it in `/data/techo5-linux/wlan-mac`, which both read.

The Echo Pop's driver takes the chip's default address instead, `00:0c:43:29:50:00` on every unit, so two
Pops on one network would share a lease. Its root filesystem and its rescue both set an address too. An
address already kept in `/data/techo5-linux/wlan-mac` stays. Otherwise they take the factory address from the
device tree, as the Pop's kernel has no `/proc/idme`, and make it locally administered.

## Package versions

The package lists name exact Alpine versions. Alpine keeps only the newest build of each package, so an
old version eventually disappears from its mirror; `fetch-inputs.py` then takes the newest and says so.
`build-dot-rootfs.py` then stops with `does not match packages-rescue.txt`: bring the list's pin up to the
version that was fetched, as the pin updates on main do, and build again.
Releases don't depend on this: the rescue packages are published with each release, and the lists are
brought up to date (and tested) before a release.

## Releases (maintainer)

```
pwsh ./tools/release-dot.ps1 -Version v0.6.0 -Notes "..." -DryRun
```

A PowerShell script for the maintainer's Windows machine. A real release (not `-DryRun`) needs
`-ThirdPartySources`, the archive from TECHO5's `tools/linux/third-party-sources.sh`, published as
`techo5-third-party-sources.tar.gz`. The root filesystem asset is named
`techo5-dot-rootfs-<version>.tar.gz`. The script builds the daemon from the TECHO5
checkout, `btbridge`, `wmtup` and the root filesystems (the Echo 3rd gen's among them), and
publishes the kernels, the rescue packages and the Echo Dot 3rd gen's module source with them. The manifest names all of them, with their sha256 and size, and is signed with
`TECHO5_SIGN_KEY`: that signature is the installer's only check on what it downloads. `SHA256SUMS` is
published too, for checking a file by hand; nothing signs it, so no installer reads it.

For the Echo Dot 4th and 5th gen, the Echo 3rd gen, and the Echo Dot 3rd gen (its 2019 refresh updates from it), the script also
runs TECHO5's `cmd/mkpack` on their root filesystems and
publishes `techo5-<board>-files-<version>.pack` and `.idx.gz` beside each tarball: every file compressed
alone, and the index naming them. A unit with the delta client downloads only the files it does not
already have and builds its other slot from them; anything that goes wrong there falls back to the
tarball. `mkmanifest -delta` makes each index again from its tarball and refuses to sign a pair that
differs, and once the release is published the script downloads both again and rebuilds them against the
tarball (`mkpack -verify`). The manifest is stamped with an expiry (`-ManifestExpires`, 180 days by
default): a unit no longer believes it after that, so a release left that long has to be signed again.

## Where things default

Everything goes into git-ignored folders in this checkout, and each can be moved with an environment
variable: `inputs/` (`TECHO5_INPUTS`), `build/` (`TECHO5_WORK`), `backups/` (`TECHO5_BACKUPS`).
