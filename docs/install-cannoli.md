# Installing on the Echo Dot 5th gen (cannoli)

`tools/install-cannoli.py` takes an Echo Dot 5th gen (2022, `cannoli`, MT8519, NAND with UBI) from
stock or rooted Fire OS to TECHO5 Linux in one run. It works on one unit so far.
Keep its backups, and please open an issue with what worked and what didn't.

[hardware-cannoli.md](hardware-cannoli.md) has the board, why the unit is pinned to Fire OS 8349, and which
other projects and sources the install depends on. The device's exploration is in TECHO5's discussion
[#610](https://github.com/HuskerMinion/techo5/discussions/610).

The Dot 5 has two boot slots and keeps both:

- **Slot A** is Fire OS, rooted by [firebreak](https://github.com/Gamer92000/firebreak)'s cannoli route.
  Every ordinary power-on starts it, so the way back is always there. The rooted slot A
  ([cannoli-os-builder](https://github.com/Gamer92000/cannoli-os-builder)'s) has Fire OS's OTA service
  autostart turned off, so it doesn't update itself past 8349 while it runs.
- **Slot B** is TECHO5 Linux. It starts when **Volume-Up is held at power-on**. Its boot image is the
  unit's own signed kernel and device tree with TECHO5's ramdisk. The ramdisk boots the root filesystem
  from a store on userdata, or stays up as a rescue environment when there is none.
- **A reboot from Linux lands in Fire OS** as firebreak installs the unit. Slot B is only chosen by
  Volume-Up at power-on, so `reboot`, a restart from Home Assistant, or an update's restart starts slot A.
  To come back to Linux, unplug the power and plug it back in holding Volume-Up. To have reboots stay in
  Linux, make TECHO5 the default ([below](#booting-techo5-by-default-optional)).

Amazon's kernel, drivers and firmware are never downloaded from here or published. The installer builds
the slot-B image on your computer from the backup it takes of the unit it runs on.

## What you need

- USB on the board: D+, D- and GND soldered from the 3×3 test pads under the rubber foot to a USB cable,
  with its 5 V wire left off. firebreak's [cannoli guide](https://github.com/Gamer92000/firebreak/blob/main/docs/cannoli.md)
  has the pads. The Dot's own 15 V adapter powers it.
- Fire OS **NS6575/8349** (6.5.7.5, build 8349), or an older build that the installer upgrades to it
  (see below). TECHO5's slot B is built for 8349: the kernel modules' CRCs and the stock boot FIT are
  that build's. Which Fire OS builds firebreak's unlock works on is in firebreak's
  [cannoli guide](https://github.com/Gamer92000/firebreak/blob/main/docs/cannoli.md). **Keep the unit off Wi-Fi** until it is installed, so it takes no
  update past 8349.
- firebreak's per-unit bundle, for a unit that isn't rooted yet. It is built for this unit's serial on an
  x86-64 Linux host (WSL is fine) with
  [cannoli-os-builder](https://github.com/Gamer92000/cannoli-os-builder) and the
  [TWRP builder](https://github.com/Gamer92000/twrp_device_amazon_cannoli). Their READMEs have the
  commands. The installer looks for it in `<unit>/bundle` (`--bundle` points elsewhere). Its
  `bundle.json` has to say `"adb": "keyless"`: a bundle from a cannoli-os-builder before `74903ad` baked
  the build host's adb key into slot A, and firebreak refuses it. The installer checks this before it asks
  anything or starts firebreak. If it stops there, rebuild the bundle with cannoli-os-builder, without
  `--adb-key` and into a fresh `--output`.

  **Build it without `--port`.** cannoli-os-builder's `--port` bakes the Echo Dot Assist port (hassmic)
  into slot A's `system_a`, and firebreak's unlock writes the bundle's slot A as it is. TECHO5 only needs
  rooted stock Fire OS there. With the port in, hassmic runs on every ordinary power-on and holds the
  speaker and microphones. Restoring a clean firebreak backup doesn't help: the next unlock with that
  bundle puts hassmic back. `ls /system/hassmic` from adb shows which one a unit has. If it's there,
  rebuild the bundle without `--port`, run `firebreak unlock` with it again, and remove the port's data
  with `rm -rf /data/local/hassmic`.
- A firebreak checkout with the cannoli route next to this one (`../firebreak`, or `--firebreak`), with
  [uv](https://docs.astral.sh/uv/). Run the installer from **Windows' own Python** when it has to unlock:
  firebreak catches the unit's preloader from native Windows, not from WSL, where the USB window is shorter
  than usbipd forwards it.
- The pieces of the slot-B build, from [building.md](building.md): the inputs (`tools/fetch-inputs.py` in
  TECHO5), `cannoli_hwfixup.ko`, the patched `wpa_supplicant`, and the root filesystem
  (`build-dot-rootfs.py --board cannoli`, to `build/techo5-cannoli-rootfs.tar.gz`). The Bluetooth payload
  for the rescue environment is built too, when its modules and `btbridge` are there.

### On a newer Linux host

On Ubuntu 26.04 (Python 3 only, Rust coreutils) the bundle builds too, with two things to know from
[#610](https://github.com/HuskerMinion/techo5/discussions/610), both in other projects' trees:

- **The TWRP build**: some prebuilt toolchain wrappers in the synced Android tree are Python 2 scripts
  that name `/usr/bin/python` by absolute path, so the TWRP builder's own Python 2.7 on `PATH` doesn't
  reach them. The build stops with `bad interpreter` at about 24 %, or, for
  `prebuilts/gcc/linux-x86/arm/arm-linux-androideabi-4.9/arm-linux-androideabi/bin/as`, with
  `clang.real: error: unable to execute command: posix_spawn failed` at about 83 % (boringssl's
  `libcrypto_no_clang`). The `arm-linux-androideabi`, `aarch64-linux-android` and `x86_64-linux-android`
  4.9 `gcc`/`g++` wrappers and that `as` built once their first line was `#!/usr/bin/env python2.7`.
  That's for the [TWRP builder](https://github.com/Gamer92000/twrp_device_amazon_cannoli) to settle.
- **`magiskpolicy32` under qemu** blocks on a futex when it's run by hand on a host whose process IDs
  pass 65535: 32-bit bionic keeps a mutex owner's ID in 16 bits. cannoli-os-builder runs it under
  `unshare --pid`, so its build isn't affected.

For TECHO5's own builds, install `pkgconf` too ([building.md](building.md)).

The unit's folder (`--unit`, default `../cannoli-<serial>`) is the one you build the bundle in:
`bundle/`, `stock-8349-parts/` (the unpacked 8349 OTA, for an upgrade) and `builds/`.

## Run it

```
python3 tools/install-cannoli.py --serial <serial> --dry-run
python3 tools/install-cannoli.py --serial <serial> --name Kitchen
```

`--dry-run` does the checks, the backups and the builds, and writes nothing to the unit. On a unit that
isn't rooted yet, it stops after the checks and prints the firebreak commands it would run. Each dry run
on a rooted unit keeps a new time-stamped copy of every volume that changed since the last one in
`m0/` (step 4), so a few runs can take several hundred MB there.

Run it from a terminal. firebreak asks its own questions (type `yes`, unplug the power and press
Enter) and writes nothing unless it can ask them, so the installer gives it the terminal.

1. **The unit's state.** The installer reads what the unit is running:

   | adb / fastboot shows | the unit runs | the installer |
   |---|---|---|
   | `device`, adb not root, orange ring | stock Fire OS, setup mode | unlocks it with firebreak |
   | `unauthorized` or `offline` | stock Fire OS whose secure adb has no screen to accept the key (a factory-reset unit) | unlocks it with firebreak, whose BL2 and fastboot path needs no adb, and reads the build from the rooted slot A afterwards |
   | `device`, root adb | firebreak's rooted Fire OS in slot A | goes on |
   | `recovery` | TWRP in slot B (Volume-Up held) | checks 8349's volumes, then boots Fire OS |
   | `fastboot` | the RAM fastboot (action button held) | stops: the build can't be read there |
   | nothing | no USB, or a factory unit on the 2022 launch firmware, which can show only its preloader (`0e8d:2000`) for a moment at power-on | stops, and prints the `firebreak unlock` command to run by hand (it needs no adb); then run the installer again from TWRP. With nothing on USB at all, check the solder joints |

2. **The build.** It reads `ro.build.display.id` and `ro.build.version.number`. From rooted Fire OS or
   TWRP it also checks that the TEE, SCP and MCUPM volumes hash to 8349's, as firebreak does.
   - **8349** goes on.
   - **An older build** (the 2022 launch build, 6.5.6.1/4936, 6.5.7.3/6562 and 7577, 6574.1/8149,
     6.5.7.5/8338 and 8344) needs the upgrade to 8349 first. The installer says so, asks you to type
     `UPGRADE`, and then runs `firebreak cannoli-upgrade` with the unpacked 8349 OTA
     (`update-kindle-cannoli-NS6575_user_8349_0013323246980.bin`, MD5
     `0bf96b3cd8fca30fdd12f61208e44d76`, from
     [FTVDB](https://ftvdb.com/echo/firmware/com.amazon.cannoli.android.os/0bf96b3cd8fca30fdd12f61208e44d76-13323246980-fire-os-6-5-7-5-ns6575-8349-2026-10-27/),
     unpacked with `payload_dump.py`). Then it runs firebreak's unlock again and writes the four
     `brhgptlk` BL2 copies from TWRP, each read back over the image's 249856 bytes. **This upgrade is
     one-way:** the first 8349 TEE boot burns the anti-rollback eFuse, and the 2022 firmware can never
     come back. An Amazon OTA to 8349 does the same. Before the upgrade it backs up the launch volumes and
     BL2 copies from TWRP.
   - **A newer build** stops with nothing written: TECHO5's slot B is built for 8349's kernel. firebreak's
     [cannoli guide](https://github.com/Gamer92000/firebreak/blob/main/docs/cannoli.md) says which builds its unlock works on.
3. **The unlock.** A stock unit is unlocked with `firebreak unlock --device cannoli`, with a fresh
   `--backup` folder in `backups/<serial>/`. Follow its power prompts (unplug the 15 V adapter, Enter,
   plug it back in). The installer doesn't do any of firebreak's work itself.
4. **The backups**, to `backups/<serial>/m0/`, before anything of TECHO5's is written: every UBI volume
   but `cache` and `userdata` (`u_<N>.bin`), the four `brhgptlk` copies, and the Wi-Fi and Bluetooth
   drivers and firmware from Fire OS (`modules/`, `firmware/`). Each copy is checked against the sha256
   the unit computes itself, and `ubi-sha256.txt` lists them with their volume names. A copy already
   there and the same is kept. If a volume has changed, the new copy is saved beside the old one with a
   time stamp. The TWRP that was in slot B is kept as `backups/<serial>/twrp-boot_b.img`: it's the way
   back to recovery. If a rooted 8349 unit's `brhgptlk` copies still hold the launch BL2, the installer
   checks that `stock-8349-parts/brhgptlk_0.img` (`--ota-parts`) is there with 8349's hash, then asks
   before it writes it to them (type `BL2`, or pass `--accept-bl2`). They are written from TWRP before
   `boot_b` is (step 7), while slot B still holds TWRP; on a reinstall over TECHO5 the installer puts the
   kept TWRP back into `boot_b` first.
5. **The build.** `tools/linux/build-cannoli-image.py` builds slot B's image from that backup: boot_a's
   stock 8349 FIT with its ramdisk replaced, checked to be byte-for-byte the stock FIT everywhere else and
   to fit what the unit's U-Boot reads of `boot_b`. Then the Bluetooth payload.
6. **Name, Wi-Fi and key**, the same as `install-dot.py`: the network Fire OS saved (asked about first) or
   `--wifi`, a name for Home Assistant, and a new key in `backups/<serial>/home-assistant.key`, or the
   ones a unit already has.
7. **The writes.** First any `brhgptlk` copies from TWRP (the unit is powered on with Volume-Up held for
   it, then rebooted into Fire OS). Then, from Fire OS in slot A: `boot_b` with `ubiupdatevol`, staged in
   memory (`/dev`) since userdata may have no room for it, and read back over the image's length. Then the root filesystem into the store's slot a (`/data/techo5-store/techo5`,
   slotctl's layout). Any earlier slot a is marked bad and removed first, so a run cut short leaves no
   half-written slot to boot, and the installer reads how much room userdata has. The
   slot takes about 63 MiB unpacked and the tarball is about 32 MB. After a factory reset userdata has
   about 155 MB free, so the whole tarball fits beside the slot. With less room, the tarball is split on
   this computer into parts that each fit and are each a whole tarball. Two of today's slots fit on
   userdata, but on a reinstall over TECHO5 an earlier slot b that leaves too little room is removed too,
   after asking (`--drop-slot-b` answers yes), and with it the way back to that root filesystem. Every part is pushed, checked by
   sha256 on the unit, unpacked with tar's exit status and errors read back, and deleted before the next.
   The slot becomes active only once it has every path the tarball has, the four files init-cannoli boots,
   and its `/bin/sh` symlink. Then come the Bluetooth payload and the name, key, Wi-Fi and wake words.
   Fire OS's own files on userdata are left as they are.

   An earlier version streamed the tarball through `adb exec-in`. On the first unit that stream lost its
   tail without a word, and busybox's tar, which makes symlinks last, left most of them out. A copy cut
   short is now caught by its sha256 before tar sees it.
8. **The first boot.** Unplug the power, hold Volume-Up, plug it back in and keep holding about 5 s. The
   installer waits on the unit's USB console (`1d6b:0104`, "Echo Dot 5 Linux") until a slot has booted
   and its `boot.sh` has counted it healthy. Home Assistant then discovers it as an ESPHome device.

## Setting it up over Bluetooth (`--for-someone-else`)

```
python3 tools/install-cannoli.py --serial <serial> --for-someone-else
```

This is for a Dot you're giving away, and for one you'd rather set up from Home Assistant than from
this computer, for example after a factory reset. It works as `install-dot.py --for-someone-else` does:

- It asks for no Wi-Fi network, name or Home Assistant key, and writes none. A unit with no network
  saved in Fire OS, such as one that was just factory-reset, is fine.
- It clears any name, key and network an earlier install left. It writes a supplicant configuration with
  no network, so Linux doesn't fall back to the network Fire OS saved, and the first-run marker
  (`/data/misc/echolocal/firstrun`).
- On its first slot-B boot the Dot starts its own setup. About 45 seconds after it starts, its ring
  breathes and it offers Improv over Bluetooth. Give it a network from Home Assistant (or
  [improv-wifi.com](https://www.improv-wifi.com)), and that Home Assistant then adds it with nothing typed.

The backups, the build and the writes are the same as without it. It can't be used with `--name`,
`--wifi`, `--wifi-passphrase-file`, `--key-file` or `--ssh-key`, or with `--rescue-only` (the rescue
environment has no setup of its own).

**No SSH key with it.** The first time the daemon sees the first-run marker, it wipes what a giver left
in its state directory, `ssh/` (the allowed SSH keys) included. So a key written alongside the marker
would be gone before the first login, and the installer refuses `--ssh-key` with it. For a unit you're
developing on, install without `--for-someone-else` and pass `--wifi` and `--ssh-key`.

## Rehearsing without a unit

`tools/sim-cannoli-adb.py` stands in for adb. It answers the installer's commands from a unit's `m0/`
backup, so a dry run checks, backs up and builds exactly as it would on that unit:

```
TECHO5_SIM_M0=../cannoli-<serial>/m0 TECHO5_SIM_SERIAL=<serial> \
  python3 tools/install-cannoli.py --adb tools/sim-cannoli-adb.py --serial <serial> --dry-run
```

`TECHO5_SIM_STATE` (`rooted`, `stock`, `recovery`, `none`) and `TECHO5_SIM_BUILD` try the other paths.
`tools/test_install_cannoli.py` runs them.

## Booting TECHO5 by default (optional)

Once TECHO5 runs from slot B, `tools/cannoli-boot-default.py` can turn the button around. A power-on with no
button held then boots TECHO5, and holding Volume-Up at power-on boots Fire OS:

```
python3 tools/cannoli-boot-default.py --serial <serial> probe     # RAM test, twice: no button, then Volume-Up
python3 tools/cannoli-boot-default.py --serial <serial> techo5    # from rooted Fire OS
python3 tools/cannoli-boot-default.py --serial <serial> fireos    # back to Fire OS by default
python3 tools/cannoli-boot-default.py --serial <serial> techo5-only   # no button reaches Fire OS (see TECHO5 only)
python3 tools/cannoli-boot-default.py --serial <serial> --ssh root@<address> fireos   # the same, from TECHO5
```

Why it works this way, and not by selecting slot B:

- **The Volume-Up hook is in slot A's U-Boot only.** It is firebreak's root-a, and its source is
  cannoli-os-builder's `cannoli_os/uboot_buttons.S`. It reads the CPLD (i2c 4-0008, register 0xf0) twice, 20 ms apart.
  When Volume-Up is held on both reads, it sets `mtk_boot` to load `boot_b` and boots that. It never
  changes the slot.
- **Slot B's U-Boot has no hook.** firebreak's recovery-b always boots `boot_b`, with TWRP's fixed load length
  and the recovery configuration. If slot B were selected (firebreak's `select-b` loader writes
  `bcb write 14 7 1 15 7 0` into `misc`), no button would get back to Fire OS. B is also left unsuccessful
  with 7 tries. A `misc` read in TWRP after one boot showed 6, so U-Boot counts the tries down. What
  happens at 0 is not known.

So the tool leaves `misc` on slot A and changes two branch instructions in slot A's U-Boot. After the change, only Volume-Up held
on both reads takes the stock (Fire OS) path, and everything else loads `boot_b`. A failed CPLD read and
U-Boot's own boot request (fastboot or recovery) still go the stock way. The image is made on your
computer from the unit's `bundle/uboot_a.img`. It changes the two instructions and the payload's
`hash-1` value, which the FIT signature does not cover (the same CVE-2026-46728 route firebreak uses).
The input and every output are pinned by sha256.

- **`probe`** loads a test U-Boot into RAM through BL2 with firebreak's listener (`--firebreak`, the
  soldered USB pads). It writes nothing. It reports only what the hook decided:
  `fastboot getvar product` reads `cannoli-keys-<read1>-<read2>-<U|N>`, where U means TECHO5 and N means
  Fire OS. On the first unit, no button gave `cannoli-keys-1e-1e-U` and Volume-Up gave
  `cannoli-keys-1a-1a-N`. Run it before the first write. Unplug the power afterwards to leave the RAM
  fastboot.
- **`techo5` / `fireos`** run from rooted Fire OS or TWRP over adb, or from TECHO5 over SSH
  (`--ssh root@<address>`, `--ssh-key` for the key TECHO5 takes). The tool reads uboot_a's sha1 and
  refuses anything that is neither image. It pushes the new image, checks it on the unit, writes it with
  `ubiupdatevol` (on TECHO5, `ubiblock update`) and reads it back. If the readback differs, it puts the
  previous image back and checks that too, before anything reboots. `--reboot` waits for the new default
  to come up.
- **The write can't be cut short from this side.** Ctrl-C is ignored from the push until the readback,
  with adb or ssh kept out of the console's Ctrl-C (install-cannoli.py's `uninterrupted()`). The write
  runs on the unit in a session of its own, so a USB cable or Wi-Fi that drops ends only the connection.
  The tool waits up to 3 minutes for the unit to answer again and then reads the result. Only a power
  loss during the few seconds of the write itself can leave uboot_a half written.

What changes once TECHO5 is the default:

- A `reboot` from Fire OS lands in TECHO5, and so does a reboot from Linux (`reboot`, a restart from Home
  Assistant, an update's restart). To reach Fire OS, hold Volume-Up at power-on (about 5 s). Without a
  working Volume-Up, run `fireos` from TECHO5 with `--ssh` ([Going back](#going-back)).
- A `boot_b` that doesn't boot means a reboot loop (`bootm` fails, then `reset`). Volume-Up at power-on
  gets out of it into Fire OS.
- If slot A's U-Boot itself fails to start, only firebreak's BL2 route over the soldered pads gets
  the unit back. The probe and the readback are there to make that unlikely.
- `install-cannoli.py` reads uboot_a's hash before its backups and says which button boots what: on a unit
  that boots TECHO5 by default, its first boot (step 8) takes no button, and Fire OS takes Volume-Up. A
  uboot_a that is neither image is taken as firebreak's. A reboot from TWRP that comes back in TWRP tells it
  the same, and it asks for Volume-Up to reach Fire OS.

## TECHO5 only: no Fire OS, and the slots on its volumes (optional)

A unit can drop Fire OS altogether, as the Echo Dot 3rd gen does: no button reaches it, and its two system
volumes (`system_a`, `system_b`, about 125 MB each) become TECHO5's root filesystem slots. Userdata
(192 MiB, shared with Fire OS's files and the store) holds one slot with little to spare: on the first unit,
slot a took 87 MB and 70 MB stayed free, so an update had no room. After the change each slot has a volume
of its own (about 114 MB of UBIFS, 49 MB free with today's root filesystem) and userdata keeps the rest.

Done on G6G22J06247213HQ, from TECHO5 over SSH, in this order:

1. **TECHO5 only.** Test it in RAM first. Both power-ons, with and without Volume-Up, should say `U`:
   ```
   python3 tools/cannoli-boot-default.py --serial <serial> probe-only
   python3 tools/cannoli-boot-default.py --serial <serial> --ssh root@<address> techo5-only --reboot
   ```
   `techo5-only` boots `boot_b` whatever the button says, and when the CPLD read fails too. U-Boot's own
   boot request (fastboot, recovery) still goes the stock way. The first unit read `1e-1e-U` without a
   button and `1a-1a-U` with Volume-Up.
2. **A boot_b whose ramdisk knows the slot volumes** (`init-cannoli`'s `slot_volumes`, this release or
   later). It does nothing until the store has a `slot-volumes` marker, so write it first.
3. **The volumes, then the marker.** Both volumes have to hold a working root filesystem before the
   marker exists. With the marker, each volume is mounted over its `slots/<x>` and hides the directory
   underneath. Wipe one with `ubiblock update /dev/ubi0_<N> /dev/null`, after `ubiblock remove` for the
   kernel's `ubi.block` device. UBIFS formats a wiped volume as it is first mounted.
   ```
   S=/store/techo5
   ubiblock remove /dev/ubi0_9;  ubiblock update /dev/ubi0_9  /dev/null    # system_a
   ubiblock remove /dev/ubi0_10; ubiblock update /dev/ubi0_10 /dev/null    # system_b
   mount -t ubifs ubi0:system_b $S/slots/b && slotctl install <rootfs.tar.gz>    # the spare slot
   mkdir /run/va && mount -t ubifs ubi0:system_a /run/va && tar -xzf <rootfs.tar.gz> -C /run/va
   umount /run/va $S/slots/b; touch $S/slot-volumes; reboot
   ```
   The volume numbers are the first unit's: `cat /sys/class/ubi/ubi0_<N>/name` says.
4. **Free userdata** once both slots have booted (`slotctl install` into the other one, reboot): the
   old slot is still in the directory under the mount. `mount --bind /data /run/raw` shows it, and
   `rm -rf /run/raw/techo5-store/techo5/slots/a/*` removes it.

The slot volumes don't change what `slotctl` and the daemon's updater do. They see the same `slots/a` and
`slots/b`. `slotctl install` empties a mounted slot instead of removing its directory, and the ramdisk's
store bind is recursive (`rbind`), so the running system sees the volumes too. A volume that won't mount
(Fire OS's SquashFS still in it) is left alone and the directory underneath is the slot. A unit part of
the way through still boots.

Fire OS is gone afterwards: its system volumes hold TECHO5, and no button reaches its boot. The way back
is firebreak over the soldered pads (`firebreak restore` with its backup, or `unlock` again), with the
volume backups `install-cannoli.py` keeps in `backups/<serial>/m0/` (`u_9.bin`, `u_10.bin`).

## Going back

- **To Fire OS:** power on without Volume-Up. Slot A is never written by this installer. If you made
  TECHO5 the default, hold Volume-Up at power-on instead, or run `cannoli-boot-default.py fireos`.
- **To Fire OS by default, from TECHO5** (for a unit whose Volume-Up doesn't work):
  `cannoli-boot-default.py --serial <serial> --ssh root@<address> fireos --reboot`. It writes firebreak's
  root-a back from TECHO5 with `ubiblock update`. A TECHO5 built before `ubiblock` had `update` gets
  `bin/ubiblock` from this computer, copied into memory for the run (`--ubiblock`, built as in
  [building.md](building.md)). If TECHO5 doesn't come up either, only firebreak's BL2 route over the
  soldered pads is left.
- **To TWRP in slot B:** from Fire OS, push `backups/<serial>/twrp-boot_b.img` to `/data/local/tmp/` and
  run `ubiupdatevol /dev/ubi0_<boot_b> /data/local/tmp/twrp-boot_b.img` (`boot_b` is volume 8 on the
  first unit; `cat /sys/class/ubi/ubi0_8/name` says).
- **To stock slot A:** `firebreak restore` with the backup firebreak made (its cannoli guide).
