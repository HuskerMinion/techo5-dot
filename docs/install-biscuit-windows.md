# TECHO5 on an Echo Dot 2nd gen, from Windows

For the 2016 Echo Dot, model **RS03QR**, also called `biscuit`. The model number is on the bottom. You don't have to open the case.

> **Read this first.** Unlocking wipes the Dot, voids what's left of the warranty, and can brick it for good. Use one you can live without. Never unplug it while something is being written.

This page is new, and nobody has followed it from start to finish on a real Dot yet. If something looks different from
what it says, stop and ask us.

## Know your buttons

- **Action**, the button with the dot. Hold this one to unlock.
- **Mic off.** Not used here. Holding it while you plug in is a different mode.
- **Volume Up.** Gets you back to the white light after the unlock.

## Step 1: Download everything

Make a folder called `C:\dot2`. Save all of these into it. You also need a micro-USB cable that carries data. A charge-only cable won't work.

| What | Where |
| --- | --- |
| Python 3 | [python-3.15.3-amd64.exe](https://www.python.org/ftp/python/3.15.3/python-3.15.3-amd64.exe), from [python.org](https://www.python.org/downloads/windows/). On that page it's called **Windows installer (64-bit)**. Don't use the Microsoft Store or the Python install manager. |
| Kindle Fire USB driver | [kindle_fire_usb_driver.zip](https://amzndevresources.com/firetablets/kindle_fire_usb_driver.zip), from [Amazon's developer page](https://developer.amazon.com/docs/fire-tablets/connecting-adb-to-device.html) |
| Android platform tools | [developer.android.com](https://developer.android.com/tools/releases/platform-tools), the Windows download |
| The unlock: `amonet-biscuit-v2.0.1.zip` | Attached at the bottom of the first post in the [XDA thread](https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-dot-2nd-gen-2016-biscuit.4761416/). You need a free XDA account. Don't use an older version. |
| Fire OS 6574.1, build 8142 | [This page on FTVDB](https://ftvdb.com/echo/firmware/com.amazon.biscuit.android.os/ead2ea9a9ca2fa1c708381a07c605356-13222530692-fire-os-6574-1-ns65741-8142-2026-09-09/). The file is `update-kindle-biscuit_puffin-NS65741_user_8142_0013222530692.bin` |
| TECHO5 Dot installer | [techo5-dot-main.zip](https://github.com/HuskerMinion/techo5-dot/archive/refs/heads/main.zip), from [GitHub](https://github.com/HuskerMinion/techo5-dot) |

## Step 2: Set up Windows

1. Run `python-3.15.3-amd64.exe`. Tick **Add python.exe to PATH** on its first screen, then click **Install Now**.

2. Right-click the driver ZIP and pick **Extract All**. Run `Fire_Devices ADB drivers.exe` and click through it.

3. Extract the other three ZIPs the same way, but change the destination to `C:\dot2` each time. You should end up with these folders:

   ```
   C:\dot2\amonet
   C:\dot2\platform-tools
   C:\dot2\techo5-dot-main
   ```

   If a folder landed one level deeper, move it up. If the unlock's folder has another name, rename it to `amonet`.
   It's the one with `fastbrick.bat` in it.

4. Click Start, type **PowerShell** and open it. Run these two lines:

   ```
   cd C:\dot2
   $env:Path += ";C:\dot2\platform-tools"
   ```

   Run them again any time you open a new PowerShell window.

5. Check that both tools answer with a version number:

   ```
   python --version
   adb version
   ```

   If `python` opens the Store, search Start for **Manage app execution aliases**, turn off both Python entries, and open a new PowerShell window.

6. Give the Fire OS file a short name, then check the download:

   ```
   Get-Item update-kindle-biscuit*.bin | Rename-Item -NewName fireos.bin
   Get-FileHash -Algorithm MD5 fireos.bin
   ```

   The hash must be `EAD2EA9A9CA2FA1C708381A07C605356`. If it isn't, download the file again.

## Step 3: Unlock the Dot

1. Unplug the Dot.

2. Go to the unlock's folder and start it. It waits for the Dot:

   ```
   cd C:\dot2\amonet
   .\fastbrick.bat
   ```

3. Hold the **Action** button (the dot). Keep holding it while you plug the Dot into your computer, straight in, with no hub.

4. Let go when the ring turns **green**. The window should say `Detected: BISCUIT`.

5. Type `YES` in capitals and press Enter.

6. Now wait, about a minute. The Dot restarts by itself and the ring turns **white**. Once it's white, press a key in the window to finish.

> **Don't touch it after you type YES.** You get 10 seconds to change your mind. After that, unplugging the Dot or closing the window can brick it.

A white ring means the Dot is in TWRP, a small recovery system. Everything from here happens in TWRP.

**Green ring, but the window doesn't find the Dot?** That's the driver. See the table at the end.

## Step 4: Put Fire OS on both slots

TECHO5 borrows its Wi-Fi firmware from Fire OS. The Dot has two copies of its system, called slot a and slot b, and both need this version.

1. Go back to the main folder and check that Windows sees the Dot. It should be listed as `recovery`:

   ```
   cd C:\dot2
   adb devices
   ```

2. Install Fire OS the first time. Run these one at a time. The push takes a few minutes:

   ```
   adb shell twrp wipe cache
   adb shell twrp wipe data
   adb push fireos.bin /sdcard/update.zip
   adb shell twrp install /sdcard/update.zip
   ```

   The ring turns green if it worked, and red if it failed. Stop if it's red.

3. Ask which slot is active. It answers `a` or `b`:

   ```
   adb shell bcbtool get_active
   ```

4. Switch to the **other** one. Run only one of these:

   | It said | Run |
   | --- | --- |
   | `a` | `adb shell bcbtool set_active b` |
   | `b` | `adb shell bcbtool set_active a` |

   If it said anything else, stop and ask us.

5. Restart into TWRP and wait for the white ring:

   ```
   adb reboot recovery
   ```

6. Install Fire OS the second time:

   ```
   adb shell twrp install /sdcard/update.zip
   ```

   Wait for the green ring again. Stop if it's red.

Stay in TWRP. Don't restart into Fire OS, and don't set the Dot up in the Alexa app. The XDA thread goes on to root Fire OS with `boot-root.zip`. You can skip that, because TECHO5 installs straight from TWRP.

## Step 5: Install TECHO5

1. Go to the installer's folder and do a dry run. It checks and backs up the Dot, but installs nothing:

   ```
   cd C:\dot2\techo5-dot-main
   python tools/install-dot.py --dry-run
   ```

   It should name `biscuit` and Fire OS 6574.1. 6575.1 is fine too. It asks for your Wi-Fi name and password. The password stays hidden while you type.

2. If the dry run finished without an error, install it:

   ```
   python tools/install-dot.py
   ```

   It asks for your Wi-Fi again, and for a name for the Dot.

3. Leave the Dot plugged into the computer until the installer finishes. The first start can take several minutes.

At the end it prints an encryption key. Copy it. Home Assistant asks for it next.

Windows doesn't always see the Dot's first start. If the installer says it never saw the USB console, give the Dot a few minutes and look for it in Home Assistant.

**Keep the folder `C:\dot2\techo5-dot-main\backups`.** It's your way back, and the key is in there too. Don't share it: it has your Dot's serial number in it.

## Step 6: Add it to Home Assistant

1. Go to **Settings > Devices & services**. The Dot should be under Discovered.

2. Click **Add** and paste the key.

3. Open the Dot's ESPHome entry, click **Configure**, and turn on **Allow the device to perform Home Assistant actions**.

4. Pick a wake word. It's under **Settings > Devices & services > ESPHome**, on the Dot's own page. Then say it and ask something.

## If something goes wrong

| What you see | What to do |
| --- | --- |
| The ring won't turn green | Unplug the Dot and wait ten seconds. Hold the dot button **before** the cable goes in, and keep holding it. Plug into the computer, not a wall adapter. |
| Green ring, but the window keeps waiting | Nothing has been written yet, so you can close the window. Try another cable and USB port first. If that doesn't help, extract [Google's USB driver](https://developer.android.com/studio/run/win-usb). With the ring green, open **Device Manager** and right-click the device with the warning sign. Pick **Update driver > Browse my computer > Let me pick**, click **Have Disk**, choose `android_winusb.inf`, and pick **Android Bootloader Interface**. |
| White ring, but `adb devices` is empty | Do the same in Device Manager, but pick **Android ADB Interface**. |
| You lost the white ring | Unplug the Dot, hold **Volume Up**, and plug it back in. This only gets you TWRP until TECHO5 is installed. |
| `adb` or `python` is not recognized | Run the two lines from step 2, part 4 again. For Python, run its installer again and tick the PATH box. |
| `needs Fire OS 6 there first` | Do step 4 again. |
| A backup copy `does not match the device` | It's usually the cable or the port. Change them and run the installer again. |
| `partition reads back ..., wanted ...` | Don't unplug the Dot. Ask us first. |
| Home Assistant doesn't find the Dot | Add the ESPHome integration by hand with the Dot's IP address, port 6053 and the key. |

Stuck on something else? [Open an issue](https://github.com/HuskerMinion/techo5-dot/issues) and paste what the window said. Leave out your Wi-Fi password, the key and the serial number.

**Don't go back to Fire OS 5 or an older amonet** once the Dot is unlocked. That can brick it for good.

The unlock is amonet-biscuit by k4y0z and R0rt1z2, and their XDA thread is the final word on steps 3 and 4. The full TECHO5 guide is [install-biscuit.md](install-biscuit.md). Written December 29, 2026.
