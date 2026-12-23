# TECHO5 on the Echo Dot 3rd gen, 2019 refresh (`crumpet`)

**First time?** [setup-crumpet.md](setup-crumpet.md) goes step by step from a Dot as Amazon sold it, unlock included.

`tools/install-crumpet.py` takes a C78MP8 that was unlocked with
[echo-mt8167-installer](https://github.com/Devily0204/echo-mt8167-installer) from Fire OS to TECHO5 in one run.
**It has been run on one Dot, from macOS,** over the TECHO5 that was already on it. That one and three more went from
Fire OS to TECHO5 [by hand](#installing-by-hand), with the same steps; the installer's own first install was tried only
against copies of one unit's flash. The board itself is in [hardware-crumpet.md](hardware-crumpet.md).

The Dot has two boot slots:

- **Slot A** stays Fire OS. Nothing writes it.
- **Slot B** is TECHO5. The Dot starts it once `misc` selects it, which is the installer's last write. Until then,
  an install cut short leaves a Dot that starts Fire OS, and running the installer again starts over.

## What you need

- **The Dot unlocked with echo-mt8167-installer**, with its wires still on the board's USB test points and the Dot's
  own power adapter. Keep the full backup it makes: the installer copies only what it replaces.
- **The folder it was unlocked with.** The first run makes `crumpet-recovery.bin` in it, the rescue system the
  installer starts in the Dot's memory. Its flash tools are used too, checked against that project's own list.
- **Linux or macOS** with Python 3 and `adb`. The way into the rescue needs pyusb: the installer looks for it in that
  folder's `.venv`, then in the Python it runs in, or takes one with `--python`. Windows has not been tried.
- **A TECHO5 release made for this Dot too.** Older ones are refused before the Dot is touched.
- 200 MB free for the copies.

The model with a clock (`doebrite`) is another board: the installer stops if it finds one.

## Run it

```
python3 tools/install-crumpet.py --mt8167 ~/echo-mt8167-installer
```

It asks for a name, the Wi-Fi network and its passphrase, then for the Dot in fastboot: unplug it, hold the Action
button, plug the power in, and let go when the ring stays green. It asks once more before erasing anything. At the
end, unplug the Dot and plug it in again with no button held. The installer watches the first start on the USB console.
It keeps the Home Assistant key in `backups/<serial>/`, and shows it.

- `--dry-run` does everything up to the first write: the download, the checks, the copies and the boot image.
- `--name`, `--wifi`, `--wifi-passphrase-file` and `--force` answer its questions from a script. `--no-wifi` writes
  no network; `tools/set-wifi.py` sets one later over USB.
- `--let-home-assistant-add` writes no key: the first Home Assistant to add the Dot sets one, within 30 minutes of
  its first start on the network.
- `--ssh-key` allows an SSH key.
- `--rootfs` and `--inputs` install your own build instead of a release ([building.md](building.md)).
  `--any-packages` goes with them, when the packages are not the versions this copy of the tools lists.
- `--select a` only makes the Dot start Fire OS again, and `--select b` TECHO5.
- `--restore` puts slot B back as it was before TECHO5, from the copies in `backups/<serial>/`.

**Leave the USB wires on the board until TECHO5 has started once.** Slot B is marked as one that works, so the Dot
does not go back to Fire OS by itself if TECHO5 does not start. `--select a` does that, over those wires.
Keep Fire OS off the network then ([the ways back](#the-ways-back)).

There is no `--for-someone-else`: a Dot installed that way gets its network over a Bluetooth connection, and on this
one TECHO5 can only listen for Bluetooth LE yet. To give one away, use `--wifi` with the new owner's network and `--let-home-assistant-add`.

The installer stops before it writes anything when the unlock is not on the Dot, when a boot slot has a bad block, and
when some part of the flash does not read. It looks for the unlock itself in `tee1` and the preloader, because the
rescue system starts on a Dot without it too.

If Fire OS runs from slot B, it stops as well. Run it with `--select a`, see that Fire OS
starts from slot A too, off the network, and then install.

Running it on a Dot that has TECHO5 installs afresh: its settings and Wi-Fi go. If the key is still in
`backups/<serial>/`, it is used again.

## What an install does

Everything runs from the rescue system, with nothing of the flash mounted at the start, and touches three things:

1. **`system_b`** is emptied and mounted as UBIFS (`compr=zlib`). The store goes in it, laid out as `slotctl`
   expects, with the root filesystem in `slots/a`. It is then mounted again and every file read back. Fire OS runs
   from `system_a` and does not need it.
2. **`boot_b`** gets the image `tools/linux/build-crumpet-image.py` makes from the unit's own `boot_a`, and is read
   back. `boot_a` can differ between two Dots of this model, so never reuse another Dot's image.
3. **`misc`** selects slot B, last of all, and has it marked as one that works. Without that mark the
   preloader takes one of the slot's tries (seven at most) at every start, good or not. With none left it sets the
   slot's priority to 0 and starts slot A from then on. This is from the preloader's code, not seen on a unit. Fire OS
   marks its own slot once it is up; TECHO5 does not write `misc`. Only the two slots' bytes may change in its record.

Before writing, `boot_a`, `boot_b`, `misc` and Fire OS's `system_b` are copied to `backups/<serial>/`, each checked
against the Dot. `boot_a` and `system_a` are read again after each step and have to be as they were; Fire OS's
`userdata` is never mounted. At its first start TECHO5 copies the Wi-Fi driver, firmware and speaker tuning from
`system_a`: nothing of Amazon's is in the release.

## Installing by hand

kasterby posted [every command in order](https://github.com/HuskerMinion/techo5-dot/issues/163#issuecomment-7967844946),
used on two units. JimmyLieb followed them on a fourth.

Before you write anything, run `/sbin/crumpet-bcb.sh status` in the rescue system. If slot B is active, Fire OS runs
from B. Make sure `boot_a` and `system_a` hold a full Fire OS first, because the install empties `system_b`.

| When | What to do |
|---|---|
| `install_bootchain.py` stops and asks for `--dummy-meid` | Add `--dummy-meid`. `install_echo.py --bootchain-only` adds it for you. |
| The root filesystem is unpacked | Set the store's folders to `0755` and its small state files to `0644` before you unmount it. The rescue system makes new folders writable by everyone. |
| Flashing `boot_b` says "Refusing to overwrite active slot" | Slot B is active. Run `/sbin/crumpet-bcb.sh activate a`, then flash `boot_b` again. |
| Everything is written | Run `/sbin/crumpet-bcb.sh activate b`, then `/sbin/crumpet-bcb.sh mark-success b`. |
| The first start has no Wi-Fi | Connect to the Dot's USB console and run `wifi-set "name" "passphrase"`. |

## Updates

A release for this Dot is the Dot 3's (`arm-donut`), and says it was made for this one too: its root filesystem has
the file `etc/techo5/boards/crumpet`. The daemon refuses one without it and changes nothing.

Updates come from the release's per-file pack, as on the
[Echo Dot 5th gen](install-cannoli.md#updates-from-the-changed-files-only-delta). The other slot is built from the
files that changed, with hard links to the rest, and boots on trial. If it does not become healthy in two starts,
`slotctl` goes back to the slot before it. If the pack cannot be used, the daemon tries the tarball. With
both slots in use that rarely fits, and is refused with nothing changed; where it fits, the ramdisk replaces the
running slot at the next start, with no older one to go back to.

## Room for updates

`system_b` holds 124.6 MB. A root filesystem works out at about 48 MB of flash, and an update was measured at about
23 MB more, since most of its files are shared with the other slot. TECHO5 counts what it writes at 60 percent of its
size here; on the unit it took 49 to 52 percent. With both slots in use, the updater's own count leaves about 12 MB to
spare for the next update.

`rescue-net/` in the store is `wpa_supplicant` and its libraries, for the ramdisk's rescue. They are hard links to a
slot's files and take no room.

## The ways back

- **A slot that does not start:** the ramdisk goes back to the other one, as above. After five starts in a row that
  never became healthy it stays in rescue: a root shell on the USB console, and SSH if a key was saved.
  `techo5-retry` tries again.
- **A boot image that does not start:** the loader does not change slots by itself. Run the installer with
  `--select a`: hold the Action button at power-on for fastboot, as for the install.
- **Fire OS:** the same, and `--select b` to return. On the unit Fire OS started, and TECHO5 after it, with its settings
  as they were. **Keep Fire OS off the network.** Amazon's updates go to the slot that is not running, which is TECHO5's,
  and one can take the unlock off too. The update blocker of echo-mt8167-installer may not be in slot A: when both slots
  held the same Fire OS, the unlock patched the one that was not running and switched to it.
- **Fire OS in slot B too, as before TECHO5:** `--restore`, with the Dot in fastboot as for the install. It selects slot
  A, writes `system_b` and `boot_b` from the copies in `backups/<serial>/`, reads both back, and puts the two slots'
  bytes back in `misc`. The copies are `system_b.img`, `boot_b.img` and `misc.img`, each with its checksum in a
  `.sha256` file beside it; it stops if one is missing, damaged or holds TECHO5. It stops as well when slot B has a Fire OS
  in it that starts or is not the one of the copies: it may be a newer one, from an update of Amazon's. If slot A's mark in
  `misc` is better now than in the copy, it stays. It was tried on copies of one unit's flash, not on a unit yet.

## Not done yet

- `install-crumpet.py` on a Dot that has only Fire OS, and on Linux and Windows.
- Bluetooth audio: the modules have to be built for the 32-bit kernel.
- Setup over Bluetooth, which needs the same modules. The Bluetooth proxy works without them: with it on, Home Assistant
  heard 54 devices through the unit in 8 seconds. It only listens, and makes no connections.
- Not tested: Spotify Connect, AirPlay, and a rollback on the unit itself (it was tried in a
  container).
