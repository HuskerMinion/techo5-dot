# Installing on the Echo Dot 4th gen with clock (ganache)

`tools/install-ganache.py` takes an Echo Dot 4th gen with clock (2020, model B7W644, `ganache`, MT8512,
SPI NAND with UBI) from stock Fire OS to TECHO5 Linux in one run. It is the Echo Dot 4th gen's installer
([install-brownie.md](install-brownie.md)) with this model's numbers: the board family, the two boot
slots and the audio are the Echo Dot 4th gen's, and it runs that model's root filesystem and daemon
(`techo5-brownie-rootfs-<version>.tar.gz`). What it adds is a four-digit LED clock, driven by a TI
LP5036 on the units seen so far. **The unit does not need rooting first**: the installer carries out the
unlock itself, through the preloader's USB download window on the board's pads, which opens before
anything on the NAND is read, so stock, rooted or half-installed units all start the same way. Every unit
needs the pads once; after that TECHO5 gives root over SSH and USB, and new root filesystems go in over
the network. **Installed end to end on four units so far**
([techo5-dot#112](https://github.com/HuskerMinion/techo5-dot/issues/112)), two of them by this guide
(2026-12-21 and 2026-12-22). Please open an issue with what worked and what didn't.

Why it has an installer of its own: each MT8512 Echo's preloader only takes a U-Boot signed for that
product, so the Echo Dot 4th gen's loaders are refused here. This one builds the access and techo5b
loaders from this model's own U-Boot, out of its own OTA, the same way (FacMak's port in
techo5-dot#112, which has how it was found). How the Echo Dot 4th gen was opened up, rooted and mapped is in the write-up
[echo-dot-assist discussion #305](https://github.com/Gamer92000/echo-dot-assist/discussions/305), and what
differs from the Echo 4th gen (`laser`) route in [firebreak](https://github.com/Gamer92000/firebreak) that
both ride.

The Dot 4 with clock has two boot slots and, by default, keeps both:

- **Slot A** stays Amazon's stock Fire OS. Nothing writes it, unless you choose TECHO5 only
  ([below](#techo5-only-optional)).
- **Slot B** is TECHO5 Linux, and the unit boots it on every power-on (misc selects slot B). Its boot image
  is this model's own signed kernel and device trees with TECHO5's ramdisk; slot B's U-Boot is this
  model's stock one with two branches changed so it boots that ramdisk. The ramdisk boots the root
  filesystem from a store on userdata, or stays up as a rescue environment when there is none. The
  rescue's Wi-Fi, SSH and firewall come from a SquashFS payload in `system_b`, since the boot volume
  (12.4 MiB) has no room for them beside the kernel.
- **The way back to Fire OS** is `--select-a` (below): it writes only misc's slot-selection block, through
  the same USB route, and the next power-on boots stock Fire OS.

Amazon's kernel, drivers and firmware are never downloaded from here or published. The installer builds
everything on your computer from Amazon's public 8349 OTA for this model, which it fetches from
[FTVDB](https://ftvdb.com/echo/firmware/com.amazon.ganache.android.os/) and checks against a pinned hash.
If FTVDB is down, it takes the same file from Amazon's own server.

## What you need

- **USB to the board.** The Dot 4 with clock has no USB port either. Its pads are the Echo Dot 4th gen's,
  on the six-pad header under the rubber foot (base side): **TM48 = D+, TM49 = D−, TM80 or TM92 = GND**.
  **Tape over TM91 first: it is the 12 V input, beside the USB pads.** 12 V on the USB lines killed the
  first Echo Dot 4th gen board. Leave the cable's red (+5 V) wire unconnected.
  [install-brownie.md](install-brownie.md#what-you-need) has a first time step by step, and a solderless
  pogo-pin adapter made for that model (not tried on this one).
  - **Keep the data wires twisted.** Inside a USB cable D+ and D− are a twisted pair under a shield. Untwist
    only the couple of inches you need to reach the pads: a pair bared and left loose for about 6 inches
    kept a Dot 4 from being seen at all ([install-brownie.md](install-brownie.md#what-you-need)).
- **Linux** with Python 3, `fastboot`, `mksquashfs` (squashfs-tools), `cpio`, `uv` and an SSH key.
  - **On macOS**, the Echo Dot 4th gen's installer, which this one shares its code with, ran natively on
    Apple Silicon ([#106](https://github.com/HuskerMinion/techo5-dot/issues/106)); what it needed there
    (platform tools and libusb from Homebrew, GNU cpio, a case-sensitive `TMPDIR`) is in
    [install-brownie.md](install-brownie.md#what-you-need). The udev rules below are for Linux only.
- **[firebreak](https://github.com/Gamer92000/firebreak)** (Gamer92000's, with the laser route), `uv sync`
  run in it. The installer runs under its environment: it uses firebreak's preloader upload, the laser
  route's window listener and misc block, and its SquashFS reader.
- **[laser-os-builder](https://github.com/Gamer92000/laser-os-builder)** (Gamer92000's): its FIT reader,
  RSA-PSS check and archive-trick re-seal build the two loaders.
- udev access to the preloader (`0e8d:2000`), the loader's fastboot (`1949:02d0`, the id in this model's
  U-Boot; the Echo Dot 4th gen's is `1949:02b0`) and the TECHO5 rescue's USB console (`1d6b:0104`) for
  your user, for example as `/etc/udev/rules.d/73-ganache.rules`:
  ```
  SUBSYSTEM=="usb", ATTR{idVendor}=="0e8d", ATTR{idProduct}=="2000", MODE="0660", GROUP="plugdev", TAG+="uaccess"
  SUBSYSTEM=="tty", ATTRS{idVendor}=="0e8d", ATTRS{idProduct}=="2000", MODE="0660", GROUP="plugdev", TAG+="uaccess"
  SUBSYSTEM=="usb", ATTR{idVendor}=="1949", ATTR{idProduct}=="02d0", MODE="0660", GROUP="plugdev", TAG+="uaccess"
  SUBSYSTEM=="tty", ATTRS{idVendor}=="1d6b", ATTRS{idProduct}=="0104", MODE="0660", GROUP="dialout", TAG+="uaccess", ENV{ID_MM_DEVICE_IGNORE}="1"
  ```
  The last line is the rescue's USB console (step 4, a USB serial port, `/dev/ttyACM*`, "Echo Dot 4
  Linux"); ModemManager is told to leave it alone. `uaccess` only takes effect from a file that sorts
  before `73-seat-late.rules`: one named `74-...` left the console unreadable in techo5-dot#112. Without
  the rule, being in the `dialout` group (`uucp` on Arch) gives you the console:
  `sudo usermod -aG dialout $USER` (or `uucp`), then log out and back in. The installer checks this
  before it touches the Dot, says what it found (and that ModemManager can take the port first:
  `sudo systemctl stop ModemManager` for the install) and asks whether to go on. A console it cannot open
  stops the install at step 4, after slot B is written, with `Permission denied`; give yourself access and
  run it again, which writes slot B again and goes on.
- **The build inputs** from [building.md](building.md): `inputs/` filled by TECHO5's `tools/fetch-inputs.py --device dot`.
  The rescue joins Wi-Fi with the patched `wpa_supplicant` (Alpine's stock one does not join on the Dot 4's
  MT7663), and the installer takes it from the root filesystem given as `--rootfs`: the release's carries
  it, so there is nothing to build. Without `--rootfs` (a dry run) it uses
  `build/wpa_supplicant/wpa_supplicant` from `tools/linux/build-wpa-supplicant.sh`, and `--wpa-supplicant
  <file>` gives another. Whichever it is, the build stops unless it is an armv7 wpa_supplicant for Alpine's
  musl.
- **The root filesystem**: the Echo Dot 4th gen's. The latest release at
  https://github.com/HuskerMinion/techo5-dot/releases carries `techo5-brownie-rootfs-<version>.tar.gz`,
  its root filesystem, and `echod-arm-brownie`, its daemon (built `-tags dot,cannoli,brownie`). Download
  the root filesystem and pass it to the installer as `--rootfs`, as the examples below do.
  To build it yourself instead: echod built from TECHO5 with `-tags dot,cannoli,brownie`, then
  ```
  python3 tools/linux/build-dot-rootfs.py --board brownie --daemon <echod-brownie> --release <version> \
      --out build/techo5-brownie-rootfs.tar.gz
  ```
  The clock is lit by the daemon ([below](#the-clock-display)): a root filesystem whose echod predates the
  clock display leaves it dark, and everything else works the same. Bluetooth and the 3.5 mm jack need
  dot-v1.0.114 or newer.
- **Keep the unit off Wi-Fi** under Fire OS until it is installed.

## Run it

Rehearse first: `--dry-run` fetches the OTA and builds everything, and touches no unit. The OTA and the
built images go in `ganache-work/` in this checkout (`--work` puts them elsewhere).

```
python3 tools/install-ganache.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --rootfs techo5-brownie-rootfs-<version>.tar.gz --dry-run

python3 tools/install-ganache.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --rootfs techo5-brownie-rootfs-<version>.tar.gz --wifi "My network" --ssh-key ~/.ssh/id_ed25519.pub
```

It stops at the first thing not right, and asks for the Dot to be **power-cycled twice**:

1. With the Dot's power out, it starts listening. **Plug the power in** (no buttons). The preloader's USB
   download window is open for about a second; the installer catches it, uploads the access loader into
   RAM, checks the unit (product `ganache`, partition sizes, which are the Echo Dot 4th gen's) and writes
   `boot_b`, `system_b` (the payload), `uboot_b` and, last, `misc`. A failure before `misc` leaves the
   unit booting Fire OS as before. `misc` is written whole (its slot-selection block, the rest zeroed);
   stock Fire OS keeps nothing else there that the Dot needs, and `--select-a` writes it the same way to
   go back.
2. **Power-cycle again.** The Dot boots the TECHO5 rescue; over its USB console the installer sets the
   Home Assistant key and name, your SSH key and Wi-Fi (the passphrase is asked for and only WPA's key
   leaves your computer), pushes the root filesystem into the store over SSH, reboots into it and waits
   for a healthy boot.

**If the rescue does not join Wi-Fi** at step 4 (`the Dot did not get an address on Wi-Fi`), the
rescue's `wpa_supplicant` is the first thing to check; running the installer again writes a new payload
to `system_b`. How to send a file to the rescue by hand over its USB console, which drops a line longer
than about 2 KB, is in [install-brownie.md](install-brownie.md#run-it).

**A Dot that has never been updated** refused the access loader on the Echo Dot 4th gen, printing
`BL2 response mismatch (expected 00 00, got ff f3)` at every power cycle; setting it up once in the Alexa
app and updating Fire OS ("Alexa, check for software updates") let the installer through
([#103](https://github.com/HuskerMinion/techo5-dot/issues/103)). If this model does the same, do that,
then run the installer again.

At the end it prints the address and the Home Assistant encryption key (kept in its work folder). In Home
Assistant: **Settings → Devices & services → Add integration → ESPHome**, host the printed address, port
6053, then the key. The address is the one the installed system came up on, or the rescue's if it could
not be read after the reboot; if Home Assistant cannot reach it, look the Dot up in your router's list of
DHCP clients. SSH from then on is the daemon's, and starts off: the key you gave with `--ssh-key` is
already on the Dot, so turning on its SSH switch in Home Assistant lets you in, and Home Assistant's
`ssh_keys` action changes the keys.

Everything it needs from you (the root filesystem's board, the SSH key pair, the name, access to the
USB console) is checked before the Dot is touched, and it stops before listening for the Dot while any
other fastboot device is attached to the computer (`another fastboot device is attached`). That includes
this Dot, still in the access loader after an earlier run stopped: take its power out (or unplug its
USB) and run the installer again.

Run it again later to reinstall: a Dot that already boots a root filesystem is restarted into the rescue
for the push. Userdata, beside Fire OS's own files, holds one slot, so a reinstall replaces it.

## What works and what doesn't yet

Works, as reported in techo5-dot#112: the wake word and Home Assistant's voice, the speaker, the
microphones and Wi-Fi, on the Echo Dot 4th gen's root filesystem and daemon unchanged, and the clock
display with an echod that has it ([below](#the-clock-display)).

Known limits:

- Bluetooth and the 3.5 mm jack need dot-v1.0.114 or newer. Tried on one unit (2026-12-22): a phone
  playing to the Dot, the jack in and out, and spoken replies through both. The Dot also played to a
  Bluetooth speaker (2026-12-23). The Bluetooth proxy is untested.
- The clock stays dark on a board whose clock is on another LED chip than the LP5036.
- With Fire OS kept, userdata holds one slot, so Home Assistant updates replace the running slot in place
  instead of A/B (no automatic rollback to the old version; see "Updates with Fire OS kept (in place)"
  below). A Dot running TECHO5 only (below) updates A/B with rollback as usual.
- Installed on four units so far.

### Restarts

Restarting this model could leave it with damaged memory: it came up with odd errors, or started again by itself, until
the power was pulled. Amazon's sound driver can leave the audio chip running over a restart. dot-v1.0.114 and newer
load a small module that stops it first. In our test 12 of 21 restarts went bad without it, and 0 of 60 with it.

**Pull the power once after the update that brings the fix.** The old version still does that one restart. Wait until the
Dot is back in Home Assistant, give it five minutes, then unplug it for 10 seconds.

It doesn't cover every restart. A reset by the hardware watchdog and a restart from the rescue system happen without the
module. If the Dot acts up after one, unplug it for 10 seconds.

## The clock display

The clock is lit by echod's clock display, documented in TECHO5's setup guide under
[The clock on an Echo Dot 4th gen with clock](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md#the-clock-on-an-echo-dot-4th-gen-with-clock):
the time, a running timer's time left, a ringing timer's 00:00 blinking, a dot for a running timer and
one for a set alarm, and in Home Assistant **Clock display**, **Clock display brightness**, **Clock
display adaptive brightness** and **Clock format**. Nothing on the computer sets it up: echod finds the
clock when it starts, through the `lp5036` frame driver in this model's own stock kernel (slot B boots
it). A board whose clock is on another LED chip, and a root filesystem whose echod predates the clock
display, leave it dark; for the second, an update from Home Assistant to a release whose echod has it
lights it. With SSH on,
`echod tools clock show 12:34` lights it by hand.

## Updates with Fire OS kept (in place)

On a unit installed the default way, Fire OS stays in slot A and TECHO5's store shares the userdata
volume with it: room for one root filesystem slot. Updates from Home Assistant replace the running slot
**in place**, as on the Echo Dot 4th gen: the same root filesystem, `slotctl` and ramdisk do it.
[install-brownie.md](install-brownie.md#updates-with-fire-os-kept-in-place) has how it works, the room it
needs, and what to do if the power goes out during one or a new release does not come up healthy; read
`install-ganache.py` there wherever it says `install-brownie.py`.

`install-ganache.py` writes a `boot_b` whose ramdisk applies in-place updates, so a Dot installed with it
and a current release updates in place from Home Assistant with nothing more to do. Updating in place
keeps no older copy to fall back to: if a new release fails to boot twice, the unit stops in the rescue
system (SSH works there) and the way back is to run `install-ganache.py` again with a root filesystem, or
go back to Fire OS (`--select-a`).

`tools/update-boot.py` stages a root filesystem on this model (`--stage-only`) but refuses to build its
`boot_b`, which comes from this model's own OTA: to write a new `boot_b`, run `install-ganache.py` again
(it installs `--rootfs` again).

### Updates from the changed files only (delta)

When a release publishes its per-file pack beside the tarball and the unit's daemon has the delta client,
the update is built in the other slot from the files that changed only, as on the Echo Dot 4th gen
([install-brownie.md](install-brownie.md#updates-from-the-changed-files-only-delta)); anything that goes
wrong falls back to the tarball and the in-place update above.

## TECHO5 only (optional)

Fire OS in slot A is a fallback some want and some don't. **TECHO5 only** puts TECHO5 in both boot slots
and gives Fire OS's system volume to TECHO5, with the Echo Dot 4th gen's `techo5-only`, which the root
filesystem carries:

- **Boot slot A gets TECHO5's boot image and loader** (copied on the unit from slot B, read back). The
  Dot's LK keeps a priority, a try count and a "booted well" mark for each slot in misc, and starts the
  slot of higher priority. `techo5-bootslot install` writes a new boot image into the slot not running
  and puts it first, unmarked, with 3 tries; the slot's `boot.sh` marks it good once the boot is healthy.
  One that never comes up falls back to the old one by itself.
- **`system_a` (Fire OS's system, 119 MB) becomes the store's slot b**, beside slot a on userdata. Two root
  filesystems fit, so an update goes into the one not running and a bad one falls back to the other.
  Fire OS's speaker coefficients are kept in the store first, for speaker tuning later.

TECHO5 only has been reported working on this model ([#160](https://github.com/HuskerMinion/techo5-dot/issues/160)).

Fire OS cannot start after it. Coming back to it means writing its volumes back from a backup through the
preloader route, by hand: no tool here does that yet (install-ganache.py writes slot B and misc only), and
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
`system_a` from the next boot, and run again it does only what is left. `techo5-bootslot status` shows
the boot slots; `slotctl status` the root filesystem slots. Fire OS's own files on userdata are left as
they were.

### Keeping Amazon's wake word engine

The first selection of **Alexa (Amazon's engine)** usually copies the engine from Fire OS. A fresh
`--techo5-only` install erases that source before you can select the engine
([#160](https://github.com/HuskerMinion/techo5-dot/issues/160)). If you want Amazon's engine, answer yes
when asked whether to keep it during the install, or pass `--techo5-only --keep-vendor-wake`.
It copies the engine and Alexa's US English models from the unit into the TECHO5 store before erasing
`system_a`. The copy takes about 30–65 MB of the store. If the requested copy fails, the installer stops
before the TECHO5-only conversion, with TECHO5 still running in slot B. With no person at the terminal,
the copy is opt-in through `--keep-vendor-wake`.

If converting by hand on a running Dot, run `techo5-vendor-wake-adopt` successfully over SSH or the
USB console before `techo5-only`. An engine already adopted on the unit is kept across the conversion.

If Fire OS is already gone, use the device's setup page under **Amazon's engine and wake words, read
on this computer** and select the downloaded Ganache OTA in `ganache-work/` (or its extracted
`ganache-work/img/system.img`). Read the file, then copy the engine as described in
[TECHO5's setup guide](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md#alexa-with-amazons-own-engine).
Other wake words and languages can also be added from the OTA this way.

## Going back

```
python3 tools/install-ganache.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder --select-a
```

With the power out, start it, then plug the power in: it builds only the access loader and the block
(no system image, `mksquashfs` or `cpio` needed), and writes only misc's block selecting slot A, and
the next power-on boots stock Fire OS. The store on userdata stays; running the installer again selects
slot B and TECHO5 comes back. The preloader's window opens before anything on the NAND is read, so this
works whatever state slot B is in. After TECHO5 only, `--select-a` starts TECHO5's slot A, not Fire OS.

The Dot's own messages (the ramdisk's and `to-fireos`'s) name `tools/install-brownie.py --select-a`,
since this model runs the Echo Dot 4th gen's software; on this model it is
`tools/install-ganache.py --select-a`. `install-brownie.py` writes nothing here: this model's preloader
refuses its loader.
