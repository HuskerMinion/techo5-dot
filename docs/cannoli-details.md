# Echo Dot 5th gen: the details

This page goes with [the install guide](install-cannoli.md). You don't need it for a normal install. It has
the other ways to do things, how updates work, and how to get out of trouble. The board is in
[hardware-cannoli.md](hardware-cannoli.md), and every build is in
[building.md](building.md#the-echo-dot-5th-gens-slot-b-image).

Commands run from your `techo5-dot` folder unless it says otherwise. `<serial>` is the Dot's serial, and
`<address>` is its IP address.

- [How it's laid out](#how-its-laid-out)
- [Which Fire OS builds work](#which-fire-os-builds-work)
- [The Dot with a clock](#the-dot-with-a-clock)
- [Windows, Mac and Raspberry Pi](#windows-mac-and-raspberry-pi)
- [What the installer does](#what-the-installer-does)
- [Which system starts](#which-system-starts)
- [How updates work](#how-updates-work)
- [Not enough room for an update](#not-enough-room-for-an-update)
- [Coming from dot-v1.0.103 or older](#coming-from-dot-v10103-or-older)
- [When an update is interrupted](#when-an-update-is-interrupted)
- [No sound, wake word or light ring](#no-sound-wake-word-or-light-ring)
- [Bluetooth in the rescue system](#bluetooth-in-the-rescue-system)
- [TECHO5 only](#techo5-only)
- [Going back](#going-back)
- [Rehearsing without a Dot](#rehearsing-without-a-dot)

## How it's laid out

The Dot 5 has two boot slots, and the normal install keeps both.

| Slot | What's in it |
| --- | --- |
| A | Fire OS, rooted by firebreak. It doesn't start Amazon's updater, and it blocks Amazon's update servers. |
| B | TECHO5. It starts with the Dot's own kernel and a small rescue system. |

TECHO5 itself lives on `userdata`, the storage it shares with Fire OS. If TECHO5 can't start, slot B stays
in the rescue system, with Wi-Fi and SSH.

After the install, slot A starts unless you hold Volume Up. That's true for restarts too: `reboot`, a
restart from Home Assistant and an update all land in Fire OS. Step 6 of the guide turns that around.

None of Amazon's software is in our downloads. The installer builds slot B on your computer, from the backup
of your own Dot.

## Which Fire OS builds work

TECHO5 runs on **NS6575/8349** (6.5.7.5) and **NS65751/8888** (6575.1). Fewer Dots have run it on 8888, and
nobody has reported on updates or [TECHO5 only](#techo5-only) there yet.

| Your Dot runs | What happens |
| --- | --- |
| 8349 or 8888 | It keeps its build if you unlock it with firebreak first, as the guide does. |
| 8149, 8338 or 8344 | Firebreak roots it on the build it has. Run the unlock again and it offers 8349, which TECHO5 needs. It isn't the one-way upgrade, since these already have 8349's low-level firmware. By firebreak's own notes, nobody has reported this second run yet. |
| Older than 8149, such as the 2022 launch build | Firebreak asks to upgrade it to 8349. **This is one-way.** It burns a fuse in the chip, and the old firmware can't come back. An update from Amazon does the same. |
| Newer than 8888 | The installer stops and writes nothing. |

[Firebreak's guide](https://github.com/Gamer92000/firebreak/blob/main/docs/cannoli.md) has the last word on
which builds it can unlock.

**Why the guide has you run firebreak yourself:** the installer can run it for you, but the version it uses
puts 8349 on the Dot whatever it had. So it stops on a stock 8888 Dot. If it can't read the build, because
adb says `unauthorized` or `offline`, it asks you to type `8349` to accept that. `--accept-8349` answers it
ahead of time. If you want to keep 8888, don't accept.

## The Dot with a clock

The Echo Dot 5th gen with clock (`cheesecake`, C4E8S3; Fire OS calls it AEOCZ) is the same board with a 5x21 dot display. It runs the same
TECHO5 download, the same root filesystem and the same updates. The installer and `update-boot.py` see which one
they have, and these parts change:

| What | On the clock model |
| --- | --- |
| Unlock | `firebreak unlock --device cheesecake`, always run by you. The installer never unlocks or upgrades this model. |
| Fire OS builds | 8349 or 8888, as above. All the builds firebreak lists share the same low-level firmware, so moving between them isn't one-way. |
| Slot B | Built from the Dot's own files, for its own board (`--board cheesecake`) |
| Which system starts | `techo5` and `fireos` only. There's no `probe`, and nobody has tried [TECHO5 only](#techo5-only) on it. |

**The display chips.** Amazon used three kinds of display chip and three kinds of light ring chip. The installer
reads which ones your Dot has from Fire OS and names them to `cannoli_hwfixup.ko`. You'll see a line like this:

```
light ring and display: lp5036@31, aw21036@34, aw21036@35, aw21036@37
```

If it can't tell, it stops with nothing written. Open an issue with the message. That's the mix on my Dot. Another
owner has the same one, and their install of dot-v1.0.120 worked: clock, ring, sound, microphones and Bluetooth.
The others come from what owners reported in
[#1053](https://github.com/HuskerMinion/techo5/issues/1053), and the names are checked only in tests.

`update-boot.py` takes the names from the image already on the Dot.

**`cannoli_hwfixup.ko`** in the release is the same file for both models. All 47 of its symbol checks pass on this
model's own 8349 and 8888 kernels. The one on my Dot is an earlier build, from Amazon's own source for the clock
model (6.5.7.1). The release's own file came up fine on that other owner's Dot, which was on 8888.

DieSchatten added this model to the installer
([#125](https://github.com/HuskerMinion/techo5-dot/pull/125)). graetzu worked out the display and the change that
makes TECHO5 start first ([techo5-cheesecake](https://github.com/graetzu/techo5-cheesecake)).

## Windows, Mac and Raspberry Pi

The unlock and install run on Windows and a Raspberry Pi too. There's nothing to compile. The release carries the
Wi-Fi program and the driver that the guide used to have you build.

**Windows:** run firebreak and the installer with Windows' own Python, not in WSL. The Dot shows up on USB
for less than a second, and WSL is too slow to catch it. The Dot without a clock has [its own Windows page](install-cannoli-windows.md). Also:

- Device Manager may show the Dot with error Code 28. Give it Google's "Android ADB Interface" driver by
  hand. You may have to do that again for TWRP, which shows up as a new device.
- You can read the serial there too. It's the last part of the instance path,
  `USB\VID_1949&PID_0660\<serial>`, when you plug the Dot in with the action button held.

**Mac:** tonygauderman unlocked and installed a Dot 5 from an Apple Silicon Mac
([#246](https://github.com/HuskerMinion/techo5-dot/issues/246)). That was before dot-v1.0.120, so they used a Linux
machine for the two builds. Those builds are gone now, but we don't have a report of an install from only a Mac yet.
After `cannoli-boot-default.py --reboot`, the script may say it timed out even though the Dot started TECHO5 fine.

**Did the Dot 5 show up on USB? (Mac)**

A snapshot such as `ioreg -p IOUSB` can miss the Dot entirely. In repeated tests the
MediaTek preloader appeared for just 623–625 ms. A short appearance still counts:
macOS saw the device, even if it's gone by the time you check.

On macOS 12 or later with the Xcode Command Line Tools, run this from the repository
root. The [listener](../tools/cannoli-usb.c) uses IOKit notifications, not polling.
It doesn't open the device or write a log.

```sh
clang tools/cannoli-usb.c -framework IOKit -framework CoreFoundation -o cannoli-usb
./cannoli-usb
```

1. Wait for `READY`. Plug in and unplug a known-good USB data device on the same
   port. Look for `ADD` and `REMOVE`. Devices already connected aren't listed.
2. With the Dot powered off, connect the USB leads. Power it on normally and
   watch for about 30 seconds. Stop with Ctrl-C.

Example (times in seconds since the listener started):

```text
+5.000s ADD MediaTek preloader (0e8d:2000)
+5.624s REMOVE MediaTek preloader (0e8d:2000)
```

- **Preloader appeared:** the USB data path worked on that attempt. This ID is
  shared by other MediaTek devices, so match the event to the Dot's power-on.
- **Only intermittent results:** with power disconnected, check the solder joints
  or reseat the Dupont connectors and check pogo-pin alignment. Change one thing
  at a time and repeat without moving the leads during the test.
- **No matching event:** try a direct port and a known-good data cable. Silence
  doesn't prove a wiring fault. **Listen to the Kernel.** Start this in a second
  terminal before power-on to catch USB errors that can occur before enumeration:

```sh
log stream --style compact --level debug --predicate 'process == "kernel" AND (senderImagePath CONTAINS[c] "USB" OR eventMessage CONTAINS[c] "XHCI")'
```

Keep raw system logs private. An exclusive-access error naming the preloader
means macOS already saw it; an error about an unrelated hub isn't evidence of a
problem with the Dot.

**Arch Linux:** there's no `dialout` group, so firebreak's `usermod` line fails as a whole and adds you to
neither group ([#136](https://github.com/HuskerMinion/techo5-dot/issues/136)). Run
`sudo usermod -aG plugdev "$USER"` and `sudo usermod -aG uucp "$USER"`.

## What the installer does

`tools/install-cannoli.py` stops at the first thing that isn't right. `--dry-run` does the checks, backups
and builds, and writes nothing to the Dot.

1. **Checks what the Dot is running.** See the table below.
2. **Checks the Fire OS build.**
3. **Unlocks it** with firebreak, if it isn't rooted yet.
4. **Backs it up** to `backups/<serial>/m0/`: every volume but `cache` and `userdata`, and the Wi-Fi and
   Bluetooth drivers. Each copy is checked against the Dot. If something changed since the last run, the new
   copy goes beside the old one, so a few runs can take several hundred MB.
5. **Builds slot B.** It takes `cannoli_hwfixup.ko` from the release's root filesystem and checks it against
   the kernel it just backed up. It stops here if the driver doesn't fit, and a real run stops if it's missing.
   `--hwfixup <file>` uses your own build, and `--no-hwfixup` leaves the driver out.
6. **Asks for your Wi-Fi and a name**, and makes the Home Assistant key. If the Dot already has them, it keeps
   them.
7. **Writes slot B**, reads it back, then copies TECHO5 onto `userdata`. If room is tight, it sends TECHO5 in
   parts. Fire OS's own files stay.
8. **Waits for the first start**, up to 15 minutes, on the Dot's USB console.

| `adb` or `fastboot` shows | The Dot is in | The installer |
| --- | --- | --- |
| `device`, not root | Stock Fire OS | Unlocks it with firebreak. On 8888 it stops. |
| `unauthorized` or `offline` | Stock Fire OS that won't accept the computer's key | Asks you to accept 8349, then unlocks it |
| `device`, root | Rooted Fire OS | Goes on |
| `recovery` | TWRP, the recovery system in slot B | Checks it, then starts Fire OS |
| `fastboot` | Fastboot, from holding the action button | Stops. It can't read the build there. |
| Nothing | No USB, or the 2022 launch firmware | Stops, and tells you to run firebreak first |

Things that look wrong but aren't:

- In TWRP the light ring keeps turning. That isn't a boot loop.
- Reading the build from TWRP takes about 3 minutes with no output.
- If firebreak suggests `uvx firebreak@latest`, ignore it. That version doesn't know the Dot 5.

If TWRP shows on USB (`18d1:d001`) but `adb devices` is empty on Linux, check that `73-cannoli.rules` is in
`/etc/udev/rules.d/`, then try `adb kill-server`. On one Dot only `adb attach usb` helped.

If the Dot still has the 2022 bootloader, the installer asks before it writes the new one. Type `BL2`, or
pass `--accept-bl2`. It needs 8349's file in `stock-8349-parts/` (`--ota-parts`).

On a reinstall, an older copy of TECHO5 may have to go to make room. It asks first, and `--drop-slot-b` says
yes ahead of time.

`--for-someone-else` clears any name, key and Wi-Fi from an earlier install. You can't combine it with
`--name`, `--wifi`, `--wifi-from`, `--wifi-passphrase-file`, `--key-file`, `--ssh-key` or `--rescue-only`. An SSH key would
be wiped at the first start anyway.

If you add an SSH key by hand on a running Dot, run `sync` before you pull the power. Otherwise you can lose
it.

## Which system starts

`tools/cannoli-boot-default.py` picks what starts when you don't hold a button:

| Command | What it does |
| --- | --- |
| `probe` | Tests the button in memory. Writes nothing. |
| `techo5` | TECHO5 by default. Volume Up starts Fire OS. |
| `fireos` | Fire OS by default. Volume Up starts TECHO5. |
| `probe-only`, `techo5-only` | The same test and change for [TECHO5 only](#techo5-only), where no button starts Fire OS |

`techo5` and `fireos` run from rooted Fire OS over USB. From TECHO5, use SSH:

```
python3 tools/cannoli-boot-default.py --serial <serial> --ssh root@<address> fireos --reboot
```

Add `--ssh-key` if your key isn't in the usual place.

**How it works.** Firebreak's bootloader in slot A checks Volume Up twice at power-on and picks the slot from
that. The tool changes two instructions in that bootloader to turn the choice around. Don't select slot B
with firebreak's `select-b` instead. Slot B's bootloader doesn't check the button, so you'd have no way back
to Fire OS from the Dot itself.

The tool only accepts bootloaders it knows. It checks the new one on the Dot, writes it, and reads it back. If
that doesn't match, it puts the old one back. Pulling the USB cable or losing Wi-Fi doesn't stop the write.
Losing power in those few seconds can leave the bootloader half written.

**What the test shows.** `cannoli-keys-1e-1e-U` means no button was seen, and `cannoli-keys-1a-1a-N` means
Volume Up was. Anything else, such as `1c`, means another button was pressed.

If TECHO5 is the default and slot B doesn't start, the Dot restarts over and over. Hold Volume Up at power-on
to get to Fire OS. If slot A's bootloader itself won't start, firebreak over the USB wires is the only way
back.

## How updates work

With Fire OS kept, there's room for only one copy of TECHO5. So the new version replaces the old one:

1. The Dot downloads the update and checks it. If there isn't enough room, it stops here with nothing
   changed.
2. It restarts. The rescue system unpacks the new version over the old one.
3. The new version gets two tries. Once it has run for 90 seconds, it's kept.

There's no older version to go back to. If the new one fails both tries, the Dot stays in the rescue system.
Fire OS isn't touched.

**Smaller downloads.** When a release has a file pack, the Dot can download only the files that changed,
about 22 MB instead of 44 MB. It builds the new version beside the running one, so this needs more room. If it
can't, it falls back to the normal update. When it does fit, the version you came from stays as a way back.
`update-boot.py --stage` may then ask you to remove that extra copy first, with `--drop-spare-slot`.

## Not enough room for an update

Nothing is changed when an update doesn't fit. The Dot stays on the version it has.

An update in place needs the size of the new version, a tenth more, and 8 MB. For dot-v1.0.114 that's about
111 MB. The room it has is the free space, plus the version it replaces, minus the download. Dots differ,
because Fire OS keeps its own files there. The update card shows both numbers.

Try these in order, and try the update again after each one:

1. **Remove Fire OS's voice prompts.** In Home Assistant, open the Dot's device page and press
   **Remove Fire OS voice prompts** under Diagnostic. Nothing is removed yet: **Update status** tells you what
   goes and what stays. If you want to go ahead, press **Yes, remove voice prompts** within 10 minutes. If not,
   do nothing, and the Dot stays as it is.

   This frees up to about 20 MB. The prompts are Fire OS's spoken messages, and TECHO5 doesn't use them. Your
   wake words and settings stay. The Dot can't put the prompts back, and neither does a restore to stock Fire OS.
   To keep a copy, turn SSH on and run this first:

   ```
   ssh root@<address> "cd /data/davs/resources && tar -czf - earconspeech_*_preinstall" > fireos-prompts.tar.gz
   ```

   To put them back later:

   ```
   ssh root@<address> "tar -C /data/davs/resources -xzf -" < fireos-prompts.tar.gz
   ```

   The buttons are only there on versions newer than dot-v1.0.114, while there are prompts to remove.

2. **Remove the old boot image.** If the message mentions `boot_b-prev.img`, run this. It frees about 12 MB,
   and the copy on your computer stays:

   ```
   python3 tools/update-boot.py --serial <serial> --address <address> --forget-previous
   ```

3. **Remove an older second copy of TECHO5.** This says if there is one:

   ```
   python3 tools/update-boot.py --serial <serial> --address <address> --stage-only --stage <rootfs.tar.gz> --dry-run
   ```

   If it finds one, add `--drop-spare-slot` and leave out `--dry-run`. That removes the old copy and stages the
   release you gave it. Restart the Dot to install it.

4. **Clear Fire OS's logs** in `/data/acedropbox`.

5. **Remove the copy of Amazon's wake word engine**, if you use **Alexa (Amazon's engine)**. That frees about
   17 MB, and the Dot copies it again from Fire OS.
   1. If you added wake words from another Echo, save them first with **Save these wake words to this
      computer** on the setup page. They're deleted with the copy.
   2. In Home Assistant, pick another wake word. The built-in Alexa is fine.
   3. Over SSH, run `rm -r /store/techo5/vendor-wake`.
   4. Update from Home Assistant.
   5. Pick **Alexa (Amazon's engine)** again.

   Updating to dot-v1.0.114 can still need this. Later updates shouldn't, because dot-v1.0.114 counts the
   room better.

**Don't delete `/data/davs` yourself.** It holds the only copy of the Dot's wake words for languages other than US
English, and you can't get them back.

Still doesn't fit? Open an issue with the message from the update card.

## Coming from dot-v1.0.103 or older

Those versions can't update in place, and the update card says "the store has no room for the new slot". You
fix it once, from a computer. After that, updates come through Home Assistant.

You need:

- The Dot running TECHO5, with its SSH switch on.
- The installer's backup, `backups/<serial>/m0/`, and the `inputs/` folder from step 4 of the guide.
- `techo5-cannoli-rootfs-<version>.tar.gz` from the release you're going to.

1. Do a dry run. It changes nothing:

   ```
   python3 tools/update-boot.py --serial <serial> --address <address> --stage ../techo5-cannoli-rootfs-<version>.tar.gz --dry-run
   ```

   It lists what's different in the new boot image, and may print a short code called a digest.

2. If the list looks right, run it for real, with the digest if there was one:

   ```
   python3 tools/update-boot.py --serial <serial> --address <address> --stage ../techo5-cannoli-rootfs-<version>.tar.gz --accept-ramdisk-changes <digest>
   ```

   **Don't unplug the Dot while it writes.** If the power goes out here, slot B may not start. Then start Fire
   OS and run the installer again.

3. Restart the Dot. It installs the new version as it starts.

4. Once it's running, free the 12 MB the old boot image takes:

   ```
   python3 tools/update-boot.py --serial <serial> --address <address> --forget-previous
   ```

If there isn't room for both, do it in two rounds. Run steps 1 and 2 without `--stage` and its file, restart,
and do step 4. Then stage the release on its own and restart again:

```
python3 tools/update-boot.py --serial <serial> --address <address> --stage-only --stage ../techo5-cannoli-rootfs-<version>.tar.gz
```

Running the installer again does the same job.

## When an update is interrupted

If the power goes out during the download, nothing happens. The old version starts as usual.

If it goes out while the new version is unpacking, plug the Dot back in. If you skipped step 6 of the guide, hold
Volume Up as you do. It starts over, up to three
times. After that it stays in the rescue system. Connect with `ssh root@<address>` and look:

```
S=/data/techo5-store/techo5
slotctl -s $S status
ls $S
```

**It says `installing`, and `inplace.tar.gz` and `inplace.pending` are there.** Try again:

```
rm $S/inplace.attempts
reboot
```

Don't run `inplace-cancel` here. It deletes the only copy of the update.

**It says `installing`, but the update is gone, or you want another version.** `<x>` is the slot that says
`installing`:

```
rm -rf $S/slots/<x>/*
slotctl -s $S inplace-cancel
mkdir -p $S/incoming
```

From your computer, copy a TECHO5 release over:

```
scp techo5-cannoli-rootfs-<version>.tar.gz root@<address>:/data/techo5-store/techo5/incoming/
```

Then back on the Dot:

```
slotctl -s $S install $S/incoming/techo5-cannoli-rootfs-<version>.tar.gz
reboot
```

**It says `bad`.** The new version didn't stay up. Copy a release you know works to `$S/incoming/` as above,
then:

```
rm -rf $S/slots/<x>/*
rm -f $S/slots/<x>.state $S/active
slotctl -s $S install $S/incoming/techo5-cannoli-rootfs-<version>.tar.gz
reboot
```

## No sound, wake word or light ring

The Dot joins Wi-Fi and Home Assistant, but it's silent and the ring is dark. Slot B was built without
`cannoli_hwfixup.ko` ([#132](https://github.com/HuskerMinion/techo5-dot/issues/132)). `echod.log` says
`no LED ring on this device`.

You don't have to reinstall. Turn on the Dot's SSH switch, then:

1. Take the driver out of the release. Download `techo5-cannoli-rootfs-<version>.tar.gz`, newer than
   dot-v1.0.119, into your `techo5-dot` folder and run this there:

   ```
   tar xzf techo5-cannoli-rootfs-<version>.tar.gz usr/lib/techo5/modules/cannoli_hwfixup.ko
   ```

2. Do a dry run. It checks the driver against your Dot's kernel:

   ```
   python3 tools/update-boot.py --serial <serial> --address <address> --hwfixup usr/lib/techo5/modules/cannoli_hwfixup.ko --dry-run
   ```

3. Run it again without `--dry-run`, and add `--accept-ramdisk-changes <digest>` with the digest it printed.
   Don't unplug the Dot while it writes.
4. Restart the Dot into TECHO5.

To check, look in `/data/techo5-linux/first-boot.log` for a line like `cannoli_hwfixup: 3 of 3 parts brought
up`.

## Bluetooth in the rescue system

TECHO5 has Bluetooth without any extra building. The release carries the modules and `btbridge`.

The installer's "no Bluetooth payload" note is about the rescue system, which doesn't use the release's
files. If you want Bluetooth there too, build the modules and `btbridge` before you install.
[building.md](building.md#kernel-modules) has the steps. `--no-bluetooth` turns the note off.

## TECHO5 only

This removes Fire OS and gives each copy of TECHO5 its own space. Updates then keep the old version, and the
Dot can go back to it by itself.

It's optional, and it's done by hand. No button starts Fire OS afterwards. The way back is firebreak over the
USB wires, so keep those and your backup. It was worked out on one Dot on 8349, and it hasn't been reported on
8888.

1. **Make TECHO5 the only system.** Run the test twice, with and without Volume Up. Both should say
   `would boot TECHO5`:

   ```
   python3 tools/cannoli-boot-default.py --serial <serial> probe-only
   python3 tools/cannoli-boot-default.py --serial <serial> --ssh root@<address> techo5-only --reboot
   ```

2. **Check the volume numbers** on the Dot, over SSH. You need the ones for `system_a` and `system_b`. On the
   first Dot they were 9 and 10:

   ```
   grep . /sys/class/ubi/ubi0_*/name
   ```

   Slot B's rescue system has to know about these volumes. If the Dot was installed with an older copy of
   `techo5-dot`, [update its boot image](#coming-from-dot-v10103-or-older) first. Don't go on if you aren't sure.
   Also run `slotctl status`: these steps expect the Dot to be running slot `a`.

3. **Put TECHO5 on both volumes.** This erases Fire OS. Swap in your own numbers if they're different. Both
   volumes need a working copy before the `touch` line, because that's what switches the Dot over:

   ```
   S=/store/techo5
   ubiblock remove /dev/ubi0_9;  ubiblock update /dev/ubi0_9  /dev/null    # system_a
   ubiblock remove /dev/ubi0_10; ubiblock update /dev/ubi0_10 /dev/null    # system_b
   mount -t ubifs ubi0:system_b $S/slots/b && slotctl install <rootfs.tar.gz>    # the spare slot
   mkdir /run/va && mount -t ubifs ubi0:system_a /run/va && tar -xzf <rootfs.tar.gz> -C /run/va
   umount /run/va $S/slots/b; touch $S/slot-volumes; reboot
   ```

4. **Start both copies, then free the old space.** After the restart, run `slotctl install <rootfs.tar.gz>` once
   more and restart again. Go on only when `slotctl status` shows a good slot and
   `mount | grep slots` shows both volumes. The old copy is hidden under the new one:

   ```
   mkdir -p /run/raw && mount --bind /data /run/raw
   rm -rf /run/raw/techo5-store/techo5/slots/a/*
   ```

Each volume holds about 114 MB. If one doesn't mount, the Dot uses the old copy underneath, so a Dot that's
partway through still starts.

## Going back

| You want | What to do |
| --- | --- |
| To start Fire OS once | Hold Volume Up as you plug the Dot in. If you skipped step 6 of the guide, plug it in without a button. |
| Fire OS by default | Run `cannoli-boot-default.py` with `fireos`, [over USB or SSH](#which-system-starts). |
| TWRP back in slot B | From Fire OS, push `backups/<serial>/twrp-boot_b.img` to `/data/local/tmp/` and run `ubiupdatevol /dev/ubi0_<N> /data/local/tmp/twrp-boot_b.img`. `<N>` is the number of `boot_b`, 8 on the first Dot. |
| Stock Fire OS | In your firebreak folder, run `uv run firebreak stock --device cannoli`, with the USB wires connected. That puts back 8349. For 8888, add `8888` to the end. [Its guide](https://github.com/Gamer92000/firebreak/blob/main/docs/cannoli.md#restore-stock) says which builds it can put back. |

## Rehearsing without a Dot

`tools/sim-cannoli-adb.py` stands in for a real Dot, using a backup you already have:

```
TECHO5_SIM_M0=backups/<serial>/m0 TECHO5_SIM_SERIAL=<serial> \
  python3 tools/install-cannoli.py --adb tools/sim-cannoli-adb.py --serial <serial> --dry-run
```

`TECHO5_SIM_STATE` (`rooted`, `stock`, `recovery` or `none`) and `TECHO5_SIM_BUILD` try the other paths.
`tools/test_install_cannoli.py` runs them.
