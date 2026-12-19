# Echo 4th gen (laser) — hardware map

> **Status: port in progress, nothing here has booted TECHO5 yet.** This document records what the
> hardware is, gathered from the stock firmware (NS6575 / build 8349), the `echo-dot-assist` laser
> device port, and firebreak's laser route. It is the groundwork for a TECHO5 Linux port; the figures
> that are marked *unverified* still need a real unit to confirm.

The **Echo 4th gen** (2020, the sphere) is codename **`laser`**, model **L4S3RE**, `ro.product.model`
**AEOLS**, `ro.product.device` **laser**. It is a different machine from the Echo *Dot* 4th gen
(`brownie`, the puck) that already has a TECHO5 port — they share the SoC but little else.

## SoC and storage

| | laser (Echo 4th gen) | brownie (Dot 4) | cannoli (Dot 5) |
|---|---|---|---|
| SoC | **MediaTek MT8512** | MT8512 | MT8169 |
| userspace | 64-bit (aarch64) | 32-bit | 32-bit |
| storage | **eMMC** | SPI NAND (UBI) | raw NAND (UBI) |
| system | **ext4, system-as-root** | UBI/SquashFS | UBI/SquashFS |
| boot slots | **A/B on eMMC** | A/B on UBI | A/B on UBI |
| slot picker | **`misc` boot-control block** | `misc` UBI vol | no misc (count in store) |

**This is the key architectural point for the port:** laser's boot/storage model is **cannoli's A/B +
firebreak + TWRP-in-slot-B flow**, but on **eMMC with ext4** instead of UBI, on the **MT8512** SoC that
`brownie` already has a kernel/driver baseline for. So the port borrows the *installer flow* from
`install-cannoli.py` and the *MT8512 loader route* from `install-brownie.py` / `laser-os-builder`.

### eMMC partitions (from firebreak's laser route)

Per-slot: `uboot_a`/`uboot_b`, `boot_a`/`boot_b`, `system_a`/`system_b`. Shared: `misc`, `userdata`,
`persist`, `idme`, `tee1`, `tee2`, `lk`, `preloader`.

- Fire OS lives in **slot A**; firebreak's `unlock --device laser` roots it and writes **TWRP into slot
  B's boot image**. TECHO5 would take **slot B** (boot_b + system_b), leaving rooted Fire OS in slot A
  as the way back — exactly cannoli's arrangement.
- `misc` is `mmcblk0p8` (1024 bytes to the kernel, 0x80000 to fastboot).

### `misc` boot-control block (from firebreak `docs/laser.md`)

The LK reads its slot decision from the end of `misc`'s first `0x368` bytes:

- magic `0x42424100`, an init byte, one flags byte per slot.
- priority = **inverted** low nibble (`0xE` selected, `0xF` not); tries = bits 4–6; bit 7 = slot
  marked successful.
- To boot a slot: write its nibble, three tries, both slots successful.
- Slot B also gets the recovery trigger — the bytes `boot-recovery` at the block's start — to enter
  TWRP/recovery; slot A gets nothing there.

## Peripherals (from `echo-dot-assist/devices/laser/board.c`, measured against stock)

| Function | Part | How it appears |
|---|---|---|
| Amplifier | **TI TAS5805M** (2 ch) | ALSA `Master TAS5805m Playback Volume A`/`B` |
| Audio AFE | **MT8512 integrated** | `mt8519-afe-pcm`: DL6→O00/O01→PCM1→O02/O03→UL5; card 0 has DL6 + UL5 |
| Mics | 7-mic array via AFE | stock mixer (`PuffinApp`) does the beamforming; Linux gets raw capture |
| Wi-Fi + BT combo | **MediaTek MT7663** | Wi-Fi `wlan_mt76x3_sdio` (gen4m) over SDIO; BT `btmtksdio`, `/dev/stpbt`; fw `mt7663_patch_e2_hdr.bin` |
| LED ring | **2× LP5036** (24 LEDs) | `/sys/class/leds/lp5036:ledmod_0..23/color`; power switches `ledhven` at i2c `0-0030` and `0-0031` |
| Light sensor | **TSL2572** | i2c `2-0039`, IIO `iio:device1` (`calibrated_lux`) |
| Thread/Zigbee | **Qorvo GP712** | `gp712_*.ko` on `/dev/gp`; Amazon `ot-rcp` |
| PMIC / power | MediaTek MT6357-class | `CONFIG_MTK_PMIC`; mains-powered, no battery |

Wi-Fi is the **same MT76x3/MT7663 family as cannoli**, so cannoli's driver, firmware-adopt path and the
`iwpriv wlan0 driver ENFORCE_POWER_MODE 0` keep-awake command all apply here.

## What the Linux image needs built on-host (never redistributed)

As with cannoli/brownie, every Amazon binary is built on the host from the unit's own firmware — nothing
of Amazon's ships in a TECHO5 release:

1. **Kernel + DTB** for MT8512 laser, from the 8349 OTA's boot image (the unit's own, signed) — only the
   ramdisk is TECHO5's.
2. **Wi-Fi/BT**: MT7663 `wlan_mt76x3_sdio` + `btmtksdio` modules and `mt7663_*` firmware, adopted from
   the unit.
3. **Audio bring-up** (`laser_hwfixup.ko`, TODO): register the **TAS5805M** amp and route the MT8512 AFE
   (DL6/UL5) so there is sound and capture — the analogue of `cannoli_hwfixup`. **Not yet written; needs
   a unit.**
4. **LED ring**: drive the two LP5036 over i2c, honour the `ledhven` power switches.

## Open questions (need a real laser unit)

- [ ] Exact DTB node names and the kernel command line U-Boot passes in slot B.
- [ ] TAS5805M init sequence / mixer path for Linux ALSA (the hwfixup).
- [ ] Whether the stock 8349 kernel has the SDIO Wi-Fi + i2c LED drivers as modules or needs a rebuild.
- [ ] GP712 `/dev/gp` + `ot-rcp` bring-up under Linux (Thread), if wanted.
- [ ] eMMC partition byte offsets confirmed against a unit's GPT (firebreak backs these up).
