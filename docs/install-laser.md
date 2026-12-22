# Installing on the Echo 4th gen (laser)

`tools/install-laser.py` takes an Echo 4th gen (2020, `laser`, MT8512, eMMC) from Fire OS to TECHO5 Linux in
one run. **The unit does not need rooting first**: the installer reaches the board through the preloader's
USB download window, which opens at power-on before anything on the eMMC is read, and uploads
[firebreak](https://github.com/Gamer92000/firebreak)'s access loader into RAM, whose fastboot writes slot B.
It is the Echo Dot 4th gen's installer ([install-brownie.md](install-brownie.md)) on the board whose route
that one borrows. **Tested on one unit so far**, from stock Fire OS NS65751/8888 in slot A with 8349 in
slot B. Please open an issue with what worked and what didn't.

The Echo 4th gen has two boot slots and keeps both:

- **Slot A** stays Fire OS. Nothing writes it.
- **Slot B** is TECHO5 Linux, and the unit boots it on every power-on. Its boot image is Amazon's own signed
  kernel and device trees with TECHO5's ramdisk. Unlike the Dot 4, no loader of ours is written: slot B's
  stock U-Boot boots the boot image's recovery configuration (the one with the ramdisk) whenever misc
  selects slot B and begins with `boot-recovery`, which it never clears; firebreak puts TWRP there the
  same way. The ramdisk boots the root filesystem from a store on userdata, or stays up as a rescue
  environment when there is none. The rescue's Wi-Fi, SSH and firewall come from a SquashFS payload in
  `system_b`.
- **The way back to Fire OS** is `--select-a` (below): it writes only misc's slot-selection block, through
  the same USB route, and the next power-on boots Fire OS.

Amazon's kernel, drivers and firmware are never downloaded from here or published. The installer builds
everything on your computer from Amazon's public 8349 OTA, which firebreak downloads into its cache from
the address it pins and checks against its pinned hash.

## What you need

- **USB to the board.** Bring out USB as firebreak's Laser guide (`docs/laser.md`, "Connect USB") says,
  and keep the Echo's power within reach: the installer asks for it to be unplugged and plugged in
  again. On the first unit the wires went to **TM1 = D+, TM2 = D-, TM6 = GND**. There is no UART on the
  board.
- **Linux** with Python 3, `fastboot`, `mksquashfs` (squashfs-tools), `cpio`, `uv` and an SSH key, and the
  memory to read the stock system image (1000 MiB) whole.
- **[firebreak](https://github.com/Gamer92000/firebreak)** (Gamer92000's, with the laser route), `uv sync`
  run in it. The installer runs under its environment: it uses firebreak's OTA download and pins, its
  Laser loader patches, its preloader window listener, its misc block and its ext4 reader.
- **[laser-os-builder](https://github.com/Gamer92000/laser-os-builder)** (Gamer92000's): its OTA payload
  reader.
- udev access to the preloader (`0e8d:2000`) and the loader's fastboot (`1949:02c0`): firebreak's
  `contrib/73-laser.rules`, installed as its guide says, plus the TECHO5 rescue's USB console, for example
  in `/etc/udev/rules.d/72-techo5.rules` (the name has to sort before `73-seat-late.rules`, or `uaccess` does
  nothing):
  ```
  SUBSYSTEM=="tty", ATTRS{idVendor}=="1d6b", ATTRS{idProduct}=="0104", MODE="0660", GROUP="dialout", TAG+="uaccess", ENV{ID_MM_DEVICE_IGNORE}="1"
  ```
- **The build inputs** from [building.md](building.md): `inputs/` filled by TECHO5's
  `tools/fetch-inputs.py --device dot`. The rescue joins Wi-Fi with the patched `wpa_supplicant`, which the
  installer takes from the root filesystem given as `--rootfs`.
- **The root filesystem**, the release's `techo5-laser-rootfs-<version>.tar.gz`, or built from TECHO5's
  echod built with `-tags dot,cannoli,brownie,laser`:
  ```
  python3 tools/linux/build-dot-rootfs.py --board laser --daemon <echod-laser> --release <version> \
      --out build/techo5-laser-rootfs.tar.gz
  ```
  It has no Bluetooth stack yet (none is built for the 4.9 kernel).
- **Keep the unit off Wi-Fi** under Fire OS until it is installed, so an update cannot replace the
  firmware this route was tested on (firebreak's guide says the same).

## Run it

Rehearse first: `--dry-run` fetches the OTA and builds everything, and touches no unit.

```
python3 tools/install-laser.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --rootfs techo5-laser-rootfs-<version>.tar.gz --dry-run

python3 tools/install-laser.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --rootfs techo5-laser-rootfs-<version>.tar.gz --wifi "My network" --ssh-key ~/.ssh/id_ed25519.pub
```

It stops at the first thing not right, and asks for the Echo to be **power-cycled twice**:

1. With the Echo's power out, it starts listening. **Plug the power in** (no buttons: holding the action
   button enters the stock fastboot, which refuses every write). The preloader's window is open for about
   1.3 s; the installer catches it, uploads the access loader into RAM, checks the unit (product `laser`,
   partition sizes) and writes `boot_b`, `system_b` (the payload) and, last, `misc`. It writes nothing
   else: not slot A, not either U-Boot. A failure before `misc` leaves the unit booting as before.
   `misc` is written whole (the recovery trigger and the slot-selection block, the rest zeroed), and
   `--select-a` writes it the same way to go back. What `misc` held before is not saved: the access
   loader's fastboot writes and reports, and reads no partition back. If the Echo does not come up after `misc` is written,
   run `--select-a` ("Going back", below): the preloader's window opens before anything on the eMMC is
   read.
2. **Power-cycle again.** The Echo boots the TECHO5 rescue; over its USB console the installer sets the
   Home Assistant key and name, your SSH key and Wi-Fi (the passphrase is asked for and only WPA's key
   leaves your computer), pushes the root filesystem into the store over SSH, reboots into it and waits
   for a healthy boot.

At the end it prints the address and the Home Assistant encryption key (kept in its work folder,
`laser-work/`). In Home Assistant: **Settings → Devices & services → Add integration → ESPHome**, host the
printed address, port 6053, then the key. SSH from then on is the daemon's: Home Assistant's `ssh_keys`
action and SSH switch. While the daemon runs with SSH off, it stops a `dropbear` started by hand.

Everything it needs from you (the root filesystem's board, the SSH key pair, the name, access to the USB
console) is checked before the Echo is touched, and it refuses to start while any other fastboot device is
attached to the computer.

Run it again later to reinstall: an Echo that already boots a root filesystem is restarted into the rescue
for the push, and keeps its Home Assistant key (unless `--key-file` gives another).

**The microphones start muted** if Fire OS had them muted: the mute is in hardware, and only the
microphone button releases it.

## What works and what doesn't yet

Works on the first unit: the wake word, the speaker (two TI TAS5805M: two tweeters and a woofer, through
Fire OS's own crossover, driver EQ and limiters for the speakers fitted), all six microphones (two TI
TLV320ADC5140 through the HiFi DSP's i2c bus) with an echo reference that carries a tweeter and the
woofer, the LED ring (24 LEDs on two LP5036s), the buttons and Wi-Fi (MT7663). The volume follows Fire
OS's own curve for this board, evenly spaced by ear and without distortion at the top.

Known limits:

- The microphone array's geometry is not measured yet, so there is no wake word direction.
- Bluetooth is not working yet: the radio comes up (MT7663, `btmtksdio`), but
  Amazon's 4.9 kernel has no Bluetooth core, and no stack is built for it yet.
- The 3.5 mm jack is not wired, and the Zigbee/Thread radio is not used.
- The light sensor (TSL2572, the Echo Dot 4th gen's chip and driver) read the room on the first unit,
  about 1250 lux open and 14 covered. But that unit's interrupt line for it (GPIO 111, level low) reads
  low all the time, also with the chip off, so the interrupt fired about 950 times a second and kept a
  kernel thread (`scp_send_thread`) on one of the two cores; the same timeouts are in its kernel log
  under Fire OS. `boot.sh` reads the interrupt's rate on every boot and unbinds the driver where the line
  is stuck, which costs that unit its room brightness and says so at boot (a `light sensor:` line).
  Whether it is the board or that one unit is not known. If yours keeps the sensor (a `Lux` reading in
  Home Assistant), or loses it, a note on the issue tracker would settle it.
  To look: `grep TSL2X7X /proc/interrupts` twice, a few seconds apart.
- Tested on one unit so far.

## Updates with Fire OS kept (in place)

The store shares userdata with Fire OS, as on the Echo Dot 4th and 5th gen, but the Echo 4th gen's
userdata is large (about 4.8 GB, 3.9 GB free on the first unit), so it holds two root filesystem slots:
Home Assistant's updates unpack into the slot not running and fall back to the old one if the new one does
not come up healthy, as on the other Dots. An update is done in place (the running slot replaced at the next
boot, as [install-brownie.md](install-brownie.md#updates-with-fire-os-kept-in-place) describes, with the
same recovery steps and `techo5-laser-rootfs` in place of `techo5-brownie-rootfs`) only when the store has
no room for a second slot. On the first unit a root filesystem pushed by hand into the slot not running
booted on trial and was committed, and one whose daemon exits at once failed its two tries and the unit
came back to the good slot by itself. An update downloaded by Home Assistant has not been tried yet.

A new `boot_b` (the rescue ramdisk) goes in by running `install-laser.py` again: `update-boot.py` writes
UBI volumes, which this board has none of.

## TECHO5 only

Not available on the Echo 4th gen: its root filesystem has no `techo5-only` or `techo5-bootslot`, which
write the Dot 4's UBI volumes. Fire OS stays in slot A, and the store's two slots on userdata already give
updates a rollback.

## Going back

```
python3 tools/install-laser.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder --select-a
```

With the power out, start it, then plug the power in: it builds only the access loader and the block, and
writes only misc's block selecting slot A, so the next power-on boots Fire OS. firebreak's own
`unlock --device laser --select-a` writes the same block. The store on userdata stays; running the
installer again selects slot B and TECHO5 comes back. `to-fireos` on the unit only reboots: misc keeps
selecting slot B until a computer writes it.

The block `--select-a` writes is empty but for selecting slot A. If you have a copy of this Echo's `misc`
from before (firebreak's backup of it, `misc.bin`, or one read as root with
`dd if=/dev/mmcblk0p8 of=misc.img`), add `--misc <file>`: that copy is written back instead, with slot A
selected in it, its request for the recovery taken out, and every other byte as saved.

Back under Fire OS, keep the unit off Wi-Fi if TECHO5 is to go on again: a Fire OS update can replace
the firmware this route was tested on.
