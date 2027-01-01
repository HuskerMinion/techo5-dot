# Putting TECHO5 on an Echo Dot 4th gen

This page is for the Echo Dot 4th gen **without** a clock: model **B7W64E**, also called `brownie`. For the
one with a clock, use [install-ganache.md](install-ganache.md).

It's been tested on two units so far, one on Fire OS NS6575/8349 and one on NS65751/8888
([techo5-dot#103](https://github.com/HuskerMinion/techo5-dot/issues/103)). Please open an issue and tell me
what worked and what didn't.

You don't need to root the Dot first. You connect a USB cable to pads on the board, and the installer does
the unlock and the install in one run. Fire OS stays on the Dot, and you can
[go back](#going-back).

One warning first. **This can brick the Dot, and 12 V on the USB lines killed the first Echo Dot 4th gen
board I tried.** So use one you can live without, and don't pull the power or the USB wires while
anything is being written.

**Keep the Dot off Wi-Fi under Fire OS until it's installed.**

## What you'll need

- The Dot and its power adapter.
- A USB cable you can cut up, or a pogo-pin adapter (step 1).
- A PC running Linux.
  It has also been installed from an Apple Silicon Mac. See [macOS](dot4-details.md#macos).
  On Windows 11, one person built the images in WSL and installed from Windows itself. See
  [their report](https://github.com/HuskerMinion/techo5-dot/issues/192). The script posted there is a
  cleaned-up version that hasn't been run on a Dot yet.
- Home Assistant with the ESPHome integration. It's built in.

## Step 1: Connect USB to the board

The Dot has no USB port. The pads are on a six-pad header under the rubber foot on the bottom.
**Unplug the Dot first.**

| Pad | What it is |
| --- | --- |
| TM48 | D+ (green wire in a usual cable) |
| TM49 | D− (white wire) |
| TM80 or TM92 | Ground (black wire) |
| **TM91** | **12 V. Tape it over before you do anything else.** |

**Leave the cable's red 5 V wire off.** Wire colors aren't always right, so check with a meter. If its probes
don't fit into the USB plug, hold a sewing needle against the contact and the probe against the needle.

To solder it, thanks to alekspere ([#103](https://github.com/HuskerMinion/techo5-dot/issues/103)) for these
steps:

1. Pull off the glued rubber foot and undo the four Torx T6 screws.
2. Cut the USB-C end off a USB-A to USB-C cable. Bare about 10 cm (4 in) of its wires, and slide heat-shrink
   tubing over the three you'll solder.
3. Cover TM91 (top left). A drop of nail polish works.
4. Solder black to TM92 (top right), white to TM49 (middle right) and green to TM48 (bottom right).

Go easy around the pads. There are tiny parts close by, and knocking one off next to the speaker chip leaves the
Dot with no sound ([#254](https://github.com/HuskerMinion/techo5-dot/issues/254)).

[Here's their photo](https://github.com/user-attachments/assets/42183f12-cee0-4b51-b292-89a27f09810d).

Or skip the soldering with our 3D-printable
[pogo-pin USB adapter](https://makerworld.com/en/models/3855696-echo-dot-4th-gen-solderless-pogo-pin-usb-adapter)
(printed and tested on our units). Cover TM91 and leave the 5 V wire off with it too. Keep
the pins still while the installer runs, because a pad that loses contact can stop a write partway.

**Keep D+ and D− twisted together** up to the last couple of inches. With about 6 inches left loose, a
Dot wasn't seen at all.

If `dmesg` says `device not accepting address` and `error -71`, the computer sees the Dot but the data is
garbled. Shorten the untwisted part of D+ and D−, solder the cable's own wires instead of using a terminal
block, and try without a hub.

On a Raspberry Pi 3 or older, you can also slow USB down. Add `dwc_otg.speed=1` to the end of the one line in
`/boot/firmware/cmdline.txt` and restart the Pi. That got a Dot 4 going for Stoney. Take it out when you're
done, because it slows everything on the Pi's USB.

## Step 2: Set up your computer

Install the tools:

```
sudo apt install git python3 fastboot squashfs-tools cpio openssh-client curl libusb-1.0-0
curl -LsSf https://astral.sh/uv/install.sh | sh
. "$HOME/.local/bin/env"
```

Get the four projects, side by side in one folder. `firebreak` and `laser-os-builder` are Gamer92000's,
and the unlock is built on them.

```
git clone https://github.com/Gamer92000/firebreak
git clone https://github.com/Gamer92000/laser-os-builder
git clone https://github.com/HuskerMinion/techo5
git clone https://github.com/HuskerMinion/techo5-dot
(cd firebreak && uv sync)
```

**On Arch Linux,** change `dialout` to `uucp` in two of the lines below before you run them: the `echo` line and
the last line. Arch has no `dialout` group.

Let your user talk to the Dot over USB:

```
sudo groupadd -f plugdev
sudo tee /etc/udev/rules.d/73-brownie.rules <<'EOF'
SUBSYSTEM=="usb", ATTR{idVendor}=="0e8d", ATTR{idProduct}=="2000", MODE="0660", GROUP="plugdev", TAG+="uaccess"
SUBSYSTEM=="tty", ATTRS{idVendor}=="0e8d", ATTRS{idProduct}=="2000", MODE="0660", GROUP="plugdev", TAG+="uaccess"
SUBSYSTEM=="usb", ATTR{idVendor}=="1949", ATTR{idProduct}=="02b0", MODE="0660", GROUP="plugdev", TAG+="uaccess"
EOF
echo 'SUBSYSTEM=="tty", ATTRS{idVendor}=="1d6b", ATTRS{idProduct}=="0104", MODE="0660", GROUP="dialout", TAG+="uaccess", ENV{ID_MM_DEVICE_IGNORE}="1"' | sudo tee /etc/udev/rules.d/72-techo5.rules
sudo udevadm control --reload-rules && sudo udevadm trigger
sudo usermod -aG plugdev,dialout "$USER"
```

Now log out and back in.

The last rule is for TECHO5's own USB console. Its file name has to sort before `73-seat-late.rules`.

If you don't have an SSH key yet, make one with `ssh-keygen -t ed25519`. It has to work without a
passphrase, or be loaded with `ssh-add` first.

## Step 3: Get the files

```
cd techo5-dot
python3 ../techo5/tools/fetch-inputs.py --device dot --dot . --out inputs
```

Then download `techo5-brownie-rootfs-<version>.tar.gz` from the
[latest release](https://github.com/HuskerMinion/techo5-dot/releases) into the `techo5-dot` folder.

## Step 4: Rehearse

This downloads Amazon's 8349 update for the Dot and builds everything. It touches no Dot.

```
python3 tools/install-brownie.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --rootfs techo5-brownie-rootfs-<version>.tar.gz --dry-run
```

Amazon's files aren't in our downloads. The installer builds them on your computer from Amazon's own
update, which it gets from
[FTVDB](https://ftvdb.com/echo/firmware/com.amazon.brownie.android.os/) and checks against a known hash.

## Step 5: Install

```
python3 tools/install-brownie.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --rootfs techo5-brownie-rootfs-<version>.tar.gz --wifi "My network" --ssh-key ~/.ssh/id_ed25519.pub
```

Already have a TECHO5 device on that Wi-Fi? Use `--wifi-from <its address>` instead of `--wifi`, and you don't
type the password. That device needs SSH switched on, with your SSH key.

It asks what to call the Dot. If it says you're not in the `dialout` group or ModemManager is running, fix
that first. Then you power-cycle the Dot twice:

1. It tells you to disconnect the Dot's power and press Enter. Then **plug the power in, with no buttons
   held**. The installer catches the Dot in the first second or so and writes TECHO5 to its second boot slot.
2. When it asks, **power-cycle again**. The Dot starts TECHO5's rescue system. The installer asks for your
   Wi-Fi password, sets up your keys, copies TECHO5 over and waits for a healthy start.

The USB wires stay connected the whole time. Give the last part a few minutes. The lights come on before
it's done.

## Step 6: Add it to Home Assistant

The installer prints the Dot's address and the path of the file that holds its encryption key, in
`brownie-work/`. Keep that folder, and keep it private.

In Home Assistant, go to **Settings → Devices & services → Add integration → ESPHome**. Enter the address
and port 6053, then the key from that file. Then open the Dot's entry there, click Configure, and turn on **Allow the
device to perform Home Assistant actions**.

SSH is off after the install. Your key is already on the Dot, so turning on its SSH switch in Home
Assistant lets you in as `root`.

You can unplug the USB wires now. The installer can use them again any time.

## Updates

Updates come through Home Assistant's update card. What the card does depends on how you installed.

## Updates with Fire OS kept (in place)

With Fire OS kept, there's room for only one copy of TECHO5, so an update can replace the running one. It's
checked first, then swapped at a restart.

**There's no older version to fall back to after that.** If a new release fails to start twice, the Dot
stays in its rescue system, with Wi-Fi and SSH. Run the installer again, or [go back](#going-back).

A Dot installed with a current release needs nothing extra. If the card says the Dot's `boot_b` ramdisk
can't finish an in-place update, or that there's `no room for the new slot`, do
[this once from your computer](dot4-details.md#update-a-dot-installed-before-in-place-updates).

[How updates work](dot4-details.md#how-updates-work) and
[what to do if one is interrupted](dot4-details.md#when-an-update-is-interrupted) are on the details page.

## What works

- The wake word and Home Assistant's voice, the speaker, all four microphones and Wi-Fi.
- The light ring, buttons and light sensor.
- Bluetooth and the 3.5 mm jack since dot-v1.0.114. I've tried a phone playing to the Dot, and the sound
  moving to the jack and back, on one Dot.
- Not tested on this system (Linux 4.9): the Dot playing to a Bluetooth speaker, and the Bluetooth proxy.

## TECHO5 only

You can drop Fire OS and use its space for a second copy of TECHO5. Updates then have an older version to
fall back to.

**Fire OS will not start again, and no tool here puts it back.** Back up first, and read
[TECHO5 only](dot4-details.md#techo5-only) before you start. It also covers keeping Amazon's wake word
engine.

## Dot 4 on Linux 6.18

This is optional. It moves a Dot 4 that already runs TECHO5 to Linux 6.18, over Wi-Fi, with no USB wires.
Bluetooth speakers and the 3.5 mm jack work there. I've run it on one Dot 4 so far, which had no Fire OS
left on it: to 6.18, back to 4.9, and to 6.18 again.

You need:

- dot-v1.0.114 or newer, installed with `install-brownie.py`. Fire OS kept or TECHO5 only.
- SSH turned on, and the private key you installed with.
- A computer with Python 3, `ssh` and about 300 MB free.

The installer also checks the Dot's flash chip and audio chips. If yours aren't supported, it stops and
changes nothing.

**Plug the Dot in where it can stay for half an hour, and don't unplug it while the installer runs.** Losing
power while it writes the loader or the kernel means opening the Dot and using USB, and there is no tested
USB rescue for that yet.

In your `techo5-dot` folder, run `git pull`, then try it without changing anything:

```
python3 tools/install-brownie618.py --host <address> --ssh-key ~/.ssh/id_ed25519 --dry-run
```

If that ends without an error, run it again without `--dry-run`. It asks you to type `INSTALL`, backs up
the Dot, writes 6.18 and restarts it twice. **Keep the `backups` folder.** You need it to go back:

```
python3 tools/install-brownie618.py --host <address> --ssh-key ~/.ssh/id_ed25519 --way-back
```

To move to 6.18 again later, run the install command with `--choose-618`. It asks for `CHOOSE-6.18`.

An update from Home Assistant never changes the kernel. The CPU temperature and the light sensor need the one from
dot-v1.0.116. If you moved to 6.18 before that, go back to 4.9 and then to 6.18 again to get it.

If it stops, read what it says and run the same command again. **If it says `FREEZE`, don't unplug the Dot
and don't try again.** Open an issue with what it printed, without your Wi-Fi name, keys or addresses. If 6.18
doesn't start, don't keep unplugging the Dot. See
[If 6.18 doesn't start](dot4-details.md#if-618-doesnt-start).

Its messages, its options and what it writes are in
[Linux 6.18: the reference](dot4-details.md#linux-618-the-reference).

## Going back

```
python3 tools/install-brownie.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder --select-a
```

With the USB wires connected, disconnect the power, press Enter when it asks, and plug the power in. The next
power-on starts stock Fire OS. TECHO5 stays on the Dot, and running the installer again brings it back.

This works whatever state TECHO5 is in. After [TECHO5 only](#techo5-only) there's no Fire OS to go back to,
and `--select-a` just starts TECHO5's other slot.

## If something goes wrong

After a stopped run, you can run the installer again. It reaches the Dot through the pads whatever is on it.

| What you see | What to do |
| --- | --- |
| `another fastboot device is attached` | Unplug other devices in fastboot. It can also be this Dot after a stopped run: pull its power and run again. |
| `the access loader was not taken` or `no fastboot came up` | Check the wires and ground, then power-cycle and run again. In a virtual machine, USB can be too slow. Use the computer itself, or a container with direct USB access. On a Mac laptop, [allow accessories](dot4-details.md#macos) first. On a Mac, try without a USB hub, or from a Linux computer ([#252](https://github.com/HuskerMinion/techo5-dot/issues/252)). |
| `BL2 response mismatch (expected 00 00, got ff f3)` at every power cycle | A Dot that has never been updated may do this. Set it up once in the Alexa app, say "Alexa, check for software updates", let it finish and run the installer again. |
| `Permission denied` on the console, or `the Dot did not answer on USB` | Check `72-techo5.rules` from step 2. Stop ModemManager with `sudo systemctl stop ModemManager`, or add yourself to `dialout` and log in again. Run it again. |
| `the Dot did not get an address on Wi-Fi` | Check the network name and password, and run it again with `--wifi`. More in [If the rescue doesn't join Wi-Fi](dot4-details.md#if-the-rescue-doesnt-join-wi-fi). |
| `did not report healthy in 5 minutes` | The Dot falls back to its rescue system on its own. The logs are in `/data/techo5-linux/`. Open an issue with them. |
| Home Assistant can't reach the address | Look the Dot up in your router's device list. |

Run the installer again to reinstall. The Dot keeps its Home Assistant key, so Home Assistant sees the same
device.

Stuck on something else? Open an issue and paste what the installer said.

Want to know how it works, or build things yourself? That's in [dot4-details.md](dot4-details.md).
