# Putting TECHO5 on an Echo Dot 3rd gen with clock

This page is for the Echo Dot 3rd gen with a clock: model **36EBT3**, also called `doebrite`. The 2019 Dot without a
clock (C78MP8) has [its own guide](install-crumpet.md), and so does [the 2018 one](install-donut.md) (D9N29T).

**This has been installed on one real Dot so far**, from Windows. The clock, speaker, microphones, wake word, buttons,
Wi-Fi and Home Assistant worked on it. Not tried on a real Dot yet: updates, `--restore`, going back to Fire OS once
TECHO5 is installed, and Bluetooth.

**If something goes wrong, this can brick the Dot for good.** Nothing here can bring one back whose loader is damaged.
Use one you can live without, and don't unplug it while anything is being written.

Slot A stays Fire OS, and nothing writes it. TECHO5 goes in slot B. The installer selects slot B as its last write, so
an install cut short before that leaves a Dot that starts Fire OS. Run it again to start over.

## What you need

- The Dot unlocked with [echo-mt8167-installer](https://github.com/Devily0204/echo-mt8167-installer) **v1.0.4**, from
  the zip on its [Releases page](https://github.com/Devily0204/echo-mt8167-installer/releases). USB has to be wired to
  the board's test points, and the Dot on its own power adapter.
- A Fire OS that project knows. Its README lists the versions for the Dot with clock.
- In that project's menu, first option **0**, the full backup. Keep it. Then option **2**, the bootchain patch. It also
  offers to block Amazon's updates. We'd say no, for the reason in the [other guide](install-crumpet.md#what-you-need).
  Keep Fire OS off your Wi-Fi from then on.
- The folder you unlocked it with. Its first run makes `doebrite-recovery.bin` there, and a `.venv` with keystone, which
  the boot image is made with. If keystone is in another Python, name that one with `--python`; pyusb has to be there too.
- Your own root filesystem and inputs folder ([building.md](building.md)). **No TECHO5 release is made for this Dot**, and
  the installer refuses one that isn't.
- Everything else as for the [Dot without a clock](install-crumpet.md#what-you-need), Windows included.

## Install

Do a dry run first. It checks the Dot, copies what will be replaced, makes the boot image, and writes nothing:

```
python3 tools/install-doebrite.py --mt8167 ~/echo-mt8167-installer --rootfs rootfs.tar.gz --inputs inputs --dry-run
```

When it asks for fastboot: unplug the Dot, hold the Action button, plug the power in, and let go when the ring stays
green. When it's done, unplug the Dot and plug it in again: Fire OS starts as before.

Then the same without `--dry-run`. It asks for a name and the Wi-Fi, shows what will go, and you type `ERASE`.

**Leave the USB wires on the board until TECHO5 has started once.** The Dot doesn't go back to Fire OS by itself.

The Home Assistant key is shown at the end and kept in `backups/<serial>/home-assistant.key`.

## The ways back

| What you want | What to run |
| --- | --- |
| Fire OS starts again, TECHO5 stays in slot B | `python3 tools/install-doebrite.py --mt8167 ~/echo-mt8167-installer --select a` |
| TECHO5 again | the same with `--select b` |
| Slot B as it was before TECHO5 | the same with `--restore` |

Keep Fire OS off the network, as on the [other Dot](install-crumpet.md#the-ways-back).

## What is different from the Dot without a clock

- **The loader stays Amazon's.** The unlock only makes the boot slots larger in the partition table, and each boot image
  is packed in a container that gets it started. `tools/linux/build-doebrite-image.py` makes it, using that project's
  own `doebrite_bootchain.py` and this Dot's loader. The installer checks both loaders and the table first.
- **TECHO5 goes in slot B only.** `--boot-slot a` is refused, so a Dot with a bad block in `boot_b` can't take it.
- **The mark** in a root filesystem made for this Dot is `etc/techo5/boards/doebrite`. Its device type is
  `A30YDR2MK8HMRV`.
- **The clock** is an LP5036 at address 0x30, with Amazon's `lp5036` driver. TECHO5 looks for that driver on every Dot.
  Its digits are wired like those of the Echo Dot 4th gen with clock, so the same code shows them.
- An update from Home Assistant is refused unless it has the mark. Official releases don't.

## If something goes wrong

| What it says | What to do |
| --- | --- |
| The unlock is not on this Dot | Run option 2 of echo-mt8167-installer. |
| The unlock was changed since this rescue system started | Unplug the Dot, plug it in again and run it again. |
| The loader is not the one the boot images are made for | Nothing was written. That project doesn't know this Fire OS version yet. |
| It was not made for this Dot | The root filesystem lacks the mark. Give your own with `--rootfs`. |
| Still waiting for the console, on Windows | A known problem: this Dot's console can show up without its serial number, and the installer then doesn't recognize it. TECHO5 is already installed by then. Look for the Dot in Home Assistant instead. |
| No Python with keystone | Run echo-mt8167-installer once, or use `--python`. |

The rest is in the [other guide](install-crumpet.md#if-something-goes-wrong).
