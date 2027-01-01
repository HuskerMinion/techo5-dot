# Putting TECHO5 on an Echo 2nd gen

This page is for the 2017 Echo: model **XC56PY**, also called `radar`. It isn't an Echo Dot. It takes the
Dot's release and installer.

This one is harder than the Dot. It has no USB socket, so you open the case and solder three
wires, or print a dock (step 1). It has been tested on one unit so far.

One warning first. Unlocking uses a bootloader exploit, and it can brick the Echo. Opening it and soldering
can damage it too. Use one you can live without, and don't pull the power or the USB cable while anything is
being written.

## What you'll need

- The Echo and its own power adapter. The Echo runs from it the whole time.
- A USB cable you can cut up, that carries data. A soldering iron.
- For the dock, a 3D printer and three P100-B1 pogo pins as well.
- A Windows, Linux or Mac computer with Python 3, git and `adb`.
  [Getting started](https://github.com/HuskerMinion/techo5/blob/main/docs/getting-started.md#set-up-your-computer-once)
  shows how to set it up. On Linux, run `sudo usermod -aG dialout $USER`, log in again, and stop
  ModemManager while you install: `sudo systemctl stop ModemManager`.
- A free XDA account, for the unlock download.
- Home Assistant with the ESPHome integration. It's built in.

On Windows, type `python` wherever this page says `python3`.

## Step 1: Wire up USB

You can solder three wires inside the case, or print a dock and leave the case closed.

### Solder the wires

1. Unplug the Echo, then open the case. [LibreEcho](https://github.com/aslater3/LibreEcho)'s disassembly guide shows how.
2. Find the USB pads on the amplifier board: **TP15** is D+, **TP14** is D− and **TP13** is GND.
3. Solder a short wire from your USB cable to each of the three.

**Leave the cable's red 5 V wire off.** The Echo is powered by its own supply.

Soldered wires are steady, and they can come off afterwards. A three-pin pogo dock we tried dropped out once TWRP
started.

### Or print a dock

[apnar's dock](https://www.printables.com/model/1990774) holds three P100-B1 pogo pins on the USB contacts
under the Echo. You only take off the base's outer cover, as
[LibreEcho's guide](https://github.com/aslater3/LibreEcho#install) describes, and stand the Echo in it. apnar has
unlocked about nine Echos with it and flashed them through TWRP, one of them with a full TECHO5 install.

- The pins sit in a keyed carrier that goes in one way, with holes only for the three contacts you need. **Don't add
  pins for the others.** LibreEcho reports 15 V on one of them.
- Leave the red 5 V wire off here too.
- **Before you connect a computer**, check with a meter that the dock's ground pin reaches the outside of the Echo's
  power jack, and that no pin reaches the jack's center.
- Don't move the Echo while anything is being written.

## Step 2: Unlock it

The unlock isn't my work. It's [amonet-radar](https://github.com/R0rt1z2/amonet/tree/mt8163-radar) v1.0.0 by
R0rt1z2. Download the ZIP from
[the XDA thread](https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-2nd-gen-2017-radar.4801290/)
and follow it.

1. Hold the **Action** button while you plug in the power. The ring turns blue, then white.
2. Run `fastbrick.ps1` on Windows, or `fastbrick.sh`, until it prints `Exploit most likely successful!`.
3. If the ring stays green for minutes, unplug the power. Plug it in again while holding **+**, to get TWRP.

TWRP shows a white ring. Check that your computer sees the Echo:

```
adb devices
```

It should be listed as `recovery`.

Holding volume down at power-on gives amonet's fastboot, with a rainbow ring.

## Step 3: Make sure it's on Fire OS 6

TECHO5 needs Fire OS 6 in both slots. If your Echo already has it, go to
[step 4](#step-4-install-techo5). The dry run in step 4 checks only the slot in use.

### Coming from Fire OS 5

An Echo still on Fire OS 5 (we've seen 5.4.2.5) needs a Fire OS 6 update first. Get an Echo 2nd gen Fire OS
6 update file named `update-kindle-radar_puffin-…`.

The one used in [techo5-dot#92](https://github.com/HuskerMinion/techo5-dot/issues/92) was Fire OS 6575.1,
NS65751 build 8888, from [FTVDB](https://ftvdb.com/echo/firmware/com.amazon.radar.android.os/). Thanks
@PhagoZ.

From amonet's TWRP, with `<build>` replaced by your file's name. On Windows, use PowerShell and not Command
Prompt:

```
adb shell twrp wipe cache
adb shell twrp wipe data
adb push update-kindle-radar_puffin-<build>.bin /sdcard/update.zip
adb shell twrp install /sdcard/update.zip
adb shell 's=$(bcbtool get_active); case $s in a) bcbtool set_active b;; b) bcbtool set_active a;; esac'
adb reboot recovery
adb shell twrp install /sdcard/update.zip
```

The fifth command switches to the other slot, so the second install fills it. After `adb reboot recovery`,
wait for TWRP before the last command.

## Step 4: Install TECHO5

A full eMMC backup from TWRP is worth taking first. It's about 3.9 GB and takes about 30 minutes over
soldered wires. The installer itself backs up every partition that boots the Echo.

Get the installer and do a dry run:

```
git clone https://github.com/HuskerMinion/techo5-dot
cd techo5-dot
python3 tools/install-dot.py --dry-run
```

The dry run writes nothing to the Echo. It checks it, backs it up, downloads the release and builds the boot
image. It may ask the same questions the real run does.

Look at the line under `device` near the top. It should name `radar` and a Fire OS 6 version. The installer
only checks for Fire OS 6, not which build.

Then install. Name your Wi-Fi network:

```
python3 tools/install-dot.py --wifi "<network name>"
```

It asks for the password, and for what to call the Echo in Home Assistant. Add `--ssh-key <file.pub>` if you
want to log in over SSH later.

Keep the wires connected until it finishes. The first start can take several minutes. At the end it says the
Echo is running TECHO5 Linux, healthy, and it prints the Home Assistant key.

**Keep the `backups/<serial>/` folder.** It's your way back, and it holds the key. Keep it private.

On Windows, if TECHO5's USB console (`18d1:4ee7`) shows up under Google's ADB driver, pick **USB Serial
Device** for it in Device Manager.

Releases from dot-v1.0.19 on include a Bluetooth kernel for the Echo 2nd gen. Older ones keep the Echo's own
kernel, without Bluetooth.

## Step 5: Add it to Home Assistant

1. Go to Settings → Devices & services. The Echo should show up under Discovered.
2. Click **Add** and paste the key the installer printed. It's also in
   `backups/<serial>/home-assistant.key`.
3. Open its ESPHome entry, click **Configure**, and turn on **Allow the device to perform Home Assistant
   actions**.
4. Pick a wake word on its Assist satellite.

Now say the wake word and ask it something. The rest is in
[Setting it up](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md).

Once it works, you can close the case. I'd wait a few days: the wires are your way to the USB console if it
ever won't start.

Giving it away? Add `--for-someone-else` to the install, and leave out `--wifi` and `--ssh-key`. See
[Giving it to someone else](dot-details.md#giving-it-to-someone-else). Decide
this before you install. A device that already runs TECHO5 has to
[go back to TWRP](dot-details.md#going-back-to-twrp-or-fire-os) first.

## Updates

Updates come through Home Assistant's update card. They install into the spare slot, and the Echo goes back
on its own if the new one doesn't start properly. They don't change the boot image. To do that, see
[Updating the boot image](dot-details.md#updating-the-boot-image).

There's also an optional Linux 6.1 kernel for this Echo. Bluetooth works on it with the kernel in releases
after dot-v1.0.119. The headphone jack isn't tested there. See [Linux 6.1 on the Echo 2nd gen](dot-details.md#linux-61-on-the-echo-2nd-gen).

## If something goes wrong

| What you see | What to do |
| --- | --- |
| `no Echo Dot is connected over adb` | Check the three wires. In TWRP, `adb devices` should say `recovery`. |
| `needs Fire OS 6 there first` | Do [Coming from Fire OS 5](#coming-from-fire-os-5). |
| A backup copy `does not match the device` | Check the soldering and the cable, then run it again. |
| `partition reads back ..., wanted ...` | Don't unplug. Your TWRP backup is at the path it prints. Ask in the issues. |
| The installer says it `is in rescue` | On its USB console, run `techo5-retry`. See [Power cuts during boot](dot-details.md#power-cuts-during-boot). |
| It never saw the USB console | Wait a few minutes and look in Home Assistant. |
| Home Assistant doesn't find it | Add the ESPHome integration by hand: the Echo's address, port 6053 and the key. |
| It came up in Fire OS | Hold **+** as you plug it in. No reinstall needed. |
| You want TWRP or Fire OS back | See [Going back](dot-details.md#going-back-to-twrp-or-fire-os). |

Stuck on something else? Open an issue and paste what the installer said. Leave out your Wi-Fi password, the
key and the serial.

The flags and recovery are in [the details page](dot-details.md). The board is in
[hardware-radar.md](hardware-radar.md).
