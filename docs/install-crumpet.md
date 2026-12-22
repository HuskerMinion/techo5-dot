# TECHO5 on the Echo Dot 3rd gen, 2019 refresh (`crumpet`)

**There is no installer for this Dot yet.** One unit has been installed by hand and runs TECHO5 from its own
storage. This page says what an install puts where, how the unit updates, and the ways back. The board itself is in
[hardware-crumpet.md](hardware-crumpet.md).

## What an install does

The unit is unlocked first with [echo-mt8167-installer](https://github.com/Devily0204/echo-mt8167-installer), which
needs wires on the board's USB test points. Keep the full backup it makes. The rest runs from that project's rescue
system, started in memory from fastboot, and touches three things:

1. **`system_b`** is emptied and mounted as UBIFS (`compr=zlib`). The store goes in it, laid out as `slotctl`
   expects, with the root filesystem in `slots/a`. Fire OS runs from `system_a` and does not need it.
2. **`boot_b`** gets the image `tools/linux/build-crumpet-image.py` makes from the unit's own `boot_a`.
3. **`misc`** selects slot B, last of all.

`boot_a`, `system_a` and Fire OS's `userdata` stay as they were. At its first start TECHO5 copies the Wi-Fi driver,
firmware and speaker tuning from `system_a`: nothing of Amazon's is in the release.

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
- **A boot image that does not start:** the loader does not change slots by itself. Hold the Action button at
  power-on for fastboot, start the rescue system in memory, and select slot A in `misc`.
- **Fire OS:** the same, from fastboot. Selecting A and B was tried on the unit in both directions; starting
  Fire OS again after TECHO5 was installed was not.

## Not done yet

- `install-crumpet.py`.
- Bluetooth audio: the modules have to be built for the 32-bit kernel.
- Not tested: 5 GHz Wi-Fi, Spotify Connect, AirPlay, the Bluetooth proxy, a rollback on the unit itself (it was
  tried in a container), and a second unit.
