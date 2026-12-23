# Echo Dot 3rd gen, 2019 refresh — `crumpet`

The 2019 refresh of the Echo Dot 3rd gen has the 2018 one's sound card, microphones, ring and keys, on other
storage and with half the memory. TECHO5 runs on it with the Dot 3's daemon (`-tags dot,donut`) and the
Dot 3's root filesystem; the boot image and the storage are its own. Everything here was read off one unit on
Fire OS 6.5.6.5. [install-crumpet.md](install-crumpet.md) says what goes where and how it updates.

## Identity

| Item | Value |
|---|---|
| Model (on the label) | C78MP8 (2019) |
| Fire OS product / model | `crumpet` / `AEOCP` |
| `/proc/idme/device_type_id` | `A1RABVCI4QCIKC` (what the ramdisk and the daemon go by) |
| Fastboot | USB `0bb4:0c01`: hold the Action button at power-on; the ring turns green |

## Board

| Item | Value |
|---|---|
| SoC | MediaTek, the 2018 Dot 3's family: the kernel's drivers are `mt8167`'s and its sound card is `mt8516-soc-card` |
| Memory | 256 MB (233,532 kB seen by Linux, about 183,000 kB available with TECHO5 running) |
| Storage | raw NAND with 256 KiB erase blocks, UBI over it |
| Kernel | Amazon's **4.4.22+, 32-bit** (the 2018 Dot 3's is 64-bit); no Bluetooth stack of its own ([Bluetooth](#bluetooth)) |
| Speaker, microphones, echo reference, ring, keys, mute | as the [Echo Dot 3rd gen](hardware-donut.md) |
| Mute latch | its state comes back on GPIO 108, whose pull-up `boot.sh` turns off: started from flash the pin has it on, and the latch cannot pull it down |
| Wi-Fi and Bluetooth | `wlan_mt76x8_sdio_prealloc.ko`, `wlan_mt76x8_sdio.ko` and `btmtksdio.ko`, from the unit's own Fire OS |

## Partitions

| MTD | Name | Size | TECHO5 |
|---|---|---|---|
| 2, 3 | `lk_a`, `lk_b` | 1.5 MiB each | not touched |
| 6 | `idme_nand` | 2 MiB | read only |
| 9 | `misc` | 2 MiB | the install selects slot B here; TECHO5 itself never writes it |
| 13 | `boot_a` | 15.25 MiB | not touched (Fire OS) |
| 15 | `boot_b` | 15.25 MiB | the unit's kernel with TECHO5's ramdisk |
| 16 | `persist` | 8 MiB | not touched |
| 17 | `userdata` | 447.5 MiB | the UBI container below |

The volumes in it, in logical blocks of 253,952 bytes:

| Volume | Blocks | TECHO5 |
|---|---|---|
| `system_a` | 538 | Fire OS's system, a SquashFS; read for the drivers, firmware and speaker tuning |
| `system_b` | 538 | TECHO5: one UBIFS volume, `compr=zlib` |
| `cache` | 32 | not touched |
| `userdata` | 638 | not touched (Fire OS's) |

## Boot

The loader that [echo-mt8167-installer](https://github.com/Devily0204/echo-mt8167-installer) puts on the unit reads
the slot from `misc` and boots an Android boot image. It does not fall back to the other slot. It gives the
kernel Fire OS's command line, where `skip_initramfs`, `root=` and `dm=` would make it ignore a ramdisk; that
project's slot-entry stub, a page in front of the kernel, blanks them. The ramdisk may take 4 MiB.
`tools/linux/build-crumpet-image.py` checks all of this before it writes an image.

## Bluetooth

`btmtksdio.ko` gives the raw H4 device, as on the 2018 Dot 3. That one's Bluetooth modules are 64-bit and do not load
here, so the image carries the same four built for this kernel in `/usr/lib/techo5/modules/crumpet`
(`tools/linux/build-crumpet-bt-modules.sh`). From there on it is the 2018 Dot's stack: `btbridge`, BlueZ and bluez-alsa on
`hci0`.

The kernel checks a module's version string and nothing else, and it has no configuration in it. A module built for
other options would load and then read the wrong fields. So the build follows the structures as the kernel's own code
uses them, read out of a unit's `boot_a`:

- The source is the Echo Input's, as for the 2018 Dot, with what a 32-bit build needs from mainline 4.4.22.
- The Bluetooth code is newer than the kernel. It is the same maintained code from the Civil Infrastructure Platform's
  4.4 (`v4.4.302-cip116`) as on the [2018 Dot](hardware-donut.md#bluetooth). To update it, change `CIP_TAG` and
  `CIP_COMMIT` in both build scripts.
- `bt-modules/crumpet.patch` adds `ptracer_cred` to `task_struct`. The shipped kernel has it and the published source does
  not. It moves the credentials after it, which Bluetooth sockets read. It also
  lets the modules count preemption themselves, so they do not need two functions that only some builds of the kernel
  have.
- `bt-modules/crumpet.fragment` has the options in which the kernel differs from `cupcake_defconfig`.

A Fire OS version with another kernel build may need this looked at again. The one it was made from is 6.5.6.5's.
