# Putting TECHO5 on an Echo Dot 5th gen

This page is for both Echo Dot 5th gen models:

| Your Dot | Model | Also called |
| --- | --- | --- |
| Without a clock | C2N6L4 | `cannoli` |
| With a clock on the front | C4E8S3 | `cheesecake` |

They run the same TECHO5 and install the same way. A few commands differ for the one with a clock, and each step
says so. **Use the right ones.** The clock model has its own bootloader. It has been installed on far fewer Dots
too, so expect more surprises with it.

This is one of the harder installs. You connect a USB cable to the board. Take your time with
that. After that the installer does the work.

One warning first. If something goes wrong, this can brick the Dot. So use one you can live without, and
don't pull the power or the USB cable while anything is being written.

**Keep the Dot off Wi-Fi until you're done.** An update from Amazon could put a newer Fire OS on it.

## What you'll need

- The Dot and its own power adapter. The adapter powers it the whole time.
- A USB cable that carries data, and a way to connect it to the board (step 1).
- A PC running Linux, such as Ubuntu. An Ubuntu live USB works too, but keep your folders on a real drive,
  because a live USB forgets everything when it restarts. On Windows, use
  [the Windows page](install-cannoli-windows.md) if yours has no clock. Using a Mac or a Raspberry Pi?
  [Read this first](cannoli-details.md#windows-mac-and-raspberry-pi).
- Home Assistant with the ESPHome integration. It's built in.

## Step 1: Connect USB to the board

The Dot 5 has no USB port, but the board has USB pads under the rubber foot on the bottom. Unplug the Dot
before you connect anything.

You need three wires: **D+**, **D−** and **GND**.
[Firebreak's guide](https://github.com/Gamer92000/firebreak/blob/main/docs/cannoli.md#connect-usb) shows
which pad is which. **Leave the cable's 5 V wire off**, and tape over the end. It's usually the red one, but
wire colors aren't always right, so check with a meter.

You can solder the wires, or 3D print an adapter that holds spring pins on the pads:

- [Our pogo-pin guide](https://makerworld.com/en/models/3842885-echo-dot-5th-gen-pogo-pin-pin-depth-spacer)
  on MakerWorld. We've used it on our own Dots.
- [BuroShi's adapter](https://www.printables.com/model/1964766) on Printables. BuroShi has done full
  installs with it.
- [apnar's dock](https://www.printables.com/model/1990766) on Printables. Peel off the rubber foot and set the Dot
  on it. Its three P100-B1 pins sit in a keyed, labeled carrier. apnar has done a full install
  with it on a Dot 5 without a clock. It hasn't been tried on the clock model.

Three things that save a lot of trouble:

- Plug the cable straight into the computer. Hubs and docks often miss the Dot.
- Keep the D+ and D− wires twisted together, up to the last couple of inches.
- If you use an adapter, make sure nothing presses the Dot's buttons and the pins can't move.

**Optional: keep the contacts steady.** For repeated USB checks, plug the Dot's
power adapter into a smart plug. You can then switch power without disturbing
the USB leads or pogo pins. If you use a script or an agent, have it wait until
the USB listener is ready, switch on once and stop on detection. Review the
result before retrying. Never cycle power on a fixed timer or during a write.

If `dmesg` says `device not accepting address` and `error -71`, the computer sees the Dot but the data is
garbled. Shorten the untwisted part of D+ and D−, solder the cable's own wires instead of using a terminal
block, and try without a hub.

On a Raspberry Pi 3 or older, you can also slow USB down. Add `dwc_otg.speed=1` to the end of the one line in
`/boot/firmware/cmdline.txt` and restart the Pi. That got a Dot 4 going for Stoney. Take it out when you're
done, because it slows everything on the Pi's USB.

## Step 2: Set up your computer

Install the tools:

```
sudo apt install git python3 curl adb fastboot libusb-1.0-0
curl -LsSf https://astral.sh/uv/install.sh | sh
. "$HOME/.local/bin/env"
```

Get the three projects, side by side in one folder:

```
git clone https://github.com/Gamer92000/firebreak
git clone https://github.com/HuskerMinion/techo5
git clone https://github.com/HuskerMinion/techo5-dot
```

**On Arch Linux,** change `dialout` to `uucp` in two of the lines below before you run them: the `echo` line and
the last line. Arch has no `dialout` group.

Let your user talk to the Dot over USB. The first rule is for the unlock, and the second is for TECHO5's
own console:

```
sudo groupadd -f plugdev
sudo install -m 644 firebreak/contrib/73-cannoli.rules firebreak/contrib/73-cheesecake.rules /etc/udev/rules.d/
echo 'SUBSYSTEM=="tty", ATTRS{idVendor}=="1d6b", ATTRS{idProduct}=="0104", MODE="0660", GROUP="dialout", TAG+="uaccess", ENV{ID_MM_DEVICE_IGNORE}="1"' | sudo tee /etc/udev/rules.d/72-techo5.rules
sudo udevadm control --reload-rules && sudo udevadm trigger
sudo usermod -aG plugdev,dialout "$USER"
```

Now log out and back in.

Don't worry if `lsusb` doesn't show the Dot. It's only on USB for less than a second when it gets power. To check
your wiring, run `sudo dmesg -W` and plug the Dot's power in. A USB device should show up for a moment.

Last, download `techo5-cannoli-rootfs-<version>.tar.gz` from the
[latest release](https://github.com/HuskerMinion/techo5-dot/releases/latest) into the folder that holds the
three projects. That's TECHO5 itself.

## Step 3: Unlock it

The unlock isn't my work. It's [firebreak](https://github.com/Gamer92000/firebreak), by Gamer92000 and
others.

```
cd firebreak
uv run firebreak unlock --device cannoli
```

If yours has a clock, run this instead. **Don't run the first one on it:**

```
uv run firebreak unlock --device cheesecake
```

Follow what it says. It has you unplug the Dot's power and plug it back in a few times. The USB cable stays
connected. It asks before it writes anything.

If your Dot has no clock and an older Fire OS, it asks to upgrade it to build 8349. **That's one-way.** The old version
can't come back.

When it's done, the Dot starts Fire OS as before, but now it's rooted. Check that your computer sees it:

```
adb devices
```

You should see one line that ends in `device`. The text before it is your Dot's serial. Store it once in this
terminal — the rest of this page uses `$DOT_SERIAL`, so after this the commands work as written:

```
export DOT_SERIAL=$(adb get-serialno)
echo "$DOT_SERIAL"
```

The `echo` prints the serial back so you can check it against `adb devices`. Open a new terminal later? Run the
`export` again there.

Two devices in the list? Then `adb get-serialno` stops with an error. Type the serial in yourself:
`export DOT_SERIAL=<serial>`.

Then check which build it's on:

```
adb shell getprop ro.build.lab126.build
```

You want to see **8349** or **8888**. Don't check `ro.build.display.id` for this — it shows only the Fire OS
name, e.g. `NS6575`, not the build number. `ro.build.lab126.build` holds the number (so does
`ro.build.version.serial`). If it's 8149, 8338 or 8344, run the unlock command once more. Firebreak then
offers to put 8349 on it. Say yes, because TECHO5 needs one of those two.

With a clock, firebreak roots the build your Dot already has. If that isn't 8349 or 8888, put stock 8888 on it with
`firebreak stock`, then unlock it again.
[Firebreak's guide](https://github.com/Gamer92000/firebreak/blob/main/docs/cheesecake.md#restore-stock) has the
steps. That isn't one-way.

## Step 4: Do a dry run

This backs up the Dot, checks everything and builds the image for your Dot. It writes nothing to the Dot.

```
cd ../techo5-dot
python3 ../techo5/tools/fetch-inputs.py --device dot --dot . --out inputs
python3 tools/install-cannoli.py --serial $DOT_SERIAL --rootfs ../techo5-cannoli-rootfs-<version>.tar.gz --dry-run
```

It may ask for your Wi-Fi and a name. Look for a line that starts with `cannoli_hwfixup.ko:` and says the symbol checks
match this Dot's kernel. That's the driver for the speaker, the microphones and the light ring. It comes with the
release. If it doesn't fit your Dot, the installer stops and says so.

You may see a note that there's no Bluetooth payload. You can ignore it. Bluetooth is already in the release.
That piece is only for the [rescue system](cannoli-details.md#bluetooth-in-the-rescue-system).

## Step 5: Install TECHO5

Now do it for real:

```
python3 tools/install-cannoli.py --serial $DOT_SERIAL --rootfs ../techo5-cannoli-rootfs-<version>.tar.gz
```

It asks for your Wi-Fi and what to call the Dot in Home Assistant. Then it writes TECHO5 and checks what it
wrote.

At the end it asks you to unplug the power, hold **Volume Up**, and plug it back in. Keep holding for about
10 seconds. Then wait. It tells you when the Dot is up and healthy.

Hang on to the `backups` folder. Your Dot's backup is in there, and so is the key Home Assistant needs. Keep
it private.

## Step 6: Start TECHO5 every time

Right now the Dot still starts Fire OS unless you hold Volume Up. You'll want to turn that around, or it's
back in Fire OS after every restart and power cut.

**With a clock,** skip the test, because it doesn't work on that model yet. Go straight to the `techo5` command
below.

Without a clock, test it first. The test writes nothing. Run it twice, once without touching a button and once holding Volume
Up as you plug the power in:

```
python3 tools/cannoli-boot-default.py --serial $DOT_SERIAL probe
```

| How you plugged it in | It should say |
| --- | --- |
| No button | `would boot TECHO5` |
| Holding Volume Up | `would boot Fire OS` |

The probe writes nothing — it only previews the new logic in RAM. Until the `techo5` command below flips it,
the Dot still boots Fire OS on no button and TECHO5 on Volume Up, which is why the next step plugs in with no
button to reach Fire OS.

If either one is different, stop here and ask. If both are right, unplug the Dot, plug it back in with no
button so it starts Fire OS, and run:

```
python3 tools/cannoli-boot-default.py --serial $DOT_SERIAL techo5 --reboot
```

This is the same command for both models. It asks you to type `WRITE`. Don't pull the power while it's writing. This changes the part that starts the Dot.

From now on the Dot starts TECHO5 by itself. Fire OS is still there if you hold Volume Up.

## Step 7: Add it to Home Assistant

In Home Assistant, go to Settings → Devices & services. The Dot should be waiting under Discovered. Click
Add and paste in the key the installer printed. Missed it? It's in `backups/$DOT_SERIAL/home-assistant.key`.

Last thing: open the Dot's ESPHome entry, click Configure, and turn on **Allow the device to perform Home
Assistant actions**.

Now say "Alexa" and ask it something. The ring stays dark until it hears you, so a dark Dot is normal. Want
another wake word, like "Okay Nabu"? Pick it on the Dot's page in Home Assistant. Music and the rest are in
[Setting it up](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md).

Once it all works, you can disconnect the USB wires. If you soldered them, I'd leave them on for a while.
They're the way back in if the Dot ever won't start.

## Giving it to someone else

Add `--for-someone-else` to the install command in step 5. It won't ask for Wi-Fi or a name. The first time
TECHO5 starts, the ring breathes orange, then pulses teal after about 45 seconds. Press any button on the
Dot, then add it from Home Assistant or [improv-wifi.com](https://www.improv-wifi.com).

The installer says `address none yet` when it finishes. That's normal, since the Dot isn't on Wi-Fi yet.

## Updates with Fire OS kept

Updates come through Home Assistant's update card. The Dot only has room for one copy of TECHO5, so the new
version replaces the old one, and there's no older version to go back to.

If the card says there isn't enough room, nothing was changed. See
[Not enough room for an update](cannoli-details.md#not-enough-room-for-an-update).

Add-ons may not fit either. TECHO5 keeps 80 MB free for updates, and an add-on has to fit in what's left. My
Dot with a clock had 58 MB free, so it refused a 9 MB add-on. [TECHO5 only](cannoli-details.md#techo5-only)
makes room by removing Fire OS. It's done by hand, and nobody has tried it on the model with a clock yet.

Did you install dot-v1.0.103 or older? You need
[one step from a computer](cannoli-details.md#coming-from-dot-v10103-or-older) first.

## TECHO5 only: no Fire OS, and the slots on its volumes

You can remove Fire OS to make room for two copies of TECHO5. Then an update that goes wrong can go back to
the version before it. It's optional, it's done by hand, and there's no button to get to Fire OS afterwards.
The steps are in [TECHO5 only](cannoli-details.md#techo5-only).

## If something goes wrong

| What you see | What to do |
| --- | --- |
| The computer never sees the Dot | Check the three wires, and plug straight into the computer. On Linux, `dmesg` saying "Maybe the USB cable is bad?" means one of the contacts is poor. |
| `adb devices` says `unauthorized` | The Dot isn't rooted yet, or another computer rooted it. Run step 3 on this computer. |
| "Permission denied" on `/dev/ttyACM0` | The `72-techo5.rules` line from step 2 is missing, or you haven't logged out and back in since. Fix that and run the installer again. |
| No sound, no wake word and no light ring | The driver for them is missing. [Add it](cannoli-details.md#no-sound-wake-word-or-light-ring), no reinstall needed. |
| It doesn't react to the wake word, but the rest works | Look at **Microphone mute** in Home Assistant first. |
| It's back in Fire OS after a restart | Do step 6. |
| Home Assistant doesn't find it | Add the ESPHome integration by hand with the Dot's IP address and port 6053. |
| TECHO5 won't start | Hold Volume Up as you plug it in to get Fire OS, then run the installer again. If you skipped step 6, plug it in without a button. |
| You want Fire OS back | See [Going back](cannoli-details.md#going-back). |

Stuck on something else? Open an issue and paste what the installer said. The more of its output you include,
the quicker we can sort it out. Leave out your Wi-Fi password, the key and the serial.

How it all works, the options and the recovery steps are in [Dot 5 details](cannoli-details.md). The board
itself is in [hardware-cannoli.md](hardware-cannoli.md).
