# Putting TECHO5 on an Echo Dot 3rd gen (2019)

This page is for the 2019 Echo Dot 3rd gen without a clock: model **C78MP8**, also called `crumpet`. The 2018 Dot,
D9N29T, has [its own guide](install-donut.md). The model with a clock **36EBT3**
(`doebrite`) is a different board, and the installer stops if it finds one.

**The installer has been run on seven Dots**, from Ubuntu, macOS and Windows. Most went straight from Fire OS to
TECHO5. Four Dots were first installed [by hand](#installing-by-hand), with the same steps.

**If something goes wrong, this can brick the Dot.** Use one you can live without, and don't unplug it while
anything is being written.

The Dot has two boot slots. Slot A stays Fire OS, and nothing writes it. TECHO5 goes in slot B. The installer
selects slot B as its last write, so an install cut short before that leaves a Dot that starts Fire OS. Run
it again to start over.

## What you need

- The Dot unlocked with [echo-mt8167-installer](https://github.com/Devily0204/echo-mt8167-installer), with USB
  still connected to the board's test points, and the Dot's own power adapter. If the Dot doesn't show up over
  USB, or the connection keeps dropping, put a USB 2.0 hub between it and the computer. That fixed it for two
  people.
- Get that project as `echo-mt8167-installer.zip` from its
  [Releases page](https://github.com/Devily0204/echo-mt8167-installer/releases), not with `git clone` or GitHub's
  **Code** button. Only the zip has the ready-made files that tool and ours need. It has no folder of its own, so
  unpack it into one: `unzip echo-mt8167-installer.zip -d ~/echo-mt8167-installer`.
- In that project's menu, run option **0** first and take the full backup. Then run option **2**, the bootchain
  patch. It also offers to block Amazon's updates. We'd say no: the blocker often goes in slot B, which TECHO5
  replaces, and can leave the Dot starting from slot B. If yours does, run our installer with `--select a` first.
  Either way, keep Fire OS off your Wi-Fi from then on.
- For USB, solder wires to the test points, or use our 3D-printable
  [pogo-pin USB adapter](https://makerworld.com/en/models/3908421-echo-dot-3rd-gen-2018-09-usb-pogo-pin-adapter).
  See [The pogo-pin adapter](#the-pogo-pin-adapter).
- The full backup from option 0. Keep it, because our installer copies only what it replaces.
- The folder you unlocked it with. Its first run makes `crumpet-recovery.bin` there, the rescue system our
  installer starts in the Dot's memory. Its flash tools are used too.
- Linux, macOS or Windows with Python 3, git and `adb`. On Windows, read [Windows](#windows) first.
  On Linux, run `sudo usermod -aG dialout $USER`, log in again, and stop ModemManager while you install:
  `sudo systemctl stop ModemManager`.
- pyusb. The installer looks for it in that folder's `.venv`, then in the Python it runs in. You can also
  name a Python with `--python`.
- A TECHO5 release made for this Dot too. Older ones are refused before the Dot is touched.
- 200 MB free for the copies.

### The pogo-pin adapter

It fits both the 2019 and the 2018 Dot 3, and we've used it on both. It takes three P100-J pins. With the Dot's
cover off, the Dot's own screws hold it. With the cover on, an M2x16 screw does.

From the pin nearest the screw: black (ground) on TM3, white (D−) on TM4, green (D+) on TM5.
Leave the red 5 V wire off. Keep the pins still while anything is being written.

### Windows

Two Dots have been installed from Windows 11, one of them with Python 3.12. If you already have a copy of this
repository, run `git pull` in it first. Older copies stop with "files on the Dot are not as they should be".

- Use `python` where this page says `python3`, if that's what your Python is called.
- Windows needs the WinUSB driver for the Dot in fastboot, `0BB4:0C01`. Put it on with
  [Zadig](https://zadig.akeo.ie). If you unlocked the Dot from this computer, that's already done.
- If `adb` isn't found, add `--adb` and the full path to `adb.exe`.
- If the installer keeps waiting for fastboot with the ring green, pyusb may not be finding libusb. The second
  line fixed it for one person. Run both in PowerShell, then the installer in the same window. Change the path to
  match your Python:

  ```
  python -m pip install --user libusb-package
  $env:Path = "$env:APPDATA\Python\Python312\site-packages\libusb_package;" + $env:Path
  ```

- Still waiting for fastboot? Leave the installer running and open Zadig. Choose **Options → List All Devices**,
  pick **Android**, choose **libusbK** and click **Replace Driver**. One person got seven Dots past it this way.
- The installer may not see the first start. On that Dot it didn't, and the Dot showed up in Home Assistant after
  a couple of minutes. Ctrl-C stops only the watching, and the installer then shows the Home Assistant key.

## Step 1: Do a dry run

Get the installer and try it without changing anything:

```
git clone https://github.com/HuskerMinion/techo5-dot
cd techo5-dot
python3 tools/install-crumpet.py --mt8167 ~/echo-mt8167-installer --dry-run
```

It downloads the release, starts the rescue system, checks the Dot, copies what it will replace and builds
the boot image. It writes nothing on the Dot.

When it asks for fastboot: unplug the Dot, hold the Action button, plug the power in, and let go when the ring
stays green. When it's done, unplug the Dot and plug it in again.

## Step 2: Install

```
python3 tools/install-crumpet.py --mt8167 ~/echo-mt8167-installer
```

It asks for a name, the Wi-Fi network and its passphrase. Then it asks for fastboot as in step 1. Before
erasing anything it shows what will go, and you type `ERASE`. **Don't unplug the Dot until it says so.**

At the end, unplug the Dot and plug it in again with no button held. The installer watches the first start on
the USB console, which takes a few minutes.

**Leave the USB wires or the adapter on the board until TECHO5 has started once.** Slot B is marked as one
that works, so the Dot doesn't go back to Fire OS by itself if TECHO5 doesn't start. This does, over USB:

```
python3 tools/install-crumpet.py --mt8167 ~/echo-mt8167-installer --select a
```

**Keep Fire OS off the network then.** See [the ways back](#the-ways-back).

## Step 3: Add it to Home Assistant

The installer shows the Home Assistant key and keeps it in `backups/<serial>/home-assistant.key`. In Home
Assistant, go to **Settings → Devices & services**. When it asks for the key, paste it in. Music, wake words
and the rest are in [Setting it up](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md).

## Options

| Option | What it does |
| --- | --- |
| `--wifi-from <address>` | Copies the Wi-Fi network and its key from a TECHO5 device already on it. That device needs SSH switched on, with your SSH key. |
| `--name`, `--wifi`, `--wifi-passphrase-file`, `--force` | Answer its questions from a script. |
| `--no-wifi` | Writes no network. Set one later over USB with `python3 tools/set-wifi.py --serial <serial> --ssid "My network"`. |
| `--let-home-assistant-add` | Writes no key. The first Home Assistant to add the Dot sets one, within 30 minutes of its first start on the network. |
| `--ssh-key` | Allows an SSH public key. |
| `--rootfs`, `--inputs` | Install your own build instead of the release's ([building.md](building.md)). |
| `--any-packages` | Goes with `--inputs`, when the packages aren't the versions this copy of the tools lists. |
| `--select a`, `--select b` | Only chooses what starts: Fire OS or TECHO5. |
| `--restore` | Puts slot B back as it was before TECHO5, from the copies in `backups/<serial>/`. |
| `--boot-slot a` | For a Dot whose `boot_b` has a bad block: TECHO5 goes in slot A, and **Fire OS doesn't start on that Dot again**. See [A bad block in boot_b](#a-bad-block-in-boot_b). |

There is no `--for-someone-else` yet. A Dot installed that way gets its network over Bluetooth, and that
hasn't been tried on a freshly installed one of these. To give one away, use `--wifi` with the new owner's
network and `--let-home-assistant-add`.

Running the installer on a Dot that has TECHO5 installs it afresh. Its settings and Wi-Fi go. The key in
`backups/<serial>/`, if it's still there, is used again.

## What an install does

Everything runs from the rescue system, with nothing of the flash mounted at the start. It touches three
things:

1. `system_b` is emptied and gets TECHO5's store, as compressed UBIFS. Every file is read back. Fire OS runs
   from `system_a` and doesn't need `system_b`.
2. `boot_b` gets an image made from this Dot's own `boot_a`, and is read back. `boot_a` can differ between two
   Dots of this model, so never use another Dot's image.
3. `misc` selects slot B, last of all, and marks it as one that works. Only the two slots' bytes may change.
   Without the mark, every start would use up one of the slot's tries, and with none left the Dot would give up
   on slot B and start Fire OS. That's from the preloader's code, not seen on a unit.

Before writing, `boot_a`, `boot_b` and `misc` are copied to `backups/<serial>/`, and so is `system_b` if it
still has Fire OS in it. Each copy is checked against the Dot. Fire OS's `userdata` is never mounted.

At its first start TECHO5 copies the Wi-Fi driver, firmware and speaker tuning from `system_a`. Nothing of
Amazon's is in the release. The board is described in [hardware-crumpet.md](hardware-crumpet.md).

## Installing by hand

kasterby posted [every command in order](https://github.com/HuskerMinion/techo5-dot/issues/163#issuecomment-7967844946),
used on two units. JimmyLieb followed them on a fourth.

Before you write anything, run `/sbin/crumpet-bcb.sh status` in the rescue system. If slot B is active, Fire
OS runs from B. Make sure `boot_a` and `system_a` hold a full Fire OS first, because the install empties
`system_b`.

| When | What to do |
|---|---|
| `install_bootchain.py` stops and asks for `--dummy-meid` | Add `--dummy-meid`. `install_echo.py --bootchain-only` adds it for you. |
| The root filesystem is unpacked | Set the store's folders to `0755` and its small state files to `0644` before you unmount it. The rescue system makes new folders writable by everyone. |
| Flashing `boot_b` says "Refusing to overwrite active slot" | Slot B is active. Run `/sbin/crumpet-bcb.sh activate a`, then flash `boot_b` again. |
| Everything is written | Run `/sbin/crumpet-bcb.sh activate b`, then `/sbin/crumpet-bcb.sh mark-success b`. |
| The first start has no Wi-Fi | Connect to the Dot's USB console and run `wifi-set "name" "passphrase"`. |

## Updates

Updates come through Home Assistant. A release for this Dot is the Dot 3's (`arm-donut`), and says it was made
for this one too: its root filesystem has the file `etc/techo5/boards/crumpet`. TECHO5 refuses one without it
and changes nothing.

An update downloads only the files that changed, as on the
[Echo Dot 5th gen](cannoli-details.md#how-updates-work). It builds the new version in the other slot, which
gets two tries to start properly. If it doesn't, the Dot goes back to the version before.

If that way can't be used, TECHO5 tries the full download. There's rarely room for that with both slots in
use, and then nothing is changed. Where there is room, the running version is replaced at the next start, and
there's no older one to go back to.

## Room for updates

`system_b` holds 124.6 MB. TECHO5 takes about 48 MB of it, and an update was measured at about 23 MB more,
since most files are shared between the two versions. With both slots in use, about 12 MB is left to spare for
the next update.

### If an update is refused for lack of room

This happens when the Dot has its copy of Amazon's wake word engine, about 17 MB. The update check asks for
more room than it needs, so it says no and changes nothing. You can make room by removing that copy for a
moment. Two people did this on their Dots to get v1.0.115.

1. If you added Amazon wake words from another Echo, press **Save these wake words to this computer** on the
   setup page. Removing the copy removes them too.
2. In Home Assistant, pick a wake word that isn't Amazon's.
3. Over SSH, run `rm -r /store/techo5/vendor-wake`.
4. Install the update right away. Don't restart the Dot first, because it puts the copy back at every start.
5. After the update, pick **Alexa (Amazon's engine)** again. The Dot takes a new copy from its own Fire OS.

You may need to do this at the next update too.

## The ways back

| What happened | What to do |
| --- | --- |
| A new version doesn't start | Nothing. The Dot goes back to the other slot by itself. |
| Five starts in a row never became healthy | It stays in rescue: a root shell on the USB console, and SSH if a key was saved. `techo5-retry` tries again. |
| TECHO5 doesn't start at all | The loader doesn't change slots by itself. Run the installer with `--select a`, using fastboot as for the install. |
| You want Fire OS for a while | The same, then `--select b` to come back. On the unit, Fire OS started, and TECHO5 after it, with its settings as they were. |
| You want Fire OS in slot B again | Run the installer with `--restore`, using fastboot as for the install. |

`to-android` on the Dot can't switch to Fire OS. It takes the computer.

**Keep Fire OS off the network.** Amazon's updates go to the slot that isn't running, which is TECHO5's, and
one can take the unlock off too. The update blocker of echo-mt8167-installer may not be in slot A: when both
slots held the same Fire OS, the unlock patched the one that wasn't running and switched to it.

`--restore` selects slot A, writes `system_b` and `boot_b` from the copies, reads both back and puts the two
slots' bytes back in `misc`. It needs `system_b.img`, `boot_b.img` and `misc.img`, with their `.sha256` files.
It stops if a copy is missing, damaged or holds TECHO5. It also stops if slot B holds a Fire OS that isn't the
one in the copies, which may be a newer one from Amazon. It has been tried on copies of one unit's flash, not
on a unit yet.

## If something goes wrong

The installer stops when something isn't right.

| What it says | What to do |
| --- | --- |
| It has no `assets/rollback/tools.json` | That folder is the project's source. Get the zip from its [Releases page](https://github.com/Devily0204/echo-mt8167-installer/releases) and unpack it into a new folder. |
| The unlock is not on this Dot | Run that project's unlock first. An update from Amazon can take it off. |
| `boot_b` has a bad block | Nothing was written. If you don't need Fire OS on this Dot, install with `--boot-slot a` ([below](#a-bad-block-in-boot_b)). |
| `boot_a` has a bad block in its boot image, or part of the flash doesn't read | Nothing was written. Open an issue with what it said. |
| This Dot starts Fire OS from slot B | Run it with `--select a`, see that Fire OS starts from slot A, off the network, and then install. |
| `misc` doesn't say which slot starts | The same: `--select a` first. |
| The rescue does not start on this Dot, perhaps with `Handoff failed during download` or `Short exploit_transfer_1` | Nothing was written. Unplug the Dot, plug it in again and run it again. If the unlock tool says one of those two, start the Dot in fastboot again before you go on. |
| The rescue image is made for another version of its bootloader | Nothing was written. With the Dot still in fastboot, run option **2** of echo-mt8167-installer from the same folder. Answer **N** to the backup and type `no` at `Type YES to install`. Leave the Dot plugged in and run our installer again. |
| It couldn't see how the first start went | That alone isn't a failure. Look for the Dot in Home Assistant in a few minutes. |

### A bad block in boot_b

Neither the loader nor the tool that writes a boot slot goes round a bad block, so a Dot with one in `boot_b`
can't take TECHO5 in slot B. Fire OS may have started from there all the same: Amazon's loader skips it.

`--boot-slot a` puts TECHO5 in slot A instead. Run the dry run with it first:

```
python3 tools/install-crumpet.py --mt8167 ~/echo-mt8167-installer --boot-slot a --dry-run
python3 tools/install-crumpet.py --mt8167 ~/echo-mt8167-installer --boot-slot a
```

- The boot image goes in `boot_a`, made from that same `boot_a` (copied first to `backups/<serial>/boot_a.img`),
  and slot A is selected and marked as one that works. **Fire OS doesn't start on the Dot after that.**
- `system_a` stays as it is: TECHO5 takes the Wi-Fi and Bluetooth driver and firmware from it. The root
  filesystem goes in `system_b` as on any Dot. UBI goes round bad blocks there.
- `boot_b` is neither read nor written.
- Before `boot_a` is written, the installer leaves `backups/<serial>/boot-slot-a`, naming the copy of Fire OS's
  `boot_a` and its sha256. From then on an install and `--restore` both take that copy, whatever `boot_a` holds,
  so a write cut off by USB or power can be run again. Keep that folder; `--restore` removes the mark when it's done.
- Installing again needs `--boot-slot a` again. The boot image is then made from the copy of Fire OS's `boot_a`.
- `--select` has nothing to choose on such a Dot and stops. `--restore` finds TECHO5 in slot A and writes
  `system_b`, `misc` and, last, `boot_a` back from the copies, so Fire OS starts from slot A again.
- Without Fire OS to go back to, the USB wires are the only way in if TECHO5 doesn't start: leave them on until
  it has.

Tried on one unit, whose `boot_b` has a factory bad block (#194): installed, started and joined Home Assistant.
**`--restore` from slot A is untested on a unit.** It has only run in the offline tests
(`tools/test_install_crumpet.py`): the one unit it was written for no longer has its USB wires.

## Not done yet

- Tried on only one or two units: music from a phone, playing to a Bluetooth speaker, setup over Bluetooth,
  the Bluetooth proxy, AirPlay, and Spotify Connect through Music Assistant.
- On one unit, Bluetooth pairing mode stayed on after a phone connected. Hold the Action button for five seconds
  to turn it off.
- Not tested: a rollback on the unit itself. It was tried in a container.
