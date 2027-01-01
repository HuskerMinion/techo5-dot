# Echo Pop: the details

This page goes with [the install guide](install-churro.md). You don't need it for a normal install.

Commands run from your `techo5-dot` folder. `<serial>` is the Pop's serial, and `<address>` is its IP address.

- [How the installer decides](#how-the-installer-decides)
- [Pops that Fire OS has updated](#pops-that-fire-os-has-updated)
- [The flash chip](#the-flash-chip)
- [What is written, and where](#what-is-written-and-where)
- [What the installer does](#what-the-installer-does)
- [Untested routes](#untested-routes)
- [If path (b) stops](#if-path-b-stops)
- [If TECHO5 doesn't start](#if-techo5-doesnt-start)
- [Going back to Fire OS](#going-back-to-fire-os)
- [Other commands](#other-commands)
- [When a run stops early](#when-a-run-stops-early)

## How the installer decides

Before it uploads or writes anything, the installer reads what the Pop reports. It prints the state it found
and the path it chose.

| What the Pop reports | Path |
| --- | --- |
| Its own fastboot (`1949:0690`, `getvar product` = `churro`) says `unlock_status: true` or `unlocked: yes`, and nothing says locked | (a): back up, write and check slot B through that fastboot |
| Fire OS on adb with a root shell | (b): back up, write and check slot B from Fire OS over adb |
| Nothing on fastboot or adb, Fire OS on adb without root, or Amazon's locked fastboot on the factory U-Boot (`2019.04-g566fab8`) | (c): the USB route at power-on |
| Amazon's locked fastboot on any other U-Boot | (d): stop, nothing written |
| Lock answers that disagree, a `getvar` that fails without a bootloader answer, a device that isn't a Pop, or TECHO5's own slot-B U-Boot (`getvar t5` answers) | stop, nothing written |

Path (c) is what the install guide does, and the only one TECHO5 has been run on. The factory boot chain
means U-Boot `2019.04-g566fab8` and the BL2 that came with it.

The installer reads adb with `getprop` and the shell's own `id`. It only tries `su` or `adb root` when you add
`--adb-root`. That changes adb on the Pop but writes no flash, and a dry run never does it.

If the USB upload ends in a fastboot that isn't TECHO5's loader, the installer reads that one too. Amazon's
locked fastboot is (d). An unlocked one is path (a). That rarely happens.

## Pops that Fire OS has updated

An updated Pop has U-Boot `2019.04-g0a0a16d` and a newer BL2. The installer loads TECHO5's RAM loader on it,
and the loader **does run**. But its boot settings don't take, and starting a kernel from it resets the Pop
inside U-Boot. So without `--flash-boot` the installer stops before it tries, with nothing written and nothing
booted. After a power cycle the Pop starts Fire OS.

rqffael worked this out in [techo5-dot#141](https://github.com/HuskerMinion/techo5-dot/issues/141) by changing
the loader's version string. The installer now gives its loader that kind of marker,
`U-Boot 2019.04-t...`, so it can tell when its own loader is answering.

rqffael also wrote `--flash-boot` ([#143](https://github.com/HuskerMinion/techo5-dot/pull/143)), which starts the
read-only kernel from slot B. In order, a full install:

1. checks that the Pop says it's on slot A, then writes the read-only kernel to `boot_b`, TECHO5's loader to
   `uboot_b`, and last `misc`, which selects slot B;
2. starts that kernel, makes the backup, and checks that the backup's slot B is what it just wrote. It puts a
   file named `STAGED` in the backup;
3. writes `misc` back to slot A, then `boot_b`, `tee2` and `uboot_b`, and last `misc` for slot B. So a power
   cut in the middle should leave the Pop on Fire OS, but nobody has tried that;
4. starts TECHO5's rescue from flash, reads everything back, and installs both root filesystems.

It works with a full install, `--backup-only` and `--select-a`. `--backup-only --flash-boot` writes slot B too,
and sets the Pop back to slot A at the end. On an updated Pop, `--restore` and `--update-kernel` don't work,
and neither does the wipe with `--restore --wipe-userdata`.

It has been run on three updated Pops. One had a Micron flash chip.

An unlocked or rooted updated Pop goes through its own fastboot or adb, and `--flash-boot` isn't for those. You
can take a backup there with `--backup-only`. Every other mode stops before any write or wipe.

## The flash chip

TECHO5 is tested on a Pop with a Toshiba flash chip, and has been run on one with a Micron chip. Some Pops may have a Macronix one. That isn't supported
yet, because writes to it may be lost.

On paths (a) and (c) the installer reads the maker after the backup and stops a new install on a Macronix
chip, with nothing written. With `--flash-boot` slot B has already been written by then, so it stops and tells
you how to start Fire OS again. `--backup-only`, `--update-kernel`, `--select-a` and `--restore` don't check.
Path (b) can't read it, so it doesn't check either. If the kernel doesn't name the maker, the install warns
and goes on.

## What is written, and where

**Slot A's boot chain is never written.** That's `mtd0` to `mtd6` (`brhgptlk_0..3`, `reserve_0..2`) and the
UBI volumes `uboot_a`, `tee1`, `boot_a`, `system_a`, `scp_a`, `mcupm_a`, `idme_nand` and `persist`. TECHO5's
kernel also refuses writes to them, and to the UBI volume table (`CONFIG_MTD_UBI_TECHO5_LOCK_VTBL=y`).

Slot B is what the Pop starts, because `misc` selects it.

| Volume | What TECHO5 puts there |
| --- | --- |
| `boot_b` | `boot-churro-techo5.fit`: Linux 6.18, its ramdisk `init-churro`, and the `t5-flash` rescue with Wi-Fi and SSH |
| `tee2` | A small settings block (`T5CONF01`) for the rescue: the key made from your Wi-Fi passphrase, your SSH public key, and an SSH host key made for this Pop. BL2 never loads `tee2` on a Pop. It loads `tee1` for both slots. |
| `uboot_b` | The Pop's own stock U-Boot (with `--flash-boot`, the one from Amazon's 8349 update), changed to allow `boot_b` and to stop in fastboot if `boot_b` fails (`mtk_boot=run b;fastboot usb 0`). It doesn't fall back to Fire OS. |
| `misc` | The record that selects slot B, written last |
| `userdata` | `/data`, TECHO5's settings, and root filesystem slot `a` (about 183 MiB) |
| `system_b` | Root filesystem slot `b` (about 125 MiB) |

The backup holds `mtd0` to `mtd6` and 13 UBI volumes: `uboot_a`, `uboot_b`, `tee1`, `tee2`, `misc`, `boot_a`,
`boot_b`, `scp_a`, `scp_b`, `mcupm_a`, `mcupm_b`, `idme_nand` and `persist`, with a `SHA256SUMS` file. It does
not hold `userdata` or `system_b`. An existing backup is never overwritten. If slot A or the raw partitions
differ from it, the run stops before it writes.

## What the installer does

A dry run checks your inputs, builds the loaders and checks their signatures, and prints the state and path
of any attached Pop. It gets `uboot.img` and `brhgptlk_0.img` from Fire OS 8349's update file, which it
downloads or takes from `--ota`.

The full install on path (c) has these parts:

1. **Backup.** It uploads the RAM loader, starts `boot-churro-flash.fit` in memory, checks that all 8 flash
   partitions are read-only with no ECC failures, and takes or checks the backup.
2. **Slot B.** It builds loaders from this Pop's own `uboot_a`. After your second power-on it writes `boot_b`,
   `tee2`, `uboot_b` and then `misc`. In the same session it starts the read-only kernel again and checks every
   byte it wrote, and that slot A still matches the backup.
3. **First start.** After your third power-on, TECHO5's rescue joins Wi-Fi. Over SSH, the installer prepares
   `userdata` and `system_b`, writes the name and Home Assistant key, and installs the system into both slots.
   Then it restarts and checks over port `6053` and the USB console (`0525:a4a7`) that slot `b` came up good.

On a reinstall, an existing TECHO5 store on `userdata` is kept, and so is the Home Assistant key. Add
`--wipe-userdata` to start clean. `--name` and `--key-file` set the name and key yourself.

## Untested routes

**Paths (a) and (b) have not been run on a real Pop.** The installer writes through them only with
`--untested-route`, and then asks you to type `UNTESTED`, also with `--force`. Every check still runs.

Without the flag, a Pop found on one of these paths gets a message and nothing is written. If it's a factory
2023 Pop, unplug it and run the same command with nothing on fastboot or adb. That's path (c). Otherwise,
report it on an issue with the output of one of these:

```
python3 tools/install-churro.py --check-pop
python3 tools/install-churro.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder --echo64 ../echo64 --dry-run
```

`--check-pop` is for a Pop on Fire OS. Add `--adb-root` if root comes from `su`, and `--backups <folder>` if
your backups aren't in the usual place. Its whole output is safe to share. From a dry run, `--backup-only` or
an install, post only the `== unit state` block, the `chosen:` line and the line starting `result:`.

Unlocking and rooting aren't part of this installer. See the XDA Echo threads and
[firebreak](https://github.com/Gamer92000/firebreak).

Both routes write only when all of this is true. Otherwise they stop after the backup with nothing written.

- The Pop has the factory BL2: the two main copies match, and the other two match or are erased.
- `uboot_a` is the stock factory U-Boot, so slot A can still start.
- `misc` selects slot A, and the running system reports slot A.

`--backup-only` writes nothing to flash and runs without `--untested-route`.

### Path (a): your own unlocked fastboot

Put the Pop into its fastboot the way your unlock does, and run the install command from the guide with
`--untested-route` added. The installer:

1. Starts `boot-churro-flash.fit` from that fastboot and takes the backup.
2. Asks you to power-cycle back into fastboot, writes `boot_b`, `tee2` and `uboot_b`, and reads them back,
   with `misc` still on slot A.
3. Writes `misc` in one more session, and checks everything again.
4. Starts TECHO5, as on path (c).

Every session has to be the same Pop, on the same U-Boot, still unlocked. Each write needs `current-slot` to
say `a`. That value follows `misc`, so it isn't proof of what started. The stock `uboot_a` is what keeps slot
A able to start.

### Path (b): a rooted Fire OS

With the Pop on adb with a root shell, run the install command with `--untested-route` added. `--ro-fit`
isn't needed. Add `--adb-root` if root comes from `su` or adbd has to restart as root.

This path does a full install or `--backup-only`, and only from Fire OS in slot A. Fire OS needs `sha256sum`,
`od`, `dd`, `head`, `tail`, `tr`, `wc` and `cut` for the backup. Writing also needs `ubiupdatevol`, `nohup`,
`setsid`, `getprop` and `setprop`. The serial in the device tree has to match the adb serial.

**Keep the Pop off Wi-Fi under Fire OS while you do this.** The installer stops `update_engine` and
`update_verifier`, but we haven't read Amazon's own update client from a Pop yet. Before a first try, run
`adb shell getprop | grep init.svc` and look for an Amazon update or OTA service.

The installer checks the flash, takes the backup, writes `boot_b`, `tee2` and `uboot_b`, checks the Pop
again, then writes `misc` and checks everything once more. Then it asks you to unplug the power and plug it
back in. **Don't restart Fire OS from software.**

Writes run apart from the adb session, so a USB drop can't cut one in half. If a write is slow, the installer
waits for it and never starts it twice. If it still hasn't finished, it says to leave the Pop powered.

## If path (b) stops

**Leave the Pop powered. Don't restart it.** Check it with this, adding `--adb-root` if root comes from `su`:

```
python3 tools/install-churro.py --check-pop
```

It only reads. It says what's safe to do, and you should ask on an issue with its output if you aren't sure.
Post that output, not the install log.

It only says more than "leave it powered" when it can check everything: nothing is writing, no other install
holds the Pop, no volume is half written, `misc` reads back as something it knows from your backup, and Fire OS
left no boot command there. Then:

| `misc` selects | What a power cycle does |
| --- | --- |
| Slot A | Starts Fire OS |
| Slot B, exactly as the installer writes it | Tries TECHO5. The check doesn't look at what slot B holds. If TECHO5 doesn't start, use path (c) with `--select-a`. |

A claim left by a stopped installer stays until the Pop restarts. If its last sign of life is more than 15
minutes old and everything else checks out with slot A, `--check-pop` gives these steps:

1. Stop the installer on every computer that may be running it, including one that's asleep. A computer that
   wakes up carries on with its install.
2. Run `--check-pop` again.
3. Power-cycle only if the new check says the same, or says plainly that slot A is safe. If any installer ran
   in between, start again at 1.

| Exit status | Meaning |
| --- | --- |
| 0 | One of the two checked states above |
| 3 | Leave the Pop powered and ask |
| 4 | The Pop couldn't be read, for example no root shell on adb |
| 5 | Slot A, but follow the three steps first |

A script that power-cycles on success, such as `--check-pop && power-cycle`, never acts on 5.

A leftover `PENDING` file from before the Pop last restarted is safe to delete. `--check-pop` tells you when
that's the case.

## If TECHO5 doesn't start

If `boot_b` fails, the Pop stops in fastboot (`1949:0690`, `getvar t5` = `2cnf`). It doesn't go back to
Fire OS by itself.

BL2's USB window still opens at every power-on. The installer doesn't write through that stopped fastboot, so
unplug the Pop's power first. With nothing on fastboot or adb, run one of these and plug the power in when it
asks:

- On a factory Pop, `--update-kernel`, `--select-a` or `--restore` from below.
- On a Pop that Fire OS has updated, `--select-a --flash-boot`.

## Going back to Fire OS

To start Fire OS again, select slot A:

```
python3 tools/install-churro.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --echo64 ../echo64 --ro-fit boot-churro-flash.fit --wifi "My network" \
    --ssh-key ~/.ssh/id_ed25519.pub --select-a
```

On a Pop that Fire OS has updated, add `--flash-boot`. It then needs no Wi-Fi, SSH key or `--ro-fit`. The rest of
this section is for factory Pops only.

To also put back `tee2`, `boot_b` and `uboot_b` from your backup:

```
python3 tools/install-churro.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --echo64 ../echo64 --ro-fit boot-churro-flash.fit --wifi "My network" \
    --ssh-key ~/.ssh/id_ed25519.pub --restore
```

`--restore` asks you to type `RESTORE`. It needs the backup in `backups/<serial>/`. It leaves `userdata` and
`system_b` alone, so your TECHO5 files and keys stay on the Pop.

**Before a Pop leaves your hands, wipe it.** `userdata` holds the key made from your Wi-Fi passphrase, the SSH
keys and the Home Assistant key.

```
python3 tools/install-churro.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --echo64 ../echo64 --ro-fit boot-churro-flash.fit --wifi "My network" \
    --ssh-key ~/.ssh/id_ed25519.pub --restore --wipe-userdata
```

The wipe needs the Pop to still be on slot B, so run this instead of `--select-a`, not after it. It asks you
to power-cycle into TECHO5 first.

Neither command brings back what Fire OS had on `userdata` and `system_b` before the install.

Fire OS may have left a boot command in `misc`, such as a restart into recovery. The installer keeps it and
prints it. After `--select-a` or `--restore`, Fire OS may then start into recovery and act on it.

## Other commands

To replace TECHO5's kernel in `boot_b` without touching your settings or root filesystems:

```
python3 tools/install-churro.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --echo64 ../echo64 --boot-fit boot-churro-techo5.fit --ro-fit boot-churro-flash.fit \
    --wifi "My network" --ssh-key ~/.ssh/id_ed25519.pub --update-kernel
```

It works only on a Pop that's already on TECHO5's slot B.

To take a backup and write nothing:

```
python3 tools/install-churro.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --echo64 ../echo64 --ro-fit boot-churro-flash.fit --wifi "My network" \
    --ssh-key ~/.ssh/id_ed25519.pub --backup-only
```

## Amazon's wake word engine

Want "Alexa" heard the way a stock Echo hears it? Pick **Alexa (Amazon's engine)** as the wake word. The Pop
copies the engine from its own Fire OS, which stays in `system_a`. No restart needed.

That works when the Pop's Fire OS has the "Alexa" files in it. Build 8349 (NS6575) does. Build 4661 (NS6559)
doesn't: it downloaded them, and the install clears that space. Then the Pop listens for no wake word until you
pick another, and the log says `no ALEXA model directory found in any language`.

If that happens, give the Pop Amazon's update file instead:

1. Find `update-kindle-churro-NS6575_user_8349_0013323246980.bin`. If the installer needed it, it's in `churro-work/`.
2. Open the Pop's setup page and find **Amazon's engine and wake words, read on this computer**.
3. Choose the file, click **Read the file on this computer**, then **Copy Amazon's engine and the ticked words**.
4. Pick **Alexa (Amazon's engine)** again.

[TECHO5's setup guide](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md#alexa-with-amazons-own-engine)
has more on this.

Tried on one Pop with the 8349 update file: it heard "Alexa" 12 times out of 12. The engine used about 7% of the
processor and 30 MB of storage.

## When a run stops early

If `misc` has changed since your first backup, for example because Fire OS wrote to it, the installer builds
the new `misc` from the current one. It saves that copy beside the backup and changes only the slot record.

A slot-B volume left in the middle of an update (`upd_marker` 1 under `/sys/class/ubi/ubi0`) stops every route
with nothing written. Slot A still starts. The message names the volume. If it's a slot-B volume, you can
empty it from a root shell on Fire OS with `ubiupdatevol --truncate /dev/ubi0_<N>` and run again.
