# Putting TECHO5 on an Echo Input

This page is for the 2018 Echo Input: model **C1125P**, also called `cupcake`. It's the Echo Dot 3rd gen's
board without a speaker.

This is one of the easier unlocks. It goes over the micro-USB socket, so there's nothing to open or solder.

It's working on **one unit** so far. Keep the installer's backups, and tell us what you find.

Know these before you start:

- There's no speaker. Sound comes from the 3.5 mm line out, or a Bluetooth speaker.
- There are no volume keys. Set the volume from Home Assistant, the setup page or a phone over Bluetooth.
- There's one light in place of the ring, and only the Action and mute buttons.

One warning first. Unlocking uses a bootloader exploit, and it can brick the Input. Use one you can live
without, and don't unplug it while anything is being written.

**Don't let it go online with the Alexa app.** It would update itself, and an update can close the hole the
unlock uses.

## What you'll need

- The Echo Input and its own power adapter.
- A micro-USB cable that carries data. If the Input drops off USB, you'll also want a powered USB hub.
- A speaker for the 3.5 mm line out, or a Bluetooth speaker.
- A computer with Python 3, git and `adb`.
  [Getting started](https://github.com/HuskerMinion/techo5/blob/main/docs/getting-started.md#set-up-your-computer-once)
  shows how to set it up. On Linux, run `sudo usermod -aG dialout $USER`, log in again, and stop
  ModemManager while you install: `sudo systemctl stop ModemManager`.
- A free XDA account, for the unlock kit.
- Home Assistant with the ESPHome integration. It's built in.

On Windows, type `python` wherever this page says `python3`.

## Step 1: Unlock it

The unlock isn't my work. It's R0rt1z2's kamakiri-cupcake kit. Do it by hand, following
[the XDA thread](https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-input-2018-cupcake.4797603/).
R0rt1z2 asks that the unlock is never run from an installer or a script.

The computer's USB port powers the Input until the install is done. That's less than its own adapter gives.
If it restarts or drops off USB, put a powered hub in between.

**Stop once TWRP is running**, with stock Fire OS still on both system slots. You don't need root in Fire OS:
the installer works from TWRP.

## Step 2: Update Fire OS to 6.5.7.5

**Do this before you install.** The build you want is Fire OS **6.5.7.5** (`NS6575/8338`). If the Input came
with something older, sideload that update in TWRP. The file is on
[FTVDB](https://ftvdb.com/echo/firmware/com.amazon.cupcake.android.os/675ff746519090e1cbd2366a92132d55-13323244164-fire-os-6-5-7-5-ns6575-8338-2026-10-14/).

On 6.5.3, the Wi-Fi firmware crashes about two minutes after start, and the Input drops off your network.

The installer won't stop you here. It only checks for Fire OS 6. Step 3 shows you how to check.

## Step 3: Install TECHO5

Get the installer and do a dry run:

```
git clone https://github.com/HuskerMinion/techo5-dot
cd techo5-dot
python3 tools/install-dot.py --dry-run
```

The dry run writes nothing to the Input. It checks it, checks where its partitions are, backs it up,
downloads the release and builds the boot image. It may ask the same questions the real run does.

**Look at the line under `device` near the top.** It should say `cupcake` and
`Fire OS 6.5.7.5 (NS6575/8338)`. If it shows an older one, go back to step 2.

Then install:

```
python3 tools/install-dot.py
```

It asks what to call the Input in Home Assistant, and for your Wi-Fi if it has none saved. To choose the
network yourself, add `--wifi "<network name>"`.

Keep it plugged into the computer until it finishes. The first start can take several minutes. At the end it
says the Input is running TECHO5 Linux, healthy, and it prints the Home Assistant key.

**Keep the `backups/<serial>/` folder.** It's your way back, and it holds the key. Keep it private: it has
your unit's serial and calibration data.

The USB console shows up as "Echo Input Linux" (`1d6b:0104`).

Then you can move it to its own power adapter.

## Step 4: Add it to Home Assistant

1. Go to Settings → Devices & services. The Input should show up under Discovered.
2. Click **Add** and paste the key the installer printed. It's also in
   `backups/<serial>/home-assistant.key`.
3. Open its ESPHome entry, click **Configure**, and turn on **Allow the device to perform Home Assistant
   actions**.
4. Pick a wake word on its Assist satellite.

Now say the wake word and ask it something. The rest is in
[Setting it up](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md).

To pair a Bluetooth phone or speaker, hold the **Action** button for 5 seconds.

Giving it away? Add `--for-someone-else` to the install command, and leave out `--wifi`. See
[Giving it to someone else](dot-details.md#giving-it-to-someone-else). Decide
this before you install. A device that already runs TECHO5 has to
[go back to TWRP](dot-details.md#going-back-to-twrp-or-fire-os) first.

## Updates

Updates come through Home Assistant's update card. They install into the spare slot, and the Input goes back
on its own if the new one doesn't start properly. On the one unit, updating this way isn't checked yet. See
also [Updating the boot image](dot-details.md#updating-the-boot-image).

## If something goes wrong

| What you see | What to do |
| --- | --- |
| `no Echo Dot is connected over adb` | Try another cable or a powered hub. In TWRP, `adb devices` should say `recovery`. |
| `has its partitions where the Linux image does not look for them` | Nothing was written. Open an issue with that line. |
| `says cupcake in its build props but device type id ...` | Nothing was written. Open an issue with the id. |
| It drops off the network after a couple of minutes | It's on an old Fire OS. [Go back to TWRP](dot-details.md#going-back-to-twrp-or-fire-os), do step 2, then install again. |
| A backup copy `does not match the device` | Use another cable, plugged straight into the computer. |
| `partition reads back ..., wanted ...` | Don't unplug. Your TWRP backup is at the path it prints. Ask in the issues. |
| The installer says it `is in rescue` | On its USB console, run `techo5-retry`. See [Power cuts during boot](dot-details.md#power-cuts-during-boot). |
| Home Assistant doesn't find it | Add the ESPHome integration by hand: the Input's address, port 6053 and the key. |
| It's still muted after giving it Wi-Fi with the mute button | Tap mute once. Only the button can unmute. |
| You want TWRP or Fire OS back | See [Going back](dot-details.md#going-back-to-twrp-or-fire-os). |

Stuck on something else? Open an issue and paste what the installer said. Leave out your Wi-Fi password, the
key and the serial.

Not checked yet on this model: the light's colors, Bluetooth pairing, a phone playing to it, the Bluetooth
proxy and Home Assistant updates.

The flags and recovery are in [the details page](dot-details.md). The board is in
[hardware-cupcake.md](hardware-cupcake.md).
