# Putting TECHO5 on an Echo Dot 2nd gen

This page is for the 2016 Echo Dot: model **RS03QR**, also called `biscuit`. The model number is on the
bottom of the Dot, or in the Alexa app under the device's settings.

You unlock the Dot and put the right Fire OS on it by hand. After that the installer does the work. You
don't have to open the case or solder anything.

On Windows? [This page](install-biscuit-windows.md) has every download and click in order.

One warning first. Unlocking uses a bootloader exploit. It wipes the Dot, voids what's left of the
warranty, and it can brick it. So use one you can live without, and never unplug it while anything is being
written. Once it's unlocked, don't flash Fire OS 5 or an older amonet onto it to go back. That can
hard-brick it.

These steps follow [@proffalken](https://github.com/proffalken)'s
[write-up](https://gist.github.com/proffalken/377ae50146affe1886dddaaacb87926b) of installing TECHO5 Dot
from Linux, which found the exact Fire OS build that avoids SELinux boot loops.

Would you rather keep Fire OS? [EchoLocal](https://github.com/ygelfand/echolocal), the project TECHO5's
daemon is built on, runs on the unlocked Dot's Fire OS 6 with its own installer. It's the gentler path.

## What you'll need

- The Dot.
- A micro-USB cable that carries data. A charge-only cable won't work.
- A Windows, Linux or Mac computer with Python 3, git and `adb`.
  [Getting started](https://github.com/HuskerMinion/techo5/blob/main/docs/getting-started.md#set-up-your-computer-once)
  shows how to set it up. On Linux, run `sudo usermod -aG dialout $USER`, log in again, and stop
  ModemManager while you install: `sudo systemctl stop ModemManager`.
- A free XDA account, for the downloads.
- Home Assistant with the ESPHome integration. It's built in.

On Windows, type `python` wherever this page says `python3`.

Download these files:

- **`amonet-biscuit-v2.0.1.zip`**, the unlock. It's attached to the first post of the
  [XDA thread](https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-dot-2nd-gen-2016-biscuit.4761416/).
  Use this ZIP, not the bare git repository.
- **`boot-root.zip`**, attached to the same post. You only need it for step 3.
- **The Fire OS update file**, from
  [FTVDB](https://ftvdb.com/echo/firmware/com.amazon.biscuit.android.os/f1678283cc18d681740410883eee3e2c-13121734532-fire-os-6-5-7-4-ns6574-7623-2026-08-03/):
  `update-kindle-biscuit_puffin-NS6574_user_7623_0013121734532.bin`
- **On Windows, the USB driver**:
  [kindle_fire_usb_driver.zip](https://amzndevresources.com/firetablets/kindle_fire_usb_driver.zip) from Amazon.
  Unzip it and run the installer inside. If the Dot isn't found with it, use
  [Google's driver](https://developer.android.com/studio/run/win-usb).

Is your Dot already unlocked, on Fire OS 6, with root `adb`? With EchoLocal installed, for example? Go
straight to [step 6](#step-6-install-techo5). Don't wipe it first, so it keeps its name and Home Assistant
key.

## Step 1: Unlock it

The unlock isn't my work. It's [amonet-biscuit](https://github.com/R0rt1z2/amonet/tree/mt8163-biscuit) by
R0rt1z2, and the XDA thread walks you through it.

Unzip the amonet ZIP and open a terminal in that folder. Then:

1. Unplug the Dot. Run `fastbrick.bat` on Windows, or `./fastbrick.sh` on Linux and Mac. It waits for the Dot.
2. Hold the **Action** button, the one with the dot, while you plug the Dot into your computer. Don't use a wall
   adapter: the same port powers the Dot and carries USB. The light turns **green**.
3. Check the device it found, and type `YES`.

**Don't unplug the Dot or close the window after that.** You get 10 seconds to change your mind. Stopping it later
can brick the Dot.

It ends with `Exploit most likely successful!`, and the Dot restarts into TWRP with a **white** light.

On a Mac, use `amonet-biscuit-v2.0.1.zip`. The GitHub branch is older and can't unlock from a Mac.

To get back into TWRP later, unplug the cable, hold **Volume Up**, plug it back in and wait for the white
light.

Check that your computer sees it:

```
adb devices
```

The Dot should be listed as `recovery`.

## Step 2: Put Fire OS 6 on both slots

The Dot takes its Wi-Fi firmware from Fire OS's system partition, so both slots need it. With TWRP running,
and in PowerShell if you're on Windows:

```
adb shell twrp wipe cache
adb shell twrp wipe data
adb push update-kindle-biscuit_puffin-NS6574_user_7623_0013121734532.bin /sdcard/update.zip
adb shell twrp install /sdcard/update.zip
adb shell 's=$(bcbtool get_active); case $s in a) bcbtool set_active b;; b) bcbtool set_active a;; *) echo unexpected $s;; esac'
adb reboot recovery
adb shell twrp install /sdcard/update.zip
```

The fifth command switches to the other slot, so the second install fills that one. If it says `unexpected`,
stop and ask us. After `adb reboot recovery`, wait for the white light before the last command.

**If the log says "no selinux policy bundled", stop.** The file doesn't match. Get the right one.

Other Fire OS 6 builds work too: the [Windows page](install-biscuit-windows.md) uses 6574.1, the one the XDA thread
names, and a Dot that already has 6575.1 in its slots is fine as it is.

You can skip steps 3, 4 and 5. The installer also works straight from TWRP, and asks for your Wi-Fi. If you
skip them, go to [step 6](#step-6-install-techo5).

## Step 3: Root it

Still in TWRP, with the `boot-root.zip` you downloaded:

```
adb push boot-root.zip /sdcard/
adb shell twrp install /sdcard/boot-root.zip
```

## Step 4: Trust your computer

The Dot has no screen to show an "allow this computer?" question on, so put your computer's `adb` key on it
now:

```
adb push ~/.android/adbkey.pub /sdcard/adbkey.pub
adb shell "mkdir -p /data/misc/adb && cp /sdcard/adbkey.pub /data/misc/adb/adb_keys && chown 1000:2000 /data/misc/adb/adb_keys && chmod 640 /data/misc/adb/adb_keys"
adb shell restorecon -v /data/misc/adb/adb_keys
adb reboot
```

On Windows the key is `%USERPROFILE%\.android\adbkey.pub` in Command Prompt, or
`$env:USERPROFILE\.android\adbkey.pub` in PowerShell. If the file doesn't exist yet, run
`adb devices` once.

## Step 5: Check the connection

**Keep the Dot off Wi-Fi until TECHO5 is on it.** The installer asks for your network and password.

```
adb devices
adb shell id
```

The Dot should be listed as `device`, and `id` should say `uid=0`.

## Step 6: Install TECHO5

Get the installer and do a dry run first:

```
git clone https://github.com/HuskerMinion/techo5-dot
cd techo5-dot
python3 tools/install-dot.py --dry-run
```

The dry run writes nothing to the Dot. It checks the Dot, backs it up, downloads the release and builds the
Dot's boot image. It may ask you the same questions the real run does.

Look at the line under `device` near the top. It names `biscuit` and the Fire OS version it found. The
installer only checks for Fire OS 6, so make sure that's the build you meant.

Then install:

```
python3 tools/install-dot.py
```

It finds the Dot on its own, and asks which one if several are plugged in. It asks what to call the Dot in
Home Assistant, unless it already has a name. Keep it plugged into the computer until it finishes. The
first start can take several minutes.

At the end you should see that the Dot is running TECHO5 Linux, healthy, and that Home Assistant's port
answers. It also prints the encryption key.

**Keep the `backups/<serial>/` folder.** It's your way back to TWRP, and it holds the key. Keep it private:
it has your Dot's serial and calibration data.

## Step 7: Add it to Home Assistant

1. Go to Settings → Devices & services. The Dot should show up under Discovered.
2. Click **Add** and paste the key the installer printed. It's also in
   `backups/<serial>/home-assistant.key`.
3. Open the Dot's ESPHome entry, click **Configure**, and turn on **Allow the device to perform Home
   Assistant actions**.
4. Pick a wake word on the Dot's Assist satellite.

Now say the wake word and ask it something. Music, wake words and the rest are in
[Setting it up](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md).

Giving the Dot away? Use `python3 tools/install-dot.py --for-someone-else`. See
[Giving it to someone else](dot-details.md#giving-it-to-someone-else). Decide
this before you install. A device that already runs TECHO5 has to
[go back to TWRP](dot-details.md#going-back-to-twrp-or-fire-os) first.

## Updates

Updates come through Home Assistant's update card. They install into the spare slot, and the Dot goes back
on its own if the new one doesn't start properly. They don't change the boot image. To do that, see
[Updating the boot image](dot-details.md#updating-the-boot-image).

## If something goes wrong

| What you see | What to do |
| --- | --- |
| `no Echo Dot is connected over adb` | Try another cable, plugged straight into the computer. In TWRP, `adb devices` should say `recovery`. |
| `adb is not root` | Do step 3, or boot TWRP. |
| `needs Fire OS 6 there first` | Do step 2. |
| A backup copy `does not match the device` | It's usually the cable or port. Use another cable, no hub or dock, and run it again. |
| `partition reads back ..., wanted ...` | Don't unplug. Your TWRP backup is at the path it prints. Ask in the issues. |
| The installer says the Dot `is in rescue` | On its USB console, run `techo5-retry`. See [Power cuts during boot](dot-details.md#power-cuts-during-boot). |
| It never saw the USB console | Wait a few minutes and look in Home Assistant. On Linux, check `dialout` and ModemManager. |
| Home Assistant doesn't find it | Add the ESPHome integration by hand: the Dot's address, port 6053 and the key. |
| It wakes but nothing is spoken | See [this](https://github.com/HuskerMinion/techo5/blob/main/docs/getting-started.md#if-it-listens-but-does-not-answer-out-loud). |
| It came up in Fire OS | Hold **+** as you plug it in. No reinstall needed. |
| You want TWRP or Fire OS back | See [Going back](dot-details.md#going-back-to-twrp-or-fire-os). |

Stuck on something else? Open an issue and paste what the installer said. Leave out your Wi-Fi password, the
key and the serial.

The flags, recovery and boot image updates are in [the details page](dot-details.md). The board is in
[hardware.md](hardware.md).
