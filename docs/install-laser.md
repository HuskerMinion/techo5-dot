# Putting TECHO5 on an Echo 4th gen

This page is for the Echo 4th gen from 2020: model **L4S3RE**, also called `laser`. The Echo Dot 4th gen is a
different device, with [its own guide](install-brownie.md).

This is one of the harder installs, because you connect USB wires to the board. You don't need to root the
Echo first. Once the wires and the computer are ready, the installer does the work and asks you to
power-cycle the Echo.

**It runs on three units so far.** All had stock Fire OS NS65751/8888 in slot A. The first one had 8349 in
slot B. Please open an issue and tell me what worked and what didn't.

**If something goes wrong, this can brick the Echo.** Use one you can live without, and don't pull the power
or the USB cable while anything is being written.

**Keep the Echo off Wi-Fi under Fire OS until it's installed.** An update could replace the firmware this was
tested on.

Fire OS stays on the Echo. TECHO5 goes into the other boot slot and starts at every power-on. To get back to
Fire OS you need the computer and the wires again.

## What you'll need

- The Echo and its power adapter, within reach.
- A USB cable that carries data, and a way to connect it to the board (step 1).
- A computer running Linux, on the same network the Echo will join. It needs enough memory to read a
  1000 MiB system image in one go.
  It has also been installed from an Orange Pi 3 running Armbian.
- An SSH key. If you have none, `ssh-keygen -t ed25519` makes one.
- Home Assistant with the ESPHome integration. It's built in.

## Step 1: Connect USB to the board

Bring out USB from the board as [firebreak's Laser guide](https://github.com/Gamer92000/firebreak/blob/main/docs/laser.md)
says, under "Connect USB". On the first unit the wires went here:

| Pad | Wire |
| --- | --- |
| TM1 | D+ |
| TM2 | D− |
| TM6 | GND |

**Want pictures?** [USB wiring, step by step](laser-usb-step-by-step.md) shows the cable, our plug and wfa001's, and how they go in.

You can solder the wires, or print a plug and skip the soldering. There are three plugs and a dock, so pick the one
that suits the parts you have. Our own and wfa001's print cap down, without supports.

Our own plug takes pogo pins:

- [echo_4th_gen_plug.stl](../hardware/laser/echo_4th_gen_plug.stl) has the plug and a spacer that sets how far the
  pins stick out.
- [echo_4th_gen_plug.scad](../hardware/laser/echo_4th_gen_plug.scad) is the OpenSCAD source, if a size needs
  changing.

It takes three P100-J pogo pins. Lay the cap on the spacer and push the pins in until their tips touch the table.

A plug by [wfa001](https://github.com/wfa001) takes ordinary jumper wires with male Dupont ends:

- [echo_4th_gen_plug_dupont.stl](../hardware/laser/echo_4th_gen_plug_dupont.stl) is the plug.
- [echo_4th_gen_plug_dupont.scad](../hardware/laser/echo_4th_gen_plug_dupont.scad) is the OpenSCAD source. It's
  made for metal pins 6.5 mm long. Measure yours first, and change `pin_len` if they differ.

It takes three single connectors. Push them in from the cap side until they stop. The pins then stick out 4 mm.

[SergeyAP's plug](https://makerworld.com/en/models/3986347-echo-4th-gen-usb-plug-3-paperclips-no-soldering)
takes three paperclips of 0.8 mm wire and two zip ties. The print file and the steps are on MakerWorld. SergeyAP did
a full install with it.

[apnar's dock](https://www.printables.com/model/1990771) takes three P100-B1 pogo pins. The Echo stands on it, so
there's nothing to tape down. A peg in the tripod thread lines it up, and the pins sit in a keyed carrier with labels.
The print files and the steps are on Printables. apnar has done eight full installs with it.

With our plug or wfa001's, push it into the hole in the cover, with the notch in its cap on the same side as the notch
beside the hole, and tape it down. The cap is marked D+, D- and G.

Keep the wires short, under a foot (30 cm). With about 6 feet of loose wire, one Echo's slot B kept
restarting and the rescue system never appeared. Shorter wires fixed it
([#188](https://github.com/HuskerMinion/techo5-dot/issues/188)).

The board has no UART.

## Step 2: Set up your computer

Install the tools:

```
sudo apt install git python3 curl openssh-client fastboot squashfs-tools cpio libusb-1.0-0
curl -LsSf https://astral.sh/uv/install.sh | sh
. "$HOME/.local/bin/env"
```

Get the four projects, side by side in one folder, and set up firebreak:

```
git clone https://github.com/Gamer92000/firebreak
git clone https://github.com/Gamer92000/laser-os-builder
git clone https://github.com/HuskerMinion/techo5
git clone https://github.com/HuskerMinion/techo5-dot
(cd firebreak && uv sync)
```

**On Arch Linux,** change `dialout` to `uucp` in two of the lines below before you run them: the `echo` line and
the last line. Arch has no `dialout` group.

Install firebreak's udev rule, `firebreak/contrib/73-laser.rules`, as its guide says. Then add a rule for
TECHO5's own USB console. The file name has to sort before `73-seat-late.rules`:

```
sudo groupadd -f plugdev
echo 'SUBSYSTEM=="tty", ATTRS{idVendor}=="1d6b", ATTRS{idProduct}=="0104", MODE="0660", GROUP="dialout", TAG+="uaccess", ENV{ID_MM_DEVICE_IGNORE}="1"' | sudo tee /etc/udev/rules.d/72-techo5.rules
sudo udevadm control --reload-rules && sudo udevadm trigger
sudo usermod -aG plugdev,dialout "$USER"
```

Log out and back in.

Download `techo5-laser-rootfs-<version>.tar.gz` from the
[latest release](https://github.com/HuskerMinion/techo5-dot/releases/latest) into the folder that holds the
four projects. That file is TECHO5 itself.

Last, fetch the build inputs. Start in the folder that holds the four projects:

```
cd techo5-dot
python3 ../techo5/tools/fetch-inputs.py --device dot --dot . --out inputs
```

## Step 3: Do a dry run

This downloads Amazon's 8349 update and builds everything. It touches no Echo.

```
python3 tools/install-laser.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --rootfs ../techo5-laser-rootfs-<version>.tar.gz --dry-run
```

It ends with `dry run: built in` and a folder name. If it stops before that, fix what it says first.

## Step 4: Install TECHO5

Unplug every other fastboot device from the computer. Then run:

```
python3 tools/install-laser.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --rootfs ../techo5-laser-rootfs-<version>.tar.gz --wifi "My network" --ssh-key ~/.ssh/id_ed25519.pub
```

Already have a TECHO5 device on that Wi-Fi? Use `--wifi-from <its address>` instead of `--wifi`, and you don't
type the password. That device needs SSH switched on, with your SSH key.

It asks what to call the Echo in Home Assistant. Then follow it:

1. When it says to, **disconnect the Echo's power**, wait 5 seconds and press Enter.
2. When it says it's listening, **plug the power in. Don't touch any button.** Holding the action button
   starts Fire OS's own fastboot, which refuses every write. The installer now writes slot B.
   If slot B is the slot in use, or it can't tell, it asks first. The Fire OS in slot B is replaced and not
   saved. Slot A keeps the other one, which may be older. When TECHO5 is already on the Echo, just say yes. If you pipe the output
   or run it from a script, it can't ask. Add `--replace-slot-b` to say yes ahead of time.
3. When it asks, **power-cycle the Echo again**. It starts TECHO5's rescue system, and the installer checks what
   it wrote. If something went wrong on the way, it asks for the power again and writes it once more.
4. Type your Wi-Fi passphrase when asked. Only the key made from it leaves your computer.

Then it copies TECHO5 over, restarts the Echo and waits for a healthy start. This takes a few minutes, and
the lights come on before it's done.

## Step 5: Add it to Home Assistant

The installer ends with the Echo's address and the file that holds its key. The file is
`laser-work/techo5-<serial>-assistant.key`. Keep it private.

In Home Assistant, go to **Settings → Devices & services → Add integration → ESPHome**. Enter the address as
the host and `6053` as the port, then paste in the key from the file.

**The microphones start muted** if Fire OS had them muted. The mute is in hardware, so press the microphone
button to release it.

Music, wake words and the rest are in [Setting it up](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md).

## What works

The wake word, the speaker, all six microphones, the LED ring, the buttons and Wi-Fi work on the first unit.
On the second one, Assist, Music Assistant, Spotify Connect and AirPlay work too. Since dot-v1.0.117 a phone can
play to it over Bluetooth, and the 3.5 mm jack works for headphones and as a [line in](#line-in). All of that was
tried on one unit. Powered speakers on the jack haven't been tried.

The Zigbee and Thread radio works with Home Assistant, also since dot-v1.0.117. It's new and off until you turn it
on. Read [its guide](https://github.com/HuskerMinion/techo5/blob/main/docs/zigbee-thread.md) first.

Wake word direction doesn't work yet.

The [light sensor](laser-details.md#light-sensor) doesn't work on the two units checked, so they have no `Lux`
reading.

Since dot-v1.0.120 the board's temperature is a sensor, off by default. It reads warmer than the room. To get a
rough room temperature, [measure the offset and set it in Home
Assistant](https://github.com/HuskerMinion/techo5/blob/main/docs/ha-dashboard.md#estimate-the-rooms-temperature).

## Line in

You can play another device through the Echo with an AUX cable. The jack can't tell a cable from headphones, so
you say which it is:

1. Set **Audio output** to **Internal speaker, jack is line in**.
2. Plug the cable in.
3. Press play on the other device.

It plays like Bluetooth does: the music turns down while the Echo listens and answers, and the volume buttons
work. Set the loudness on the Echo, and leave the other device around the middle of its range.

The Echo lets go of the speaker after 15 seconds of silence. If you say "stop", pause the other device for
15 seconds and play it again.

To use headphones, set **Audio output** back to **Automatic** first.

## Updates with Fire OS kept (in place)

Updates come through Home Assistant. TECHO5 has room for two copies of itself, so a new version goes into the
spare one. If it doesn't start properly, the Echo goes back to the old one.

If there's no room for a second copy, the running one is replaced at the next boot instead. That's an update
"in place", and it leaves no older version to go back to. If one is interrupted, follow the Echo Dot 4th gen's
[steps for an interrupted update](dot4-details.md#when-an-update-is-interrupted). Use `techo5-laser-rootfs`
where they say `techo5-brownie-rootfs`.

An update from the setup page worked on the second unit. On the first one, with a version copied over by
hand, a good one started and was kept, and a broken one rolled back by itself.

`update-boot.py` doesn't work on this Echo. To get a newer rescue system onto it, run `install-laser.py`
again.

## Restarts

Restarting this Echo could leave it with damaged memory: dead buttons, odd errors, until the power was pulled.
Amazon's sound driver can leave the audio chip running over a restart. dot-v1.0.118 and newer stop it first. In our test
the audio chip was still writing after 35 of 35 restarts without the fix, and after 0 of 30 with it.

**If you're updating from an older version, pull the power once after the update.** The old version still does that
one restart. Wait until the Echo is back in Home Assistant, give it five minutes, then unplug it for 10 seconds.
Do the same after an install, which ends with a restart from the rescue system.

A reset by the hardware watchdog and a restart from the rescue system still happen without the fix. If the Echo acts
up after one, unplug it for 10 seconds.

## TECHO5 only

There's no TECHO5-only option on the Echo 4th gen. Fire OS stays in slot A. You don't need the space, since
updates already have a second copy to fall back to.

## Going back to Fire OS

```
python3 tools/install-laser.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder --select-a
```

Disconnect the power when it says to, press Enter, and plug the power in when it's listening. The next start
is Fire OS. Running the installer again brings TECHO5 back.

`to-fireos` on the Echo doesn't do this. It only restarts into TECHO5.

Under Fire OS, keep the Echo off Wi-Fi if you want to install TECHO5 again. If you saved a copy of this
Echo's `misc` partition earlier, [you can put it back](laser-details.md#put-your-own-misc-back).

## If something goes wrong

| What you see | What to do |
| --- | --- |
| `run with firebreak's environment` | Run `uv sync` in the `firebreak` folder. |
| `another fastboot device is attached` | Unplug it and run the installer again. |
| `the access loader was not taken` | Check the three wires and the udev rule. Then run it again, and plug the power in only after it says it's listening. |
| It stops before writing `misc` on a first install | If slot A was the slot in use, Fire OS still starts. If it was slot B, the Echo may not start. Either way, run the installer again. |
| `slot B is in use` or `may be in use`, `and nobody is at the terminal` | Run it without piping the output, or add `--replace-slot-b`. |
| The Echo doesn't start after `misc` was written | [Go back to Fire OS](#going-back-to-fire-os). That works even when the Echo won't start. |
| `slot B keeps restarting` or `did not read back as written` | The installer writes it once more by itself. If it stops after that, shorten the USB wires to under a foot, check the connections and run it again. |
| `did not get an address on Wi-Fi` | Check that your router isn't blocking the Echo. TECHO5 uses the same MAC address as Fire OS, so an old block still counts. Then run it again with `--wifi` and your network's name. |
| `did not report healthy in 5 minutes` | The Echo falls back to its rescue system by itself. Its USB console and the logs in `/data/techo5-linux/` say why. |
| It doesn't react to the wake word | Press the microphone button. It may be muted. |

Running the installer again reinstalls TECHO5. The Echo keeps its Home Assistant key unless you pass
`--key-file` with another one.

Stuck on something else? Open an issue and paste what the installer said. Leave out your Wi-Fi password, the
key and the serial.

How it works, building your own root filesystem and the hardware notes are in
[Echo 4th gen details](laser-details.md).
