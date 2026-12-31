# TECHO5 on an Echo Dot 5th gen, from Windows

For the 2022 Echo Dot without a clock, model **C2N6L4**, also called `cannoli`. **Don't use this page for the one
with a clock** (C4E8S3). It has its own bootloader and different commands, so follow the
[main guide](install-cannoli.md) for that one.

Thanks to [Wadim-dev](https://github.com/Wadim-dev), who worked these steps out on two Dots and wrote them up. They
built two pieces in WSL back then. Those come with the release now, so everything here runs in Windows itself. Nobody
has followed this shorter version from start to finish yet, so if something looks different, stop and ask us.

> **Read this first.** This can brick the Dot, so use one you can live without. Never pull the power or the USB cable
> while something is being written. Keep the Dot off Wi-Fi until you're done, or Amazon could update it.

## What you'll need

- The Dot and its own power adapter. The adapter powers it the whole time.
- A Windows 11 PC. On 25H2, on anything older than 23H2, or on ARM, read
  [firebreak's Windows notes](https://github.com/Gamer92000/firebreak/blob/main/docs/troubleshooting.md#windows)
  first. One of the drivers is reported broken on 25H2, and ARM won't work.
- A USB cable that carries data, and a way to connect it to the board.
- A Torx T8 screwdriver, if you open the Dot to solder.
- Home Assistant with the ESPHome integration. It's built in.

## Step 1: Connect USB to the board

Unplug the Dot. Take off the rubber foot on the bottom. The pads are a square of nine, under it.

Hold the board so **FLEX SIDE** is at the top:

| Wire | Pad |
| --- | --- |
| **GND** | The center one |
| **D−** | Right below GND |
| **D+** | The corner, just left of D− |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/cannoli-usb/pads-dark.svg">
  <img src="images/cannoli-usb/pads-light.svg" width="560" alt="The board with FLEX SIDE at the top. The nine USB pads sit between the two large screw holes. GND is the center pad, D− is right below it, and D+ is the corner pad left of D−. The 5 V wire stays unconnected.">
</picture>

Drawing by Gamer92000, from [echo-dot-assist](https://github.com/Gamer92000/echo-dot-assist) (MIT).

**Leave the cable's 5 V wire off**, and tape over the end. Plug the cable straight into the PC, not into a hub.

You can solder the wires or use an adapter with spring pins. The [main guide](install-cannoli.md#step-1-connect-usb-to-the-board)
has links to both, and what to do when the connection is poor.

## Step 2: Install the tools and drivers

Click Start, type **PowerShell**, right-click it and pick **Run as administrator**. Use an administrator window for
every step on this page.

Install the programs:

```powershell
winget install Git.Git
winget install Python.Python.3.13
winget install Google.PlatformTools
winget install astral-sh.uv
```

Then the drivers. Paste the whole block:

```powershell
cd $env:TEMP
$c = "https://catalog.s.download.windowsupdate.com/d/msdownload/update/driver/drvs/2016/10/"
curl.exe -fo fastboot.cab "${c}20940218_0ae8695c01fb84d1fdea5c9a04baf336ec5b1ba7.cab"
$g = "https://github.com"
curl.exe -fLo UsbDk.msi "$g/daynix/UsbDk/releases/download/v1.00-22/UsbDk_1.0.22_x64.msi"
curl.exe -fLo libusb.7z "$g/libusb/libusb/releases/download/v1.0.30/libusb-1.0.30.7z"
curl.exe -fLo usb_driver.zip "https://dl.google.com/android/repository/latest_usb_driver_windows.zip"
mkdir -Force fastboot
expand -F:* fastboot.cab fastboot
pnputil /add-driver fastboot\tplink_winusb.inf /install
tar -xf usb_driver.zip
pnputil /add-driver usb_driver\android_winusb.inf /install
$d = "$env:LOCALAPPDATA\Programs\libusb"
mkdir -Force $d
tar -xf libusb.7z -C $d VS2022/MS64/dll/libusb-1.0.dll
$p = [Environment]::GetEnvironmentVariable("Path", "User")
[Environment]::SetEnvironmentVariable("Path", "$p;$d\VS2022\MS64\dll", "User")
Start-Process msiexec -Wait -ArgumentList "/i $env:TEMP\UsbDk.msi /qn"
mkdir -Force $env:USERPROFILE\.android
Add-Content $env:USERPROFILE\.android\adb_usb.ini "0x1949"
```

Close PowerShell and open a new administrator window, so it finds everything you just installed.

## Step 3: Download the projects

```powershell
mkdir -Force C:\echo
cd C:\echo
git clone https://github.com/Gamer92000/firebreak
git clone https://github.com/HuskerMinion/techo5
git clone https://github.com/HuskerMinion/techo5-dot
```

Then TECHO5 itself, the latest release:

```powershell
$r = Invoke-RestMethod https://api.github.com/repos/HuskerMinion/techo5-dot/releases/latest
$a = $r.assets | Where-Object name -like "techo5-cannoli-rootfs-*.tar.gz"
curl.exe -fLo $a.name $a.browser_download_url
```

And the last pieces the installer needs:

```powershell
cd C:\echo\techo5-dot
python ..\techo5\tools\fetch-inputs.py --device dot --dot . --out inputs
```

## Step 4: Unlock it

The unlock isn't my work. It's [firebreak](https://github.com/Gamer92000/firebreak), by Gamer92000 and others.

```powershell
cd C:\echo\firebreak
uv run firebreak unlock --device cannoli
```

Read what it asks before you type `yes`. Each time it says to disconnect the power, unplug the Dot, press Enter, and
plug it back in. The USB cable stays connected.

On an older Fire OS it asks to upgrade the Dot to build 8349. **That's one-way.** The old version can't come back.

If it stops with `Cannoli fastboot failed`, Windows picked the wrong driver:

1. Open **Device Manager** and find **USB download gadget**.
2. Right-click it, then **Update driver** → **Browse my computer** → **Let me pick**.
3. Pick **Show All Devices** → **Google, Inc.** → **Android Bootloader Interface**.
4. Run the unlock command again.

When it's done, the Dot starts Fire OS as before, but now it's rooted. Check that Windows sees it, and which build it's
on:

```powershell
adb devices
adb shell getprop ro.build.lab126.build
```

You want one line that ends in `device`, and build **8349** or **8888**. Any other build? Run the unlock command once
more, and say yes when it offers 8349.

## Step 5: Do a dry run

This backs up the Dot and checks everything. It writes nothing to the Dot.

```powershell
cd C:\echo\techo5-dot
$serial = adb get-serialno
$f = Get-ChildItem C:\echo\techo5-cannoli-rootfs-*.tar.gz | Sort-Object LastWriteTime
$rootfs = ($f | Select-Object -Last 1).FullName
python tools\install-cannoli.py --serial $serial --rootfs $rootfs --dry-run
```

Look for a line that starts with `cannoli_hwfixup.ko:` and says the symbol checks match this Dot's kernel. If it doesn't
fit your Dot, the installer stops and says so.

Keep this window open for the next steps. In a new one, run the first four lines again.

## Step 6: Install TECHO5

```powershell
python tools\install-cannoli.py --serial $serial --rootfs $rootfs
```

It asks for your Wi-Fi and what to call the Dot in Home Assistant. Then it writes TECHO5 and checks what it wrote.

At the end it asks you to unplug the power, hold **Volume Up**, and plug it back in. Keep holding for about 10 seconds.
Then wait until it says the Dot is up and healthy.

Hang on to the `C:\echo\techo5-dot\backups` folder. Your Dot's backup is in there, and so is the key Home Assistant
needs. Keep it private.

## Step 7: Start TECHO5 every time

Right now the Dot still starts Fire OS unless you hold Volume Up. Test the button first. The test writes nothing:

```powershell
python tools\cannoli-boot-default.py --serial $serial probe
```

Run it twice:

| How you plugged it in | It should say |
| --- | --- |
| No button | `would boot TECHO5` |
| Holding Volume Up | `would boot Fire OS` |

If either one is different, stop here and ask.

If both are right, unplug the Dot and plug it back in **with no button**, so it starts Fire OS. Then run:

```powershell
python tools\cannoli-boot-default.py --serial $serial techo5 --reboot
```

It asks you to type `WRITE`. Don't pull the power while it's writing. This changes the part that starts the Dot.

From now on the Dot starts TECHO5 by itself. Fire OS is still there if you hold Volume Up.

## Step 8: Add it to Home Assistant

1. Go to **Settings** → **Devices & services**. The Dot should be waiting under **Discovered**.
2. Click **Add** and paste in the key the installer printed. Missed it? It's in
   `C:\echo\techo5-dot\backups\<serial>\home-assistant.key`.
3. Open the Dot's ESPHome entry, click **Configure**, and turn on **Allow the device to perform Home Assistant actions**.

Now say "Alexa" and ask it something. The ring stays dark until it hears you, so a dark Dot is normal. Want
another wake word, like "Okay Nabu"? Pick it on the Dot's page in Home Assistant. Music and the rest are in
[Setting it up](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md).

If you soldered the wires, I'd leave them on for a while. They're the way back in if the Dot ever won't start.

## If something goes wrong

| What you see | What to do |
| --- | --- |
| Windows never sees the Dot | It's only on USB for less than a second when it gets power. Check the three wires, and plug straight into the PC. |
| Device Manager shows it with error Code 28 | Give it a driver by hand, like in step 4, but pick **Android ADB Interface**. |
| The ring keeps turning and `adb devices` is empty | Leave the Dot as it is. Look for it in Device Manager and give it **Android ADB Interface**, then run the unlock command again. |
| `python` or `uv` isn't found | Open a new administrator PowerShell window. |

Anything else, and how to get Fire OS back, is in the [main guide](install-cannoli.md#if-something-goes-wrong) and
[Dot 5 details](cannoli-details.md).
