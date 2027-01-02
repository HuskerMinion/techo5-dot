# Putting TECHO5 on an Echo 3rd gen

> **Draft. Don't follow this yet.** TECHO5 runs on one Echo 3rd gen, mine, installed with my own test scripts. No
> release has files for this Echo, and the unlock tool doesn't support it yet. Steps marked **[not ready]** can't be
> followed. Parts marked **[not tested]** are written but have never run on a real Echo.

This page is for the round, fabric-covered Echo 3rd gen, model **R9P2A5**, also called `pascal`. The model number is on
the bottom. The small Echo Dot 3rd gen has its own guides:
[2018](install-donut.md) and [2019](install-crumpet.md).

You take the rubber foot off the Echo, connect a USB cable to three pads, back it up, unlock it and install TECHO5. Fire OS stays in
slot A, and TECHO5 goes in slot B.

**This can brick the Echo.** Use one you can live without. Plug it straight into the wall, and don't unplug it while
anything is being written.

## What you need

- The Echo and its own power adapter.
- A computer with Linux, Python 3, git and `adb`. That's what I used. Windows and macOS haven't been tried.
- A way to hold a USB cable on three small pads: soldered wires, or a pogo-pin adapter. I used pogo pins.
- A good, short USB data cable. A poor one cost me more time than everything else.
- Plain headphones, if you want to test the jack. Ones with a microphone or volume buttons may not work in it.

## What the ring is telling you

You'll watch the ring a lot, so here's what it means.

| Ring | What it means |
| --- | --- |
| Solid blue that stays | The Echo is in fastboot and waiting for USB. |
| Green | Fastboot, and USB is connected. Let go of the Action button. |
| Spinning blue and teal | Fire OS is starting. |
| Pulsing orange or yellow | TECHO5 is running and hasn't been set up yet. |
| Red | The microphones are muted. |

## Step 1: Connect USB

Unplug the Echo and take off the rubber foot. The pads are behind a small window in the base. Connect three wires of
the USB cable to these pads:

| USB wire | Pad |
| --- | --- |
| Green (D+) | TM4 |
| White (D−) | TM5 |
| Black (ground) | TM37 |
| Red (5 V) | **Leave it off** |

![The Echo's board with the six USB pads enlarged: D+ is TM4 and D− is TM5 in the top row, ground is TM37 below TM4, and TM33 below TM5 stays empty](images/pascal-usb/pads.jpg)

The board photo is from the FCC teardown. The labels are mine.

**Stay off TM33.** It's right beside them, and it carries about 17 V on the Echo Plus 2nd gen. Unplug the power and
the USB cable every time you touch or move a wire.

### The adapter I used

The pads are laid out as on the Echo Plus 2nd gen, and the same 3D-printed adapter fits both:

- [echo_plus_2nd_gen_screw_plug.stl](../hardware/lidar/echo_plus_2nd_gen_screw_plug.stl) is the plug.
- [echo_plus_2nd_gen_screw_plug.scad](../hardware/lidar/echo_plus_2nd_gen_screw_plug.scad) is the OpenSCAD source, if a
  size needs to change.

Print it with the engraved side down, without supports. It takes three P100-J pogo pins, marked D+, D− and GND. Let
the tips stick out about 4 mm from the flat underside of the bar. Two of the Echo's own base screws hold it, and it
only fits one way around. There's no hole over TM33.

![The base of the Echo with the rubber foot off and the plug screwed on, three pogo pins standing in it with a test clip on each](images/pascal-usb/plug.jpg)

That's mine, with the case closed and a test clip on each pin. Only one of the two screws is in.

[apnar's dock](https://www.printables.com/model/1993259) is another way, and was made on an Echo 3rd gen. The Echo
stands on it with its case on. It takes three P100-B1 pins.

Clean the pads first. If the computer doesn't see the Echo, swapping D+ and D− does no harm.

## Step 2: Start fastboot

1. Unplug the Echo's power.
2. Hold the **Action** button.
3. Plug the power in, and keep holding until the ring turns **green**.
4. Let go.

If the ring stays **blue**, the button worked and USB didn't. Check the pads and the cable, then try another USB port. A
USB hub between the Echo and the computer is worth trying too. That's where mine first connected.

## Step 3: Back it up

**[not ready]** The unlock tool's backup has to support this Echo first.

The backup is about 510 MB. Keep a second copy on another computer. It's made for your Echo only, so never use
somebody else's.

## Step 4: Unlock it

**[not ready]** This uses [echo-mt8167-installer](https://github.com/Devily0204/echo-mt8167-installer), which
doesn't support this Echo yet.

The unlock changes the partition table, and that's the riskiest moment. If the power goes out during it, the Echo may
not start again.

**Keep Fire OS off your Wi-Fi from now on.** An Amazon update could write over TECHO5 or take the unlock off.

**Never flash or erase a boot slot from fastboot on this Echo.** After the unlock the slots overlap other partitions
the Echo needs.

## Step 5: Install TECHO5

**[not ready] [not tested]** The installer passes its offline tests, but it hasn't installed a real Echo yet. It needs
an unlock tool that supports this Echo, and a TECHO5 release with files for it.

Do a dry run first. It checks everything and writes nothing on the Echo:

```
git clone https://github.com/HuskerMinion/techo5-dot
cd techo5-dot
python3 tools/install-pascal.py --mt8167 ~/echo-mt8167-installer --dry-run
```

If that ends well, install:

```
python3 tools/install-pascal.py --mt8167 ~/echo-mt8167-installer
```

It asks for a name and your Wi-Fi, and then for fastboot as in step 2. Before it erases anything, it shows what will
go and you type `ERASE`. Don't unplug the Echo until it says so.

At the end, unplug the Echo and plug it in again with no button held. The first start takes about half a minute.
Leave the USB wires on until you've seen TECHO5 start.

## Step 6: Add it to Home Assistant

Go to **Settings → Devices & services**. The Echo should be there under Discovered. Click **Add** and paste in the
key the installer shows.

If the Wi-Fi changes later, set it over USB:

```
python3 tools/set-wifi.py --serial <serial> --ssid "My network"
```

Music, wake words and the rest are in
[Setting it up](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md).

## What works

| Part | On my Echo |
| --- | --- |
| Speaker | Works, with Amazon's own tuning read from the Echo. Sounds fine loud too; the highest level in my log is 21 of 30. |
| 3.5 mm jack, as an output | Works. The sound moves to it when you plug in, and back when you unplug. |
| Microphones | All seven work. |
| Wake word | Works, also over music. |
| Action, volume and mute buttons | Work. |
| Wi-Fi, Bluetooth music, Home Assistant, Music Assistant | Work. |
| Light sensor | Works, and shows in Home Assistant. |
| Timers | Work, with sound. |
| 3.5 mm jack, as a line input | Works. Tested with music from another Echo on a 3.5 mm cable. Choose **Internal speaker, jack is line in** under **Audio output**. |
| Updates and Roll back from Home Assistant | Work. |
| A new version that doesn't start | **[not tested]** TECHO5 should go back to the version before by itself. |
| Going back to Fire OS | **[not tested]** |

## Updates

Updates come through Home Assistant, and only the files that changed are downloaded. On my Echo one took 17 MB of
download and about 90 seconds. The version before stays in the other slot, and **Roll back** returns to it.

TECHO5 takes about 49 MB of the 124 MB it has. An update adds 23 to 27 MB, because the two versions share most files.
If an update is refused for lack of room, do what the [2019 Dot's guide](install-crumpet.md#room-for-updates) says.

## Going back to Fire OS

**[not tested]** Fire OS hasn't started on my Echo since the unlock changed the partition table. These are written, and
pass their offline tests. Both need the USB wires and fastboot.

Start Fire OS, and keep TECHO5 in slot B:

```
python3 tools/install-pascal.py --mt8167 ~/echo-mt8167-installer --select a
```

Put slot B back as it was before TECHO5, from the copies in `backups/<serial>/`:

```
python3 tools/install-pascal.py --mt8167 ~/echo-mt8167-installer --restore
```

**Keep Fire OS off your Wi-Fi then too.**

## If something goes wrong

| What you see | What to do |
| --- | --- |
| The ring stays blue | Fastboot is waiting for USB. See step 2. |
| The computer's log says `error -71` or `error -110` | The USB signal is bad. Try a better cable, clean the pads, or go through a USB hub. |
| The ring turns green, but the computer can't talk to it | The first question to fastboot can time out. Try again without touching the Echo. |
| No sound from the headphones | Try a plain pair, without a microphone or buttons. |
| The ring spins blue and teal when you expected TECHO5 | Fire OS is starting. Unplug the Echo before it gets on your Wi-Fi. |
| TECHO5 doesn't start | Hold Action and plug in the power. Fastboot still works, so the Echo can be rescued over USB. |
