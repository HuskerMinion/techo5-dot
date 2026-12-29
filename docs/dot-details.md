# Echo Dot installer details

This page is for the four devices that use `tools/install-dot.py`:

- [Echo Dot 2nd gen](install-biscuit.md), `biscuit`
- [Echo 2nd gen](install-radar.md), `radar`
- [Echo Dot 3rd gen, 2018](install-donut.md), `donut`
- [Echo Input](install-cupcake.md), `cupcake`

Start with your device's guide. This page holds what they share.

- [What the installer does](#what-the-installer-does)
- [Installer flags](#installer-flags)
- [Giving it to someone else](#giving-it-to-someone-else)
- [Power cuts during boot](#power-cuts-during-boot)
- [Going back to TWRP or Fire OS](#going-back-to-twrp-or-fire-os)
- [Updating the boot image](#updating-the-boot-image)
- [Linux 6.1 on the Echo 2nd gen](#linux-61-on-the-echo-2nd-gen)
- [Changing Wi-Fi](#changing-wi-fi)

## What the installer does

1. Checks the device: which board it is, Fire OS 6, `adb` as root, and a Wi-Fi network. It takes a unit in
   TWRP, or in Fire OS with root `adb`. It only checks for Fire OS 6, not which build.
2. Backs up every partition that boots the unit into `backups/<serial>/`, and checks each copy against the
   device. In TWRP it reads the real bootloader partitions, not amonet's decoys.
3. Downloads the signed release, and checks its signature and every checksum. It builds this unit's boot
   image from its own backup. No Amazon file is downloaded or published.
4. Keeps the unit's Home Assistant name and key if it has them, or makes new ones.
5. Writes the boot image and reads it back. That's the `recovery` partition on the Dot 2nd gen and Echo 2nd
   gen, and `swdl` on the Dot 3rd gen and Echo Input. TWRP was there.
6. Unpacks the root filesystem into slot `a`. The slots live on the cache partition on the Dot 2nd gen and
   Echo 2nd gen, and on userdata on the Dot 3rd gen and Echo Input.
7. Restarts into TECHO5 and waits on the USB console for a healthy start.

It also keeps a copy of your TWRP on the unit, so you can get it back.

The Dot 3rd gen and Echo Input keep their own kernel, taken from the Fire OS boot slot, with Bluetooth added
as modules.

## Installer flags

Run it with nothing and it asks what it needs.

| Flag | What it does |
| --- | --- |
| `--dry-run` | Checks, backups, download and boot image. Writes nothing to the unit |
| `--serial <serial>` | Picks the unit, by its `adb devices` serial |
| `--name "Kitchen"` | The name in Home Assistant, for a unit that has none |
| `--wifi "<network name>"` | Joins this network instead of the one Fire OS saved |
| `--wifi-from <address>` | Copies the Wi-Fi network and its key from a TECHO5 device already on it, so you don't type the password. That device needs SSH switched on, with your SSH key |
| `--wifi-passphrase-file <file>` | Reads the `--wifi` password from a file, for scripts |
| `--ssh-key <file.pub>` | Lets this key log in once SSH is switched on |
| `--key-file <file>` | Where a new Home Assistant key is kept |
| `--for-someone-else` | See [below](#giving-it-to-someone-else) |
| `--release dot-vX.Y.Z` | A certain release. Use the full tag |
| `--rootfs <file>` | A root filesystem you built ([building.md](building.md)) |
| `--kernel <file>` | A kernel you built. Not on the Dot 3rd gen or Echo Input |
| `--no-bluetooth-kernel` | Keeps the unit's own kernel, without Bluetooth. Not on the Dot 3rd gen or Echo Input |
| `--linux-61` | Echo 2nd gen only. See [below](#linux-61-on-the-echo-2nd-gen) |
| `--wake-words <list>` | Which wake words go on a unit that has none |
| `--backups <folder>`, `--work <folder>` | Where backups and downloads go |
| `--adb <path>` | Which `adb` to use |

On Linux, the installer warns you if you aren't in the `dialout` group (`uucp` on some systems), or if
ModemManager is running. Either can keep it from seeing the first start.

On Windows, if the Dot 2nd gen's or Echo 2nd gen's USB console (`18d1:4ee7`) shows up under Google's ADB
driver, pick **USB Serial Device** for it in Device Manager.

## Giving it to someone else

```
python3 tools/install-dot.py --for-someone-else
```

The backups and the install are the same. It asks for no Wi-Fi network, name or key, writes none, and clears
any from an earlier install. The first start clears anything an earlier owner left. You can't combine it
with `--name`, `--wifi`, `--wifi-from`, `--wifi-passphrase-file`, `--key-file` or `--ssh-key`.

For the new owner:

1. Power it on and wait 45 seconds. The light breathes orange, then pulses teal.
2. Press any button on the device.
3. Send it the Wi-Fi details from Home Assistant or [improv-wifi.com](https://www.improv-wifi.com), over
   Bluetooth. Home Assistant then adds it with nothing to type.

## Power cuts during boot

Each start counts as one try. The count goes back to zero once TECHO5 has been up for about a minute and a
half. A power cut before that costs a try.

After five bad starts in a row, TECHO5 stops trying the slots and stays in rescue, with a USB console and
the firewall, and SSH if you saved a key. The slots are usually fine. From the USB console or SSH, run:

```
techo5-retry
```

It clears the count and restarts into the slots.

A cut in the first seconds of a start can land in Fire OS instead
([#37](https://github.com/HuskerMinion/techo5-dot/issues/37)). The bootloader clears the request for TECHO5
on every start, and TECHO5 hasn't asked again yet.

Some bootloader builds keep the request, so even an early cut comes back to TECHO5:

- kaeru `2.0.0-g7673aa2`, from the September 2026 amonet and kamakiri-donut kits, on the Dot 2nd and 3rd gen
  and the Echo 2nd gen
- the Echo Input's kaeru

Other builds get the request they clear ([#101](https://github.com/HuskerMinion/techo5-dot/issues/101)). An
older install picks this up with [an updated boot image](#updating-the-boot-image).

If you land in Fire OS, you don't need to reinstall:

- Hold **+** as you plug it in.
- Or run `adb reboot recovery`, if Fire OS has `adb` over USB.
- The Echo Input has no **+** button, so use `adb`.
- On a Dot 3rd gen in Alexa setup with an orange ring, see
  [this](install-donut.md#if-it-comes-up-in-alexa-setup).

## Going back to TWRP or Fire OS

TECHO5 lives where TWRP was, and asks for it on every start. So holding **+** at power-on starts TECHO5, not
TWRP. Flashing Fire OS again changes neither.

**While TECHO5 runs.** Switch SSH on in Home Assistant. It needs a key, for example from `--ssh-key`. Log in
with `ssh root@<address>`, then:

```
to-twrp --yes
```

It puts your own TWRP back and restarts into it. To return to TECHO5 from TWRP:

| Device | Command |
| --- | --- |
| Dot 2nd gen, Echo 2nd gen | `adb shell sh /cache/techo5/back-to-linux.sh` |
| Dot 3rd gen, Echo Input | `adb shell sh /data/techo5-store/techo5/back-to-linux.sh` |

**Fire OS, on the Dot 3rd gen and Echo Input.** `to-android --yes` starts Fire OS, and it stays there until
you run `adb reboot recovery`. Only do this if Fire OS has `adb` over USB, or you may not get back. Keep it
off your network too, because an update can close the hole the unlock uses.

**From amonet's fastboot, on the Dot 2nd gen.** See the unlock thread for how to get there. With your
`backups/<serial>/` folder:

```
fastboot -s <serial> flash recovery backups/<serial>/recovery.img
fastboot -s <serial> flash misc backups/<serial>/misc.img
fastboot -s <serial> reboot
```

The first puts TWRP back. The second puts back the old boot setting, so the Dot stops going straight to
recovery. Then hold **+** at power-on for TWRP, or power on normally for Fire OS.

**Don't flash Fire OS 5 or an older amonet** onto an unlocked Dot 2nd gen to go back. It can hard-brick it.

## Updating the boot image

Home Assistant updates carry the root filesystem only. The boot image holds the kernel and the rescue
system, and it's built from your unit's own backup. You update it from a computer, over SSH. A common reason
is adding the Bluetooth kernel to a Dot 2nd gen installed before it existed.

Switch SSH on in Home Assistant, with a key set. Then:

```
python3 tools/update-boot.py --serial <serial> --address <address>
```

It needs the `backups/<serial>/` folder from the install. If that's gone or on another computer, take a
fresh set over SSH first:

```
python3 tools/backup-dot.py --serial <serial> --address <address>
```

It gets TWRP from the copy kept on the unit. `--boot-only` copies only what `update-boot.py` reads.

`update-boot.py` restarts the unit and waits for a healthy start. There's no `--dry-run` for these four
devices. It hasn't been tried on a Dot 3rd gen.

If the new image doesn't come up:

- If it gets as far as rescue, reach it on the USB console or over SSH.
- On a Dot 2nd gen or Echo 2nd gen with no console and no SSH, hold Volume Down while powering on, for
  fastboot. Run `fastboot flash recovery backups/<serial>/recovery.img`, unplug it, plug it in while holding **+** to start TWRP, then run
  `adb shell sh /cache/techo5/back-to-linux.sh`.
- On a Dot 3rd gen or Echo Input, a power cycle starts Fire OS. With root `adb`, run
  `adb shell dd if=/data/techo5-store/techo5/linux.img of=/dev/block/mmcblk0p12`, then `adb reboot recovery`.
  With no root `adb` on a Dot 3rd gen, attach the USB wires, run the unlock kit's `fastboot-step.sh` to get
  TWRP back, and run `install-dot.py` again.

Either way you're back on the last image that started healthy.

## Linux 6.1 on the Echo 2nd gen

The Echo 2nd gen can run [LibreEcho](https://github.com/aslater3/LibreEcho-Linux)'s Linux 6.1 kernel instead
of the 3.18 one. It's optional.

```
python3 tools/install-dot.py --linux-61
python3 tools/update-boot.py --serial <serial> --address <address> --linux-61
python3 tools/update-boot.py --serial <serial> --address <address> --linux-318
```

The first is for a new install, the second for an Echo already on TECHO5, and the third goes back to 3.18.
An Echo on 6.1 stays on it when you run `update-boot.py` without either flag.

Tested on one unit: Wi-Fi, Home Assistant, the wake word and answers, the speaker, the light ring, the
buttons, mute, a phone playing over Bluetooth, and the Bluetooth proxy. Not tested: the headphone jack, AirPlay 2,
a Bluetooth speaker, and proxy connections to devices.

Bluetooth needs the 6.1 kernel from a release after dot-v1.0.119. With an older 6.1 kernel it stays off. Home
Assistant's updates don't change the kernel, so if you're already on 6.1, run the second command once more.
If a phone you paired on 3.18 doesn't connect, pair it again. More is in
[hardware-radar.md](hardware-radar.md#linux-61-optional).

## Changing Wi-Fi

Hold the mute button for five seconds and send the new network over Bluetooth with Improv. Or use the USB
console from a computer:

```
python3 tools/set-wifi.py --serial <serial> --ssid "MyNetwork"
```

`--forget` in place of `--ssid` goes back to the network Fire OS saved.
