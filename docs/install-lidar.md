# Putting TECHO5 on an Echo Plus 2nd gen

This page is for the Echo Plus 2nd gen from 2018: model **L9D29R**, also called `lidar`. It's a small round
tower with a temperature sensor and a Zigbee radio. The first Echo Plus and the Echo 2nd gen are different devices.

This is one of the harder installs. You have to unlock the Echo first, and you connect USB wires to its board.

**It runs on two units so far.** On mine, the installer has done all of these steps from Linux: back to Fire OS, the
backup and a new install. The second one was installed from Windows 11. macOS hasn't been tried. Please open an
issue and tell me what worked and what didn't.

**If something goes wrong, this can brick the Echo.** Use one you can live without, and don't pull the power or the
USB wires while anything is being written.

Fire OS stays on the Echo, in slot A. TECHO5 goes into slot B and starts at every power-on. TECHO5 reads its Wi-Fi
firmware and speaker tuning from Fire OS each time it starts, so Fire OS has to stay there.

## What you'll need

- An Echo Plus 2nd gen that's already unlocked with
  [davidwatters' echo-plus-2-unlock v0.2.1](https://github.com/davidwatters/echo-plus-2-unlock/releases/tag/v0.2.1),
  and the unpacked folder you unlocked it with.
- Its own power adapter. The adapter powers it the whole time.
- A USB cable that carries data, and a way to hold three wires on the board.
- A computer with Windows, macOS or Linux.
- A Wi-Fi network with a WPA2 password.
- Home Assistant with the ESPHome integration. It's built in.

## Step 1: Connect USB to the board

If your wires from the unlock are still on, go to step 2.

Unplug the power adapter **and** the USB cable first. Do that every time you touch, move or remove a wire.

The pads are in a small block next to the amplifier's flat cable.
[This drawing](https://github.com/LeagueRaINi/lidar-mainline/blob/main/docs/test-points.svg) shows which is which.

| Pad | Wire | Usual color |
| --- | --- | --- |
| TM4 | D+ | Green |
| TM5 | D− | White |
| TM37 | GND | Black |

**Stay away from TM33.** It carries about 17 V from the power adapter, and it's right next to these pads. If it
touches a USB wire, it can destroy the Echo and your computer. Check your wires for a slip before you plug the
power in.

**Leave the cable's red 5 V wire disconnected and insulated.** Wire colors aren't always right, so check with a
meter.

You can solder the wires, or print something that holds spring pins on the pads. I use
[this plug](../hardware/lidar/echo_plus_2nd_gen_screw_plug.stl), held by two of the base screws, with three P100-J
pins. Its [OpenSCAD source](../hardware/lidar/echo_plus_2nd_gen_screw_plug.scad) is there too. I haven't tried these
two:

- [LeagueRaINi's pogo-pin jig](https://github.com/LeagueRaINi/lidar-mainline/tree/main/pogo-jig). It's held on with one
  screw.
- [apnar's dock](https://www.printables.com/model/1993259). The Echo stands on it, with its case on. It takes three
  P100-B1 pins in a keyed, labeled carrier, with no hole over TM33. It was made on an Echo 3rd gen, which has the same
  pads, and hasn't been tried on an Echo Plus yet. Seat the Echo on it before you plug the power in, and lift it off
  only with the power out.

Keep the wires short, and plug the cable straight into the computer.

Fix the wires so they stay put by themselves. Don't hold them by hand: the power is on for a long time, and you need
your hands for the buttons.

## Step 2: Set up your computer

Get these, whatever your computer runs:

- [Python 3](https://www.python.org/downloads/)
- [Android platform-tools](https://developer.android.com/tools/releases/platform-tools), for `fastboot`
- [TECHO5's tools](https://github.com/HuskerMinion/techo5-dot/archive/refs/heads/main.zip). Unpack the ZIP.

The installer downloads TECHO5 itself and checks it.

**On Windows,** the Echo needs the WinUSB driver in fastboot. If `fastboot devices` lists it already, you're done.
If not, follow
[the unlock's Zadig steps](https://github.com/davidwatters/echo-plus-2-unlock/blob/main/docs/ONE_SESSION_BOOTCHAIN_INSTALL.md#windows-zadig-only-if-fastboot-isnt-detected).
Use Command Prompt or PowerShell, not Git Bash. Where this page says `python3`, type `python`.

**On Arch Linux,** change `dialout` to `uucp` in two of the lines below before you run them: the rule that says
`GROUP="dialout"`, and the last line. Arch has no `dialout` group.

**On Linux,** let your user talk to the Echo over USB:

```
sudo groupadd -f plugdev
sudo tee /etc/udev/rules.d/72-lidar.rules <<'EOR'
SUBSYSTEM=="usb", ATTR{idVendor}=="0e8d", ATTR{idProduct}=="0003", MODE="0660", GROUP="plugdev", TAG+="uaccess"
SUBSYSTEM=="usb", ATTR{idVendor}=="0bb4", ATTR{idProduct}=="0c01", MODE="0660", GROUP="plugdev", TAG+="uaccess"
SUBSYSTEM=="tty", ATTRS{idVendor}=="1d6b", ATTRS{idProduct}=="0104", MODE="0660", GROUP="dialout", TAG+="uaccess", ENV{ID_MM_DEVICE_IGNORE}="1"
EOR
sudo udevadm control --reload-rules && sudo udevadm trigger
sudo usermod -aG plugdev,dialout "$USER"
```

Log out and back in.

Is it really unlocked? With the wires on, hold the Action button while you plug the power in, until the ring is
green. Then run `fastboot getvar unlock_status`. Only `unlock_status: true` counts.

## Step 3: Save your way back

The install replaces one part of Fire OS, called `boot_a`. A copy of your own `boot_a` is the only way back, so the
installer won't write anything without one.

The unlock didn't save it, and the Echo's fastboot can't read it. So the installer reads it the way the unlock talked
to the chip, with the unlock's own tools. It only reads. This takes about 10 minutes.

Unplug the Echo's power. Open a terminal in the `techo5-dot` folder and run this, with the place of your unlock
folder:

```
python3 tools/install-lidar.py --backup-only --unlock-kit ../echo-plus-2-bootchain-v0.2.1
```

When it says it's waiting for the device:

1. Hold the Action button and plug the power in.
2. Let go when it says it found the device.
3. It asks about a short. You don't need one here, so press Enter.
4. Wait until it says `boot_a is safe`. Then unplug the power, hold the Action button and plug it back in, until the
   ring is green. The installer notes which Echo the copy is from, so it can't end up on another one.
5. When it says so, unplug the power.

Stay close for number 4. The installer waits for half an hour, then it stops. Your copy is still good if that
happens. Step 4 then asks if the copy is from this Echo. If it is, type `SAME`.

Did you use a short for the unlock? Take it off before you start, with the power and USB unplugged.

The copy is in `lidar-work/backup`. Put a second copy of the whole `lidar-work` folder somewhere safe, and keep it
private. On Windows, keep it inside your own user folder, so other accounts can't read it.

This step also checks that Fire OS runs from slot A. If it runs from slot B, the installer stops here, because the
install would erase it.

**On macOS** the unlock has no instructions, and I haven't tried this step there. Do it on Windows or Linux, then
move the `lidar-work` folder over.

**Already have a copy of your `boot_a`?** Skip this step, and add `--boot-a <your file>` in step 4. Make sure it's
from this same Echo. Slot A is then only checked in step 4, after U-Boot is written. If the installer stops there,
you have to [go back](#going-back-to-fire-os).

## Step 4: Install TECHO5

Unplug every other fastboot device from the computer. On macOS, unplug other USB serial devices too. Then run:

```
python3 tools/install-lidar.py --wifi "My network"
```

It asks what to call the Echo and for your Wi-Fi password. Before it writes, you type `INSTALL`. Then follow it:

1. When it says to, unplug the power, **hold the Action button** and plug the power back in. Hold it for about
   15 seconds, until the ring is green. The installer writes U-Boot, the program that starts TECHO5.
2. The Echo restarts and waits for the installer. If the installer says so, unplug the power and plug it back in
   while you **hold Volume Up** for about 20 seconds. You always need this if TECHO5 was on the Echo before.
3. It checks Fire OS once more and writes TECHO5. This takes a few minutes, because USB is slow on this Echo.
4. TECHO5 starts. The installer sets up Wi-Fi over USB and restarts the Echo once.

If anything interrupts it, run the same command again. It goes on from where it was. It asks for the Action button
again, because that's how it knows it's the same Echo.

Already have a TECHO5 device on that Wi-Fi? Use `--wifi-from <its address>` instead of `--wifi`, and you don't type
the password. That device needs SSH switched on, with your SSH key.

## Step 5: Add it to Home Assistant

The installer ends with the Echo's address. Its key is in `lidar-work/techo5-assistant.key`. Keep it private.

In Home Assistant, go to **Settings → Devices & services → Add integration → ESPHome**. Enter the address as the host
and `6053` as the port, then paste in the key from the file.

Now unplug the power and the USB cable. Then take the wires off and put the Echo back together.
It doesn't need USB any more.

Music, wake words and the rest are in [Setting it up](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md).

## What works

On my unit, the wake word, spoken replies, the light ring, the buttons, music, Wi-Fi, the light and temperature
sensors and Home Assistant work. Home Assistant also connects to the Zigbee radio, but no Zigbee or Thread device has
been paired with it yet.

Bluetooth audio, AirPlay, the 3.5 mm jack and the line in work too.

Amazon's own wake word engine works on a second unit: choose **Alexa (Amazon's engine)** as the wake word. TECHO5
copies it from the Fire OS on your Echo, so it needs Fire OS left in slot A.

## Updates

Updates come through Home Assistant. Slot B has room for two copies of TECHO5, so a new version goes beside the old
one, and Fire OS isn't touched. Running the installer again also puts a newer version on, but it erases your
settings. It asks first, and you have to type `ERASE`.

## Going back to Fire OS

This worked on my unit. Fire OS started and said it was ready to set up.

Connect the USB wires again, with the power unplugged, and run:

```
python3 tools/install-lidar.py --restore
```

Type `RESTORE` when it asks. Then hold the Action button while you plug the power in, as in step 4.
The installer writes your own `boot_a` back, and the Echo starts Fire OS.

Keep it off Wi-Fi under Fire OS if you want TECHO5 back later. A Fire OS update goes into slot B, and it could undo
the unlock.

What was in slot B before the install doesn't come back. That was Fire OS's spare copy, and the installer doesn't
save it.

## If something goes wrong

| What you see | What to do |
| --- | --- |
| `there is no copy of this Echo's boot_a yet` | Do step 3 first. |
| `reading over USB stopped` | Unplug the power and run step 3 again. It goes on from what it has. If it keeps stopping, shorten the wires. |
| `it holds U-Boot, not Fire OS` | This copy was made after an install. You need an older one. |
| `Fire OS runs from slot B` | This installer can't do your Echo. If it already wrote `boot_a`, [go back](#going-back-to-fire-os). |
| `has not marked slot A as started well` | Start Fire OS once and leave it on for ten minutes. If the installer already wrote `boot_a`, [go back](#going-back-to-fire-os) first. |
| `This user may not open the Echo's USB` | Add the udev rules from [step 2](#step-2-set-up-your-computer), then plug the USB cable in again. |
| `more than one fastboot device` | Unplug the others. |
| `this is not the Echo that` ... `is for` | This folder belongs to another Echo. Use that Echo's own folder with `--work`. |
| `The installer cannot tell whether the copy` | Type `SAME` only if the copy is from this Echo. If you aren't sure, stop. |
| `Writing it again ERASES its settings` | Only type `ERASE` if you want to start over. |
| `the Echo did not show up on USB in time` | Check the three wires. On Windows, check the driver too. |
| The Echo starts Fire OS after U-Boot was written | It runs from slot B. [Go back](#going-back-to-fire-os). |
| `writing system_b failed` | Run it again, and hold the Action button when it says so. |
| `did not get an address on Wi-Fi` | Check the name and password, and run it again. Leave the Echo on. It goes straight to that step. |
| Nothing starts any more | Hold the Action button while you plug the power in. That fastboot isn't touched by the install. Then run the installer again, or go back. |

Installing on more than one Echo? Give each its own folder with `--work <folder>`, so their copies don't get mixed
up.

Stuck on something else? Open an issue and paste what the installer said. Leave out your Wi-Fi password, the key and
the files in `lidar-work`.

## What it writes

The installer flashes two partitions, `boot_a` and `system_b`. U-Boot also saves its settings at the end of `misc`,
in a part Fire OS doesn't use. Nothing else is written. The unlock, the bootloader and `system_a` stay as they are.

## Credits

- [davidwatters](https://github.com/davidwatters/echo-plus-2-unlock) made the unlock. Step 3 uses its reader.
- [LeagueRaINi's lidar-mainline](https://github.com/LeagueRaINi/lidar-mainline) is where the Linux kernel, U-Boot and
  most of what's known about this board come from.
