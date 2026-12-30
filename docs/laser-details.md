# Echo 4th gen: the details

This page goes with [the install guide](install-laser.md). You don't need it for a normal install.

- [How it's laid out](#how-its-laid-out)
- [What the installer does](#what-the-installer-does)
- [Put your own misc back](#put-your-own-misc-back)
- [Build your own root filesystem](#build-your-own-root-filesystem)
- [SSH](#ssh)
- [Hardware notes](#hardware-notes)
- [Zigbee and Thread radio](#zigbee-and-thread-radio)
- [Light sensor](#light-sensor)

## How it's laid out

The Echo 4th gen is a MediaTek MT8512 with eMMC and two boot slots.

| Slot | What's in it |
| --- | --- |
| A | Fire OS. Nothing writes it. |
| B | TECHO5: Amazon's own signed kernel and device trees, with TECHO5's ramdisk. |

The root filesystems live in a store on `userdata`, which TECHO5 shares with Fire OS. It's about 4.8 GB, with
3.9 GB free on the first unit, so it holds two of them. The ramdisk starts one, or stays up as a rescue
system when there's none. The rescue system's Wi-Fi, SSH and firewall come from a SquashFS image in
`system_b`.

No loader of ours is written. Slot B's stock U-Boot starts the boot image's recovery configuration, which has
the ramdisk, whenever `misc` selects slot B and begins with `boot-recovery`. It never clears that.
[Firebreak](https://github.com/Gamer92000/firebreak) puts TWRP there the same way.

Amazon's kernel, drivers and firmware aren't in our downloads. The installer builds them in on your computer,
from the 8349 update that firebreak downloads and checks against its pinned hash.

## What the installer does

The installer runs under firebreak's environment and uses firebreak and
[laser-os-builder](https://github.com/Gamer92000/laser-os-builder), both by Gamer92000.

1. It checks your files, keys and USB console access before the Echo is touched.
2. It builds firebreak's access loader, slot B's boot image and the rescue image. The rescue system gets the
   `wpa_supplicant` from your `--rootfs`.
3. It catches the preloader's USB download window, which opens for about 1.3 seconds at power-on, before
   anything on the eMMC is read. It loads the access loader into RAM and checks the product and partition
   sizes.
4. It reads `current-slot` and asks before replacing slot B if that's the slot in use. Then it writes `boot_b`,
   `system_b` and, last, `misc`. It doesn't write slot A or either U-Boot.
5. In the rescue system, it compares the sha256 of `boot_b` and `system_b` with what it sent. If they differ, or
   the Echo starts five times within 45 seconds and the rescue doesn't come up, it writes slot B once more.
6. Then, over the USB console, it sets the key, the name, your SSH key and Wi-Fi. It pushes
   the root filesystem over SSH, restarts and waits for a healthy start.

`misc` is written whole: the recovery request and the slot selection, with the rest zeroed. What was there
before isn't saved, because the access loader can't read a partition back.

On a reinstall, an Echo that already runs TECHO5 is restarted into the rescue system, and both copies of
TECHO5 are replaced.

## Put your own misc back

`--select-a` normally writes a `misc` that is empty apart from selecting slot A. If you have a copy of this
Echo's `misc` from before, add `--misc <file>`. The copy can be firebreak's backup, `misc.bin`, or one read
as root with:

```
dd if=/dev/mmcblk0p8 of=misc.img
```

The installer writes it back with slot A selected and the recovery request taken out. Everything else stays
as you saved it.

Firebreak's own `unlock --device laser --select-a` writes the same empty block as `--select-a`.

## Build your own root filesystem

You don't need this with a release. Build TECHO5's daemon with `-tags dot,cannoli,brownie,laser`, fill
`inputs/` as [building.md](building.md) says, and run:

```
python3 tools/linux/build-dot-rootfs.py --board laser --daemon <echod-laser> --release <version> \
    --out build/techo5-laser-rootfs.tar.gz
```

It needs the Android NDK for the radio's three small programs, as the wake word helpers do. Set
`NDK=/path/to/ndk` or add `--ndk`.

For Bluetooth, add `--bt-modules build/brownie-bt-modules`. They are the Echo Dot 4th gen's
[kernel modules](building.md#the-echo-dot-4th-gens-kernel-modules-linux), and this kernel takes them as they are.

## SSH

After the install, Home Assistant controls SSH, with the `ssh_keys` action and the SSH switch. While the
switch is off, TECHO5 stops a `dropbear` you start by hand.

## Hardware notes

- The speaker is two tweeters and a woofer on two TI TAS5805M amplifiers, with Fire OS's own crossover,
  driver EQ, limiters and volume curve.
- The six microphones are on two TI TLV320ADC5140 converters. The echo reference carries one tweeter and the
  woofer.
- The ring is 24 LEDs on two LP5036 chips.
- Wi-Fi and Bluetooth are a MediaTek MT7663. Amazon's 4.9 kernel has no Bluetooth core, so it comes as the Echo
  Dot 4th gen's modules. All 269 symbols they use have the same versions in this kernel (checked 2026-12-26).
- Amazon's driver can leave the audio DSP running over a restart, and the next start then sometimes finds damaged
  memory. `t5_dsphold.ko` ([tools/linux/dsphold](../tools/linux/dsphold)) stops it at a restart from TECHO5. After one,
  `dmesg | grep AXI_MST_DSP` should print nothing. [Not every restart is covered](install-laser.md#restarts).
- The microphone array isn't measured yet, which is why there's no wake word direction.

## Zigbee and Thread radio

The radio is a Qorvo GP712 on SPI. It isn't a serial Zigbee stick inside the Echo. Fire OS has a driver for
it, three kernel modules, and a program called `ot-rcp` that turns it into a standard Spinel stream. That's
what an OpenThread border router talks to, and Zigbee programs that work with an OpenThread radio.
One relay has run on it, on Zigbee and on Thread. How to use it is in [the Zigbee and Thread guide](https://github.com/HuskerMinion/techo5/blob/main/docs/zigbee-thread.md).

The driver and `ot-rcp` are Amazon's, so they aren't in our downloads. `/usr/local/sbin/techo5-rcp` takes
them from your own Echo's Fire OS:

```
techo5-rcp check    # can this Echo do it?
techo5-rcp run      # the radio, as a stream on stdin and stdout
```

| Exit code | What it means |
| --- | --- |
| 0 | It works, or `run` ended normally. |
| 1 | Something else went wrong. The message says what. |
| 3 | This Echo's Fire OS files are missing. |
| 4 | The driver won't load, for example because it's for another kernel. It's never forced. |
| 5 | The radio is already in use. |

The first `run` copies about 5.6 MB from `system_a` to `/store/techo5/radio`. That happens once. After that
nothing is written, and the radio works even if Fire OS is gone. `system_a` is only read, never written.

`ot-rcp` runs locked in. It has its own user with no rights, a read-only folder with just its own files, and
the radio. It can't open a network connection or write to a file, so send its output through a pipe:
`techo5-rcp run | cat > out.bin`. It waits for Fire OS's power manager, which TECHO5 doesn't
have, so two tiny libraries of ours stand in for it. Their source is in
[tools/linux/rcp](../tools/linux/rcp).

Nothing loads until the radio is used. After that the driver stays loaded until the next restart.

Spinel has no password and no encryption. So the Echo's firewall keeps the radio's port, 6638, closed, and
only the TECHO5 daemon can let someone in.

## Light sensor

The sensor is a TSL2572, the same as on the Echo Dot 4th gen. On the first unit it read about 1250 lux in the
open and 14 covered. But its interrupt line, GPIO 111, is stuck low. It fired about 950 times a second and
kept one of the two cores busy. That unit's kernel log shows the same timeouts under Fire OS.

So TECHO5 checks the rate at every start. Where the line is stuck, it switches the sensor's driver off and
logs a `light sensor:` line. That Echo then has no room brightness.

A second unit does the same thing ([#187](https://github.com/HuskerMinion/techo5-dot/issues/187)). Its line is
stuck too, at about 970 times a second. So it looks like the board, not one bad Echo. If you do have a `Lux`
reading in Home Assistant, please tell me on the issue tracker. To see what yours logged, run this over SSH:

```
grep "light sensor" /data/techo5-linux/first-boot.log
```
