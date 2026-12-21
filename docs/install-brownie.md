# Installing on the Echo Dot 4th gen (brownie)

`tools/install-brownie.py` takes an Echo Dot 4th gen (2020, model B7W64E, `brownie`, MT8512, SPI NAND
with UBI) from stock Fire OS to TECHO5 Linux in one run. **The unit does not need rooting first**: the
installer carries out the unlock itself, through the preloader's USB download window on the board's pads
(below), which opens before anything on the NAND is read, so stock, rooted or half-installed units all
start the same way. Every unit needs the pads once; after that TECHO5 gives root over SSH and USB, and
new root filesystems go in over the network. **Tested on two units so far**: ours on Fire OS NS6575/8349 (its
first unlock from stock, and reinstalls since, used the same upload and loader), and one on NS65751/8888
(techo5-dot#103), installed from Linux and from an Apple Silicon Mac (techo5-dot#106). Please open an issue with what worked and what didn't.

How the unit was opened up, rooted and mapped is in the write-up
[echo-dot-assist discussion #305](https://github.com/Gamer92000/echo-dot-assist/discussions/305): the
board's USB pads and serial console, the patch offsets, and what differs from the Echo 4th gen (`laser`)
route in [firebreak](https://github.com/Gamer92000/firebreak) that this rides.

The Dot 4 has two boot slots and, by default, keeps both:

- **Slot A** stays Amazon's stock Fire OS. Nothing writes it, unless you choose TECHO5 only
  ([below](#techo5-only-optional)).
- **Slot B** is TECHO5 Linux, and the unit boots it on every power-on (misc selects slot B). Its boot image
  is Amazon's own signed kernel and device trees with TECHO5's ramdisk; slot B's U-Boot is the stock one
  with two branches changed so it boots that ramdisk. The ramdisk boots the root filesystem from a store
  on userdata, or stays up as a rescue environment when there is none. The rescue's Wi-Fi, SSH and
  firewall come from a SquashFS payload in `system_b`, since the boot volume (12.4 MiB) has no room for
  them beside the kernel.
- **The way back to Fire OS** is `--select-a` (below): it writes only misc's slot-selection block, through
  the same USB route, and the next power-on boots stock Fire OS.

Amazon's kernel, drivers and firmware are never downloaded from here or published. The installer builds
everything on your computer from Amazon's public 8349 OTA, which it fetches from
[FTVDB](https://ftvdb.com/echo/firmware/com.amazon.brownie.android.os/) and checks against a pinned hash.

## What you need

- **USB to the board.** The Dot 4 has no USB port. D+, D− and ground are on the six-pad header under the
  rubber foot (base side): **TM48 = D+, TM49 = D−, TM80 or TM92 = GND**. **Tape over TM91 first: it is the
  12 V input, beside the USB pads.** 12 V on the USB lines killed the first board. A short cable with
  soldered leads or spring probes worked; leave the cable's red (+5 V) wire unconnected. The labelled
  photo is in the write-up.
  - **A first time, step by step** (alekspere's, [#103](https://github.com/HuskerMinion/techo5-dot/issues/103)):
    pull off the glued rubber foot and undo the four Torx T6 screws. Cut the USB-C end off an ordinary
    USB-A to USB-C cable and bare about 10 cm of its wires, and slide a piece of heat-shrink tubing over
    each of the three you will solder. Cover TM91 (top left) with a drop of nail polish before touching
    anything else, then solder black to TM92 (top right, ground), white to TM49 (middle right, D−) and
    green to TM48 (bottom right, D+). It only has to be done once.
    [Their photo of the result](https://github.com/user-attachments/assets/42183f12-cee0-4b51-b292-89a27f09810d).
  - **Without soldering:** a 3D-printable
    [solderless pogo-pin USB adapter](https://makerworld.com/en/models/3855696-echo-dot-4th-gen-solderless-pogo-pin-usb-adapter)
    on MakerWorld holds spring pins against the same pads (made by us, printed and tested on our units). Cover TM91
    and leave the 5 V wire off with it too, and keep the pins still while the installer runs: a pad that
    loses contact mid-write is a write that stops partway.
  - **Keep the data wires twisted.** Inside a USB cable D+ and D− are a twisted pair under a shield. Untwist
    only the couple of inches you need to reach the pads: when we bared about 6 inches and left them loose,
    the unit wasn't seen at all; twisting them back together and wrapping the old shield over them, with
    about 2½ inches left untwisted, made it work again (2026-12-20).
- Optional but useful: a **1.8 V** USB-serial adapter on **J6** (base side, left edge, near U19): the end
  pad nearest the LED ring is TX, 921600 8N1; the far end is GND; the middle is not the console.
- **Linux** with Python 3, `fastboot`, `mksquashfs` (squashfs-tools), `cpio`, `uv` and an SSH key.
  - **On macOS** (Apple Silicon, natively; v9zsp8xwtj-rgb's,
    [#106](https://github.com/HuskerMinion/techo5-dot/issues/106)): `brew install --cask
    android-platform-tools` and `brew install libusb`; GNU cpio, since macOS's own rejects
    `--no-absolute-filenames` (`brew install cpio`, then `export PATH="$(brew --prefix cpio)/bin:$PATH"`);
    and a case-sensitive `TMPDIR`, for example on a case-sensitive APFS sparse image, since the payload has
    file names that differ only in case. The `Unrecognised xattr prefix com.apple.provenance` lines from
    mksquashfs are harmless. The udev rules below are for Linux only. The root filesystem and echod are still built on
    x86_64 Linux (the musl.cc toolchain is x86_64 only).
- **[firebreak](https://github.com/Gamer92000/firebreak)** (Gamer92000's, with the laser route), `uv sync`
  run in it. The installer runs under its environment: it uses firebreak's preloader upload, the laser
  route's window listener and misc block, and its SquashFS reader.
- **[laser-os-builder](https://github.com/Gamer92000/laser-os-builder)** (Gamer92000's): its FIT reader,
  RSA-PSS check and archive-trick re-seal build the two loaders.
- udev access to the preloader (`0e8d:2000`) and the loader's fastboot (`1949:02b0`) for your user, for
  example as `/etc/udev/rules.d/73-brownie.rules`:
  ```
  SUBSYSTEM=="usb", ATTR{idVendor}=="0e8d", ATTR{idProduct}=="2000", MODE="0660", GROUP="plugdev", TAG+="uaccess"
  SUBSYSTEM=="tty", ATTRS{idVendor}=="0e8d", ATTRS{idProduct}=="2000", MODE="0660", GROUP="plugdev", TAG+="uaccess"
  SUBSYSTEM=="usb", ATTR{idVendor}=="1949", ATTR{idProduct}=="02b0", MODE="0660", GROUP="plugdev", TAG+="uaccess"
  SUBSYSTEM=="tty", ATTRS{idVendor}=="1d6b", ATTRS{idProduct}=="0104", MODE="0660", GROUP="dialout", TAG+="uaccess", ENV{ID_MM_DEVICE_IGNORE}="1"
  ```
  The last line is the TECHO5 rescue's USB console (step 4); ModemManager is told to leave it alone.
- **The build inputs** from [building.md](building.md): `inputs/` filled by TECHO5's `tools/fetch-inputs.py --device dot`.
  The rescue joins Wi-Fi with the patched `wpa_supplicant` (Alpine's stock one does not join on the Dot 4's
  MT7663), and the installer takes it from the root filesystem given as `--rootfs`: the release's carries
  it, so there is nothing to build. Without `--rootfs` (a dry run) it uses
  `build/wpa_supplicant/wpa_supplicant` from `tools/linux/build-wpa-supplicant.sh`, and `--wpa-supplicant
  <file>` gives another. Whichever it is, the build stops unless it is an armv7 wpa_supplicant for Alpine's
  musl.
- **The root filesystem**: the latest release at
  https://github.com/HuskerMinion/techo5-dot/releases carries `techo5-brownie-rootfs-<version>.tar.gz`,
  its root filesystem, and `echod-arm-brownie`, its daemon (built `-tags dot,cannoli,brownie`). Download
  the root filesystem and pass it to the installer as `--rootfs`, as the examples below do.
  To build it yourself instead: echod built from TECHO5 with `-tags dot,cannoli,brownie`, then
  ```
  python3 tools/linux/build-dot-rootfs.py --board brownie --daemon <echod-brownie> --release <version> \
      --out build/techo5-brownie-rootfs.tar.gz
  ```
  It has no Bluetooth stack yet (none is built for the Dot 4's 4.9 kernel).
- **Keep the unit off Wi-Fi** under Fire OS until it is installed.

## Run it

Rehearse first: `--dry-run` fetches the OTA and builds everything, and touches no unit.

```
python3 tools/install-brownie.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --rootfs techo5-brownie-rootfs-<version>.tar.gz --dry-run

python3 tools/install-brownie.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --rootfs techo5-brownie-rootfs-<version>.tar.gz --wifi "My network" --ssh-key ~/.ssh/id_ed25519.pub
```

It stops at the first thing not right, and asks for the Dot to be **power-cycled twice**:

1. With the Dot's power out, it starts listening. **Plug the power in** (no buttons). The preloader's USB
   download window is open for about 1.2 s; the installer catches it, uploads the access loader into RAM,
   checks the unit (product `brownie`, partition sizes) and writes `boot_b`, `system_b` (the payload),
   `uboot_b` and, last, `misc`. A failure before `misc` leaves the unit booting Fire OS as before.
   `misc` is written whole (its slot-selection block, the rest zeroed); stock Fire OS keeps nothing else
   there that the Dot needs, and `--select-a` writes it the same way to go back.
2. **Power-cycle again.** The Dot boots the TECHO5 rescue; over its USB console the installer sets the
   Home Assistant key and name, your SSH key and Wi-Fi (the passphrase is asked for and only WPA's key
   leaves your computer), pushes the root filesystem into the store over SSH, reboots into it and waits
   for a healthy boot.

**If the rescue does not join Wi-Fi** at step 4 (`the Dot did not get an address on Wi-Fi`), the
rescue's `wpa_supplicant` is the first thing to check. The installer up to dot-v1.0.110 put in whatever
file was at `build/wpa_supplicant/wpa_supplicant`, checking only that it was there; it now takes the
release's from `--rootfs` and checks it, and running the installer again writes the new payload to
`system_b`. To send a file to the rescue by hand over its USB console (it has no network yet): the
console's shell drops a line longer than about 2 KB (BusyBox's line editing), so send it as base64 in
lines of at most 1024 characters (`echo <line> >> /tmp/f.b64`), then `base64 -d /tmp/f.b64 > /tmp/f` and
compare its `sha256sum` with the one on your computer. The rescue copies its tree from `system_b` at
every start, so a file replaced there lasts until the next restart.

**A Dot that has never been updated** (one kept in its box since 2021, say) may refuse the access
loader: the installer keeps printing `BL2 response mismatch (expected 00 00, got ff f3)` at every power
cycle. Set it up once in the Alexa app and update Fire OS ("Alexa, check for software updates"; it took
under 20 minutes in techo5-dot#103), then run the installer again.

At the end it prints the address and the Home Assistant encryption key (kept in its work folder). In Home
Assistant: **Settings → Devices & services → Add integration → ESPHome**, host the printed address, port
6053, then the key. SSH from then on is the daemon's: Home Assistant's `ssh_keys` action and SSH switch.

Everything it needs from you (the root filesystem's board, the SSH key pair, the name, access to the
USB console) is checked before the Dot is touched, and it refuses to start while any other fastboot device
is attached to the computer.

Run it again later to reinstall: a Dot that already boots a root filesystem is restarted into the rescue
for the push. The Dot keeps its Home Assistant key (unless `--key-file` gives another), so Home Assistant
sees the same device. Userdata (about 180 MB, Fire OS's own files beside the store) holds one slot, so a
reinstall replaces it.

## What works and what doesn't yet

Works on the first unit: the wake word and Home Assistant's voice, the speaker (TI TAS5805M), all four
microphones (TI TLV320ADC5140, raw at 96 kHz through the HiFi DSP's i2c bus, which the boot brings up from
the unit's DSP firmware), the LED ring (LP5036), the four buttons, the light sensor (TSL2572) and Wi-Fi
(MT7663).

Since v1.0.93 the microphone array's geometry is measured, so the wake word's direction and the beam
work as on the other Dots; since v1.0.97 the speaker plays Fire OS's own tuning for this board, with its
excursion limiter (#913).

Known limits:

- Bluetooth is not working yet (the stack needs building for the 4.9 kernel).
- The 3.5 mm jack is not wired.
- With Fire OS kept, userdata holds one slot, so Home Assistant updates replace the running slot in place
  instead of A/B (no automatic rollback to the old version; see "Updates with Fire OS kept (in place)"
  below). A Dot running TECHO5 only (below) updates A/B with rollback as usual.
- Tested on two units so far.

## Updates with Fire OS kept (in place)

On a unit installed the default way, Fire OS stays in slot A and TECHO5's store shares the ~180 MB userdata
volume with it: room for one root filesystem slot (about 80 MB free beside it). The A/B update that other
Dots use cannot unpack a second one there. This build updates the running slot **in place** instead, and the
update card says "installing" as before:

1. The tarball is downloaded and checked (size and SHA-256) into the store's own `incoming` folder on
   userdata (the store is a separate mount, so a download anywhere else would be copied, not moved, and need
   room twice). It needs its own size plus 8 MB free, and the new tree, once unpacked, must fit in the room
   the running slot gives up: free space + the slot's size - the tarball >= the tree + 10% + 8 MB. Nothing
   has been touched yet if either check fails.
2. `slotctl inplace` checks the tarball is a TECHO5 Dot rootfs, renames it into the store as `inplace.tar.gz`
   (it refuses a tarball from outside the store rather than copy it) and writes the marker `inplace.pending`
   last. The running slot is not changed while it runs.
3. The device reboots. The ramdisk (`boot_b`), before it picks a slot, finds the marker, sets the slot's
   state to `installing`, unpacks the tarball over it, puts it on trial and removes the marker and tarball.
   The reboot is what switches; nothing runs from the slot while it is replaced.
4. The new slot boots on trial (two tries); once the daemon has stayed up 90 s it is committed.

Updating in place keeps no older copy to fall back to: if a new release fails to boot twice, the unit stops
in the rescue system (SSH works there) and the way back is to run `install-brownie.py` again with a root
filesystem, or go back to Fire OS (`--select-a`).

**If the power goes out:**
- before step 2 finishes: the old slot is whole and boots as usual (a leftover tarball is swept at the next
  update);
- during the unpack: the slot is `installing`, which the ramdisk never boots. The next boot unpacks the
  staged tarball again (up to three tries; a power cut during an unpack uses one of them, because the try is
  counted before the unpack starts). A tarball that cannot be unpacked empties the half-written slot, so
  the store is not left full. If the tarball is gone or three tries failed, the unit stays in the rescue
  environment (Wi-Fi/SSH or USB console), where `slotctl -s $S status` shows `installing`
  (`S=/data/techo5-store/techo5` in the rescue environment). Then:
  - to **try again** with the tarball still in the store (`ls $S` shows `inplace.tar.gz` and
    `inplace.pending`): `rm $S/inplace.attempts` and reboot. Do not run `slotctl inplace-cancel`: it deletes
    the only copy of the tarball;
  - to **install something else**: first empty the half slot (`rm -rf $S/slots/<x>/*`, with `<x>` the slot
    `slotctl -s $S status` shows as `installing`) and `slotctl -s $S inplace-cancel`, then
    `slotctl -s $S install` a new rootfs. `slotctl install` unpacks into the *other* slot, so while the half
    tree is still there the store has no room for it;
- on trial: **there is no old slot to fall back to.** If the new version does not stay up (it never reaches
  90 s with the daemon running), its two tries run out, the slot is marked bad and the unit ends in the
  rescue environment, with Wi-Fi/SSH and USB console but no TECHO5 system. To recover from rescue
  (`ssh root@<address>` or USB console; `S=/data/techo5-store/techo5`):
  1. `slotctl -s $S status` shows which slot is bad. Copy a known good rootfs tarball into the store, for
     example `scp techo5-brownie-rootfs.tar.gz root@<address>:$S/incoming/` (make the folder first).
  2. Empty the bad slot and forget it, so the install goes into it: `rm -rf $S/slots/<x>/*;
     rm -f $S/slots/<x>.state $S/active`.
  3. `slotctl -s $S install $S/incoming/techo5-brownie-rootfs.tar.gz`, then `reboot`.
  In-place updates only run on the Fire-OS-kept layout (one filesystem on userdata, no `slot-volumes` marker);
  a unit running TECHO5 only (below, with `system_a` mounted on `slots/b`) updates A/B with rollback instead.

Fire OS is untouched throughout: `install-brownie.py --select-a` (in "Going back" below) reaches it. There
is no previous TECHO5 version to roll back to with one slot, since the old tree is gone once the unpack starts.

This needs both a `boot_b` whose ramdisk knows `inplace-apply` and a running release whose daemon and
`slotctl` know in-place updates (this release or later). A unit already in the field runs a release that
predates in-place updates: Home Assistant's updater runs the daemon and `slotctl` already on the unit, so
updating `boot_b` alone still leaves the next Home Assistant update trying A/B and failing with "no room for
the new slot". Update `boot_b` and stage the new release once from a computer, with the unit running TECHO5
and its SSH switch on. It needs the release's root filesystem (`techo5-brownie-rootfs-<version>.tar.gz`),
Fire OS 8349's stock `boot.img` (found in `backups/<serial>/` or `brownie-work/unit/boot.img` from
`install-brownie.py`, or passed with `--boot`) and the build inputs (`tools/fetch-inputs.py --device dot` in
TECHO5). No patched `wpa_supplicant` build is needed: `boot_b` holds the shell-only ramdisk while Wi-Fi, SSH
and the DSP firmware remain in `system_b`'s payload.

1. A dry run first, which changes nothing on the unit or the computer:
   `python3 tools/update-boot.py --serial <serial> --address <address> --stage techo5-brownie-rootfs-<version>.tar.gz --dry-run`.
   It builds the new `boot_b`, checks it fits, checks the tarball's board, that the store is one volume (not
   TECHO5 only) and that the store has room, and lists how the ramdisk differs from the one the unit boots.
   Critical rescue files must not differ at all (it stops if they do); other differences, such as a newer
   library from a package update, are listed under a short digest.
2. If the list looks right, run the same command without `--dry-run`, plus `--accept-ramdisk-changes <digest>`
   if step 1 printed a digest and `--stage techo5-brownie-rootfs-<version>.tar.gz`. It keeps the old image as
   `boot_b-prev.img` in the store and on the computer, writes `boot_b` with `ubiupdatevol`, reads it back by
   sha256 (and writes the old one back if the readback differs), then copies the release tarball into the
   store, stages it with this checkout's `slotctl inplace`, checks the marker and leaves the reboot to you.
   Before it writes `boot_b`, it puts slot B on trial (`techo5-bootslot trial`: 3 tries, good bit cleared),
   so if the new image, or a `boot_b` cut off mid-write, never comes up healthy, the bootloader falls back to
   slot A (Fire OS) on the fourth start; a healthy boot marks slot B good again. Slot A must be bootable in
   `misc` for this fallback (non-zero priority and either marked good or tries left); otherwise nothing is
   written and the reason is shown. It also waits until the Dot has been up four minutes (or has said it is
   healthy), so the running boot's own check cannot undo the trial; run it again then if it says so. Let
   the first boot of the new image run for four minutes before you reboot or cut power: each start before
   it is marked good uses up a try.
   Do not unplug the unit while it writes. If a power cut leaves `boot_b` unreadable anyway, the trial above
   brings Fire OS up after three starts; the preloader USB route (`install-brownie.py --select-a` to boot
   Fire OS, or re-running `install-brownie.py` to rewrite `boot_b`) stays the way back if it does not.
3. Restart the Dot. The new `boot_b` unpacks the staged release at the next boot, and Home Assistant handles
   every update after that in place.

Re-running `install-brownie.py` does the same. If `boot_b` already holds an in-place-capable ramdisk,
`--stage-only --stage techo5-brownie-rootfs-<version>.tar.gz` stages the release without rewriting `boot_b`.
After the new `boot_b` and release have booted healthy,
`python3 tools/update-boot.py --serial <serial> --address <address> --forget-previous` removes
`boot_b-prev.img` from the unit's store (it checks that `boot_b` still holds what was written, that the unit
rebooted since, and that the booted slot is good) and frees the ~12 MB the previous image holds, which
updates need; the copy on the computer stays. (If a tight store cannot hold both `boot_b-prev.img` and the
tarball at once, update `boot_b` without `--stage`, reboot, run `--forget-previous`, and then run
`--stage-only --stage <rootfs.tar.gz>`.) The TECHO5-only step below stays optional: it puts slot b on
`system_a` and so keeps A/B updates with a rollback, at the cost of Fire OS.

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

## TECHO5 only (optional)

Fire OS in slot A is a fallback some want and some don't. **TECHO5 only** puts TECHO5 in both boot slots
and gives Fire OS's system volume to TECHO5:

- **Boot slot A gets TECHO5's boot image and loader** (copied on the unit from slot B, read back). The
  Dot's LK keeps a priority, a try count and a "booted well" mark for each slot in misc, and starts the
  slot of higher priority. A slot not yet marked good loses a try each time it starts and, with none left,
  is given up for the other: both seen on the first unit. `techo5-bootslot install` writes a new boot
  image into the slot not running and puts it first, unmarked, with 3 tries; the slot's `boot.sh` marks it
  good once the boot is healthy. One that never comes up falls back to the old one by itself.
- **`system_a` (Fire OS's system, 119 MB) becomes the store's slot b**, beside slot a on userdata. Two
  root filesystems fit, so an update goes into the one not running and a bad one falls back to the other.
  Fire OS's speaker coefficients are kept in the store first, for speaker tuning later.

Fire OS cannot start after it. Coming back to it means writing its volumes back from a backup through the
preloader route, by hand: no tool here does that yet (install-brownie.py writes slot B and misc only), and
the slot running must be marked good first (`techo5-bootslot status`). **Back up first**, over SSH with
TECHO5 running (about 300 MB):

```
mkdir backup && cd backup
for v in $(ssh root@<address> 'ls /sys/class/ubi | grep _'); do
    n=$(ssh root@<address> cat /sys/class/ubi/$v/name)
    [ $n = userdata ] || ssh root@<address> cat /dev/$v > $n.img
done
```

Then either install with `--techo5-only` (it runs the step at the end), or on a Dot already running
TECHO5 run `techo5-only` over SSH or its USB console, then reboot: it asks first, slot b is mounted on
`system_a` from the next boot, and run again it does only what is left. `techo5-bootslot status` shows the boot slots; `slotctl status` the root filesystem slots. Fire
OS's own files on userdata are left as they were.

## Dot 4 on Linux 6.18

`tools/install-brownie618.py` moves a Dot 4 that already has the standard TECHO5 install (`install-brownie.py`: Linux 4.9
in slot B, stock Fire OS in slot A) to TECHO5 on Linux 6.18, **over Wi-Fi and SSH from your computer**. It needs no USB
cable and no pads when everything goes well. Slot A (`uboot_a`, `boot_a`, `system_a`), `tee1`, `tee2`, `idme_nand`,
`persist` and `misc` are never written. 6.18 goes into slot B: its loader, its kernel and its root filesystem, which is
one SquashFS image in `system_b`.

**Supported flash chip: only the Macronix MX35LF4G24AD.** The installer reads the chip's identity from the unit, read only,
before anything else, and **refuses any other chip, and a chip it cannot identify**, with nothing changed. If yours is
refused, nothing is wrong with it: it keeps running TECHO5 on 4.9. Please open an issue with the chip name it printed.

**This installer has never run on a device.** It is a first version for the one bench unit and then for reviewed units.
The way back (`--way-back`) and the USB reinstall (`--usb-reinstall`) are written but have only run against a fake unit.
Two parts are still missing: the installer channel for units that cannot keep a way back over the air, and the signed
4.9 download; those cases stop with a message before anything is changed. Two steps (the loader write and the kernel write) can leave a unit that only a USB write brings back if power
is lost in the middle of them: **keep the Dot plugged in the whole time.**

### Before you start

- The unit runs the standard TECHO5 4.9 install from slot A's store, answers over SSH as root with your key, has been on
  and healthy for a while, and runs a 4.9 release that honors the update lock and the gate (the installer checks).
  Slot A must still be stock Fire OS (checked by hash). A unit that went back from 6.18 to 4.9 is also accepted, with
  `--choose-618` (below).
- Three files: the kernel FIT for `boot_b`, the `uboot_b` loader and the 6.18 root filesystem as **one SquashFS image**
  (not a tarball), each pinned by its SHA-256. An unpinned file, or one whose hash differs, is never written.
- About 300 MiB free on this computer for the backups, and room on the unit's `/data` for the 4.9 way-back files (about
  22 MB, twice on a unit that went back) plus margins; the installer measures it.

### Run it

```
python3 tools/install-brownie618.py --host 198.51.100.7 --ssh-key ~/.ssh/techo5 \
    --kernel-fit boot-b.fit --uboot uboot-b.img --rootfs brownie618-rootfs.sqfs --rootfs-release 6.18.56 \
    --expect-fit-sha256 <sha256> --expect-uboot-sha256 <sha256> --expect-rootfs-sha256 <sha256> \
    --t49-bytes <bytes> --s49-new-bound <bytes> --dry-run
```

`--dry-run` does every read-only check and writes nothing, on the unit or on your computer. Run it first, then the same
command without `--dry-run`. It asks once; type `INSTALL`. It prints one "space report" line (storage figures only, no
serial, address or name); please paste it into the pinned issue if you are asked.

What it does, stopping at the first thing that is not right:

0. **Gate and checks.** First a gate file on the unit (`migrating-618`) and every write under the shared update lock, so
   no other updater can run meanwhile; then the read-only checks (standard 4.9 layout or a unit that went back, chip,
   13 volumes, UBI health, no stale 6.18 records, slot A and the TEEs proved intact, free space), the typed question, the
   backups, and the way-back set on the unit. Only then does the gate say `go`.
   **Backups** go to `backups/dot4-<id>/original/` (the id is a short hash of the serial, never the serial): the full
   images of `system_b`, `uboot_b`, `boot_b` and `misc`, the store records, an archive of the settings and keys, and
   `recovery-b/`, the unit's own 4.9 boot files for a USB recovery. The first set is never written again; a later run
   makes `set-2` beside it. **Keep this folder.**
1. `uboot_b` gets the 6.18 loader, read back in full. (Skipped on a unit that went back: it already has it.)
2. The unit reboots into 4.9 under the 6.18 loader, and the installer waits for a new boot of 4.9 from slot A.
3. `system_b` gets the 6.18 root filesystem image, read back in full.
4. The store records, each read back: the image's `.meta` first, then the 6.18 marker, the slot state and the tries
   record. 4.9 ignores them.
5. `boot_b` gets the 6.18 kernel, read back in full.
6. The active slot becomes b.
7. It reboots and waits for 6.18 (a new boot id).
8. It checks 6.18: the root is a read-only image under a read-write overlay on RAM, backed by the `system_b` volume that
   matches the image's hash; userdata is read-write; kernel and ABI; no write-verify failures; counters 0; no bad blocks;
   NAND ECC 12/9; the one expected lock self-test line; the daemon running; the way-back set verified again.
9. The gate is removed last.

Every write is read back; any result it cannot explain is a `FREEZE` (no retry, no revert, the gate stays). Ctrl-C does
nothing while it writes. **`misc` is read and verified after every step and never written.**

If the unit has no room for the 4.9 way-back files beside 6.18 (the installer measures this, counting the files it is about
to write), it says, before it writes anything: "This Dot 4 does not have room for any way back to 4.9 after this update.
Going back would need a full reinstall over USB from a computer. A full USB reinstall on a nearly full unit has not been
shown to work yet." It needs `--accept-usb-only` (or typing `USB-ONLY`). The files are then dropped at the end and the
unit records `return-49-mode` as `usb-only`.

`--t49-bytes` and `--s49-new-bound` (the signed 4.9 tree asset and the new tree's bound, from the release manifest) are
required for that measurement; the installer has no built-in guess.

### If updates left TECHO5 in two slots

An update from Home Assistant can leave the Dot running its second slot, or keep the older version there. The move needs
TECHO5 in slot a only, so the installer sorts that out first. It asks you to type `ONE-SLOT`.

If the Dot runs slot b, the version it runs goes to slot a and the Dot restarts once. That takes about five minutes. Slot b
stays until the Dot has started healthy from slot a, so if anything goes wrong it goes back to slot b. Then the other version
is removed. You can't roll back to that one any more.

To do only this part and stay on 4.9, add `--one-slot`. A dry run tells you if your Dot needs it. The free space is measured
after it, so do another dry run then if you want to see the figures. That also means the notice about having no room for the
way back can come after the other version is gone. To see it first, run `--one-slot`, then a dry run.

### After a stop, `--release-gate`, `--abort`

Run the same command again: a gate left on the unit says where the run stopped, and the run resumes from there (after `go`,
step by step, deciding each step by reading the unit back). **`--release-gate`** removes the gate of a run that never reached
`go` (nothing had been written to a volume); in `go` or later it is never allowed. **`--abort`**, on 4.9 and only while
`boot_b` was not written, puts `system_b`, `uboot_b` and the store records back from the backup, removes the way-back set
and the gate. After step 5 started it refuses; a rerun resumes instead. If a volume write was cut in the middle, `--abort` must check it against the files the move wrote: run the same command plus `--abort` (the three files, their pins and `--rootfs-release`).

Stale 6.18 records from an earlier install or a USB reinstall (`slot-volumes-618`, `slots/*.meta`, `slots/a.img`,
`update-618/`, `return-49/`, `way-back-4.9/` and the others of the design's list L) make the installer refuse. After the
backup verifies, `--reset-stale-618` removes them. A unit that went back keeps `way-back-4.9/` legitimately.

### A unit that went back to 4.9

Run with `--choose-618`; it needs the original backup and the way-back set, writes a new backup set beside the original,
skips the loader write, and asks you to type `CHOOSE-6.18` (`--yes` does not answer it). `--finish-choice` finishes the
move after 6.18 answers if the run was stopped after step 7. The unit's old way-back files are replaced only at the end.

### If 6.18 does not start

If boot_b was written and 6.18 does not answer, or answers but is unhealthy:

- Do not power-cycle in a loop. Keep the whole `backups/dot4-<id>/` folder and the installer's output.
- **There is no public USB rescue yet.** The USB loader behind `install-brownie.py` takes at most 30 MiB per download;
  `recovery-b/` holds the small 4.9 boot files for it, but the route is not tested. Open an issue with the output
  (leave out your Wi-Fi name, keys and addresses) rather than guessing.
- Every rescue is USB until the 6.18 rescue from userdata passes its tests (design section 8). After that a 6.18 that boots
  gets a rescue network from the live Wi-Fi and key files on userdata; if userdata does not mount there is none, only the
  USB console.
- When the store's records are a mix of old and new and `system_b` has no rescue payload, 4.9 may not bring up Wi-Fi or SSH
  at all; that case may need the board's serial console. Do not count on SSH.

### Going back from 6.18 (`--way-back`)

`--way-back` needs your backup folder (`backups/<unit-id>/`), the same one the move made. It puts the 4.9 boot image
from that folder in place, reboots the unit into the boot ramdisk's return mode, and finishes on 4.9: it restores the
rescue payload and removes the 6.18 records. If it stops, run it again; it picks up from the phase file on the unit.
Slot A, `misc` and the TEEs are never written.

For whoever writes the unit's own 4.9 hook: the installer writes the phase `on-49 ... by=installer` when no hook moved
the return on within `--hook-seconds`. The hook must skip a phase marked `by=installer` and must never write `system_b`
while it is there. An `on-49` without that mark is the hook's own; the installer then only waits for `payload-restored`.

TODO(U16): while `return-49/payload-write` exists, the 4.9 init should skip the payload copy. A cut write leaves the UBI update
marker on `system_b`, and the init's mount through `/dev/ubiblock` then fails with block I/O and SquashFS errors. Those lines do not
count as storage errors for the installer. Character-device reads of a marked volume log `vol_cdev_read: damaged volume, update marker
is set`; the installer does not count that exact line either when it handles a known cut (and only then). Any other UBI error still stops it. A slot a boot
gets its Wi-Fi modules, firmware, DSP firmware and SSH config from the store on userdata, not from the payload, so the unit stays
reachable over SSH after a cut payload write. Only the rescue (no slot) needs the payload for the network.

### USB reinstall (`--usb-reinstall`)

For a unit with no room for any way back. It checks free space first (no credit for what the cleanup will free), then
writes `boot_b`, `system_b`, `uboot_b` and `misc` over USB like `install-brownie.py`, removes the stale 6.18 records,
checks free space again, and pushes the 4.9 root filesystem. If it stops after the flash, run it again: it sees the
recorded flash and goes on from the cleanup. A full USB reinstall on a nearly full unit has not been shown to work yet.

## Going back

```
python3 tools/install-brownie.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder --select-a
```

With the power out, start it, then plug the power in: it builds only the access loader and the block
(no system image, `mksquashfs` or `cpio` needed), and writes only misc's block selecting slot A, and
the next power-on boots stock Fire OS. The store on userdata stays; running the installer again selects
slot B and TECHO5 comes back. The preloader's window opens before anything on the NAND is read, so this
works whatever state slot B is in. After TECHO5 only, `--select-a` starts TECHO5's slot A, not Fire OS.
