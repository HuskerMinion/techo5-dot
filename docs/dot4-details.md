# Echo Dot 4th gen: the details

This page goes with the two install guides, [without clock](install-brownie.md) (`brownie`) and
[with clock](install-ganache.md) (`ganache`). You don't need it for a normal install.

Commands run from your `techo5-dot` folder. `<address>` is the Dot's IP address. Where the two models
differ, it says so. Everything else is the same for both.

- [How it's laid out](#how-its-laid-out)
- [What the installer does](#what-the-installer-does)
- [macOS](#macos)
- [Serial console](#serial-console)
- [Building the pieces yourself](#building-the-pieces-yourself)
- [If the rescue doesn't join Wi-Fi](#if-the-rescue-doesnt-join-wi-fi)
- [How updates work](#how-updates-work)
- [Update a Dot installed before in-place updates](#update-a-dot-installed-before-in-place-updates)
- [When an update is interrupted](#when-an-update-is-interrupted)
- [TECHO5 only](#techo5-only)
- [The clock](#the-clock), model with clock
- [Linux 6.18: the reference](#linux-618-the-reference)

## How it's laid out

Both are an MT8512 with SPI NAND under UBI, and have two boot slots.

| Slot | What's in it |
| --- | --- |
| A | Stock Fire OS. Nothing writes it, unless you choose [TECHO5 only](#techo5-only). |
| B | TECHO5. The Dot starts it on every power-on. |

Slot B's boot image is Amazon's own signed kernel and device trees with TECHO5's ramdisk. Its U-Boot is the
stock one with two branches changed so it starts that ramdisk. The ramdisk starts TECHO5 from a store on
`userdata`, or stays up as a rescue system when there is none. The rescue's Wi-Fi, SSH and firewall sit in
`system_b`, because the 12.4 MiB boot volume has no room for them beside the kernel.

| | Without clock | With clock |
| --- | --- | --- |
| Loaders | Built from this model's U-Boot | Built from this model's U-Boot. The other model's are refused. |
| Loader's fastboot USB ID | `1949:02b0` | `1949:02d0` |
| TECHO5 | `techo5-brownie-rootfs` and `echod-arm-brownie` | The same files |
| Extra hardware | None | A four-digit LED clock, a TI LP5036 on the units seen |

The loaders for the model with clock are FacMak's port
([techo5-dot#112](https://github.com/HuskerMinion/techo5-dot/issues/112)). How the Echo Dot 4th gen was opened
up, rooted and mapped is in
[echo-dot-assist discussion #305](https://github.com/Gamer92000/echo-dot-assist/discussions/305), with a
labeled photo of the pads, the patch offsets, and what differs from the Echo 4th gen (`laser`) route in
[firebreak](https://github.com/Gamer92000/firebreak).

## What the installer does

It checks your files, SSH key, name and USB console access before it touches the Dot. Then:

1. Downloads Amazon's 8349 update and builds two loaders, slot B's boot image and the rescue system.
2. Loads the first loader into the Dot's RAM through the preloader's USB window. That window opens before
   anything on the flash is read, so stock, rooted and half-installed Dots all start the same way.
3. Checks the product name and partition sizes, then writes `boot_b`, `system_b`, `uboot_b` and, last,
   `misc`. A failure before `misc` on a first install leaves the Dot starting Fire OS.
4. In the rescue system, over the USB console, sets the Home Assistant key and name, your SSH key and Wi-Fi.
   Your Wi-Fi password never leaves your computer; only the WPA key made from it does.
5. Copies TECHO5 over SSH, restarts into it and waits for a healthy start.

`misc` is written whole, with everything but its slot-selection block zeroed. Stock Fire OS keeps nothing
else there that the Dot needs.

Reinstalling works the same way. A Dot already running TECHO5 is restarted into the rescue for the copy.
`userdata` is about 180 MB, shared with Fire OS's own files, and holds one copy, so a reinstall replaces it.

`--name`, `--key-file`, `--identity` and `--work` change the defaults. `--help` lists them.

## macOS

Follow [install-brownie.md](install-brownie.md) with the macOS changes below.

v9zsp8xwtj-rgb installed a Dot without clock from an Apple Silicon Mac
([#106](https://github.com/HuskerMinion/techo5-dot/issues/106)). getOffIt also verified the full installation
from an Intel iMac on macOS 15.7.7. Sams337 installed a Dot with clock from an Apple Silicon Mac on macOS 27.2.1
([#253](https://github.com/HuskerMinion/techo5-dot/issues/253)).

- **Step 2, the tools.** Use Homebrew instead of `apt`: `brew install --cask android-platform-tools` and
  `brew install libusb squashfs cpio`. Skip the Linux USB permissions block (the udev rules and group
  commands). On an Intel Mac, Homebrew may build some of these from source.
- **Before steps 4 and 5**, in the Terminal window you run the installer from, put GNU cpio first, because
  macOS's own rejects `--no-absolute-filenames`. Also give the installer a case-sensitive `TMPDIR`, because
  the rescue system has file names that differ only in case. A sparse image is one way to get that:

  ```
  hdiutil create -size 20g -type SPARSE -fs "Case-sensitive APFS" -volname techo5-tmp ~/techo5-tmp.sparseimage
  hdiutil attach ~/techo5-tmp.sparseimage -mountpoint /Volumes/techo5-tmp
  mkdir -p /Volumes/techo5-tmp/tmp
  export PATH="$(brew --prefix cpio)/bin:$PATH"
  export TMPDIR=/Volumes/techo5-tmp/tmp/
  ```

  If `/Volumes/techo5-tmp` is missing, for example after a restart, run the `hdiutil attach` line again. The two
  `export` lines last until the Terminal window is closed. On macOS 27, `hdiutil` prints a deprecation notice that
  points to `diskutil image`. The commands above still work.
- **Before step 5, on a Mac laptop with Apple silicon**, let the Dot connect without a prompt. Go to **System
  Settings → Privacy & Security**, set **Allow accessories to connect** to **Automatically when unlocked**, and
  keep the Mac unlocked. Set it back after the install.

  If the Mac asks first, the Dot is gone again before you can click Allow: it's on USB for less than a second at
  power-on. Until it's allowed, the installer doesn't see it at all, which looks just like a bad solder joint. To
  tell the two apart, power-cycle the Dot and run this:

  ```
  /usr/bin/log show --last 10m --style compact --predicate 'process == "kernel" AND (eventMessage CONTAINS "0x0e8d" OR eventMessage CONTAINS "transport restrictions")'
  ```

  `enumerated 0x0e8d/2000` means the USB wires are fine. `device functionality blocked by transport restrictions`
  right after it means macOS blocked the Dot.
- **Step 5, `--wifi`.** Give the network's name as the Wi-Fi menu shows it. On macOS 15, `ipconfig getsummary`
  prints `<redacted>` as the name.

The `Unrecognised xattr prefix com.apple.provenance` lines from `mksquashfs` are harmless. Building the root
filesystem yourself still needs x86_64 Linux.

## Serial console

Useful, not needed. Connect a **1.8 V** USB-serial adapter to **J6**, on the base side at the left edge near
U19. The end pad nearest the LED ring is TX, at 921600 8N1. The far end is ground. The middle pad is not the
console. This was found on the model without clock.

## Building the pieces yourself

The release's root filesystem has everything. To build your own, build `echod` from TECHO5 with
`-tags dot,cannoli,brownie`, then:

```
python3 tools/linux/build-dot-rootfs.py --board brownie --daemon <echod-brownie> --release <version> \
    --out build/techo5-brownie-rootfs.tar.gz
```

Amazon's 4.9 kernel has no Bluetooth stack, so build the modules first with
`tools/linux/build-brownie-bt-modules.sh`. Its header and [building.md](building.md) list what it needs. The
model with clock needs its own `boot.img` there too, and gets its restart fix from the same script.

The rescue system needs the patched `wpa_supplicant`, because Alpine's does not join Wi-Fi on the Dot's
MT7663. The installer takes it from `--rootfs`. A dry run without `--rootfs` uses
`build/wpa_supplicant/wpa_supplicant` from `tools/linux/build-wpa-supplicant.sh`. `--wpa-supplicant <file>`
gives another one. It must be an armv7 build for Alpine's musl.

An echod without the clock display leaves the clock dark. Everything else works the same.

## If the rescue doesn't join Wi-Fi

The rescue's `wpa_supplicant` is the first thing to check. Running the installer again writes a fresh rescue
system to `system_b`.

To send a file to the rescue over its USB console, when it has no network: the console drops a line longer
than about 2 KB. Send the file as base64 in lines of at most 1024 characters
(`echo <line> >> /tmp/f.b64`), then run `base64 -d /tmp/f.b64 > /tmp/f` and compare its `sha256sum` with the
one on your computer. The rescue copies itself from `system_b` at every start, so a file you replace there
lasts until the next restart.

## How updates work

With Fire OS kept, `userdata` holds one copy of TECHO5, with about 80 MB free beside it. When a second copy
doesn't fit, the update is done in place:

1. The new release is downloaded into the store and checked.
2. It has to fit. The download needs its own size plus 8 MB free. The new system, unpacked, plus 10 percent
   plus 8 MB, must fit in the free space plus what the running copy gives back, minus the download. If not,
   nothing is changed.
3. The Dot restarts. Its ramdisk unpacks the new release over the old one.
4. The new copy gets two tries. It's kept once the daemon has stayed up 90 seconds.

This needs a `boot_b` ramdisk and a running release that both know in-place updates.

**Changed files only.** When a release has its per-file pack and the daemon can use it, the update is built
in the other slot: unchanged files are linked or copied from the running one and only the changed files are
downloaded. Every file is checked before the switch, and the previous copy stays as the way back. If there
isn't room, or anything goes wrong, the Dot falls back to the in-place update above. It only empties the
other slot when that makes the new one fit. If the download then fails, you keep the release you have, with
nothing to roll back to until the next update.

Newer versions than dot-v1.0.114 have a button for more room. In Home Assistant, open the Dot's device page and
press **Remove Fire OS voice prompts** under Diagnostic. Nothing is removed yet: **Update status** tells you what
goes and what stays. To go ahead, press **Yes, remove voice prompts** within 10 minutes. If not, do nothing. It
frees up to about 20 MB. The Dot can't put the prompts back, so
[save a copy first](cannoli-details.md#not-enough-room-for-an-update) if you want one. Your wake words stay. The
buttons are only there while there are prompts to remove.

With [TECHO5 only](#techo5-only) there are two full slots, so updates go into the one not running and a bad
one falls back to the other.

## Update a Dot installed before in-place updates

A release from before in-place updates keeps failing with `no room for the new slot`. Updating `boot_b`
alone doesn't help, because the old updater on the Dot still runs. Do both once from your computer. The Dot
must be running TECHO5 with its SSH switch on.

**Model with clock:** `update-boot.py` won't build your `boot_b`. Run `install-ganache.py` again with the
new root filesystem instead. To stage a release on a Dot whose `boot_b` is already current, use the
`--stage-only` command below.

**Model without clock:** you need the release's `techo5-brownie-rootfs-<version>.tar.gz`, the `inputs/`
folder from the install guide, and Fire OS 8349's stock `boot.img`. It's found in `brownie-work/unit/` or
`backups/<serial>/`, or you pass it with `--boot`. `<serial>` is the Dot's serial number, and names its
folder under `backups/`.

1. Try it first. This changes nothing on the Dot:
   ```
   python3 tools/update-boot.py --serial <serial> --address <address> \
       --stage techo5-brownie-rootfs-<version>.tar.gz --dry-run
   ```
2. Read the list of ramdisk differences. If it looks right, run it again without `--dry-run`. If step 1
   printed a digest, add `--accept-ramdisk-changes <digest>`.
3. Restart the Dot. It installs the release at this start. **Leave it powered for four minutes.** Each start
   before it's marked good uses up a try.

**Don't unplug the Dot while it writes.** It keeps the old image, checks the new one by reading it back, and
puts the old one back if they differ. It also puts slot B on trial first, so a new image that never starts
healthy falls back to Fire OS after three tries. That needs a bootable slot A, and without one it writes
nothing. If the Dot started less than four minutes ago and isn't healthy yet, it stops and writes nothing.
Run it again later.

If a power cut leaves the Dot not starting at all, use the USB pads. Run your install command again to write
`boot_b`, or run it with `--select-a` to start Fire OS.

If `boot_b` is already current, stage the release without rewriting it:

```
python3 tools/update-boot.py --serial <serial> --address <address> \
    --stage-only --stage techo5-brownie-rootfs-<version>.tar.gz
```

| What it says | What to do |
| --- | --- |
| It names a second slot and offers `--drop-spare-slot` | An earlier update left an older copy that shares files with the running one. Add `--drop-spare-slot` to remove it. |
| Not enough room, with `boot_b-prev.img` | Run it without `--stage`, restart, run `--forget-previous`, then run `--stage-only --stage <rootfs.tar.gz>`. |

Once the new `boot_b` and release have started healthy, this frees the 12 MB or so the old image takes:

```
python3 tools/update-boot.py --serial <serial> --address <address> --forget-previous
```

## When an update is interrupted

| When the power went | What happens |
| --- | --- |
| Before the restart | The old copy is whole and starts as usual. |
| While unpacking | The next start unpacks it again, up to three tries. A power cut uses one. After three, or if the download is gone, the Dot stays in the rescue system. |
| The new release won't start twice | The Dot stays in the rescue system. There is no older copy. |

In the rescue system you have SSH on Wi-Fi, or the USB console. The store is at `/data/techo5-store/techo5`.
Start with:

```
S=/data/techo5-store/techo5
slotctl -s $S status
ls $S
```

**The slot says `installing` and `inplace.tar.gz` is still there.** Try again with
`rm $S/inplace.attempts`, then `reboot`. Don't run `slotctl inplace-cancel` here: it deletes the only copy of
the download.

**The slot says `installing` or `bad` and you want a fresh install.** The easy way is to run the installer
again. To do it by hand, `<x>` is the slot `status` shows:

1. Only if `ls $S` showed `inplace.pending`: `slotctl -s $S inplace-cancel`.
2. Empty the slot and forget it: `rm -rf $S/slots/<x>/*; rm -f $S/slots/<x>.state $S/active`
3. From your computer, copy a good release over:
   ```
   ssh root@<address> 'mkdir -p /data/techo5-store/techo5/incoming && cat > /data/techo5-store/techo5/incoming/techo5-brownie-rootfs.tar.gz' \
       < techo5-brownie-rootfs-<version>.tar.gz
   ```
4. On the Dot: `slotctl -s $S install $S/incoming/techo5-brownie-rootfs.tar.gz`, then `techo5-retry`, then
   `reboot`. Without `techo5-retry`, the failed starts still count and the Dot can stay in the rescue system.

With Fire OS kept, `--select-a` still gets you back to Fire OS.

## TECHO5 only

TECHO5 goes in both boot slots, and Fire OS's system volume becomes room for a second copy:

- Boot slot A gets a copy of slot B's boot image and loader. The Dot keeps a priority and a try count for
  each slot, and a new boot image that never starts healthy falls back to the old one by itself.
- `system_a`, 119 MB, becomes the store's second slot. Fire OS's speaker settings are saved first.

**Fire OS cannot start after this.** Getting it back means writing its volumes from a backup through the
preloader, by hand. No tool here does that yet. `install-brownie.py` and `install-ganache.py` write slot B and
`misc` only.

**Back up first**, with TECHO5 running and SSH on. It takes about 300 MB:

```
mkdir backup && cd backup
for v in $(ssh root@<address> 'ls /sys/class/ubi | grep _'); do
    n=$(ssh root@<address> cat /sys/class/ubi/$v/name)
    [ $n = userdata ] || ssh root@<address> cat /dev/$v > $n.img
done
cd ..
```

Check that the `backup` folder now holds about 300 MB before you go on.

Then either add `--techo5-only` to the install command, or on a Dot already running TECHO5 run `techo5-only`
over SSH or the USB console and `reboot`. It asks first. It needs the Dot healthy and running store slot `a`,
and says so if not. If it stops, run it again; it does only what is left.

`techo5-bootslot status` shows the boot slots, and `slotctl status` the two copies of TECHO5.

### Keeping Amazon's wake word engine

The first time you pick **Alexa (Amazon's engine)**, the Dot copies the engine from Fire OS. TECHO5 only
erases that source ([#160](https://github.com/HuskerMinion/techo5-dot/issues/160)). If you want the engine:

- **Installing with `--techo5-only`:** answer yes when it asks, or add `--keep-vendor-wake`. It takes about
  30 to 65 MB of the store. If the copy fails, the installer stops before erasing anything.
- **Converting by hand:** run `techo5-vendor-wake-adopt` on the Dot, and check it worked, before
  `techo5-only`.
- **Fire OS already gone:** open the Dot's setup page, find **Amazon's engine and wake words, read on this
  computer**, and give it the update file in `brownie-work/` or `ganache-work/`, or `img/system.img` inside
  that folder. [TECHO5's setup guide](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md#alexa-with-amazons-own-engine)
  has the steps. Other wake words can be added the same way.

An engine already copied is kept.

## The clock

Model with clock only. `echod` finds the clock when it starts, through the `lp5036` driver in the Dot's stock
kernel. There's nothing to set up on the computer. What it shows and its Home Assistant settings are in
[TECHO5's setup guide](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md#the-clock-on-an-echo-dot-4th-gen-with-clock).

If it's dark, your echod may be too old, and a Home Assistant update lights it. A board with a different clock
LED chip stays dark. With SSH on, `echod tools clock show 12:34` writes to it by hand.

## Linux 6.18: the reference

Start with the short version, which has the warnings: [without clock](install-brownie.md#dot-4-on-linux-618) or
[with clock](install-ganache.md#linux-618).

Your settings, Home Assistant key and Fire OS in slot A stay as they are.

### What the Dot needs

- The Macronix MX35LF4G24AD or Micron MT29F4G01ABAFD flash chip. With another chip, please open an issue with
  the name it prints.
- No bad blocks on the flash. The installer refuses a Dot with even one, so that Dot stays on 4.9.
- The TAS5805M amplifier and TLV320ADC5140 microphone converter.
- Slot A holding a stock Fire OS build it knows, or a TECHO5 only layout. Without clock: 6562, 8149, 8338, 8344,
  8349 or 8888. With clock: 6448 or 8349.
- A healthy, settled start. If the Dot was just updated or restarted, give it five minutes.

### When it says something else

| What it says | What to do |
| --- | --- |
| Asks for `ONE-SLOT` | TECHO5 is in both slots. Type it and the installer tidies up first, which takes up to ten minutes and up to two restarts. You can't roll back to the older version afterward. On a TECHO5 only Dot the older copy stays on `system_a`, unused. `--one-slot` does just this part. |
| A TECHO5 only Dot starts from boot slot A | On the Dot, run `techo5-bootslot select b`, restart, wait five minutes and run the installer again. |
| You want a TECHO5 only Dot's second slot back on 4.9 | Run with `--restore-two-slots`. |
| Asks for `USB-ONLY` | The Dot has no room to keep a way back to 4.9. Going back would mean a full reinstall over USB, which hasn't been shown to work on a nearly full Dot. Free some space first. With `--yes` it needs `--accept-usb-only`. |
| `storage not healthy` on a `--dry-run`, with a number other than 0 after `BAD` | The flash has bad blocks. Nothing was written, so you can restart and use the Dot as usual, whatever the `FREEZE` text says. It stays on 4.9. |
| Not enough room | Remove add-ons or logs from the Dot and run it again. With Fire OS kept, its logs in `/data/acedropbox` and `/data/minerva/metrics` can go. Leave `/data/davs` alone, it holds Amazon's wake words for other languages. |
| `Add --release dot-v...` | A newer release came out after you started. Add what it says. |
| An earlier run stopped during the backup | Run with `--release-gate`, delete the unfinished folder under `backups`, and start again. |
| Stale 6.18 records | Run again with `--reset-stale-618`. It removes them after the backup is checked. |
| The release expired | Check your computer's clock, then run it again. |

Changed your mind partway? `--abort` puts everything back, as long as the kernel hasn't been written. After
that, finish the move and then use `--way-back`.

### Going back to 4.9

`--way-back` asks you to type `GO-BACK`. Run it from the same folder, because it uses your backup. If the Dot
no longer has its own 4.9, the installer downloads a signed 4.9 release and sends it over. If it stops, run it
again.

To move to 6.18 again later, run the install command with `--choose-618`. It asks for `CHOOSE-6.18`.

### If 6.18 doesn't start

- Don't keep unplugging it.
- Keep the whole `backups` folder and what the installer printed.
- Open an issue. There is no tested USB rescue for this yet. The 4.9 boot files for one are in `recovery-b` in
  your backup.

### What it writes

Every write is read back, and it stops at the first thing that isn't right.

| Step | What |
| --- | --- |
| 0 | A gate file on the Dot (`migrating-618`) so nothing else updates it, the checks, the backups, and the way back to 4.9 |
| 1 | `uboot_b`: the 6.18 loader, made on your computer from the Dot's own, and matched against a known hash |
| 2 | A restart, still on 4.9 |
| 3 | `system_b`: the 6.18 system, one SquashFS image |
| 4 | The store's records for slot b |
| 5 | `boot_b`: the 6.18 kernel |
| 6 | Slot b becomes active |
| 7 | The restart into 6.18 |
| 8 | Checks on 6.18: the system, storage errors, kernel, daemon and the way-back files |
| 9 | The gate is removed |

`uboot_a`, `boot_a`, `system_a`, `tee1`, `tee2`, `idme_nand`, `persist` and `misc` are never written.

Backups go to `backups/dot4-<id>/original`. The ID is a short hash, not the serial number. A later run makes
`set-2` beside it and never changes the first one.

### Options

| Option | What it's for |
| --- | --- |
| `--release dot-v...` | A release other than the latest |
| `--kernel-fit`, `--rootfs`, `--rootfs-release` | Your own build. Also give `--expect-fit-sha256`, `--expect-rootfs-sha256`, `--t49-bytes` and `--s49-new-bound`. |
| `--uboot`, `--expect-uboot-sha256` | Your own loader |
| `--finish-choice` | Finishes a `--choose-618` run that stopped after the last restart |
| `--usb-reinstall` | A full 4.9 reinstall over USB for a Dot with no way back. It has only run against a simulated Dot. |
