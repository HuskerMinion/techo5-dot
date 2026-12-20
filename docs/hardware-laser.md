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
| kernel/userspace | **32-bit ARM** (FIT `arch=arm`, kernel load 0x40008000) | 32-bit | 32-bit |
| storage | **eMMC** | SPI NAND (UBI) | raw NAND (UBI) |
| system | **ext4, system-as-root** | UBI/SquashFS | UBI/SquashFS |
| boot slots | **A/B on eMMC** | A/B on UBI | A/B on UBI |
| slot picker | **`misc` boot-control block** | `misc` UBI vol | no misc (count in store) |

**This is the key architectural point for the port:** laser's boot/storage model is **cannoli's A/B +
firebreak + TWRP-in-slot-B flow**, but on **eMMC with ext4** instead of UBI, on the **MT8512** SoC that
`brownie` already has a kernel/driver baseline for. So the port borrows the *installer flow* from
`install-cannoli.py` and the *MT8512 loader route* from `install-brownie.py` / `laser-os-builder`.

### eMMC partitions (confirmed on a unit, `/dev/block/platform/bootdevice/by-name`)

| name | dev | name | dev |
|---|---|---|---|
| boot_a | mmcblk0p10 | boot_b | mmcblk0p11 |
| system_a | mmcblk0p13 | system_b | mmcblk0p14 |
| uboot_a | mmcblk0p3 | uboot_b | mmcblk0p5 |
| misc | mmcblk0p8 | recovery | mmcblk0p16 |
| tee1 | mmcblk0p4 | tee2 | mmcblk0p6 |
| persist | mmcblk0p9 | userdata | mmcblk0p17 |
| cache | mmcblk0p15 | lk | mmcblk0boot0 (eMMC boot) |

boot_a/boot_b are 16 MiB each.

### The boot image is a U-Boot FIT (confirmed)

`boot_a`/`boot_b` are **FIT images** (magic `0xd00dfeed`), not Android boot images. Structure:

- `images/kernel-1`: type kernel, **arch arm**, compression none, load/entry **0x40008000** (32-bit).
- `images/ramdisk-1`: type ramdisk, **gzip**, load 0x48000000, with a `hash-1` of **algo sha256**.
- `images/fdt-1,3..7`: board-revision FDTs (Proto / 8512 Proto / HVT1 / EVT / EVT-1.1 …), load 0x44000000.
- `configurations`:
  - `conf-1` (default) = kernel-1 + **fdt-7**, **signed** (`sha256,rsa2048`, key `fireos-production`,
    `sign-images = "fdt","kernel"`). No ramdisk → normal boot is **system-as-root, dm-verity**
    (`skip_initramfs root=/dev/dm-0 ... /dev/mmcblk0p13`, verity disabled; see cmdline below).
  - `laser-mt8512` = same.
  - **`laser-mt8512-recovery`** = kernel-1 + fdt-7 + **ramdisk-1** (signed the same way). **This is the
    config that uses the ramdisk** — the one TWRP (and TECHO5's first build) ride.

**Key for the port:** the config signature covers only `"fdt","kernel"` — **the ramdisk is not signed**.
So replacing `ramdisk-1`'s data and recomputing its `hash-1` (sha256) yields a FIT whose signed kernel +
FDT still verify. That is exactly how TWRP boots on slot B, and what `tools/linux/build-laser-image.py`
does. The ramdisk is reached by booting the `-recovery` config, i.e. selecting slot B **with the
recovery trigger** (`tools/update_boot_laser.py select-b`).

Stock slot-A kernel command line (from `/proc/cmdline` on a unit):

```
console=ttyS0,921600n1 init=/init rootwait ro ... androidboot.hardware=mt8512
earlycon=uart8250,mmio32,0x11002000 androidboot.slot_suffix=_a skip_initramfs
root=/dev/dm-0 dm="system none rw,0 1 android-verity /dev/mmcblk0p13" androidboot.veritymode=disabled ...
```

So UART is **ttyS0 @ 921600 8N1**; the normal path sets `skip_initramfs` (our `-recovery` ramdisk path
does not).

### eMMC partitions (per-slot summary, from firebreak's laser route)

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
| Amplifier | **TI TAS5805M** (2 ch) | i2c `0-002d`, ALSA `Master TAS5805m Playback Volume A`/`B`; speaker = `aplay -D hw:0,1` (DL2 → ETDM2-out → amp) |
| Audio AFE | **MT8512 integrated** | `mt8512-afe-pcm` (built-in) + the audio DSP (`mt8512-adf-pcm`, needs `dsp_firmware.bin`); card 0 = `mtsndcard` once the DSP is up |
| Mics | **2× TLV320ADC5140** (7-mic array) | on the DSP's `i2c-ipi` bus (`2-004c`/`2-004e`); raw per-mic tap = `arecord -D hw:0,8 -f S32_LE -c 8 -r 96000` (ETDM1-in → UL8, fixed 96 kHz/8ch/32-bit DSP_A; ch0-3 = codec A). Stock does beamforming/denoise in the DSP. |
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
3. **Audio** — **working**, and it needs no custom module (not the `cannoli_hwfixup` analogue once assumed):
   it is a runtime bring-up done by [`rootfs-laser-sysb/usr/local/sbin/techo5-audio.sh`](../tools/linux/rootfs-laser-sysb/usr/local/sbin/techo5-audio.sh).
   The card deferred (`snd_soc_register_card -517`, `FE_HOSTLESS_VA not registered`) only because the
   **audio DSP never booted**: its firmware `dsp_firmware.bin` is loaded by a built-in one-shot initcall
   at ~0.5 s, which fails on a slot-B boot (our rootfs isn't mounted that early). The script adopts
   `dsp_firmware.bin` + `dsp_hal.ko`/`mt8512-dsp-hal-pcm.ko` from system_a, re-triggers the load via
   `/sys/devices/platform/dsp_fw_load/reload`, binds the deferred `adsp_pcm` to `mt8512-adf-pcm` (which
   registers `FE_HOSTLESS_VA`), and the card then registers with the TAS5805M + both ADC5140s. Output
   and raw mic capture both verified on a unit. **Speaker + raw mics work; DSP beamforming path TODO.**
4. **LED ring**: drive the two LP5036 over i2c, honour the `ledhven` power switches.

## Open questions (need a real laser unit)

- [ ] Exact DTB node names and the kernel command line U-Boot passes in slot B.
- [x] TAS5805M speaker + ADC5140 raw mic capture (done via `techo5-audio.sh`, no module needed).
- [ ] DSP beamformed/denoised mic path (GASRC → capture-manager → DSP), and codec B's 3 mics (slots 4-7).
- [ ] Whether the stock 8349 kernel has the SDIO Wi-Fi + i2c LED drivers as modules or needs a rebuild.
- [ ] GP712 `/dev/gp` + `ot-rcp` bring-up under Linux (Thread), if wanted.
- [ ] eMMC partition byte offsets confirmed against a unit's GPT (firebreak backs these up).
