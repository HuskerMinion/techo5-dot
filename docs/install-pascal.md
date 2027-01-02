# Putting TECHO5 on an Echo 3rd gen

This page is for the Echo 3rd gen from 2019: model **R9P2A5**, also called `pascal`. It's a small round tower, the same
shape as the Echo Plus 2nd gen. The model number is on the bottom. The small Echo Dot 3rd gen has its own guides: [2018](install-donut.md) and
[2019](install-crumpet.md).

This is one of the harder installs. You connect USB to three pads under the rubber foot, build the unlock tool, unlock
the Echo and then install TECHO5. You don't open the case.

**It runs on one Echo so far, mine, installed from Linux with the steps below.** I unlocked that one with my own scripts
before the unlock tool knew this Echo. The tool has since backed it up and checked its unlock, but nobody has done a
first unlock with the tool yet. Please open an issue and tell me how it went.

**If something goes wrong, this can brick the Echo.** Use one you can live without. Plug it straight into the wall, and
don't unplug it or touch the USB wires while anything is being written.

Fire OS stays on the Echo, in slot A. TECHO5 goes in slot B and starts at every power-on.

You need a TECHO5 release newer than dot-v1.0.122. Older ones have no files for this Echo, and the installer stops
before it touches anything.

## What you'll need

- The Echo and its own power adapter. The adapter powers it the whole time.
- A computer with Linux. I used Ubuntu. macOS hasn't been tried, and the unlock tool refuses this Echo on Windows.
- A good, short USB data cable. A poor one cost me more time than everything else.
- A way to hold three wires on small pads. I use a 3D-printed plug with pogo pins. [Step 2](#step-2-connect-usb) has it.
- A Wi-Fi network with a WPA2 password.
- Home Assistant with the ESPHome integration. It's built in.
- About an hour.

## What the ring is telling you

You'll watch the ring a lot, so here's what it means.

| Ring | What it means |
| --- | --- |
| Solid blue that stays | Fastboot, and the Echo is waiting for USB. |
| Green | Fastboot, and USB is connected. Let go of the Action button. |
| Spinning blue and teal | Fire OS is starting. |
| Orange after a reset, or after `--select a` | Fire OS is waiting to be set up. Leave it. |
| Pulsing orange or yellow | TECHO5 is running and hasn't been set up yet. |
| Red | The microphones are muted. |

## Step 1: Set up your computer

These are for Ubuntu and Debian. First, get what the tools need:

```
sudo apt update
sudo apt install git make bzip2 curl unzip python3 python3-venv adb gcc gcc-arm-linux-gnueabihf g++-arm-linux-gnueabihf libc6-dev-armhf-cross linux-libc-dev-armhf-cross
```

Then let your user talk to the Echo over USB:

```
sudo groupadd -f plugdev
sudo tee /etc/udev/rules.d/72-pascal.rules <<'EOR'
SUBSYSTEM=="usb", ATTR{idVendor}=="0bb4", ATTR{idProduct}=="0c01", MODE="0660", GROUP="plugdev", TAG+="uaccess"
SUBSYSTEM=="usb", ATTR{idVendor}=="18d1", ATTR{idProduct}=="d001", MODE="0660", GROUP="plugdev", TAG+="uaccess"
SUBSYSTEM=="tty", ATTRS{idVendor}=="1d6b", ATTRS{idProduct}=="0104", MODE="0660", GROUP="dialout", TAG+="uaccess", ENV{ID_MM_DEVICE_IGNORE}="1"
EOR
sudo udevadm control --reload-rules && sudo udevadm trigger
sudo usermod -aG plugdev,dialout "$USER"
```

Log out and back in.

### Build the unlock tool

The unlock tool is [echo-mt8167-installer](https://github.com/Devily0204/echo-mt8167-installer) by Devily0204. I added
this Echo to it in [pull request 54](https://github.com/Devily0204/echo-mt8167-installer/pull/54), which isn't in
one of its releases yet. So you build the tool from that pull request. It took about three minutes here:

```
cd ~
git clone https://github.com/Devily0204/echo-mt8167-installer echo-mt8167-source
cd echo-mt8167-source
git fetch origin pull/54/head
git checkout FETCH_HEAD
python3 -m venv .venv
.venv/bin/pip install keystone-engine pyusb
bash recovery/build_binaries.sh build/recovery
.venv/bin/python tools/package_release.py --initramfs build/recovery/crumpet-initramfs.cpio.gz --manifest build/recovery/initramfs-manifest.json --output dist
unzip dist/echo-mt8167-installer.zip -d ~/echo-mt8167-installer
```

You use the `~/echo-mt8167-installer` folder from here on. Keep it, because TECHO5's installer needs it too.

Check that it's ready. This doesn't need the Echo:

```
cd ~/echo-mt8167-installer
./install-echo.sh --backup-only --check-only
```

It should say `Python ... and ADB are ready.`

### Get TECHO5's installer

```
cd ~
git clone https://github.com/HuskerMinion/techo5-dot
```

## Step 2: Connect USB

Unplug the power **and** the USB cable first. Do that every time you touch, move or remove a wire.

Take off the rubber foot. The pads are behind a small window in the base. Connect three wires of the USB cable:

| USB wire | Pad |
| --- | --- |
| Green (D+) | TM4 |
| White (D−) | TM5 |
| Black (ground) | TM37 |
| Red (5 V) | **Leave it off**, and insulate it |

![The Echo's board with the six USB pads enlarged: D+ is TM4 and D− is TM5 in the top row, ground is TM37 below TM4, and TM33 below TM5 stays empty](images/pascal-usb/pads.jpg)

The board photo is from the FCC teardown. The labels are mine.

**Stay off TM33.** It's right beside them, and it carries about 17 V on the Echo Plus 2nd gen. That can destroy the
Echo and your computer.

Clean the pads before you connect anything. Wire colors aren't always right, so check yours with a meter.

### The plug I use

The pads are laid out as on the Echo Plus 2nd gen, and the same 3D-printed plug fits both:

- [echo_plus_2nd_gen_screw_plug.stl](../hardware/lidar/echo_plus_2nd_gen_screw_plug.stl) is the plug.
- [echo_plus_2nd_gen_screw_plug.scad](../hardware/lidar/echo_plus_2nd_gen_screw_plug.scad) is the OpenSCAD source, if a
  size needs to change.

Print it with the engraved side down, without supports. It takes three P100-J pogo pins, marked D+, D− and GND. Let
the tips stick out about 4 mm from the flat underside of the bar. Two of the Echo's own base screws hold it, and it
only fits one way around. There's no hole over TM33.

![The base of the Echo with the rubber foot off and the plug screwed on, three pogo pins standing in it with a test clip on each](images/pascal-usb/plug.jpg)

That's mine, with the case closed and a test clip on each pin. Only one of the two screws is in.

You can also use [apnar's dock](https://www.printables.com/model/1993259), which was made on an Echo 3rd gen. The Echo
stands on it with its case on. It takes three P100-B1 pins. Soldered wires should work too.

## Step 3: Make Fire OS forget your Wi-Fi

Plug the Echo in and let Fire OS start. Hold the **Action** button for 25 seconds, until the ring turns orange. That
resets the Echo to how it came from the factory. Let it start once more, then unplug it. **Don't set it up again.**

From now on, keep Fire OS off your Wi-Fi. An Amazon update could write over TECHO5 or take the unlock off.

## Step 4: Start fastboot

You'll do this each time a tool asks for fastboot, so try it once now:

1. Unplug the Echo's power.
2. Plug the USB cable into the computer.
3. Hold the **Action** button, the one with the dot.
4. Plug the power in, and keep holding until the ring turns **green**.
5. Let go.

If the ring stays **blue**, the button worked and USB didn't. Check the pads and the cable. Then try another USB port,
or a USB hub between the Echo and the computer. Mine first connected through a hub.

## Step 5: Back it up

This reads the whole Echo and writes nothing to it:

```
cd ~/echo-mt8167-installer
./install-echo.sh --backup-only --full-speed-usb
```

1. At `Select backup type`, press Enter for the full backup.
2. At `New backup directory on the PC`, press Enter.
3. When it asks for fastboot, start it as in step 4. Then press Enter.
4. Wait for `Full partition backup completed`. It shows where the backup is. The Echo turns itself off.

The first run needs the internet, because it downloads a few files and builds the rescue system.

The backup is about 510 MB. Put a second copy on another computer. It holds your Echo's keys, so keep it private, and
never use somebody else's.

`--full-speed-usb` is the slower, steadier USB speed. Mine didn't work without it.

If it says `RAM recovery does not yet support this device/LK build`, stop here. The tool knows one version of this
Echo's loader, `6f7225e-20230407_015438`. Mine had it with Fire OS build 8888, the newest at the time. An Echo with an
older Fire OS has to take Amazon's update first. Then do steps 3 to 5 again.

Before you go on, open `device-report.txt` in the backup folder and find these two lines:

- `lk_a == lk_b:` has to say `True`. If it says `False`, stop here and don't unlock. The Echo has two different loaders,
  and TECHO5's installer refuses that. An Amazon update changes only one slot, so this can happen after one. I don't
  have a tested way around it yet.
- `active_slot:` says which slot Fire OS starts from. If it's `b`, step 7 will stop. See
  [If something goes wrong](#if-something-goes-wrong).

## Step 6: Unlock it

**This is the riskiest step.** It changes the Echo's partition table. If the power goes out while it's being written, the
Echo may never start again.

```
./install-echo.sh --bootchain-only --no-block-ota --full-speed-usb
```

1. Start fastboot as in step 4 when it asks, and press Enter.
2. It offers another backup. You have one, so type `N`.
3. It says what it will do. Type `YES`.
4. Wait for `Bootchain patch is installed and verified`. The Echo turns itself off. The tool says to plug it in again, but
   go on to step 7 instead.

Keep `--no-block-ota`. Without it the tool offers to block updates, and that blocker doesn't work on this Echo.

**Never flash or erase a boot slot from fastboot after this.** The bigger boot slots lie over other partitions the Echo
needs.

## Step 7: Do a dry run

This checks everything, downloads TECHO5 and builds your Echo's boot image. It writes nothing on the Echo:

```
cd ~/techo5-dot
python3 tools/install-pascal.py --mt8167 ~/echo-mt8167-installer --dry-run
```

Start fastboot as in step 4 when it says so. It finds the Echo by itself, so you don't press Enter here.

When it's done, unplug the Echo.

## Step 8: Install TECHO5

```
python3 tools/install-pascal.py --mt8167 ~/echo-mt8167-installer
```

1. Type a name, your Wi-Fi network and its password.
2. Start fastboot when it asks.
3. It shows what will be erased. Type `ERASE`. This takes a few minutes. **Don't unplug anything.**
4. When it says `Installed`, unplug the Echo and plug it in again. Don't hold a button this time.
5. It watches the first start over USB, and ends with `Done: it is running TECHO5, and healthy.` Mine took under a
   minute. TECHO5 restarts itself once to set the time zone.

Leave the USB wires on until you've seen TECHO5 start. They're the way back if it doesn't.

## Step 9: Add it to Home Assistant

1. Go to **Settings → Devices & services**. The Echo should be there under Discovered.
2. Click **Add** and paste in the key the installer showed. It's also in `backups/<serial>/home-assistant.key`.
3. Open the Echo's ESPHome entry, click **Configure**, and turn on **Allow the device to perform Home Assistant
   actions**.
4. Pick a wake word on the Echo's Assist satellite.

Now say the wake word and ask it something.

Once it all works, unplug the power and the USB cable. Then take the plug or the wires off and put the rubber foot back.

Music, wake words and the rest are in
[Setting it up](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md).

## What works

| Part | On my Echo |
| --- | --- |
| Speaker | Works, with Amazon's own tuning read from the Echo. |
| Microphones and wake word | All seven work. It hears the wake word over music too. |
| Buttons, light ring, hardware mute | Work. |
| Wi-Fi, Bluetooth music, Home Assistant, Music Assistant | Work. |
| 3.5 mm jack, as an output | Works. The sound moves to it when you plug in, and back when you unplug. |
| 3.5 mm jack, as a line in | Works. Choose **Internal speaker, jack is line in** under **Audio output**. |
| Light sensor | Works, and shows in Home Assistant. |
| Timers | Work, with sound. |
| Updates and **Roll back** from Home Assistant | Work. |
| A new version that doesn't start | Works. I gave mine a broken one. It tried it twice, which takes about 8 minutes, and then went back to the version before by itself. |

## Options

| Option | What it does |
| --- | --- |
| `--wifi-from <address>` | Copies the Wi-Fi network and its password from a TECHO5 device already on it. That device needs SSH switched on, with your SSH key. |
| `--name`, `--wifi`, `--wifi-passphrase-file`, `--force` | Answer its questions from a script. |
| `--no-wifi` | Writes no network. Set one later over USB with `python3 tools/set-wifi.py --serial <serial> --ssid "My network"`. |
| `--let-home-assistant-add` | Writes no key. The first Home Assistant to add the Echo sets one, within 30 minutes of its first start on the network. |
| `--ssh-key <file>` | Allows an SSH public key. |
| `--rootfs`, `--inputs` | Install your own build instead of the release's ([building.md](building.md)). |
| `--select a`, `--select b` | Only chooses what starts: Fire OS or TECHO5. |
| `--restore` | Puts slot B back as it was before TECHO5. |

Running the installer on an Echo that has TECHO5 installs it afresh. Its settings and Wi-Fi go. The key in
`backups/<serial>/`, if it's still there, is used again.

## Updates

Updates come through Home Assistant, and only the files that changed are downloaded. On my Echo one took 17 MB of
download and about 90 seconds. The version before stays in the other slot, and **Roll back** returns to it.

TECHO5 takes about 49 MB of the 124 MB it has. An update adds 23 to 27 MB, because the two versions share most files.
If an update is refused for lack of room, do what the [2019 Dot's guide](install-crumpet.md#if-an-update-is-refused-for-lack-of-room) says.

## Going back to Fire OS

Both ways need the USB wires and fastboot.

This starts Fire OS and keeps TECHO5 in slot B:

```
python3 tools/install-pascal.py --mt8167 ~/echo-mt8167-installer --select a
```

Use `--select b` to come back to TECHO5. I did both on mine. Fire OS came up
at its setup prompt, and TECHO5 came back after it with its settings as they were.

This puts slot B back as it was before TECHO5, from the copies in `backups/<serial>/`:

```
python3 tools/install-pascal.py --mt8167 ~/echo-mt8167-installer --restore
```

I haven't run `--restore` on a real Echo. It passes its offline tests.

**Keep Fire OS off your Wi-Fi then too.**

## If something goes wrong

| What you see | What to do |
| --- | --- |
| The ring stays blue | Fastboot is waiting for USB. See [step 4](#step-4-start-fastboot). |
| The computer's log says `error -71` or `error -110` | The USB signal is bad. Try a better cable, clean the pads, or go through a USB hub. |
| The ring turns green, but the computer can't talk to it | The first question to fastboot can time out. Try again without touching the Echo. |
| The unlock tool waits for the rescue system | Give it two minutes. Mine takes about 45 seconds to show up over USB. |
| `Pascal (Echo 3rd Gen) supports Mode 0 ... only` | Use the two commands in steps 5 and 6 as they are. The tool's menu offers things this Echo can't do. |
| `this needs a version of echo-mt8167-installer that supports the Echo 3rd gen` | `--mt8167` points at another copy of the tool. Use the folder you built in [step 1](#build-the-unlock-tool). |
| `echo-mt8167-installer's unlock is not on this Echo` | Do step 6 first. An Amazon update can take the unlock off too. |
| `has no root filesystem for arm-pascal` | That TECHO5 release has no files for this Echo. You need one newer than dot-v1.0.122. |
| `was not made for this Echo` | The file you gave with `--rootfs` is for another device. Build it with `--board pascal`. |
| `this Echo's two loaders are not the same one` | Nothing was written. I don't have a tested way around this yet. Please open an issue. |
| `this Echo starts Fire OS from slot B` | Nothing was written. Run the installer with `--select a`, and check that Fire OS starts. Keep it off your Wi-Fi. Then do step 7 again. |
| `misc does not say which slot starts` | The same: `--select a` first. |
| `has no pascal-recovery-ro.bin` | The unlock tool makes that file in step 5. Use the folder you did step 5 with. |
| `is echo-mt8167-installer's source` | You gave `echo-mt8167-source`. Use `~/echo-mt8167-installer`. Don't get the zip from the Releases page, because it doesn't support this Echo yet. |
| `No module named 'keystone'` | Run `~/echo-mt8167-installer/.venv/bin/pip install pyusb`, then run the installer again. |
| It couldn't see how the first start went | That alone isn't a failure. Look for the Echo in Home Assistant in a few minutes. |
| The ring spins blue and teal when you expected TECHO5 | Fire OS is starting. Unplug the Echo, and run the installer with `--select b`. |
| No sound from the headphones | Try a plain pair, without a microphone or buttons. |
| A restart hangs, and the Echo isn't back after two minutes | Unplug it and plug it in again. Mine did this once in 16 restarts, and I don't know why yet. |
| `the rescue did not start (try 1 of 3)` | Nothing. It tries again by itself. |
| TECHO5 doesn't start | Hold Action and plug in the power. Fastboot still works, so run the installer again, or go back to Fire OS. |

Stuck on something else? Open an issue and paste what the installer said. Leave out your Wi-Fi password, the key, the
serial number and the files in `backups`.

## What it writes

The unlock changes the partition table, so the boot slots are bigger.

The installer writes three things: `system_b` with TECHO5's files, `boot_b` with its boot image, and the record in
`misc` that says which slot starts. It copies `boot_a`, `boot_b`, `misc` and Fire OS's `system_b` to
`backups/<serial>/` first, and reads back everything it writes. Slot B is chosen last, so an install that's cut short
still starts Fire OS.

The board is described in [hardware-pascal.md](hardware-pascal.md).

## Credits

- [Devily0204](https://github.com/Devily0204/echo-mt8167-installer) made the unlock tool and its rescue system.
- [apnar](https://www.printables.com/model/1993259) made the dock.
- TECHO5 on this Echo builds on the 2019 Echo Dot 3rd gen's port by [Jer0](https://github.com/Jer0).
