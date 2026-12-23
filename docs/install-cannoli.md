# Installing on the Echo Dot 5th gen (cannoli)

`tools/install-cannoli.py` takes an Echo Dot 5th gen (2022, `cannoli`, MT8519, NAND with UBI) from
stock or rooted Fire OS to TECHO5 Linux in one run. It has installed a handful of units so far, from the
launch firmware, 6574.1 and 8349, and the first units on Fire OS NS65751/8888, rooted keeping 8888 first
([#135](https://github.com/HuskerMinion/techo5-dot/issues/135), TECHO5 discussion [#610](https://github.com/HuskerMinion/techo5/discussions/610)); see
[What you need](#what-you-need). Fewer 8888 units have run it than 8349 ones, and in-place updates and the
TECHO5-only mode haven't been reported on 8888 yet.
Keep its backups, and please open an issue with what worked and what didn't.

> **The release alone is not enough for this one.** Unlike the Dots `tools/install-dot.py` installs, the Echo
> Dot 5th gen's slot-B image is built on your computer from the unit's own kernel, and the installer needs
> pieces you build first that no release carries: the build inputs (`tools/fetch-inputs.py` in TECHO5),
> the patched `wpa_supplicant` and `cannoli_hwfixup.ko` (both built in Linux or WSL, the module from
> Amazon's kernel source drops). The release gives the root filesystem. [Before the first run](#before-the-first-run) has
> the order. Without the inputs the installer stops at the start; without `cannoli_hwfixup.ko` a real run
> stops once it has backed up the unit, because slot B would boot with no speaker, microphones, wake word
> or LED ring ([#132](https://github.com/HuskerMinion/techo5-dot/issues/132)).

> **Updates (December 2026).** An Echo Dot 5th gen that keeps Fire OS (the usual install) has room for
> only one copy of TECHO5, so updates from Home Assistant on dot-v1.0.103 and earlier stop with "the store
> has no room for the new slot" (nothing is changed; the device stays on the version it has). From the
> release after dot-v1.0.103 updates run in place, after one step from a computer: see
> [Updates with Fire OS kept](#updates-with-fire-os-kept-in-place)
> ([#113](https://github.com/HuskerMinion/techo5-dot/issues/113)). A unit that still has Fire OS's
> preinstalled packs on userdata could not update in place to dot-v1.0.109 and dot-v1.0.110 either ("the new
> root filesystem needs ... bytes once unpacked"). From the release after dot-v1.0.110 the root filesystem
> is smaller: an in-place update needs about 110.5 MB of room where dot-v1.0.110 needed 120.3 MB, which fits
> such a unit. If an update still says there isn't enough room, see
> [If an update still says there isn't enough room](#if-an-update-still-says-there-isnt-enough-room)
> ([#1073](https://github.com/HuskerMinion/techo5/issues/1073)).

[hardware-cannoli.md](hardware-cannoli.md) has the board, why the unit is pinned to Fire OS 8349 and 8888, and which
other projects and sources the install depends on. The device's exploration is in TECHO5's discussion
[#610](https://github.com/HuskerMinion/techo5/discussions/610).

The Dot 5 has two boot slots and keeps both:

- **Slot A** is Fire OS, rooted by [firebreak](https://github.com/Gamer92000/firebreak)'s cannoli route
  (`uv run firebreak unlock --device cannoli`). Every ordinary power-on starts it, so the way back is
  always there. The rooted slot A starts no OTA updater service and blocks Amazon's update hosts, so it
  doesn't update itself past the build it is on while it runs.
- **Slot B** is TECHO5 Linux. It starts when **Volume-Up is held at power-on** (about 10 s). Its boot image
  is the unit's own signed kernel and device tree with TECHO5's ramdisk. The ramdisk boots the root
  filesystem from a store on userdata, or stays up as a rescue environment when there is none.
- **A reboot from Linux lands in Fire OS** as firebreak installs the unit. Slot B is only chosen by
  Volume-Up at power-on, so `reboot`, a restart from Home Assistant, or an update's restart starts slot A.
  To come back to Linux, unplug the power and plug it back in holding Volume-Up. To have reboots stay in
  Linux, make TECHO5 the default ([below](#booting-techo5-by-default-optional)).

Amazon's kernel, drivers and firmware are never downloaded from here or published. The installer builds
the slot-B image on your computer from the backup it takes of the unit it runs on.

## What you need

- USB on the board: D+, D- and GND soldered from the 3×3 test pads under the rubber foot to a USB cable,
  with its 5 V wire left off. firebreak's [cannoli guide](https://github.com/Gamer92000/firebreak/blob/main/docs/cannoli.md)
  has the pads. **Plug the USB cable into a port on the computer rather than a USB hub** (the preloader's
  `0e8d:2000` port is usable for only about 150-220 ms at power-on; some hubs never enumerate it, and
  behind others firebreak's handshake stops halfway with `ClearCommError failed (PermissionError(13, ...))`).
  Keep the D+ and D− wires twisted together, as they are inside the cable, and untwist only the couple of
  inches you need to reach the pads: a long loose stretch can keep the unit from being seen at all.
  The Dot's own 15 V adapter powers it.
  **Without soldering:** a 3D-printable
  [pogo-pin guide with a pin-depth spacer](https://makerworld.com/en/models/3842885-echo-dot-5th-gen-pogo-pin-pin-depth-spacer)
  on MakerWorld holds spring pins against the same pads on an ordinary USB data cable (our remix,
  credited on its page, printed and tested on our units). BuroShi's
  [reusable pogo-pin adapter](https://www.printables.com/model/1964766) on Printables is another, with a
  modular and a one-piece version: only the rubber pad on the bottom comes off, and its author has used it
  through full installs on two units (we haven't printed it ourselves). Leave the 5 V wire off with either
  one too, and keep the pins still while the installer runs: a pad that loses contact mid-write is a write
  that stops partway.
- On Windows, the unit's fastboot (`1949:0660`) shows in Device Manager with error Code 28 for each new
  unit: assign Google's "Android ADB Interface" driver to it by hand. Device Manager is also the surest
  place to read the serial for `--serial`: the device's instance path is `USB\VID_1949&PID_0660\<serial>`
  (plug in with the action button held). `fastboot devices` works too, but on some units fastboot drops
  off after a few seconds, before `getvar` answers.
- Fire OS **NS6575/8349** (6.5.7.5, build 8349) or **NS65751/8888** (6575.1, build 8888), or an older
  build that firebreak upgrades to 8349 (see below). TECHO5's slot B is built for these two: 8888 carries
  8349's BL2, U-Boot, TEE, SCP and MCUPM byte for byte, its kernel has 8349's configuration and exported
  symbols, so TECHO5's kernel modules load on both, and the installer knows both stock boot FITs. Slot B
  is made from the unit's own `boot_a`, so on a unit whose slot A was rooted keeping 8888, slot B runs
  8888's kernel.
  **On 8888, root the unit first.** The firebreak unlock this installer runs (a pinned firebreak) puts
  rooted Fire OS 8349 in slot A, whatever the unit ran, so the installer stops a stock 8888 unit before
  it, with nothing written. To keep 8888, root the unit with firebreak's own route first: its
  [cannoli guide](https://github.com/Gamer92000/gamer-firebreak/blob/main/docs/cannoli.md#a-dot-on-build-8888) says which builds that route roots and how. Then run the installer
  again: on a rooted unit it runs no unlock and keeps the build slot A has. A stock unit whose adb lists
  as `unauthorized` or `offline` can't be read before firebreak runs, so before firebreak starts the
  installer says that firebreak's unlock puts Fire OS 8349 in slot A whatever the unit runs, and asks you
  to type `8349` to accept it (`--accept-8349` where nobody is at the terminal). Anything else, or
  nobody to answer, stops with nothing written and firebreak not run. On an 8888 unit that should keep
  8888, don't accept: root it with firebreak's route first too.
  **The first 8888 installs went this way** ([#135](https://github.com/HuskerMinion/techo5-dot/issues/135), TECHO5 discussion
  [#610](https://github.com/HuskerMinion/techo5/discussions/610)): firebreak's route rooted the unit keeping 8888, its root adb
  locked to the computer's key worked on the first boot (no `--insecure-adb`), the installer put
  dot-v1.0.109 in slot B on 8888's own kernel, and `cannoli-boot-default.py techo5` then made TECHO5 the
  default. Fewer 8888 units have run it than 8349 ones, so have the USB test pads wired and know how you
  would put stock Fire OS back (firebreak's guide says which builds its restore puts back), and please
  tell us how it went in an issue. Which Fire OS builds firebreak's unlock works
  on is in firebreak's [cannoli guide](https://github.com/Gamer92000/firebreak/blob/main/docs/cannoli.md).
  **Keep the unit off Wi-Fi** until it is installed, so it takes no update past the build it is on.
- A [firebreak](https://github.com/Gamer92000/firebreak) checkout next to this one (`../firebreak`, or
  `--firebreak`), with [uv](https://docs.astral.sh/uv/) and `adb`/`fastboot` installed (plus
  `contrib/73-cannoli.rules` in `/etc/udev/rules.d/` on Linux). firebreak's "Prepare the host" adds you
  to `plugdev` and `dialout` in one `usermod`; on Arch, which has no `dialout` group (its serial ports
  belong to `uucp`), that command fails as a whole and adds you to neither
  ([#136](https://github.com/HuskerMinion/techo5-dot/issues/136)), so add the groups one at a time:
  `sudo usermod -aG plugdev "$USER"`, then `sudo usermod -aG dialout "$USER"`, or on Arch
  `sudo usermod -aG uucp "$USER"`. **No bundle is needed:** firebreak
  downloads the pinned recovery and tools itself and builds the rooted slot-A image on your computer, with
  no overlay (`--overlay` is not passed, so plain rooted stock Fire OS goes into slot A without `hassmic`
  holding the speaker and microphones). Linux works directly; on Windows, run from **Windows' own Python**
  rather than WSL, where `usbipd` does not attach the short BL2 USB window in time.
- TECHO5 checked out next to this one (`../techo5`), for `tools/fetch-inputs.py`, and Linux or WSL for
  the two builds below. For TECHO5's own builds on Linux, install `pkgconf` too ([building.md](building.md)).
- The pieces of the slot-B build, which the release does not carry ([Before the first run](#before-the-first-run)):
  the inputs in `inputs/`, the patched `wpa_supplicant` in `build/wpa_supplicant/`, and `cannoli_hwfixup.ko`
  in `build/cannoli-hwfixup/`. The Bluetooth payload for the rescue environment is built too, when its
  modules and `btbridge` are there.
- The root filesystem: the release's `techo5-cannoli-rootfs-<version>.tar.gz`, passed with `--rootfs`, or
  your own build at `build/techo5-cannoli-rootfs.tar.gz` (`build-dot-rootfs.py --board cannoli`), which is
  the default. A real run stops without one unless `--rescue-only` is passed.

### Before the first run

Run these from this checkout. [building.md](building.md#the-echo-dot-5th-gens-slot-b-image) has the
details of each build.

**The builds in steps 2 and 4 need an x86_64 computer** (a PC running Linux, an Ubuntu live USB, or WSL's
Ubuntu on Windows): they download an x86_64 cross compiler (`armv7l-linux-musleabihf-cross`
from musl.cc), which doesn't run on a Raspberry Pi or another Arm computer. The unlock and the install
itself do run on a Pi. If you build on another computer than the one that took the backup, copy
`backups/<serial>/` over first. On a live USB, keep the work folders (`~/wpa-build`, `~/cannoli-kernel-6571`)
on a real drive, since a live session forgets everything when it restarts.

1. **The inputs** (Alpine's base image, `busybox.static`, the rescue packages):
   `python3 ../techo5/tools/fetch-inputs.py --device dot --dot . --out inputs`. The installer stops at the
   start without `inputs/busybox.static` (`--inputs`, or `TECHO5_INPUTS`).
2. **The patched `wpa_supplicant`**, in Linux or WSL: `tools/linux/build-wpa-supplicant.sh`. Without it the
   rescue environment carries Alpine's, which does not join on this unit's Wi-Fi driver.
3. **The unit's backup:** `python3 tools/install-cannoli.py --serial <serial> --dry-run` on a rooted unit
   backs up every UBI volume but `cache` and `userdata`, and the stock drivers and firmware, to
   `backups/<serial>/m0/` in this checkout (`--backups`).
   On a stock unit the dry run stops after the checks: the first real run unlocks it with firebreak, takes
   the backup, and then stops for step 4 with nothing written to slot B. The installer creates no
   `../cannoli-<serial>` folder; it only reads one (`--unit`) if you keep a firebreak `bundle/`, an unpacked
   8349 OTA (`stock-8349-parts/`) or a `builds/cannoli_hwfixup.ko` there.
4. **`cannoli_hwfixup.ko`**, in Linux or WSL, from that backup and Amazon's 6.5.7.1 and 6.5.5.5 source
   drops:
   `FILL=<6.5.5.5 kernel tree> tools/linux/build-cannoli-hwfixup.sh <6.5.7.1 drop>/platform.tar backups/<serial>/m0/u_<N>.bin backups/<serial>/m0/modules/*.ko`,
   with `u_<N>` the `boot_a` row of `backups/<serial>/m0/ubi-sha256.txt`
   ([building.md](building.md#the-echo-dot-5th-gens-slot-b-image) says which folder `FILL` is). It writes
   `build/cannoli-hwfixup/cannoli_hwfixup.ko`, where the installer looks (or pass `--hwfixup <file>`).
   **When Amazon's source page can't be reached**, the release's
   `techo5-cannoli-bt-modules-source.tar.xz` serves instead of both drops: it is the tree the release's
   modules were built from, with what came from 6.5.5.5 already in it. Unpack it where the script keeps its
   tree, `kernel/mediatek/` under `WORK` (default `~/cannoli-kernel-6571`), and leave `FILL` unset:

   ```
   mkdir -p ~/cannoli-kernel-6571/kernel/mediatek
   tar xJf techo5-cannoli-bt-modules-source.tar.xz -C ~/cannoli-kernel-6571/kernel/mediatek
   tools/linux/build-cannoli-hwfixup.sh none backups/<serial>/m0/u_<N>.bin backups/<serial>/m0/modules/*.ko
   ```

   With the tree there the script doesn't open `platform.tar`, but it still takes a first argument, so any
   word does (`none` above). The CRC check is the same: on an 8888 unit, with its own `boot_a` and
   modules, it printed `47 imports, every CRC the shipped kernel's`
   ([#135](https://github.com/HuskerMinion/techo5-dot/issues/135)). `build-cannoli-bt-modules.sh` takes
   the same arguments ([building.md](building.md#kernel-modules)).
5. **The install**, below.

## Run it

```
python3 tools/install-cannoli.py --serial <serial> --dry-run
python3 tools/install-cannoli.py --serial <serial> --name Kitchen
```

`--dry-run` does the checks, the backups and the builds, and writes nothing to the unit. On a unit that
isn't rooted yet, it stops after the checks and prints the firebreak commands it would run. A dry run
without `cannoli_hwfixup.ko` goes on and says so; a real run stops for it once the backup is taken
(`--no-hwfixup` installs without it, with no sound or LED ring). Each dry run
on a rooted unit keeps a new time-stamped copy of every volume that changed since the last one in
`m0/` (step 4), so a few runs can take several hundred MB there.

Run it from a terminal. firebreak asks its own questions (type `yes`, unplug the power and press
Enter) and writes nothing unless it can ask them, so the installer gives it the terminal.

1. **The unit's state.** The installer reads what the unit is running:

   | adb / fastboot shows | the unit runs | the installer |
   |---|---|---|
   | `device`, adb not root, orange ring | stock Fire OS, setup mode | unlocks it with firebreak |
   | `unauthorized` or `offline` | stock Fire OS whose secure adb has no screen to accept the key (a factory-reset unit) | asks for `8349` to be typed (or `--accept-8349`): the build can't be read, and firebreak's unlock puts Fire OS 8349 in slot A whatever the unit runs. Then unlocks it with firebreak, whose BL2 and fastboot path needs no adb, and reads the build from the rooted slot A afterwards |
   | `device`, root adb | firebreak's rooted Fire OS in slot A | goes on |
   | `recovery` | TWRP in slot B (Volume-Up held) | checks 8349's volumes (8888 has the same), then boots Fire OS |
   | `fastboot` | the RAM fastboot (action button held) | stops: the build can't be read there. The stock fastboot has no `fetch` or `getvar all`, and its `version-bootloader` is the same on 6574.1 and 8349 |
   | nothing | no USB, or a factory unit on the 2022 launch firmware (6.5.5.5, NS6555/4302 on one unit), which can show only its preloader (`0e8d:2000`) for a moment at power-on | stops, and prints `uv run firebreak unlock --device cannoli` to run first (it needs no adb); once firebreak roots Fire OS in slot A, run the installer again. With nothing on USB at all, check the solder joints and avoid USB hubs |

   **TWRP and adb.** In TWRP the ring keeps turning for as long as TWRP runs; that is TWRP, not a boot
   loop. TWRP is on USB as `18d1:d001` ("Cannoli-TWRP"; `lsusb` may call it "Nexus 4 (fastboot)"). If
   that shows but `adb devices` stays empty:
   - On Linux, check that firebreak's `contrib/73-cannoli.rules` is in `/etc/udev/rules.d/` (then
     `sudo udevadm control --reload-rules && sudo udevadm trigger` and plug in again), and try
     `adb kill-server`. On one unit only `adb attach usb` brought it into `adb devices` (newer adb can
     hold a USB device detached).
   - On Windows, TWRP is a new device that needs the Android ADB Interface driver assigned by hand, as
     the fastboot device did.

2. **The build.** It reads `ro.build.display.id` and `ro.build.version.number`. From rooted Fire OS or
   TWRP it also checks that the TEE, SCP and MCUPM volumes hash to 8349's, as firebreak does. TWRP's own
   build props say nothing about Fire OS, so there it reads them from slot A's `system_a`, mounted
   read-only through `bin/ubiblock` (`--ubiblock`, built as in [building.md](building.md)).
   - **8349** goes on. **8888** goes on when slot A is already rooted on 8888; a stock 8888 unit stops
     before firebreak's unlock, which would put 8349 in slot A (see [What you need](#what-you-need)).
     8888 carries 8349's TEE, SCP and MCUPM, so it never takes the upgrade.
   - **An older build that already carries 8349's TEE, SCP and MCUPM** goes on without the upgrade.
     6574.1/8149 and 6574.1/8138 do. On a stock unit adb can't read those volumes, so for an older build
     the installer runs firebreak's unlock first: it checks them itself and roots the unit directly if
     they are 8349's, and asks before upgrading if they are older.
   - **Any other build older than 8349** needs the upgrade to 8349 first: for example the 2022 launch
     build, 6.5.6.1/4936, 6.5.7.3/6562 and 7577, 6.5.7.5/8338 and 8344. The list is examples, not every
     build that works; whether firebreak's loader runs on a given build is a question for firebreak. From TWRP, where those volumes have been read, the installer
     says so, asks you to type `UPGRADE`, and then runs `firebreak unlock --device cannoli`, which
     downloads the pinned 8349 OTA (`update-kindle-cannoli-NS6575_user_8349_0013323246980.bin`), asks
     before upgrading the nine volumes, flashes the four `brhgptlk` BL2 copies, and roots slot A. **This
     upgrade is one-way:** the first 8349 TEE boot burns the anti-rollback eFuse, and the 2022 firmware
     can never come back. An Amazon OTA to 8349 does the same.
   - **Any other build newer than 8349** stops with nothing written: TECHO5's slot B is built for 8349's
     and 8888's kernels only, and the upgrade would take a newer TEE back. In TWRP, a TEE that isn't 8349's with
     a `system_a` whose build can't be read stops too. firebreak's
     [cannoli guide](https://github.com/Gamer92000/firebreak/blob/main/docs/cannoli.md) says which builds its unlock works on.
3. **The unlock.** A stock (or older-build) unit is unlocked with `uv run firebreak unlock --device cannoli`
   (which saves its own slot backups in `~/.local/share/firebreak-backups/cannoli-<serial>` on Linux).
   Follow its power prompts (unplug the 15 V adapter, Enter, plug it back in). The installer doesn't do
   any of firebreak's work itself. Some things to expect from firebreak:
   - It asks for `yes` before writing (and once more before upgrading a launch-firmware unit to 8349).
     That `yes` is firebreak's write confirmation. On a unit whose build couldn't be read, the installer
     has already asked for `8349` (step 2) before starting firebreak, since the unlock puts 8349 in slot A.
   - With the unit in TWRP, it reads `system_a` for about 3 minutes without printing anything. That isn't a hang.
   - To reach TWRP, `unlock` writes TWRP to `boot_b` and `uboot_b` before it backs up the volumes, so the
     unit's stock `boot_b` and `uboot_b` aren't kept in the backup.
   - If it suggests `uvx firebreak@latest`, ignore that: the firebreak on PyPI has no cannoli route.
4. **The backups**, to `backups/<serial>/m0/`, before anything of TECHO5's is written: every UBI volume
   but `cache` and `userdata` (`u_<N>.bin`), the four `brhgptlk` copies, and the Wi-Fi and Bluetooth
   drivers and firmware from Fire OS (`modules/`, `firmware/`). Each copy is checked against the sha256
   the unit computes itself, and `ubi-sha256.txt` lists them with their volume names. A copy already
   there and the same is kept. If a volume has changed, the new copy is saved beside the old one with a
   time stamp. The TWRP that was in slot B is kept as `backups/<serial>/twrp-boot_b.img`: it's the way
   back to recovery. If a rooted unit's `brhgptlk` copies still hold the launch BL2, the installer
   checks that `stock-8349-parts/brhgptlk_0.img` (`--ota-parts`) is there with 8349's hash, then asks
   before it writes it to them (type `BL2`, or pass `--accept-bl2`). They are written from TWRP before
   `boot_b` is (step 7), while slot B still holds TWRP; on a reinstall over TECHO5 the installer puts the
   kept TWRP back into `boot_b` first.
5. **The build.** `tools/linux/build-cannoli-image.py` builds slot B's image from that backup: boot_a's
   stock FIT with its ramdisk replaced (it must be the stock FIT of the build the unit runs, 8349's or
   8888's), checked to be byte-for-byte the stock FIT everywhere else and
   to fit what the unit's U-Boot reads of `boot_b`. Then the Bluetooth payload.
6. **Name, Wi-Fi and key**, the same as `install-dot.py`: the network Fire OS saved (asked about first) or
   `--wifi`, a name for Home Assistant, and a new key in `backups/<serial>/home-assistant.key`, or the
   ones a unit already has.
7. **The writes.** First any `brhgptlk` copies from TWRP (the unit is powered on with Volume-Up held for
   it, then rebooted into Fire OS). Then, from Fire OS in slot A: `boot_b` with `ubiupdatevol`, staged in
   memory (`/dev`) since userdata may have no room for it, and read back over the image's length. Then the root filesystem into the store's slot a (`/data/techo5-store/techo5`,
   slotctl's layout). Any earlier slot a is marked bad and removed first, so a run cut short leaves no
   half-written slot to boot, and the installer reads how much room userdata has. The
   slot takes about 81 MiB unpacked and the tarball is about 42 MB. After a factory reset userdata has
   about 110 to 155 MB free, so the whole tarball may not fit beside the slot. Then it is split on
   this computer into parts that each fit and are each a whole tarball. On a reinstall over TECHO5, an
   earlier slot b that leaves too little room is removed too,
   after asking (`--drop-slot-b` answers yes), and with it the way back to that root filesystem. Every part is pushed, checked by
   sha256 on the unit, unpacked with tar's exit status and errors read back, and deleted before the next.
   The slot becomes active only once it has every path the tarball has, the four files init-cannoli boots,
   and its `/bin/sh` symlink. Then come the Bluetooth payload and the name, key, Wi-Fi and wake words.
   Fire OS's own files on userdata are left as they are.

   An earlier version streamed the tarball through `adb exec-in`. On the first unit that stream lost its
   tail without a word, and busybox's tar, which makes symlinks last, left most of them out. A copy cut
   short is now caught by its sha256 before tar sees it.
8. **The first boot.** Unplug the power, hold Volume-Up, plug it back in and keep holding about 10 s. The
   installer waits up to 15 minutes on the unit's USB console (`1d6b:0104`, "Echo Dot 5 Linux") until a
   slot has booted and its `boot.sh` has counted it healthy. Home Assistant then discovers it as an
   ESPHome device.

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

- **The Volume-Up hook is in slot A's U-Boot only.** It is firebreak's root-a (`firebreak/assets/cannoli/uboot_buttons.S`). It reads the CPLD (i2c 4-0008, register 0xf0) twice, 20 ms apart.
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
computer from firebreak's root-a `uboot_a.img`, the same on 8349 and 8888 (found in `~/.cache/firebreak/cannoli-made/uboot_a.img`,
`backups/<serial>/m0/`, or passed with `--uboot-a`). It changes the two instructions and the payload's
`hash-1` value, which the FIT signature does not cover (the same CVE-2026-46728 route firebreak uses).
The input and every output are pinned by sha256.

- **`probe`** loads a test U-Boot into RAM through BL2 with firebreak's listener (`--firebreak`, the
  soldered USB pads). It writes nothing. It reports only what the hook decided:
  `fastboot getvar product` reads `cannoli-keys-<read1>-<read2>-<U|N>`, where U means TECHO5 and N means
  Fire OS. On the first unit, no button gave `cannoli-keys-1e-1e-U` and Volume-Up gave
  `cannoli-keys-1a-1a-N`. Run it before the first write. Unplug the power afterwards to leave the RAM
  fastboot.
- **`techo5` / `fireos`** run from rooted Fire OS or TWRP over adb, or from TECHO5 over SSH
  (`--ssh root@<address>`, `--ssh-key` for the key TECHO5 takes). Started as the unit is plugged in, it
  waits up to 3 minutes for Fire OS to come up on adb, which takes about a minute. The tool reads uboot_a's sha1 and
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

## Updates with Fire OS kept (in place)

On a unit installed the default way, Fire OS stays in slot A and TECHO5's store shares the 192 MiB userdata
with it: room for one root filesystem slot (on the first unit slot a took 87 MB and 70 MB stayed free). The
A/B update that other Dots use cannot unpack a second one there. This build updates the running slot **in
place** instead, and the update card says "installing" as before:

1. The tarball is downloaded and checked (size and SHA-256) into the store's own `incoming` folder on userdata
   (the store is a separate mount, so a download anywhere else would be copied, not moved, and need room twice). It needs its own size plus 8 MB
   free, and the new tree, once unpacked, must fit in the room the running slot gives up: free space + the
   slot's size - the tarball >= the tree + 10% + 8 MB. With the first unit's numbers (70 MB free, slot 87 MB,
   tarball about 40 MB, tree about 90 MB) that is 117 MB against 107 MB needed. Nothing has been touched yet
   if either check fails.
2. `slotctl inplace` checks the tarball is a TECHO5 Dot rootfs, renames it into the store as `inplace.tar.gz`
   (it refuses a tarball from outside the store rather than copy it) and writes the marker `inplace.pending` last. The running slot is not changed while it runs.
3. The device reboots. The ramdisk (boot_b), before it picks a slot, finds the marker, sets the slot's state to
   `installing`, unpacks the tarball over it, puts it on trial and removes the marker and tarball. The
   reboot is what switches; nothing runs from the slot while it is replaced.
4. The new slot boots on trial (two tries); once the daemon has stayed up 90 s it is committed.

Updating in place keeps no older copy to fall back to: if a new release fails to boot twice, the unit stops
in the rescue system (SSH works there) and the way back is to run `install-cannoli.py` again with a root
filesystem, or go back to Fire OS.

**If the power goes out:**
- before step 2 finishes: the old slot is whole and boots as usual (a leftover tarball is swept at the next
  update);
- during the unpack: the slot is `installing`, which the ramdisk never boots. The next boot unpacks the
  staged tarball again (up to three tries; a power cut during an unpack uses one of them, because the try is
  counted before the unpack starts). A tarball that cannot be unpacked empties the half-written slot, so
  the store is not left full. If the tarball is gone or three tries failed, the unit stays in the rescue
  environment: Wi-Fi and SSH as in "Going back". Set `S=/data/techo5-store/techo5` there first;
  `slotctl -s $S status` shows `installing`. Then:
  - to **try again** with the tarball still in the store (`ls $S` shows `inplace.tar.gz` and
    `inplace.pending`): `rm $S/inplace.attempts` and reboot. Do not run `slotctl -s $S inplace-cancel`: it deletes
    the only copy of the tarball;
  - to **install something else**: first empty the half slot (`rm -rf $S/slots/<x>/*`, with `<x>` the slot
    `slotctl -s $S status` shows as `installing`) and `slotctl -s $S inplace-cancel`, then
    `slotctl -s $S install` a new rootfs. It unpacks into the *other* slot, so while the half tree is
    still there the store has no room for it;
- on trial: **there is no old slot to fall back to.** If the new version does not stay up (it never reaches
  90 s with the daemon running), its two tries run out, the slot is marked bad and the unit ends in the
  rescue environment, with Wi-Fi and SSH but no TECHO5 system. To recover from rescue (`ssh root@<address>`;
  `S=/data/techo5-store/techo5`):
  1. `slotctl -s $S status` shows which slot is bad. Copy a known good rootfs tarball into the store, for
     example `scp techo5-cannoli-rootfs.tar.gz root@<address>:$S/incoming/` (make the folder first).
  2. Empty the bad slot and forget it, so the install goes into it: `rm -rf $S/slots/<x>/*;
     rm -f $S/slots/<x>.state $S/active`.
  3. `slotctl -s $S install $S/incoming/techo5-cannoli-rootfs.tar.gz`, then `reboot`.
  In-place updates also need the slot and the store on one filesystem (userdata); a unit whose slots have
  volumes of their own (the TECHO5-only step below) updates A/B with a rollback instead.

Fire OS is untouched throughout: power on with Volume-Up (or without it, on a unit not set to boot TECHO5
by default) to reach it. There is no previous version to roll back to with one slot, since the old tree
is gone once the unpack starts.

### The root filesystem's size

What decides whether a unit with Fire OS kept can update in place is the new tree's unpacked size (the
tarball's, as gzip records it): it needs that plus a tenth plus 8 MB, against the store's free space plus the
running slot minus the tarball. Fire OS's own files on userdata differ from unit to unit; a unit that still
has the preinstalled packs Fire OS keeps in `/data/davs` (about 28 MB) had 110.9 MB, where dot-v1.0.109's
tree needed 116.9 MB and dot-v1.0.110's 120.3 MB (101.8 MB unpacked)
([#1073](https://github.com/HuskerMinion/techo5/issues/1073)). So the root filesystem was made smaller, with
nothing taken away that the unit uses:

- `btbridge` and `ubiblock` are no longer programs of their own: they are hard links to the daemon, which
  runs as either when started by that name (3.5 MB). The rescue Bluetooth payload and `install-cannoli.py`
  still use stand-alone builds of them, since those run without the daemon.
- `/bin/busybox` is the static busybox under a second name (0.7 MB); it has every applet the other had.
- Left out: `eapol_test` and `btmon` (2.1 MB), which nothing on the unit runs, the GObject introspection
  files, which only language bindings the image does not have would read (1.1 MB), and libraries that no
  program in the image loads (1.3 MB). The build checks, on every image, that every library a program needs
  is still in it.
- The Spotify Connect receiver (`techo5-librespot`) is built for size.

Built from dot-v1.0.110's inputs, the tree is 93.0 MB unpacked (91.8 MB in files) and needs 110.7 MB in
place, and the tarball is 44.1 MB instead of 48.2 MB. That is before `techo5-librespot` is rebuilt for size,
which should take it to about 89 MB unpacked and 106.4 MB needed. A unit on dot-v1.0.110 also gets back the
4 MB the smaller tarball does not take. A unit's own numbers are in the update card's message when an update
does not fit.

The image grew back a little: dot-v1.0.112 needed 111.3 MB, 0.3 MB more than one unit had
([#158](https://github.com/HuskerMinion/techo5-dot/issues/158)). From the release after dot-v1.0.112, the
Bluetooth mesh daemon and some test and command-line tools are left out too. Nothing on the Dot runs them. That
takes the need down to about 110.5 MB.

What this means if your Echo Dot 5th gen keeps Fire OS: from the release after dot-v1.0.110, an update in
place needs about 110.5 MB of room (the tree, a tenth more and 8 MB) where dot-v1.0.110 needed 120.3 MB. On a
unit set up like the one in [#1073](https://github.com/HuskerMinion/techo5/issues/1073), which had 111.5 MB
for dot-v1.0.110, the smaller release fits, with under 1 MB to spare (a little more once the smaller tarball is
the one downloaded), so anything else that takes room on the store can still stop it. It has been installed on an Echo Dot 5th gen both into an empty slot and in place over
dot-v1.0.110, and runs as before. Nothing changes in how you update: Home Assistant's update card installs it
in place as described above.

These numbers are the Echo Dot 5th gen's. The Echo Dot 4th gen and the Echo Pop have root filesystems and
stores of their own sizes; their guides say what they need.

#### If an update still says there isn't enough room

Nothing on the unit is changed when an update is refused for room: it stays on the version it has. The update
card says why, in one of these forms:

- "update: the new root filesystem needs N bytes once unpacked and the store has M for it with the running
  slot emptied (...)": the new tree does not fit where the running one is.
- "update: N bytes free for the download of M bytes (and 8388608 to spare)": the tarball itself does not fit.

What to do, in this order:

1. If the message goes on "The store still holds boot_b-prev.img (N MB), the boot image update-boot.py kept
   before it wrote boot_b", run `python3 tools/update-boot.py --serial <serial> --address <address>
   --forget-previous` from this checkout (once the new `boot_b` has started TECHO5; the copy on the computer
   stays). That frees about 12 MB, more than most units are short. Then update again from Home Assistant.
2. If an earlier A/B update left a second, older slot beside the running one, `update-boot.py --stage
   <rootfs.tar.gz> --dry-run` names it and offers `--drop-spare-slot` (see above).
3. Fire OS's logs under `/data/acedropbox` can be cleared. **Do not delete `/data/davs`**: it holds the only
   copy of the unit's non-`en-US` wake word models.
4. If you use **Alexa (Amazon's engine)**, its copy can be removed for the update. That frees about 17 MB, and
   your Dot copies it again from Fire OS.
   1. If you added wake words from another Echo, save them first with **Save these wake words to this computer**
      on the setup page. They are deleted with the copy.
   2. In Home Assistant, pick another wake word. The built-in Alexa is fine.
   3. Over SSH, run `rm -r /store/techo5/vendor-wake`.
   4. Update from Home Assistant.
   5. Pick **Alexa (Amazon's engine)** again.

   Updating to dot-v1.0.114 can still need this. Later updates shouldn't, because dot-v1.0.114 counts the room
   better.
5. If it still does not fit, please open an issue with the update card's message (its two numbers are what
   is needed to tell how far short the unit is).

This needs both a `boot_b` whose ramdisk knows `inplace-apply` and a running release whose daemon and
`slotctl` know in-place updates (this release or later). A unit already in the field runs a release that
predates in-place updates: Home Assistant's updater runs the daemon and `slotctl` already on the unit, so
updating `boot_b` alone still leaves the next Home Assistant update trying A/B and failing with "no room for
the new slot". Update `boot_b` and stage the new release once from a computer, with the unit running TECHO5
and its SSH switch on. It needs the release's root filesystem (`techo5-cannoli-rootfs-<version>.tar.gz`),
the installer's backup of the unit (`backups/<serial>/m0`) and the build inputs (`tools/fetch-inputs.py
--device dot` in TECHO5); the rescue keeps the `wpa_supplicant`, `busybox.static` and shared libraries the
unit already runs from its current `boot_b` unless you pass your own `wpa_supplicant`.

1. A dry run first, which changes nothing on the unit or the computer:
   `python3 tools/update-boot.py --serial <serial> --address <address> --stage techo5-cannoli-rootfs-<version>.tar.gz --dry-run`.
   It builds the new `boot_b`, checks it fits, checks the tarball's board, that the store is one volume (not
   TECHO5 only) and that the store has room, and lists how the ramdisk differs from the one the unit boots.
   The rescue's programs, drivers and firmware must not differ at all (it stops if they do); other
   differences, such as a newer library from a package update, are listed under a short digest.
2. If the list looks right, run the same command without `--dry-run`, plus `--accept-ramdisk-changes <digest>`
   with the digest from step 1 (if one was printed) and `--stage techo5-cannoli-rootfs-<version>.tar.gz`. It
   keeps the old image as `boot_b-prev.img` in the store and on the computer, writes `boot_b` with
   `ubiblock update`, reads it back by sha256 (and writes the old one back if the readback differs), then
   copies the release tarball into the store, stages it with this checkout's `slotctl inplace`, checks the
   marker and leaves the reboot to you. Do not unplug the unit while it writes: a power cut during the
   `boot_b` write itself can leave `boot_b` unreadable, and the way back is to boot Fire OS in slot A (power
   on without Volume-Up, or holding Volume-Up if TECHO5 is the default) and re-run `install-cannoli.py` (or
   write `backups/<serial>/boot_b-prev.img` with `ubiupdatevol`, as "Going back" does for `twrp-boot_b.img`),
   or firebreak's BL2 route over the soldered USB pads (`firebreak restore` or `uv run firebreak unlock
   --device cannoli`, in "Going back") if Fire OS cannot be reached.
3. Restart the Dot. The new `boot_b` unpacks the staged release at the next boot, and Home Assistant handles
   every update after that in place.

Re-running the installer does the same. If `boot_b` already holds an in-place-capable ramdisk, `--stage-only
--stage techo5-cannoli-rootfs-<version>.tar.gz` stages the release without rewriting `boot_b`. After the new
`boot_b` and release have booted healthy,
`python3 tools/update-boot.py --serial <serial> --address <address> --forget-previous` removes
`boot_b-prev.img` from the unit's store (it checks that `boot_b` still holds what was written, that the unit
rebooted since, and that the booted slot is good) and frees the ~12 MB the previous image holds, which
updates need; the copy on the computer stays. (If a tight store cannot hold both `boot_b-prev.img` and the
tarball at once, update `boot_b` without `--stage`, reboot, run `--forget-previous`, and then run
`--stage-only --stage <rootfs.tar.gz>`.)

If the store is still short of room because an earlier A/B update left an older second slot beside the
running one (along with `vendor-wake/`), `update-boot.py --stage` reports the non-booted, non-active spare
slot and offers `--drop-spare-slot`. Re-running without `--dry-run` and with `--drop-spare-slot` removes
only that spare slot (after re-checking over SSH that the booted slot is active and good, and that the
target is neither active nor booted) and then re-checks free space before writing `boot_b` or staging the
tarball.

**Do not delete `/data/davs` to free space.** On the Echo Dot 5th gen, `/data/davs` (under
`/data/davs/resources`) holds the only copy of the non-`en-US` wake word models preinstalled on the unit;
they are not on the read-only system partition and cannot be recovered once deleted without a backup. If
you need to free space on `/data` by hand, remove the unused spare slot (with `--drop-spare-slot`) or clear
Fire OS's logs under `/data/acedropbox` instead—both are safe to free.

The TECHO5-only step below stays optional: it gives each slot a
volume of its own and so keeps A/B updates with a rollback, at the cost of Fire OS.

### Updates from the changed files only (delta)

When a release publishes its per-file pack beside the tarball (`techo5-<board>-files-<version>.pack` and
`.idx.gz`) and the unit's daemon has the delta client, the update is built in the other slot instead:
the files the running slot already has are hard linked (under `/usr`, `/lib`, `/bin` and `/sbin`) or
copied from it, and only the files that changed are downloaded (about 22 MB instead of the 44 MB tarball
from v1.0.110 to v1.0.111). The new slot is checked file by file against the release's index before the
unit switches to it, boots on trial as an A/B update does, and the slot it came from stays as the way back.
Anything that goes wrong falls back to the tarball and the in-place update above.

When the store has room for the new files beside both slots, the new tree is built next to the other
slot (`slots/<x>.next`), which keeps the previous release until the new tree has been checked and takes
its place. When it does not, the other slot is emptied first only if what emptying it gives back, as
measured when that slot was built, makes the build fit; otherwise the delta update is refused and nothing
is removed. If the other slot was emptied for room and the connection then fails while the changed files
download, the unit keeps running the release it has, with no older one to roll back to until the next
update. `update-boot.py --stage` needs that other slot empty when it shares files with the running one,
and says so (`--drop-spare-slot`).

## No sound, wake word or LED ring (slot B without `cannoli_hwfixup.ko`)

U-Boot leaves the ring, the amplifier and the microphone converter disabled on a slot-B boot, and
`cannoli_hwfixup.ko` in slot B's ramdisk brings them up. Installers before this check built slot B without
it, with only a note, when it had not been built
([#132](https://github.com/HuskerMinion/techo5-dot/issues/132)). Such a unit joins Wi-Fi and Home Assistant
but plays nothing, hears nothing and shows no ring: `echod.log` says `open /dev/snd/controlC0: no such file
or directory` and `no LED ring on this device`, and `/data/techo5-linux/first-boot.log` has no
`cannoli_hwfixup: N of M parts brought up` line after `init started`. `update-boot.py` now refuses to
rebuild such an image without a choice. To add the module, with the unit running TECHO5 and its SSH switch
on (with a key):

1. Build the inputs, the patched `wpa_supplicant` (optional here: without one, the one in the unit's
   image is kept) and `cannoli_hwfixup.ko` from the installer's backup in `backups/<serial>/m0/`, as in
   [Before the first run](#before-the-first-run) (steps 1, 2 and 4).
2. A dry run, which writes nothing:
   `python3 tools/update-boot.py --serial <serial> --address <address> --hwfixup build/cannoli-hwfixup/cannoli_hwfixup.ko --dry-run`.
   It lists the ramdisk changes, the module among them, under a short digest.
3. The same command without `--dry-run`, plus `--accept-ramdisk-changes <digest>` with the digest from
   step 2. It keeps the old image as `boot_b-prev.img`, writes `boot_b` and reads it back.
4. Restart the Dot into slot B (Volume-Up held at power-on, unless TECHO5 is the default). `first-boot.log`
   then has the `cannoli_hwfixup: N of M parts brought up` line.

## TECHO5 only: no Fire OS, and the slots on its volumes (optional)

A unit can drop Fire OS altogether, as the Echo Dot 3rd gen does: no button reaches it, and its two system
volumes (`system_a`, `system_b`, about 125 MB each) become TECHO5's root filesystem slots. Userdata
(192 MiB, shared with Fire OS's files and the store) holds one slot with little to spare: on the first unit,
slot a took 87 MB and 70 MB stayed free, so an A/B update had no room (updates then run in place, see above). After the change each slot has a volume
of its own (about 114 MB of UBIFS, 49 MB free with today's root filesystem) and userdata keeps the rest.

Done on the first unit, from TECHO5 over SSH, in this order:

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
