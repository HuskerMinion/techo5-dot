# Putting TECHO5 on an Echo Dot 3rd gen (2018)

This page is for the 2018 Echo Dot 3rd gen: model **D9N29T**, also called `donut`. The model number is on
the bottom of the Dot, or in the Alexa app.

Check that number. The 2019 refresh, C78MP8, is a different board with its
[own guide](install-crumpet.md). The Dot 3rd gen with clock isn't supported.

USB is on test pads under the base. You solder three wires to them, or print our pogo-pin adapter and skip
the soldering. The install has been tested on two units.

One warning first. Unlocking uses a bootloader exploit. It can brick the Dot, and so can a slip with the
iron or a pin that loses contact. Use one you can live without, and don't pull the power or the USB cable
while anything is being written.

## What you'll need

- The Dot and its own power adapter. The Dot gets power from the adapter only.
- A USB cable you can cut up, that carries data.
- A soldering iron, or the pogo-pin adapter (step 1).
- A computer with Python 3, git and `adb`.
  [Getting started](https://github.com/HuskerMinion/techo5/blob/main/docs/getting-started.md#set-up-your-computer-once)
  shows how to set it up. On Linux, run `sudo usermod -aG dialout $USER`, log in again, and stop
  ModemManager while you install: `sudo systemctl stop ModemManager`.
- A free XDA account, for the unlock kit.
- Home Assistant with the ESPHome integration. It's built in.

On Windows, type `python` wherever this page says `python3`.

## Step 1: Connect USB to the board

Unplug the Dot. The test pads are under the base. Solder:

| Wire | Pad |
| --- | --- |
| White (D−) | TM4 |
| Green (D+) | TM5 |
| Black (ground) | TM1 |

**Leave the red 5 V wire off.**

TM1 and TM3 are both ground, so either one works for the black wire. The adapter below uses TM3.

Or skip the soldering with our 3D-printable
[pogo-pin USB adapter](https://makerworld.com/en/models/3908421-echo-dot-3rd-gen-2018-09-usb-pogo-pin-adapter).
It fits both the 2018 and the 2019 Dot 3, and we've used it on both. It takes three P100-J pins. With the
Dot's cover off, the Dot's own screws hold it. With the cover on, an M2x16 screw does.

From the pin nearest the screw: black (ground) on TM3, white (D−) on TM4, green (D+) on TM5.
The red wire stays off here too. Keep the pins still while anything is being written.

[apnar's dock](https://www.printables.com/model/1990779) is another way, for the 2018 Dot 3. Peel off the rubber
foot, leave the cover on and set the Dot on it. It takes three P100-B1 pins in a keyed, labeled carrier, and lines up
with the Dot's screw holes. apnar has done a full install with it.

## Step 2: Unlock it

The unlock isn't my work. It's R0rt1z2's kamakiri-donut kit, v1.0.0. Get it from
[the XDA thread](https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-dot-3rd-gen-2018-donut.4801400/)
and follow the thread. Two things to know:

1. Start kamakiri with the Dot powered off.
2. Then hold the **Action** button while you plug in the power. Without the button, the Dot misses the
   unlock.

A second unit was unlocked this way from Windows, with UsbDk.

When the kit is done, TWRP is on the Dot, in the partition called `swdl`. Check that your computer sees it:

```
adb devices
```

It should be listed as `recovery`.

The installer takes any Fire OS 6. The first unit had 6574.1 after the unlock. The second had 6.5.5.5
(`NS6555/4301`), and that installed fine too.

You can install from TWRP, as below. To install from Fire OS with root `adb` instead, flash `boot-root.zip`
first.

## Step 3: Install TECHO5

**Keep the Dot off Wi-Fi until TECHO5 is on it.**

Get the installer and do a dry run:

```
git clone https://github.com/HuskerMinion/techo5-dot
cd techo5-dot
python3 tools/install-dot.py --dry-run
```

The dry run writes nothing to the Dot. It checks it, checks where its partitions are, backs it up, downloads
the release and builds this Dot's boot image. It may ask the same questions the real run does.

Look at the line under `device` near the top. It should name `donut` and a Fire OS 6 version.

Then install:

```
python3 tools/install-dot.py
```

It asks what to call the Dot in Home Assistant, and for your network and password. If Fire OS already has a
network saved, it offers that one first. You can also name the network with
`--wifi "<network name>"`.

Keep the wires connected until it finishes. The first start can take several minutes. At the end it says the
Dot is running TECHO5 Linux, healthy, and it prints the Home Assistant key.

**Keep the `backups/<serial>/` folder.** It's your way back, and it holds the key. Keep it private: it has
your Dot's serial and calibration data.

On Windows, TECHO5's console shows up as a USB serial device, `1d6b:0104`.

## Step 4: Add it to Home Assistant

1. Go to Settings → Devices & services. The Dot should show up under Discovered.
2. Click **Add** and paste the key the installer printed. It's also in
   `backups/<serial>/home-assistant.key`.
3. Open the Dot's ESPHome entry, click **Configure**, and turn on **Allow the device to perform Home
   Assistant actions**.
4. Pick a wake word on the Dot's Assist satellite.

Now say the wake word and ask it something. The rest is in
[Setting it up](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md).

Once it all works, you can take the wires off. I'd leave them for a while. They're the way back if the Dot
ever won't start.

Giving it away? Add `--for-someone-else` to the install command, and leave out `--wifi`. See
[Giving it to someone else](dot-details.md#giving-it-to-someone-else). Decide
this before you install. A device that already runs TECHO5 has to
[go back to TWRP](dot-details.md#going-back-to-twrp-or-fire-os) first.

## Updates

Updates come through Home Assistant's update card. They install into the spare slot, and the Dot goes back
on its own if the new one doesn't start properly. They don't change the boot image. See
[Updating the boot image](dot-details.md#updating-the-boot-image). That tool hasn't been tried on a Dot 3
yet.

## If something goes wrong

| What you see | What to do |
| --- | --- |
| `no Echo Dot is connected over adb` | Check the three wires or pins. In TWRP, `adb devices` should say `recovery`. |
| `has its partitions where the Linux image does not look for them` | Nothing was written. Open an issue with that line. |
| A backup copy `does not match the device` | Check the soldering or the pins, and the cable, then run it again. |
| `partition reads back ..., wanted ...` | Don't unplug. Your TWRP backup is at the path it prints. Ask in the issues. |
| The installer says the Dot `is in rescue` | On its USB console, run `techo5-retry`. See [Power cuts during boot](dot-details.md#power-cuts-during-boot). |
| Home Assistant doesn't find it | Add the ESPHome integration by hand: the Dot's address, port 6053 and the key. |
| Alexa setup and an orange ring | See [below](#if-it-comes-up-in-alexa-setup). |
| You want TWRP or Fire OS back | See [Going back](dot-details.md#going-back-to-twrp-or-fire-os). |

Stuck on something else? Open an issue and paste what the installer said. Leave out your Wi-Fi password, the
key and the serial.

### If it comes up in Alexa setup

A Dot 3 in Fire OS's Alexa setup with an orange ring has lost the boot message that sends it to TECHO5. To
get it back:

1. Attach the USB wires. The Dot shows up in fastboot (`0bb4:0c01`).
2. Run the kit's `fastboot-step.sh`. It puts TWRP back.
3. Run `python3 tools/install-dot.py --dry-run`, then `python3 tools/install-dot.py`.

Your backups, Home Assistant identity, key, wake words and Wi-Fi are kept.

The flags and recovery are in [the details page](dot-details.md). The board is in
[hardware-donut.md](hardware-donut.md).
