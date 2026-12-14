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
- **The build inputs** from [building.md](building.md): `inputs/` filled by TECHO5's `tools/fetch-inputs.py --device dot`, and the
  patched `wpa_supplicant` (`tools/linux/build-wpa-supplicant.sh`). Alpine's stock one does not join Wi-Fi
  on the Dot 4's MT7663.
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
- With Fire OS kept, userdata holds one slot, so a Home Assistant update stops with "no room for the new
  slot". Updating in place, as the Echo Dot 5th gen does, will follow in an upcoming release. Until then,
  run the installer again with the new release's root filesystem: it replaces the slot and keeps the Home
  Assistant key. A Dot running TECHO5 only (below) updates from Home Assistant as usual.
- Tested on two units so far.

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

## Going back

```
python3 tools/install-brownie.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder --select-a
```

With the power out, start it, then plug the power in: it builds only the access loader and the block
(no system image, `mksquashfs` or `cpio` needed), and writes only misc's block selecting slot A, and
the next power-on boots stock Fire OS. The store on userdata stays; running the installer again selects
slot B and TECHO5 comes back. The preloader's window opens before anything on the NAND is read, so this
works whatever state slot B is in. After TECHO5 only, `--select-a` starts TECHO5's slot A, not Fire OS.
