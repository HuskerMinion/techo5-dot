# Putting TECHO5 on an Echo Dot 4th gen with clock

This page is for the Echo Dot 4th gen **with** a clock: model **B7W644**, also called `ganache`. It has a
four-digit LED clock on the front. For the one without a clock, use [install-brownie.md](install-brownie.md).

Four units have been installed end to end so far, two of them with this installer
([techo5-dot#112](https://github.com/HuskerMinion/techo5-dot/issues/112)). Please open an issue and tell me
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
  The installer this one shares its code with also ran on an Apple Silicon Mac. See
  [macOS](dot4-details.md#macos).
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

**Leave the cable's red 5 V wire off.** Wire colors aren't always right, so check with a meter.

To solder it, thanks to alekspere ([#103](https://github.com/HuskerMinion/techo5-dot/issues/103)) for these
steps, written for the Dot without a clock, which has the same pads:

1. Pull off the glued rubber foot and undo the four Torx T6 screws.
2. Cut the USB-C end off a USB-A to USB-C cable. Bare about 10 cm (4 in) of its wires, and slide heat-shrink
   tubing over the three you'll solder.
3. Cover TM91 (top left). A drop of nail polish works.
4. Solder black to TM92 (top right), white to TM49 (middle right) and green to TM48 (bottom right).

[Here's their photo](https://github.com/user-attachments/assets/42183f12-cee0-4b51-b292-89a27f09810d).

Or skip the soldering with our 3D-printable
[pogo-pin USB adapter](https://makerworld.com/en/models/3855696-echo-dot-4th-gen-solderless-pogo-pin-usb-adapter)
(made for the Dot without a clock, and not tried on this one). Cover TM91 and leave the 5 V wire off with it too. Keep
the pins still while the installer runs, because a pad that loses contact can stop a write partway.

**Keep D+ and D− twisted together** up to the last couple of inches. With about 6 inches left loose, a
Dot wasn't seen at all.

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

Let your user talk to the Dot over USB:

```
sudo groupadd -f plugdev
sudo tee /etc/udev/rules.d/73-ganache.rules <<'EOF'
SUBSYSTEM=="usb", ATTR{idVendor}=="0e8d", ATTR{idProduct}=="2000", MODE="0660", GROUP="plugdev", TAG+="uaccess"
SUBSYSTEM=="tty", ATTRS{idVendor}=="0e8d", ATTRS{idProduct}=="2000", MODE="0660", GROUP="plugdev", TAG+="uaccess"
SUBSYSTEM=="usb", ATTR{idVendor}=="1949", ATTR{idProduct}=="02d0", MODE="0660", GROUP="plugdev", TAG+="uaccess"
EOF
echo 'SUBSYSTEM=="tty", ATTRS{idVendor}=="1d6b", ATTRS{idProduct}=="0104", MODE="0660", GROUP="dialout", TAG+="uaccess", ENV{ID_MM_DEVICE_IGNORE}="1"' | sudo tee /etc/udev/rules.d/72-techo5.rules
sudo udevadm control --reload-rules && sudo udevadm trigger
sudo usermod -aG plugdev,dialout "$USER"
```

Now log out and back in. On Arch, there's no `dialout` group, so use `uucp` in both places.

The last rule is for TECHO5's own USB console. Its file name has to sort before `73-seat-late.rules`.

If you don't have an SSH key yet, make one with `ssh-keygen -t ed25519`. It has to work without a
passphrase, or be loaded with `ssh-add` first.

## Step 3: Get the files

```
cd techo5-dot
python3 ../techo5/tools/fetch-inputs.py --device dot --dot . --out inputs
```

Then download `techo5-brownie-rootfs-<version>.tar.gz` from the
[latest release](https://github.com/HuskerMinion/techo5-dot/releases) into the `techo5-dot` folder. Yes,
`brownie`: the model with clock runs the same TECHO5 as the one without.

## Step 4: Rehearse

This downloads Amazon's 8349 update for the Dot and builds everything. It touches no Dot.

```
python3 tools/install-ganache.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --rootfs techo5-brownie-rootfs-<version>.tar.gz --dry-run
```

Amazon's files aren't in our downloads. The installer builds them on your computer from Amazon's own
update, which it gets from
[FTVDB](https://ftvdb.com/echo/firmware/com.amazon.ganache.android.os/) and checks against a known hash. If FTVDB
is down, it takes the same file from Amazon's server.

## Step 5: Install

```
python3 tools/install-ganache.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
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
`ganache-work/`. Keep that folder, and keep it private.

In Home Assistant, go to **Settings → Devices & services → Add integration → ESPHome**. Enter the address
and port 6053, then the key from that file. Then open the Dot's entry there, click Configure, and turn on **Allow the
device to perform Home Assistant actions**.

SSH is off after the install. Your key is already on the Dot, so turning on its SSH switch in Home
Assistant lets you in as `root`.

The install ends with a restart that the [restart fix](#restarts) doesn't cover. Once the Dot is in Home
Assistant, give it five minutes, then unplug its power for 10 seconds.

You can unplug the USB wires now. The installer can use them again any time.

## Updates

Updates come through Home Assistant's update card.

With Fire OS kept, there's room for only one copy of TECHO5, so an update can replace the running one.
**There's no older version to fall back to after that.** If a new release fails to start twice, the Dot stays
in its rescue system, with Wi-Fi and SSH. Run the installer again, or [go back](#going-back).

[How updates work](dot4-details.md#how-updates-work) and
[what to do if one is interrupted](dot4-details.md#when-an-update-is-interrupted) are on the details page.
`install-brownie.py` and `install-brownie618.py` are for the Dot without a clock. Where a message names
`install-brownie.py`, use `install-ganache.py`.

## Restarts

Restarting this model could leave it with damaged memory: odd errors, or restarts on its own, until the
power was pulled. Amazon's sound driver can leave the audio chip running over a restart. dot-v1.0.114 and
newer stop it first. In our test 12 of 21 restarts went bad without the fix, and 0 of 60 with it.

**If you're updating from an older version, pull the power once after the update.** The old version still
does that one restart. Wait until the Dot is back in Home Assistant, give it five minutes, then unplug it
for 10 seconds.

A reset by the hardware watchdog and a restart from the rescue system still happen without the fix. If the
Dot acts up after one, unplug it for 10 seconds.

## What works

As reported in [#112](https://github.com/HuskerMinion/techo5-dot/issues/112): the wake word and Home
Assistant's voice, the speaker, the microphones, Wi-Fi and the clock.

- Bluetooth and the 3.5 mm jack need dot-v1.0.114 or newer. Tried on one unit: a phone playing to the Dot,
  the jack in and out, spoken replies through both, and the Dot playing to a Bluetooth speaker.
- Not tested: the Bluetooth proxy.
- The clock stays dark on a board whose clock uses another LED chip than the LP5036.

The clock shows the time and your timers and alarms. Its settings are in
[TECHO5's setup guide](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md#the-clock-on-an-echo-dot-4th-gen-with-clock).

## TECHO5 only

You can drop Fire OS and use its space for a second copy of TECHO5. Updates then have an older version to
fall back to. It has been reported working on this model
([#160](https://github.com/HuskerMinion/techo5-dot/issues/160)).

**Fire OS will not start again, and no tool here puts it back.** Back up first, and read
[TECHO5 only](dot4-details.md#techo5-only) before you start. It also covers keeping Amazon's wake word
engine.

## Going back

```
python3 tools/install-ganache.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder --select-a
```

With the USB wires connected, disconnect the power, press Enter when it asks, and plug the power in. The next
power-on starts stock Fire OS. TECHO5 stays on the Dot, and running the installer again brings it back.

This works whatever state TECHO5 is in. After [TECHO5 only](#techo5-only) there's no Fire OS to go back to,
and `--select-a` just starts TECHO5's other slot.

The Dot's own messages may name `tools/install-brownie.py --select-a`. On this model, use the command above.

## If something goes wrong

After a stopped run, you can run the installer again. It reaches the Dot through the pads whatever is on it.

| What you see | What to do |
| --- | --- |
| `another fastboot device is attached` | Unplug other devices in fastboot. It can also be this Dot after a stopped run: pull its power and run again. |
| `the access loader was not taken` or `no fastboot came up` | Check the wires and ground, then power-cycle and run again. In a virtual machine, USB can be too slow. Use the computer itself, or a container with direct USB access. |
| `BL2 response mismatch (expected 00 00, got ff f3)` at every power cycle | This happened on the Dot without a clock when it had never been updated. If yours does it, set it up once in the Alexa app, say "Alexa, check for software updates", let it finish and run the installer again. |
| `Permission denied` on the console, or `the Dot did not answer on USB` | Check `72-techo5.rules` from step 2. Stop ModemManager with `sudo systemctl stop ModemManager`, or add yourself to `dialout` and log in again. Run it again. |
| `the Dot did not get an address on Wi-Fi` | Check the network name and password, and run it again with `--wifi`. More in [If the rescue doesn't join Wi-Fi](dot4-details.md#if-the-rescue-doesnt-join-wi-fi). |
| `did not report healthy in 5 minutes` | The Dot falls back to its rescue system on its own. The logs are in `/data/techo5-linux/`. Open an issue with them. |
| Home Assistant can't reach the address | Look the Dot up in your router's device list. |

Run the installer again to reinstall. The Dot keeps its Home Assistant key, so Home Assistant sees the same
device.

Stuck on something else? Open an issue and paste what the installer said.

Want to know how it works, or build things yourself? That's in [dot4-details.md](dot4-details.md).
