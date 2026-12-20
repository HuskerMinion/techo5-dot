# Installing TECHO5 on the Echo 4th gen (laser) — plan

> **Status: in progress. The installer is a scaffold — it detects the unit, gates on identity/build and
> prints the plan under `--dry-run`, but it does not yet build or write a TECHO5 image.** The hardware
> bring-up it depends on (kernel/DTB from the unit, the TAS5805M + MT8512-AFE audio fixup, the MT7663
> Wi-Fi/BT adopt, the LP5036 LED ring) is not written yet. See
> [hardware-laser.md](hardware-laser.md) for the map and the open questions.

The Echo 4th gen (laser) is eMMC with A/B slots. The plan mirrors the Echo Dot 5th gen (cannoli): keep
(rooted) Fire OS in **slot A** as the way back, put **TECHO5 Linux in slot B**, built on the host from
the unit's own kernel, drivers and firmware (Amazon's — never redistributed).

## First build: boot + USB console

The first milestone is deliberately small: **get the unit's U-Boot to boot our ramdisk from slot B and
give a root shell over USB.** Once there's a shell, the rest (mount the ext4 root, audio, LEDs, Wi-Fi,
Thread) is brought up interactively instead of blind. To that end:

- [`tools/update_boot_laser.py`](../tools/update_boot_laser.py) — reads/writes the `misc` boot-control
  block to select slot B and set the recovery trigger. **Implemented and covered by `--self-test`.**
- [`tools/linux/init-laser`](../tools/linux/init-laser) — a bring-up ramdisk: it brings up the USB-ACM
  console (and a UART shell), prints what the kernel gave it (UDC, eMMC `by-name` partitions, cmdline),
  and stays as a rescue shell. It does **not** `switch_root` and never writes a slot, so a first boot
  can't brick or loop. **Written; needs a real unit to exercise.**
- [`tools/linux/build-laser-image.py`](../tools/linux/build-laser-image.py) — takes the unit's own boot
  FIT and swaps `ramdisk-1` for ours, recomputing the sha256 `hash-1` and leaving the signed kernel +
  FDTs byte-for-byte (the ramdisk is unsigned, so the config signature still verifies — TWRP's trick).
  **Implemented, `--self-test` passes, and verified against a real `boot_a` dump** (kernel/fdt-7
  preserved, ramdisk+hash swapped, recovery config intact, `dtc` re-reads the output).

### Remaining before a first boot can be attempted

1. A **32-bit ARM `busybox.static`** (the kernel is `arch=arm`) placed in `tools/linux/rootfs-laser/`
   next to `init-laser`, so the ramdisk has a PID-1 interpreter. (Alpine armhf/armv7 busybox-static,
   fetched at build time like the other boards' — never committed.)
2. Pack `rootfs-laser/` → `ramdisk.cpio.gz` and build the FIT:
   `build-laser-image.py --template <boot_a dump> --ramdisk-dir rootfs-laser/ --out boot_b.fit`.
3. On the unit (in TWRP or rooted Fire OS): write `boot_b.fit` to `boot_b` (mmcblk0p11), set the misc
   block with `update_boot_laser.py select-b`, power-cycle, and watch for the USB-ACM console
   (`1d6b:0104`, "Laser-TECHO5 console"). Slot A is untouched; firebreak restores slot B if needed.

## Prerequisites

- The unit **rooted by firebreak** (`firebreak unlock --device laser`), which also leaves **TWRP in
  slot B** — the write path this installer uses. (If you followed the laser runbook, this is done.)
- `firebreak` / `gamer-firebreak` and `laser-os-builder` checked out beside this repo, as brownie needs.
- Linux host with Python 3, `adb`, `fastboot`, `mksquashfs`/`mke2fs`, `cpio`.
- USB data brought out to the board pads (laser has no usable case USB data — see the laser runbook).

## Intended flow (mirrors `install-cannoli.py`)

```
python3 tools/install-laser.py --firebreak ../gamer-firebreak --dry-run
python3 tools/install-laser.py --firebreak ../gamer-firebreak \
    --rootfs techo5-laser-rootfs-<version>.tar.gz --wifi "My network" --ssh-key ~/.ssh/id_ed25519.pub
```

1. **Find the unit and what it runs** — stock Fire OS (setup mode), rooted Fire OS (slot A), TWRP (slot
   B), or the RAM fastboot — and read its Fire OS build.
2. **Gate on identity + build** — `ro.product.device == laser`, model `AEOLS`/`L4S3RE`, build
   **NS6575 / 8349** (the only verified build). Anything else stops.
3. **Root if needed** — run `firebreak unlock --device laser` (skipped if already rooted + TWRP present).
4. **Back up** slot A, slot B, `misc` and the Wi-Fi/BT firmware read-only first (firebreak already does
   most of this; its backup dir is reused).
5. **Build slot B's image on the host** — kernel/DTB from the unit's 8349 boot image, TECHO5 ramdisk
   (`init-laser`), `laser_hwfixup.ko` for the TAS5805M + MT8512 AFE, the MT7663 Wi-Fi/BT payload.
   *(build-laser-image.py — not written yet.)*
6. **Ask** for name, Wi-Fi and Home Assistant key (shared with `install-dot.py`).
7. **Write** `boot_b`, `system_b`, then the `misc` boot-control block for slot B (recovery trigger +
   slot-B nibble), each read back. Slot A, the LK, the TEEs and userdata are never written.
8. **Boot slot B** and wait on the USB console for a healthy boot.

`--dry-run` does 1, 2 and prints 4–7 without writing. `--select-a` writes only `misc`'s slot-A block
(the way back to Fire OS).

## Why slot B / eMMC differs from cannoli

- laser is **ext4 system-as-root on eMMC**, not UBI — the ramdisk mounts `boot_b`/`system_b` as block
  devices (`mmcblk0p*`), and the store/try-count can live in `misc` or on `userdata` (TBD; cannoli had
  no misc and kept the count in the store — laser *does* have misc, so it can use it like brownie).
- The slot picker is the real `misc` boot-control block (see hardware-laser.md), so no UBI volume
  juggling.

## Not done yet (tracked in hardware-laser.md "Open questions")

- `tools/linux/build-laser-image.py`, `tools/linux/init-laser`, `tools/linux/rootfs-laser/`
- `tools/linux/laser_hwfixup` (TAS5805M + AFE) and its build script
- `tools/update_boot_laser.py` (the `misc` block writer/reader) + tests
- confirming partitions/offsets, DTB nodes and the slot-B kernel command line on a real unit
