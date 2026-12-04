# Installing on the Echo Dot 4th gen (brownie)

`tools/install-brownie.py` takes an Echo Dot 4th gen (2020, model B7W64E, `brownie`, MT8512, SPI NAND
with UBI) from stock Fire OS to TECHO5 Linux in one run. **The unit does not need rooting first**: the
installer carries out the unlock itself, through the preloader's USB download window on the board's pads
(below), which opens before anything on the NAND is read, so stock, rooted or half-installed units all
start the same way. Every unit needs the pads once; after that TECHO5 gives root over SSH and USB, and
new root filesystems go in over the network. **Tested on one unit so far**, on Fire OS NS6575/8349: its
first unlock from stock, and reinstalls since, used the same upload and loader. Please open an issue with what worked and what didn't.

How the unit was opened up, rooted and mapped is in the write-up
[echo-dot-assist discussion #305](https://github.com/Gamer92000/echo-dot-assist/discussions/305): the
board's USB pads and serial console, the patch offsets, and what differs from the Echo 4th gen (`laser`)
route in [firebreak](https://github.com/Gamer92000/firebreak) that this rides.

The Dot 4 has two boot slots and keeps both:

- **Slot A** stays Amazon's stock Fire OS. Nothing writes it.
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
- Optional but useful: a **1.8 V** USB-serial adapter on **J6** (base side, left edge, near U19): the end
  pad nearest the LED ring is TX, 921600 8N1; the far end is GND; the middle is not the console.
- **Linux** with Python 3, `fastboot`, `mksquashfs` (squashfs-tools), `cpio`, `uv` and an SSH key.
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
- **The root filesystem** (no release carries one for this device yet): echod built from TECHO5 with
  `-tags dot,cannoli,brownie`, then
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
    --rootfs build/techo5-brownie-rootfs.tar.gz --dry-run

python3 tools/install-brownie.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --rootfs build/techo5-brownie-rootfs.tar.gz --wifi "My network" --ssh-key ~/.ssh/id_ed25519.pub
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

Not yet: **Bluetooth** (the stack needs building for the 4.9 kernel), **speaker tuning** (it plays flat;
Fire OS's EQ and limiters for this board are not read yet), **the microphone array's geometry** (so no wake
direction and no beam; the four microphones are averaged), the **3.5 mm output**, signed releases and
updates for this device, and TECHO5 in slot A.

## Going back

```
python3 tools/install-brownie.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder --select-a
```

With the power out, start it, then plug the power in: it builds only the access loader and the block
(no system image, `mksquashfs` or `cpio` needed), and writes only misc's block selecting slot A, and
the next power-on boots stock Fire OS. The store on userdata stays; running the installer again selects
slot B and TECHO5 comes back. The preloader's window opens before anything on the NAND is read, so this
works whatever state slot B is in.
