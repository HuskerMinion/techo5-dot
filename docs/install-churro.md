# Installing on the Echo Pop 1st gen (churro)

`tools/install-churro.py` takes an Amazon Echo Pop 1st gen (2023, model C2H4R9, `churro`, MediaTek MT8519,
SPI NAND with UBI) from stock Fire OS to **mainline Linux 6.18 (arm64)** TECHO5 in slot B, with a verified
read-only backup of `mtd0..mtd6` and the 13 bootloader/firmware/identity UBI volumes before the first write,
plus A/B root filesystem rollback across `userdata` and `system_b`.

**The unit does not need rooting first** (a factory unit is reached over USB at power-on; a unit that is
already unlocked or rooted is reached the way it already allows), and **nothing of Fire OS is adopted**: the mainline Linux 6.18
kernel and root filesystem carry every driver (Wi-Fi `mt76` on `wlan0`, Bluetooth `btmtksdio` on `hci0`,
microphones, speaker amplifier, LED bar, buttons, thermal sensors, and hardware watchdog) and the open
`linux-firmware` MT7663 files.

## Which units, and how the installer decides

Before it uploads or writes anything, the installer reads what the Pop reports and prints the state it
found and the path it chose. `--dry-run` does the same and stops there.

| What the Pop reports | Path |
|---|---|
| Its own fastboot (`1949:0690`, `getvar product` = `churro`) answers `getvar unlock_status: true` | **(a)** back up, write, and verify slot B through that fastboot |
| Fire OS on adb, with root (adbd as root, or `su`) | **(b)** back up, write, and verify slot B from Fire OS over adb |
| Nothing on fastboot or adb, Fire OS on adb without root, or the factory 2023 U-Boot (`2019.04-g566fab8`) | **(c)** the USB route at power-on (BL2 window and TECHO5's RAM access loader), as for factory units |
| Amazon's locked fastboot on any other U-Boot (for example `2019.04-g0a0a16d`) | **(d)** stop; nothing is written |

- **Factory launch units** (2023 Fire OS NS6559, U-Boot `2019.04-g566fab8`) take path (c), the route this
  guide was first written for.
- **Units Fire OS has updated** (U-Boot `2019.04-g0a0a16d`) do not run TECHO5's RAM access loader: in
  [techo5-dot#141](https://github.com/HuskerMinion/techo5-dot/issues/141) such a unit ended in Amazon's own
  locked fastboot (`getvar bootimage_size` "Variable not implemented"). The installer now reads that fastboot
  instead of stopping blind: if it reports unlocked, it goes on through it as path (a) (asking first); if
  it is locked, that is path (d), and the installer stops with nothing written, so the Pop boots Fire OS as
  before.
- **Unlocking or rooting is not part of this installer.** For the state of unlocks on the Echo Pop, see the
  XDA Echo threads and [firebreak](https://github.com/Gamer92000/firebreak); run this installer once the Pop
  is unlocked or rooted.
- **What paths (a) and (b) write to `uboot_b`** is the unit's own stock U-Boot re-sealed, as in path (c), and
  BL2 has to accept it from flash. The installer builds it only where that is known: the factory BL2 with
  the factory U-Boot, or a newer BL2 that already starts such a re-sealed U-Boot from `uboot_a` (with `misc`
  selecting slot A). Otherwise it stops after the backup with nothing written.
- **Path (b) runs from Fire OS in slot A only** (`ro.boot.slot_suffix` = `_a`) and needs `ubiupdatevol`,
  `sha256sum`, `od`, `dd`, `head`, `tail`, `tr`, `wc`, and `cut` on the unit; it checks for them first. It
  does a full install or `--backup-only`; the other operations run once TECHO5 is in slot B.
- **A Pop stopped in TECHO5's own slot-B U-Boot** (`getvar t5` answers) is not written from there: power-cycle
  it and run the installer again.

## How the two boot slots are laid out

- **Slot A's boot chain stays stock and untouched.** Raw partitions `mtd0..mtd6` (`brhgptlk_0..3`,
  `reserve_0..2`) and UBI volumes `uboot_a`, `tee1`, `boot_a`, `system_a`, `scp_a`, `mcupm_a`, `idme_nand`,
  and `persist` are never written by the installer, and Linux 6.18's kernel UBI lock
  (`CONFIG_MTD_UBI_TECHO5_LOCK_VTBL=y`) refuses writes to them and to the UBI volume table at runtime.
- **Slot B runs TECHO5 Linux 6.18 on every power-on** (`misc` selects slot B):
  - `boot_b` holds `boot-churro-techo5.fit` (Linux 6.18 + `init-churro` + `t5-flash` Wi-Fi/SSH rescue).
  - `tee2` (never loaded by BL2 on `churro`, which loads `tee1` for both slots) holds a 1-LEB `T5CONF01`
    rescue configuration blob (derived 256-bit WPA2-PSK key, your SSH public key, and a per-unit Ed25519
    Dropbear host key; your plaintext Wi-Fi passphrase never leaves your computer).
  - `uboot_b` holds the unit's own stock U-Boot (matched from its `uboot_a` backup) with signature check
    unlocked for `boot_b` and `mtk_boot=run b;fastboot usb 0` (`2c-nofallback`: if `boot_b` ever fails to
    boot, the unit stops safely in fastboot instead of booting Fire OS).
  - **Dual-slot A/B TECHO5 root filesystems:** `userdata` (~183 MiB UBIFS) holds `/data`, the TECHO5 store,
    and **slot `a`**; `system_b` (~125 MiB UBIFS) is mounted over **slot `b`**. Both slots are populated
    during installation (`userdata` and `system_b` are unmapped and reformatted as clean UBIFS; neither is
    included in the pre-write backup), so future updates from Home Assistant install into the inactive slot
    and roll back automatically if a new release fails to become healthy.
- **Going back to stock Fire OS:** `--select-a` writes and read-only-verifies `misc` for slot A so the
  next power-on boots stock Fire OS. `--restore` requires a preexisting verified stock backup in
  `backups/<serial>/` and restores `misc` (slot A first), `tee2`, `boot_b`, and `uboot_b`; pass
  `--restore --wipe-userdata` when scrubbing a unit before it leaves your possession so `userdata` (which
  also stores TECHO5's derived WPA2-PSK key, Dropbear host key, and Home Assistant key) and `system_b` are
  unmapped and erased before slot B is restored.

## What you need

- **USB to the pads under the rubber foot.** Peel back the glued bottom rubber foot to expose the test
  pad array. Connect **D+, D-, and GND only** from an ordinary USB data cable (leave the red **+5 V** wire
  disconnected and insulated; the Pop's own 12 V barrel adapter powers the unit). Plug the USB cable
  directly into a port on your computer rather than through a hub, because MediaTek BL2's `0e8d:2000`
  download window is open for under a second at power-on.
  - Soldering D+, D-, and GND to a short pigtailed micro-USB or USB-A lead routed out under the foot edge
    lets you keep USB reachable after reassembly.
  - **Without soldering:** a 3D-printable
    [pogo-pin guide](https://makerworld.com/en/models/3844095-echo-pop-pogo-pin-guide) on MakerWorld holds
    spring pins against the same pads (made by us, printed and tested on our units). Leave the 5 V wire off with it too,
    and keep the pins completely still while the installer runs: a pad that loses contact mid-write is a
    write that stops partway.
- **Linux (x86_64 or arm64)** with:
  - Python 3, `uv`, `ssh`, and an SSH key pair (`ssh-keygen -t ed25519`),
  - Android `fastboot` **34.0.x** (`android-sdk-platform-tools` / platform-tools 34.0.4 or 34.0.5; the
    installer checks `fastboot --version` because Pop U-Boot's pre-flash `getvar` sequence is verified
    against 34.0.x),
  - AArch64 GNU cross-binutils and static C compiler (`aarch64-linux-gnu-as`, `aarch64-linux-gnu-objcopy`,
    `aarch64-linux-gnu-gcc`, package `gcc-aarch64-linux-gnu` + `libc6-dev-arm64-cross` on Debian/Ubuntu),
    used to assemble `echo64`'s EL3-to-EL2 RAM handoff stub and compile `tools/linux/churro-ubiwipe.c`.
- **Three sibling checkouts:**
  - **[firebreak](https://github.com/Gamer92000/firebreak)** with `uv sync` run inside it (`--firebreak`),
  - **[laser-os-builder](https://github.com/Gamer92000/laser-os-builder)** (or `cannoli-os-builder`,
    `--laser-os-builder`),
  - **[echo64](https://github.com/b0bs0n/echo64)** (`--echo64`, provides `scripts/uboot-el3-handoff.S`).
- **udev rules** on Linux so your user can open BL2 (`0e8d:2000`), Pop fastboot (`1949:0690`), and the
  Linux 6.18 USB serial console (`0525:a4a7`) without ModemManager grabbing them, for example as
  `/etc/udev/rules.d/73-churro.rules`:
  ```udev
  SUBSYSTEM=="usb", ATTR{idVendor}=="0e8d", ATTR{idProduct}=="2000", MODE="0660", GROUP="plugdev", TAG+="uaccess"
  SUBSYSTEM=="tty", ATTRS{idVendor}=="0e8d", ATTRS{idProduct}=="2000", MODE="0660", GROUP="plugdev", TAG+="uaccess", ENV{ID_MM_DEVICE_IGNORE}="1"
  SUBSYSTEM=="usb", ATTR{idVendor}=="1949", ATTR{idProduct}=="0690", MODE="0660", GROUP="plugdev", TAG+="uaccess"
  SUBSYSTEM=="tty", ATTRS{idVendor}=="0525", ATTRS{idProduct}=="a4a7", MODE="0660", GROUP="dialout", TAG+="uaccess", ENV{ID_MM_DEVICE_IGNORE}="1"
  ```
  Reload rules after saving (`sudo udevadm control --reload-rules && sudo udevadm trigger`).
- **The three TECHO5 Echo Pop release artifacts** (or local builds):
  - `--boot-fit`: `boot-churro-techo5.fit` (permanent slot-B Linux 6.18 kernel + `init-churro` ramdisk),
  - `--ro-fit`: `boot-churro-flash.fit` (read-only Linux 6.18 verification kernel carrying `t5-ubiattach`
    and `bench-net`, with all 8 MTD partitions read-only),
  - `--rootfs`: `techo5-churro-rootfs-<version>.tar.gz` (built with `build-dot-rootfs.py --board churro`); the commands below use v1.0.110, so put in the version you downloaded.
- **A WPA2-PSK 2.4 GHz / 5 GHz Wi-Fi network** (`--wifi`), and **keep the unit off Wi-Fi under Fire OS**
  before installing.

## Rehearse first (`--dry-run`)

`--dry-run` checks all inputs, assembles the EL3 stub, compiles `churro-ubiwipe`, fetches (or reads `--ota`)
Fire OS 8349's `uboot.img` and `brhgptlk_0.img`, builds and RSA-PSS-verifies the 8349 loaders, validates
`--boot-fit`, `--ro-fit` (including initramfs contents), and `--rootfs`, and prints the detected state and
path from read-only `fastboot getvar` and adb queries of an attached Pop. It uploads nothing and writes
nothing; a locked unit (path d) is reported and the run stops:

```bash
python3 tools/install-churro.py \
    --firebreak ../firebreak \
    --laser-os-builder ../laser-os-builder \
    --echo64 ../echo64 \
    --boot-fit boot-churro-techo5.fit \
    --ro-fit boot-churro-flash.fit \
    --rootfs techo5-churro-rootfs-v1.0.110.tar.gz \
    --dry-run
```

## Full installation

The steps below are path (c). Paths (a) and (b) differ only in how the unit is reached, as described
after the steps; the backup, the write order (`misc` last), and the read-back are the same.

```bash
python3 tools/install-churro.py \
    --firebreak ../firebreak \
    --laser-os-builder ../laser-os-builder \
    --echo64 ../echo64 \
    --boot-fit boot-churro-techo5.fit \
    --ro-fit boot-churro-flash.fit \
    --rootfs techo5-churro-rootfs-v1.0.110.tar.gz \
    --wifi "My network" \
    --ssh-key ~/.ssh/id_ed25519.pub
```

The installer stops immediately if any check fails and guides you through **three power cycles**:

1. **Read-only backup (zero flash writes):** With power unplugged, the listener arms for `0e8d:2000`. Plug
   power in (no buttons held). The installer uploads the RAM access loader, checks `product == churro`,
   RAM-boots `--ro-fit`, verifies all 8 MTD partitions are read-only with `0` ECC failures, and backs up
   `mtd0..mtd6` plus 13 UBI volumes (`uboot_a`, `uboot_b`, `tee1`, `tee2`, `misc`, `boot_a`, `boot_b`,
   `scp_a`, `scp_b`, `mcupm_a`, `mcupm_b`, `idme_nand`, `persist`) with `SHA256SUMS` into
   `backups/<serial>/` (mode `0700`). Existing backups are never overwritten, and any drift on protected
   slot-A/raw partitions stops the run before writes.
2. **Slot-B flash + mandatory read-only readback:** From your unit's backed-up `uboot_a.img` (2023 factory;
   see "Which units" above for updated units), the installer builds unit-matched `access` and `techo5b` loaders. Power-cycle when
   prompted: it uploads the unit-matched RAM access loader, flashes `boot_b`, `tee2`, `uboot_b`, and
   (**last**) `misc`, then immediately RAM-boots `--ro-fit` from that same fastboot session before any
   flash boot can run. In the read-only kernel it verifies full-volume byte counts, SHA-256 digests, `0xFF`
   tails, `misc` slot-B selection, `0` ECC errors, and byte-for-byte identity of `mtd0..mtd6`, `uboot_a`,
   and `tee1` against `backups/<serial>/SHA256SUMS`.
3. **First flash boot & dual-slot rootfs provisioning:** Power-cycle when prompted so BL2 boots slot B
   behind the real BL31 (all 4 Cortex-A55 cores online). `t5-flash` joins Wi-Fi and starts Dropbear SSH
   with the unit's pinned Ed25519 host key (on a reinstall where an earlier slot boots, the installer
   switches it into rescue first). Over host-key-pinned SSH, the installer prepares UBIFS on `userdata` and
   `system_b`, writes the Home Assistant key and device name, installs `--rootfs` into **both** slot `a`
   (`userdata`, marked `good` fallback) and slot `b` (`system_b`, active), reboots, and confirms over TCP
   `6053` and USB console (`0525:a4a7`) that slot `b` committed `good`.

At completion it prints the Pop's IPv4 address and the path to its per-unit Home Assistant encryption key
file under `churro-work/private/<unit-tag>/assistant.key` (gitignored, mode `0600`). Add it in Home
Assistant under **Settings -> Devices & services -> Add integration -> ESPHome** (port `6053`).

### Path (a): a Pop whose own fastboot is unlocked

Bring the Pop into its own fastboot the way your unlock does (or let the USB route land there), and run the
same command. The installer checks on every session that the fastboot is the same unit, the same
`version-bootloader`, still unlocked, and not TECHO5's slot-B U-Boot, then:

1. **Read-only backup:** `fastboot boot` of `--ro-fit` from the unit's own fastboot, the same read-only
   checks and backup into `backups/<serial>/` as step 1 above.
2. **Slot-B flash + read-only readback:** power-cycle back into the Pop's own fastboot when asked (when the
   first session came from the USB upload, the installer catches the window again), flash `boot_b`, `tee2`,
   `uboot_b`, and (**last**) `misc`, then `fastboot boot` the read-only kernel and verify everything as in
   step 2 above, before the first flash boot.
3. **First flash boot:** as step 3 above.

### Path (b): a rooted Fire OS

With the Pop on adb as root (adbd as root or `su`), run the same command; `--ro-fit` is not needed for this
path. The installer:

1. **Backs up** `mtd0..mtd6` and the same 13 UBI volumes from Fire OS (each copy checked by size and against
   the unit's own SHA-256) into `backups/<serial>/`, with the same refusal on drift of protected partitions.
2. **Writes** `boot_b`, `tee2`, `uboot_b`, and (**last**) `misc` with `ubiupdatevol`, each image first checked
   by SHA-256 where it is staged on the unit and each volume read back whole (`0xFF` tail included) before the
   next, then checks `mtd0..mtd6`, `uboot_a`, and `tee1` against the backup and the `misc` slot-B record.
3. **First flash boot:** unplug the Pop's power and plug it back in (do not restart Fire OS from software),
   then the same as step 3 above.

## Other operations

- **Backup only (zero flash writes):**
  ```bash
  python3 tools/install-churro.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
      --echo64 ../echo64 --ro-fit boot-churro-flash.fit --wifi "My network" \
      --ssh-key ~/.ssh/id_ed25519.pub --backup-only
  ```
- **Update the slot-B Linux 6.18 kernel (`boot_b`) without touching `/data` or rootfs slots:**
  ```bash
  python3 tools/install-churro.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
      --echo64 ../echo64 --boot-fit boot-churro-techo5.fit --ro-fit boot-churro-flash.fit \
      --wifi "My network" --ssh-key ~/.ssh/id_ed25519.pub --update-kernel
  ```
- **Select slot A (boot stock Fire OS on next power-on):**
  ```bash
  python3 tools/install-churro.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
      --echo64 ../echo64 --ro-fit boot-churro-flash.fit --wifi "My network" \
      --ssh-key ~/.ssh/id_ed25519.pub --select-a
  ```
- **Restore slot B from `backups/<serial>/` (and optionally wipe `userdata` + `system_b`):**
  ```bash
  python3 tools/install-churro.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
      --echo64 ../echo64 --ro-fit boot-churro-flash.fit --wifi "My network" \
      --ssh-key ~/.ssh/id_ed25519.pub --restore --wipe-userdata
  ```
  `--restore` alone restores `misc` (slot A first), `tee2`, `boot_b`, and `uboot_b` from a verified stock
  `backups/<serial>/` set, leaving `userdata` and `system_b` untouched. Always include `--wipe-userdata`
  before a unit ever leaves your possession so the Wi-Fi PSK, SSH keys, Dropbear host key, and Home
  Assistant key on `userdata` are unmapped and erased alongside `tee2`.

## Troubleshooting

- **No preloader caught (`0e8d:2000`):** Confirm D+ and D- are not swapped, GND is solid, +5 V is
  disconnected, the cable goes directly to a host USB port (no hub), udev rules are loaded, and the 12 V
  power barrel is unplugged for 5 full seconds before plugging back in after `"listening for MT8519 BL2"`.
- **`fastboot` version rejected:** Install Android platform-tools 34.0.x (`34.0.4` or `34.0.5`) and put it
  first on `PATH`.
- **Flash `boot_b` failed to boot:** `uboot_b` (`2c-nofallback`) stops safely in fastboot (`1949:0690`,
  `getvar t5` = `2cnf`) instead of booting Fire OS, and BL2's `0e8d:2000` window still opens at every
  power-on so `--update-kernel`, `--select-a`, or `--restore` always works.
