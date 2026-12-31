# Putting TECHO5 on an Echo Pop 1st gen

This page is for the 2023 Echo Pop 1st gen: model **C2H4R9**, also called `churro`.

**Not every Pop can be installed. Read the next section before you buy one or open one up.**

## Which units can be installed

| Your Pop | Can TECHO5 go on it? |
| --- | --- |
| A factory 2023 Pop that Amazon hasn't updated | Yes. |
| A Pop that Fire OS has updated (6562 through 8888) | Yes, with one more option. Read [If Fire OS has updated your Pop](#if-fire-os-has-updated-your-pop) first. |
| A Pop with a Macronix flash chip | Not yet. The installer stops before it installs TECHO5. |
| A Pop that's already unlocked or rooted | There are [untested routes](churro-details.md#untested-routes), for the factory boot chain only. |

You can't tell from the outside. A Pop that has been online with Alexa may well have updated. If yours is
still on its factory software, keep it off Wi-Fi under Fire OS until TECHO5 is on it.

To find out, connect USB (step 1), set up your computer (step 2) and run the check in
[step 4](#step-4-check-your-pop). The check writes nothing to the Pop. It can't see the flash chip. The
install reads that itself. On a factory Pop it does so before it writes anything.

You don't need to unlock or root a factory Pop first. TECHO5 runs its own Linux 6.18 on it, with nothing
taken from Fire OS.

## Before you start

If something goes wrong, flashing can brick the Pop. So use one you can live without.

- Don't pull the power or the USB cable, or bump the pins, while anything is being written.
- The install erases `userdata` and `system_b`. Fire OS's data there is **not** in the backup.
- The rest of Fire OS in slot A is never written, so you can [go back](churro-details.md#going-back-to-fire-os)
  to starting it.
- It has been tried on one factory Pop, and by three people on updated ones.

## What you'll need

- The Pop and its own 12 V power adapter. The adapter powers it the whole time.
- A USB data cable, and a way to connect it to the board (step 1).
- A computer running Linux, x86_64 or arm64.
- A 2.4 GHz or 5 GHz Wi-Fi network with WPA2-PSK, which your computer can reach too.
- Home Assistant with the ESPHome integration. It's built in.

## Step 1: Connect USB to the board

Unplug the Pop. Peel back the glued rubber foot on the bottom. Under it is a row of seven gold pads.

![The seven pads on an Echo Pop, numbered, with D+, D− and GND marked](../images/churro-pads.jpg)

The pads have no labels on the board. The numbers are ours. Pad 1 is at the end by the wide part of the board,
where the sticker is (the gray box in the picture). Pad 7 is at the narrow end.

Connect these three, from an ordinary USB data cable:

| Pad | Signal | Usual wire color |
| --- | --- | --- |
| 2 | D+ | Green |
| 3 | D− | White |
| 5, or the metal-lined hole next to pad 7 | GND | Black |

Leave pads 1, 4, 6 and 7 alone. We don't know what they do.

**Leave the cable's red 5 V wire disconnected and insulated.** Wire colors aren't always right, so check with
a meter.

Thanks to [Brian Dorey's teardown](https://www.briandorey.com/post/echo-pop-smart-speaker-teardown) for D+, D−
and the GND hole. I found GND on pad 5 while testing mine, and that's the pad I used.

You have two ways to do it:

- Solder a short lead to the three pads and route it out under the edge of the foot. USB then stays within
  reach after you put the Pop back together.
- Print our [pogo-pin guide](https://makerworld.com/en/models/3844095-echo-pop-pogo-pin-guide), which holds
  spring pins on the same pads. We've printed it and tested it on our units. Leave the 5 V wire off here too,
  and keep the pins completely still while the installer runs. A pin that loses contact can stop a write
  partway.

Plug the cable straight into the computer, not through a hub. The Pop's download window is open for less than
a second at power-on.

## Step 2: Set up your computer

Install the tools. On Debian or Ubuntu:

```
sudo apt install git python3 openssh-client curl gcc-aarch64-linux-gnu libc6-dev-arm64-cross
curl -LsSf https://astral.sh/uv/install.sh | sh
. "$HOME/.local/bin/env"
```

You also need `fastboot` from Android platform-tools **34.0.x**, such as 34.0.4 or 34.0.5. On recent Ubuntu
versions, `sudo apt install fastboot` gives you one. Check with `fastboot --version`, because the installer
refuses other versions.

If you don't have an SSH key, make one with `ssh-keygen -t ed25519`.

Get the four projects, side by side in one folder:

```
git clone https://github.com/HuskerMinion/techo5-dot
git clone https://github.com/Gamer92000/firebreak
git clone https://github.com/Gamer92000/laser-os-builder
git clone https://github.com/b0bs0n/echo64
(cd firebreak && uv sync)
```

firebreak and laser-os-builder are by Gamer92000, and echo64 is by b0bs0n. `cannoli-os-builder` works in place
of `laser-os-builder`.

**On Arch Linux,** change `dialout` to `uucp` in two of the lines below before you run them: the rule that says
`GROUP="dialout"`, and the last line. Arch has no `dialout` group. If your system doesn't have one
either, do the same.

Let your user talk to the Pop over USB:

```
sudo groupadd -f plugdev
sudo tee /etc/udev/rules.d/72-churro.rules <<'EOF'
SUBSYSTEM=="usb", ATTR{idVendor}=="0e8d", ATTR{idProduct}=="2000", MODE="0660", GROUP="plugdev", TAG+="uaccess"
SUBSYSTEM=="tty", ATTRS{idVendor}=="0e8d", ATTRS{idProduct}=="2000", MODE="0660", GROUP="plugdev", TAG+="uaccess", ENV{ID_MM_DEVICE_IGNORE}="1"
SUBSYSTEM=="usb", ATTR{idVendor}=="1949", ATTR{idProduct}=="0690", MODE="0660", GROUP="plugdev", TAG+="uaccess"
SUBSYSTEM=="tty", ATTRS{idVendor}=="0525", ATTRS{idProduct}=="a4a7", MODE="0660", GROUP="dialout", TAG+="uaccess", ENV{ID_MM_DEVICE_IGNORE}="1"
EOF
sudo udevadm control --reload-rules && sudo udevadm trigger
sudo usermod -aG plugdev,dialout "$USER"
```

Now log out and back in.

Last, download three files from the
[latest release](https://github.com/HuskerMinion/techo5-dot/releases/latest) into your `techo5-dot` folder:

- `boot-churro-techo5.fit`: the kernel TECHO5 starts from.
- `boot-churro-flash.fit`: a read-only kernel that backs up and checks the Pop from memory.
- `techo5-churro-rootfs-<version>.tar.gz`: TECHO5 itself.

## Step 3: Rehearse

This checks your tools and files. It uploads nothing and writes nothing. It also downloads an Amazon update
file it takes the bootloader from.

```
cd techo5-dot
python3 tools/install-churro.py \
    --firebreak ../firebreak \
    --laser-os-builder ../laser-os-builder \
    --echo64 ../echo64 \
    --boot-fit boot-churro-techo5.fit \
    --ro-fit boot-churro-flash.fit \
    --rootfs techo5-churro-rootfs-<version>.tar.gz \
    --dry-run
```

A dry run can't tell you whether a factory-locked Pop can be installed. It only sees a Pop that's already on
`fastboot` or `adb`. Step 4 is the real check.

## Step 4: Check your Pop

Leave the Pop unplugged from power, with the USB lead in your computer. Then run:

```
python3 tools/install-churro.py \
    --firebreak ../firebreak \
    --laser-os-builder ../laser-os-builder \
    --echo64 ../echo64 \
    --ro-fit boot-churro-flash.fit \
    --wifi "My network" \
    --ssh-key ~/.ssh/id_ed25519.pub \
    --backup-only
```

Already have a TECHO5 device on that Wi-Fi? Use `--wifi-from <its address>` instead of `--wifi`, and you don't
type the password. That device needs SSH switched on, with your SSH key.

Use your own Wi-Fi name. It asks for the passphrase. When it says to, press Enter and then plug the power in,
without holding any button.

The installer loads a small loader into the Pop's memory. On a factory Pop it then starts the read-only
kernel and takes a backup. The last line tells you where you stand:

| The `result:` line says | What it means |
| --- | --- |
| `backup finished; nothing was written to flash` | Your Pop can be installed, unless it has a Macronix flash chip. Unplug it and go on. |
| `(newer boot chain), so it needs --flash-boot; nothing written` | Fire OS has updated this Pop. Go to [If Fire OS has updated your Pop](#if-fire-os-has-updated-your-pop). If you'd rather stop here, unplug it and plug it back in, and it starts Fire OS. |
| Anything else | See [If something goes wrong](#if-something-goes-wrong). |

The backup is in `backups/<serial>/`. Keep it, and keep it private.

## Step 5: Install TECHO5

Unplug the Pop's power. Then run:

```
python3 tools/install-churro.py \
    --firebreak ../firebreak \
    --laser-os-builder ../laser-os-builder \
    --echo64 ../echo64 \
    --boot-fit boot-churro-techo5.fit \
    --ro-fit boot-churro-flash.fit \
    --rootfs techo5-churro-rootfs-<version>.tar.gz \
    --wifi "My network" \
    --ssh-key ~/.ssh/id_ed25519.pub
```

It asks for your Wi-Fi passphrase and what to call the Pop in Home Assistant. Then it asks you to type
`ERASE`. Your passphrase stays on your computer. The Pop only gets the key made from it.

You'll plug the power in three times. Each time, follow the prompt.

1. It checks the backup. Nothing is written.
2. It writes slot B and reads every byte back.
3. TECHO5 starts from flash, joins your Wi-Fi, and the installer puts the system in both of its slots.

When it's done, it prints the Pop's address and where the Home Assistant key is.

Hang on to the `backups` and `churro-work` folders. The backup and the Pop's keys are in them. You need them
to go back.

### If Fire OS has updated your Pop

An updated Pop can't start the read-only kernel from memory. With `--flash-boot`, the installer writes that
kernel to slot B and starts it from there. So on these Pops, slot B is written **before** the backup is made.

That means:

- The backup doesn't have Fire OS's own slot B. It can't be put back later.
- Fire OS in slot A isn't touched, and you can start it again.
- If your Pop has a Macronix flash chip, the installer only finds out after that first write. It then stops
  and tells you how to start Fire OS again.
- Nobody has tried losing power during a write. Keep it plugged in.
- Slot B gets a copy of Amazon's newer U-Boot, not the one from your Pop's slot A.

If that's fine with you, run the command from step 5 with `--flash-boot` at the end. Run it in a normal
terminal, because it needs you at the prompts. You'll plug the power in twice instead of three times.

If it stops partway, or you want Fire OS back:

```
python3 tools/install-churro.py \
    --firebreak ../firebreak \
    --laser-os-builder ../laser-os-builder \
    --echo64 ../echo64 \
    --select-a --flash-boot
```

It asks you to type `SELECT_A`. The Pop then starts Fire OS from slot A.

rqffael worked out this route, with help from Ordexon, balbo97 and Flambeau-Phoenix. Thank you!

## Step 6: Add it to Home Assistant

In Home Assistant, go to Settings → Devices & services. Add the Pop with the ESPHome integration, using the
address the installer printed and port 6053. It may already be waiting under Discovered. The key is in
`churro-work/private/`, in a folder for your Pop, in the file `assistant.key`.

Last thing: open the Pop's ESPHome entry, click Configure, and turn on **Allow the device to perform Home
Assistant actions**.

## Updates

Updates come through Home Assistant's update card. A new release goes into the slot that isn't running. If it
doesn't come up healthy, the Pop goes back to the one before.

## How the two boot slots are laid out

Slot A is Fire OS's boot chain, and the installer leaves it alone. Slot B is TECHO5, and the Pop starts it at
every power-on.

TECHO5 keeps two copies of itself: one on `userdata`, about 183 MiB, and one on `system_b`, about 125 MiB. An
update has to fit in the one that isn't running. If Home Assistant says it doesn't, leave things as they are
and open an issue with the message.

The full list of partitions is in [the details](churro-details.md#what-is-written-and-where).

### Updating in place

The Pop doesn't update in place. If an update says there's no room beside the running TECHO5, open an issue
with the message.

Versions up to dot-v1.0.114 tell you to run `tools/update-boot.py` instead. Don't. That tool doesn't handle
the Pop, and it flashes nothing on one.

## If something goes wrong

| What you see | What to do |
| --- | --- |
| Nothing is caught at `0e8d:2000` | Check that D+ and D− aren't swapped, GND is good and 5 V is off. Plug straight into the computer. Check the udev rules. Leave the power unplugged for 5 full seconds before each try. |
| `fastboot must be Android platform-tools 34.0.x` | Install 34.0.x and put it first on your `PATH`. |
| `run with firebreak's virtual environment` | Run `uv sync` in the `firebreak` folder. |
| `expected exactly one fastboot device` | Unplug your other Android and Echo devices. |
| `has a passphrase` | Load your SSH key with `ssh-add`, or make one without a passphrase. |
| `did not pass MTD/UBI gate or obtain a Wi-Fi IPv4 lease` | Check the Wi-Fi name and passphrase, and that the network is WPA2-PSK. |
| `did not answer over SSH in flash rescue` | Keep USB connected, or add `--host <address>`. |
| `userdata could not be mounted in rescue` | Run it again with `--wipe-userdata`. It erases `userdata` and `system_b`. |
| `Amazon's own and locked` | This Pop can't be installed. Nothing was written. |
| `TECHO5's RAM loader is still running` | It's left over from an earlier try. Unplug the power, wait 5 seconds and leave it unplugged. Run the installer again, and plug the power in when it asks. |
| `Macronix flash chip` | Not supported yet. The message says whether anything was written, and how to start Fire OS again if it was. Please say so on an issue. |
| The Pop sits in fastboot after the install | TECHO5's kernel didn't start. See [Going back and repairs](churro-details.md#if-techo5-doesnt-start). |
| Home Assistant can't find the Pop after an update | Since dot-v1.0.117 each Pop has its own Wi-Fi MAC address, so your router may give it a new IP address after that update. Look the new address up in your router. In Home Assistant, open the Pop's ESPHome entry, choose **Reconfigure** and type it in. If you reserved an address for the Pop in your router, reserve it again for the new MAC address. |
| You were installing from a rooted Fire OS and it stopped | **Leave the Pop powered. Don't restart it.** Follow [this](churro-details.md#if-path-b-stops). |

Stuck on something else? Open an issue. Post only the `== unit state` block, the `chosen:` line and the line
starting `result:`. Don't post `error:` lines or the whole log, since they can hold details about your
computer.

Everything else is in [Echo Pop details](churro-details.md).
