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

Before it uploads or writes anything (and after it has checked its own inputs), the installer reads what
the Pop reports and prints the state it found and the path it chose. `--dry-run` does the same and stops
there.

| What the Pop reports | Path |
|---|---|
| Its own fastboot (`1949:0690`, `getvar product` = `churro`) answers `unlock_status: true` (or `unlocked: yes`) and nothing says locked | **(a)** back up, write, and verify slot B through that fastboot |
| Fire OS on adb with a root shell (adbd as root; `su` or `adb root` only with `--adb-root`) | **(b)** back up, write, and verify slot B from Fire OS over adb |
| Nothing on fastboot or adb, Fire OS on adb without root, or Amazon's locked fastboot on the factory 2023 U-Boot (`2019.04-g566fab8`) | **(c)** the USB route at power-on (BL2 window and TECHO5's RAM access loader) |
| Amazon's locked fastboot on any other U-Boot | **(d)** stop; nothing is written |
| After the USB upload, TECHO5's own RAM loader answers (its version marker, `U-Boot 2019.04-t...`) but its boot settings are missing | stop before any kernel is started; nothing is written |
| Lock answers that disagree, a `getvar` that fails without a bootloader answer, or TECHO5's own slot-B U-Boot (`getvar t5` answers) | stop; nothing is written |

- **Path (c) is the route TECHO5 has been run on**: the factory boot chain (U-Boot `2019.04-g566fab8` and the
  BL2 that came with it).
- **Paths (a) and (b) have not been run on a unit yet.** They write only where every check holds: the
  factory BL2 (both populated BL2 copies the same, the others the same or erased), a stock factory U-Boot in
  `uboot_a` so slot A stays bootable, `misc` selecting slot A, and the running system reporting slot A
  (`getvar current-slot` in fastboot, checked again before every write of a full install, and
  `ro.boot.slot_suffix` in Fire OS, checked again before the first write and before `misc`). U-Boot's
  `current-slot` follows `misc`, so it is not separate proof of what booted; what keeps slot A bootable is
  the stock factory `uboot_a`. A U-Boot that does not report `current-slot` stops path (a) after the
  backup. Otherwise they stop after the backup with nothing written.
- **Updated units (newer boot chain, U-Boot `2019.04-g0a0a16d`) use `--flash-boot`.** On the newer
  boot chain that [techo5-dot#141](https://github.com/HuskerMinion/techo5-dot/issues/141) met,
  `fastboot boot` of an unsigned FIT resets the SoC after 5.0 s, so `--flash-boot` stages the read-only
  kernel in slot B (`boot_b`, no-fallback `uboot_b`, slot-B `misc`) and boots it from flash instead:
  - **Trade-off:** the pre-write backup's `boot_b.img`, `uboot_b.img`, and `misc.img` hold those staged
    bootstrap images rather than stock Fire OS slot B. Slot A Fire OS (`mtd0..mtd6`, `uboot_a`, `tee1`,
    `boot_a`, `system_a`) is untouched, so `--select-a --flash-boot` (or `--select-a` on 2023 units) still
    returns the unit to Fire OS.
  - `--flash-boot` is valid with a full install, `--backup-only` (which returns `misc` to slot A at the
    end), and `--select-a`; `--restore` and `--update-kernel` keep the RAM-boot path.
- **Without `--flash-boot`, the newer boot chain is not written to:** on the newer boot chain,
  BL2 does run TECHO5's RAM access loader (shown there by changing the loader's version string), but the
  loader's boot settings do not take, and starting a kernel from it resets the Pop inside U-Boot. The
  installer now builds that loader with its own version marker of the same length (`U-Boot 2019.04-t...`), so
  it knows when its loader is the one answering; then it stops before trying to start any kernel, with
  nothing written, and the Pop starts Fire OS after a power cycle. Booting TECHO5 from that U-Boot is not
  supported yet. Whether that BL2 starts TECHO5's slot-B loader from flash has not been tried either, and a
  refused loader may leave no way back over USB. On such a Pop the installer can take a backup
  (`--backup-only`, through an unlocked fastboot or a rooted Fire OS) and stops before any write or wipe, in
  every mode (`--select-a`, `--restore`, and `--update-kernel` included).
- **If the USB upload ends in a fastboot that is not TECHO5's loader** (no marker), the installer reads it:
  Amazon's locked fastboot is (d); an unlocked one is path (a), behind `--untested-route`, which in practice
  rarely happens.
- **Unlocking or rooting is not part of this installer.** See the XDA Echo threads and
  [firebreak](https://github.com/Gamer92000/firebreak); run this installer once the Pop is unlocked or rooted.
- **Path (b) runs from Fire OS in slot A only.** A backup needs `sha256sum`, `od`, `dd`, `head`, `tail`, `tr`,
  `wc`, and `cut` on the unit; writing also needs `ubiupdatevol`, `nohup`, `setsid`, `getprop`, and
  `setprop`, and the device-tree serial must be the adb serial. It does a full install or `--backup-only`.
- **A Pop stopped in TECHO5's own slot-B U-Boot** is not written through that fastboot. On the factory boot
  chain BL2's USB window opens at every power-on before U-Boot: power-cycle it with nothing on fastboot or adb
  and run the installer with `--update-kernel`, `--select-a`, or `--restore`.
- **If `misc` changed outside its boot record since the first backup** (Fire OS writes there, for example
  before a recovery reboot), every mode builds `misc` from a fresh copy of the current one (checked against
  the unit and kept beside the backup) with only the boot record changed, never from the older backup. Those
  kept bytes include any boot command Fire OS left there (for example `boot-recovery` with recovery
  arguments); the installer prints it when there is one. After `--select-a` or `--restore`, Fire OS may then
  start into recovery and act on that command.
- **A slot-B volume left in the middle of an update** (`upd_marker 1` under `/sys/class/ubi/ubi0`) stops every
  route with nothing written, and slot A still boots. The message names the volume; a slot-B-only volume can
  be emptied from a root shell on Fire OS with `ubiupdatevol --truncate /dev/ubi0_<N>`, then run again.

## Untested routes

Paths (a) and (b) write slot B by routes that have not been tested on a real unit yet, so the installer
writes through them only with `--untested-route`. Without it, a Pop detected for path (a) or (b) gets a
message saying so and nothing is written: if it is a factory 2023 Pop, unplug it and run the same command
with nothing on fastboot or adb (the USB route, path c); otherwise report on the techo5-dot issue with the
output of the check or the dry run below. With `--untested-route`, the installer warns and asks you to type
`UNTESTED` before any write, also with `--force` (which never answers it), and every check described below
still runs.

The two read-only commands, exactly (put in your own checkout paths):

```bash
python3 tools/install-churro.py --check-pop
python3 tools/install-churro.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder --echo64 ../echo64 --dry-run
```

`--check-pop` is for a Pop on Fire OS (add `--adb-root` if root comes from `su`, and `--backups <folder>` if
your backups are not in the default folder); its whole output is meant to be shared. From any other run (a dry
run, `--backup-only` or an install), post only
its `== unit state` block, its `chosen:` line and the line beginning `result:` (not the lines after it), which is fixed text with no
paths, serials or tokens (for any outcome it does not know it says `other error (not shareable; ask on the
issue)`). Do not post `error:` lines: they can hold local paths. `--dry-run`
reports which route would be taken and that it needs the flag; `--backup-only` writes nothing to flash and
runs without it.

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
path from read-only `fastboot getvar` and adb queries of an attached Pop (`getprop` and the adb shell's
own `id`; never `su` or `adb root`, even with `--adb-root`). It uploads nothing and writes nothing; a locked
unit (path d) is reported and the run stops:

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

Not yet run on a unit; needs `--untested-route` (see "Untested routes"). Bring the Pop into its own fastboot the way your unlock does (or
let the USB route land there), and run the same command. Every session must be the unit and the
`version-bootloader` found at the start, still unlocked with consistent answers, and not TECHO5's slot-B
U-Boot. Then:

1. **Read-only backup:** `fastboot boot` of `--ro-fit` from the unit's own fastboot, the same read-only
   checks and backup into `backups/<serial>/` as step 1 above.
2. **Slot-B flash + read-only readback:** power-cycle back into the Pop's own fastboot when asked (when the
   first session came from the USB upload, the installer catches the window again), flash `boot_b`, `tee2`,
   and `uboot_b`, then `fastboot boot` the read-only kernel and verify them, with `misc` still on slot A.
3. **misc last:** one more session into the Pop's own fastboot, `misc` alone, and the same read-only
   verification of everything with `misc` now on slot B, before the first flash boot.
4. **First flash boot:** as step 3 above.

### Path (b): a rooted Fire OS

Not yet run on a unit; needs `--untested-route` (see "Untested routes"). With the Pop on adb with a root shell, run the same command;
`--ro-fit` is not needed for this path. If root on the Pop comes from `su`, or adbd has to restart as root,
add `--adb-root` to let the installer try them (it changes adb on the unit, writes no flash). The installer:

1. **Checks before reading:** ECC counters on `mtd0..mtd7`, `ubi0` on `mtd7`, and no UBI volume marked
   corrupted or mid-update.
2. **Backs up** `mtd0..mtd6` and the same 13 UBI volumes from Fire OS (each copy checked by size and against
   the unit's own SHA-256) into `backups/<serial>/`, with the same refusal on drift of protected partitions.
3. **Stops Fire OS's update services by exact name** (`update_engine`, `update_verifier`), proving each is
   stopped or absent, or stops the run. Amazon's own OTA client on the Pop has not been read from a unit
   yet, so keep the Pop off Wi-Fi under Fire OS while installing. Before a first try of this path, list the
   Pop's services with `adb shell getprop | grep init.svc` and look for Amazon's update or OTA client among
   them.
4. **Writes** `boot_b`, `tee2`, and `uboot_b` with `ubiupdatevol`, run apart from the adb session so a USB drop
   cannot cut a write in half. If a write takes too long, or the answer to starting it is lost, the
   installer waits on it rather than starting it again; if it still has not finished, it keeps the staging
   folder (with `PENDING` and the write's exit status file) and says so: leave the Pop powered. `PENDING` is
   removed only once the exit status is written.
   The whole run, from the backup through the writes and the final check, holds one claim on the unit
   (`/dev/techo5-churro.claim`, shared by adbd and `su` runs, kept in memory so a restart clears it).
   Another run, in either mode, stops while it is held, and no run ever sets one aside.
   **When anything stops, the advice is the same unless the unit is in one of two checked states:** leave
   the Pop powered, do not restart it, check it with `python3 tools/install-churro.py --check-pop` (add
   `--adb-root` if root comes from `su`), and ask for help in the TECHO5 issues with that output. `--check-pop` uses adb only
   and sends only read commands; it never uploads, writes or takes the USB route, and if adb shows no Pop
   (offline, unauthorized, none) or no root shell, it says so and stops. It says more only when every check
   holds (every process read and no `ubiupdatevol` running, no `PENDING` from this boot in either staging
   folder, no claim from this boot (a boot ID that is missing or not complete counts as this boot), no volume marked mid-update or corrupted, `misc` read whole and an image the installer can account
   for from the backup folder, no boot command Fire OS left in `misc`), and then only:
   - `misc` selects slot A: power-cycling starts slot A (Fire OS);
   - `misc` is exactly the slot-B image the installer builds: the next start tries slot B. The check does not
     verify what slot B holds; if TECHO5 does not come up, the USB route (path c) with `--select-a`
     (add `--flash-boot` on `2019.04-g0a0a16d` units) selects slot A again.
   A `PENDING` recorded before the Pop last restarted has no writer; `--check-pop` names it as safe to
   delete, and it does not stop the USB route.
   If an install stopped without giving its claim back (a cable bump, a host that slept, an installer that
   was killed), its claim stays until the Pop restarts. A running install refreshes a heartbeat in its claim
   when it sends commands to the Pop (no more often than every 30 seconds); a stopped one does not. When that
   heartbeat is more than 15 minutes of Pop uptime old and every other check holds with `misc` reading slot
   A, `--check-pop` does not say to power-cycle; it gives these steps, in this order:
   1. Stop the installer on every computer that may be running it, including one that is asleep or paused
      (close it): a computer that wakes up resumes its install.
   2. Run `python3 tools/install-churro.py --check-pop` again.
   3. Power-cycle only if that new check, made after step 1, gives the same result (exit status 5) or the
      plain slot-A result (exit status 0). If any installer ran or resumed during or after it, discard it and
      start again from step 1.
   The heartbeat is used for this advice only; nothing takes or deletes a claim because of it. Without a
   backup folder for the Pop's serial under `--backups`, `misc` cannot be verified and the check says so.
   `--check-pop`'s output is meant to be shared: it shows no serial, local path, boot ID or claim token, and it
   says only that Fire OS left a boot command in `misc`, never the command or its arguments. A backup folder
   it cannot read counts as no backup (the default advice), and an unexpected error exits 4 naming only the
   kind of error.
   `--check-pop` exits with status 0 for one of the checked states, 3 for the default advice, 4 when the
   Pop could not be read at all (no Pop or no root shell on adb), and 5 for the slot-A state seen under a
   claim whose heartbeat went stale, which allows a power-cycle only after the numbered steps above (so
   `--check-pop && power-cycle` never acts on it).
   When asking for help, post the `--check-pop` output, not the install log: the install log is meant for
   you. The installer shows your home folder as `~` in what it prints, but the log still holds other local
   details.
   `--backup-only` takes the claim too. Each image is staged in a `0700` folder as a `0600` file, checked by SHA-256 on
   the unit, and each volume is read back whole (`0xFF` tail included) before the next.
5. **Checks the unit again before misc:** the running slot, the services, ECC and UBI flags, `mtd0..mtd6`,
   `uboot_a`, `tee1`, and `misc` against the backup, and the three volumes just written. Only then is `misc`
   written and everything checked once more with the slot-B record.
6. **First flash boot:** unplug the Pop's power and plug it back in (do not restart Fire OS from software),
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
