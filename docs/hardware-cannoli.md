# Echo Dot 5th gen (2022) — `cannoli`

The Echo Dot 5th gen is a new machine for TECHO5: a MediaTek MT8519 with NAND under UBI, two boot slots,
and no eMMC. Fire OS stays in slot A, rooted by firebreak, and TECHO5 Linux runs from slot B when
Volume-Up is held at power-on. The daemon has its own build (`-tags dot,cannoli`). Everything here was
read off one unit on Fire OS 6.5.7.5 (NS6575/8349).

The hardware was explored in the open, in TECHO5's discussion
[#610, "Echo Dot 5th gen, 2022 (cannoli)"](https://github.com/HuskerMinion/techo5/discussions/610):
the board, the boot chain, the firmware generations, and what each step of the port found. Read it
before changing anything pinned below.

Installing: [install-cannoli.md](install-cannoli.md). Building the slot-B pieces:
[building.md](building.md).

## Identity

| Item | Value |
|---|---|
| Model (on the label) | C2N6L4 (2022) |
| Fire OS `ro.product.device` | `cannoli` |
| Firmware TECHO5 is pinned to | Fire OS 6.5.7.5, **NS6575/8349**, and 6575.1, **NS65751/8888** (same boot chain, a kernel rebuild; the first 8888 units run TECHO5, [#135](https://github.com/HuskerMinion/techo5-dot/issues/135)) |
| USB ids | Fire OS adb `1949:*` (Amazon), firebreak's TWRP `18d1:d001` ("Cannoli-TWRP"; `lsusb` may name it "Nexus 4 (fastboot)"), TECHO5's console `1d6b:0104` ("Echo Dot 5 Linux") |

## Board

| Item | Value |
|---|---|
| SoC / storage | MediaTek MT8519, NAND with UBI: 17 volumes, mostly in `_a`/`_b` pairs, with `userdata` and `cache` among them |
| Kernel | Amazon's 5.4.86 (`-ab0013323246848` on 8349, `-ab0013759592448` on 8888), 32-bit ARM, `MODVERSIONS` on and no module signing |
| Speaker amp | Maxim MAX98396 at i2c 3-0038 or, on some boards, a TI TAS2764 at i2c 3-003e; on eTDM2 at a fixed 96 kHz. Plays from `DL2 Playback` (card 0, device 1) |
| Speaker tuning | Fire OS's own chain, IIR rather than the Dot 3's FIR: a volume EQ (`VolEQ_10..100.cfg`), 16 biquads for the driver (`Singleton_DEQ.cfg`, about +17 dB at 60–120 Hz and −7 dB at 3 kHz over 1 kHz), then a 4-band limiter (200/900/5000 Hz) and a −0.1 dB full-band one from `AFE.cfg`. Slot B's `boot.sh` adopts `/vendor/etc/audio-algorithms` once from `system_a` (SquashFS, mounted through `ubiblock`) into the store; echod's `lib/asp` runs it as `asp.Cannoli` |
| Microphones | 3 mics on a TI TLV320ADC5140 (i2c 4-004c) or, on some boards, an AKM AK5704 (i2c 4-0010), over eTDM1, captured on `UL9` (card 0, device 9) without the HiFi5 DSP. ch0–2 are the mics, ch3 is unwired. Which hole is which channel is not known yet |
| Echo reference | the playback looped into the same capture: `O30 I40` / `O31 I41` put DL2 on UL9's channels 4 and 5 |
| LED ring | ISSI IS31FL3246 or, on some boards, TI LP5036 (i2c 0-0031; #780), 12 RGB LEDs as `<chip>:ledmod_0..11`. `ledmod_0` sits over the power socket; the numbers run clockwise from above |
| Light sensor | `tsl2540` (IIO, raw counts; lux from the unit's idme calibration) |
| Buttons / mute | CPLD `amzn_cpld` at i2c 4-0008: volume up 115, volume down 114, action 138; mute 113 and the privacy switch 14 |
| Wi-Fi / Bluetooth | MediaTek MT7663 on SDIO, through the unit's own Amazon modules. Bluetooth is `btmtksdio`'s raw `/dev/stpbt`, put behind `hci0` by `btbridge` |
| USB | none on the case. D+, D− and GND are on the 3×3 test pads under the rubber foot (firebreak's [cannoli guide](https://github.com/Gamer92000/firebreak/blob/main/docs/cannoli.md) shows them; without soldering, our 3D-printable [pogo-pin guide with a pin-depth spacer](https://makerworld.com/en/models/3842885-echo-dot-5th-gen-pogo-pin-pin-depth-spacer) holds pins on them); power comes from the 15 V adapter. If the D+ or D− pad has torn off, one owner soldered to the tinned points marked FL2, just above the pads, and USB worked ([#176](https://github.com/HuskerMinion/techo5-dot/issues/176)). We haven't tried it. |

On a slot-B boot U-Boot leaves the amplifier, the microphone converter and the LED driver disabled in the
device tree. `cannoli_hwfixup.ko` creates their devices from their nodes; of the two converters it makes
the one that answers and links the sound card to it, and the same for the two amplifiers. The amplifiers
share one reset line, which a recovery boot leaves asserted, so it is driven high while they are asked.
A TAS2764 also gets the `amp_temp` thermal zone, which the tree points at the MAX98396: without a zone
naming it, its driver's probe fails (`failed to register the thermal sensor -19`) and the card never
comes up. Fire OS's U-Boot makes the same two changes on those boards. The ring's chip is read first,
without writing to it: an LP5036 at 0x30-0x33 is known by its configuration registers (reserved bits 0,
DEVICE_CONFIG1 0x3c-0x3f), and anything else is taken as the IS31FL3246 at 0-0031. Its line in `dmesg`
says what it read and chose. To pick the ring by hand, build the image with the module's parameters,
which init-cannoli puts on its insmod line:

    python3 tools/install-cannoli.py ... --hwfixup-args ring=/soc/i2c@10019100/lp5036@31

(`ring=none` brings up no ring; an AW21036 board, not seen yet, needs `ring=` with its node.)

## Boot selection

- Slot A is Fire OS, rooted by firebreak's cannoli route (`uv run firebreak unlock --device cannoli`),
  with OTA updates turned off. Slot B is TECHO5 Linux.
- As firebreak installs it, slot B is chosen only by Volume-Up held at power-on, so every reboot from
  Linux lands in Fire OS: `reboot`, a restart from Home Assistant and an update's restart all start
  slot A. Power on holding Volume-Up to come back to Linux.
- Once `tools/cannoli-boot-default.py` has made TECHO5 the default, it is the other way around: a reboot
  from Linux comes back to Linux, and Fire OS needs Volume-Up held at power-on.

`misc` holds the slot record that firebreak's `select-a` and `select-b` loaders write with `bcb write`. It is
priority, tries and successful for each slot, and at offset 0x360 it reads `00 'ABB' 01` followed by one byte per slot:
4 bits of priority, 3 bits of tries, 1 bit for successful. After firebreak's install it is on A
(15/7/1, B 14/7/1). Volume-Up at power-on is a hook in slot A's U-Boot that loads `boot_b` without
changing the slot. Slot B's U-Boot has no hook. `tools/cannoli-boot-default.py` turns the hook around so
that TECHO5 boots by default ([install-cannoli.md](install-cannoli.md#booting-techo5-by-default-optional)).
Neither that path nor TECHO5 writes `misc`: the hook only sets U-Boot's in-memory `mtk_boot` (no `saveenv`),
and TECHO5's init never opens it. On the first unit, booting TECHO5 by default, the whole `misc` volume
read the same before and after a reboot, and the slot record still read A 15/7/1, B 14/7/1.

## Why 8349 and 8888, and what isn't reversible

- TECHO5's pins are 8349 and 8888, each with its stock boot FIT's sha256
  (`FIRE_OS_BUILDS` in `tools/linux/build-cannoli-image.py`): the installer stops on any other newer build
  with nothing written, and a unit's `boot_a` must be the stock FIT of the build it runs. Amazon's 8888
  update carries 8349's BL2, U-Boot, TEE, SCP and MCUPM byte for byte; only `boot` and `system` differ.
  Which builds firebreak's unlock (CVE-2026-46728 in U-Boot) works on is in firebreak's
  [cannoli guide](https://github.com/Gamer92000/firebreak/blob/main/docs/cannoli.md). Keep a unit off Wi-Fi
  until it is installed, so it takes no update past the build it is on.
- The Bluetooth modules and `cannoli_hwfixup.ko` are built against 8349's kernel. Every CRC they import is
  checked against the stock `boot.img`'s (`tools/linux/cannoli-kernel.sh`). 8888's kernel is a rebuild
  with the same configuration and every exported symbol's CRC the same (checked on 2026-12-17 against
  Amazon's 8888 update), so the same modules load on it; their vermagic carries 8349's release, which a
  `MODVERSIONS` kernel does not compare. Slot B on a unit whose slot A was rooted keeping 8888 runs
  8888's own kernel; the first such units boot TECHO5, with speaker, microphones and wake word working
  ([#135](https://github.com/HuskerMinion/techo5-dot/issues/135), TECHO5 discussion [#610](https://github.com/HuskerMinion/techo5/discussions/610)).
- The installer doesn't upgrade an 8888 unit it can read. The firebreak unlock it runs (a pinned
  firebreak) puts rooted 8349 in slot A whatever the unit ran, so a stock 8888 unit stops before it, with
  nothing written, and is rooted first with firebreak's own route ([its guide](https://github.com/Gamer92000/gamer-firebreak/blob/main/docs/cannoli.md#a-dot-on-build-8888) says which
  builds that route keeps). A locked unit (adb unauthorized or offline) can't be read before that
  unlock, so the installer asks for `8349` to be typed (or `--accept-8349`) before firebreak starts,
  accepting that slot A gets Fire OS 8349; anything else stops with nothing written. Root a locked
  8888 unit with firebreak's route before running the installer.
- An older unit, including the 2022 launch firmware, is brought up to 8349 with `firebreak cannoli-upgrade`
  and the four `brhgptlk` copies from the same OTA. **That is one-way:** the first 8349 TEE boot burns the
  anti-rollback eFuse.

## What it depends on

TECHO5 doesn't carry any of Amazon's code or firmware for this unit. The pieces come from these places,
and every image that holds Amazon's kernel or drivers is built on your computer for your unit:

| Piece | Where it comes from | What it's used for |
|---|---|---|
| [firebreak](https://github.com/Gamer92000/firebreak) | Gamer92000 | `unlock --device cannoli` (roots slot A with keyless adb, puts headless TWRP in slot B, and upgrades older launch firmware + `brhgptlk` to 8349 after asking) and `stock --device cannoli` |
| [twrp_device_amazon_cannoli](https://github.com/Gamer92000/twrp_device_amazon_cannoli) | Gamer92000 | Publishes the pinned TWRP ramdisk, `adbd`, `ubivol` and SELinux policy tool that firebreak downloads |
| [TECHO5](https://github.com/HuskerMinion/techo5) | HuskerMinion | `echod` (`-tags dot,cannoli`) and `btbridge` |
| Amazon's GPL kernel source | [amazon.com/echonotices](https://amazon.com/echonotices) | The kernel tree the modules build against: `Echo_Dot_5th_Gen_src-6.5.7.1-20251027` (every CRC matches), with the full `6.5.5.5-20221208` drop for the files the newer one lacks; or the release's `techo5-cannoli-bt-modules-source.tar.xz`, the same tree already filled ([building.md](building.md#kernel-modules)) |
| The 8349 OTA | [FTVDB's record](https://ftvdb.com/echo/firmware/com.amazon.cannoli.android.os/0bf96b3cd8fca30fdd12f61208e44d76-13323246980-fire-os-6-5-7-5-ns6575-8349-2026-10-27/) (`update-kindle-cannoli-NS6575_user_8349_0013323246980.bin`, MD5 `0bf96b3cd8fca30fdd12f61208e44d76`) | Downloaded and verified by firebreak during `unlock --device cannoli` (and kept in `~/.cache/firebreak/cannoli-parts/`) |
| Alpine Linux armv7 | Alpine's mirrors, pinned in `tools/linux/packages-*.txt` | The rescue ramdisk and the root filesystem, BlueZ and bluez-alsa |

`tools/linux/kcrc.py`, which reads the stock kernel's CRCs out of `boot.img`, comes from
[echo-dot-assist](https://github.com/Gamer92000/echo-dot-assist) and is carried here under its MIT
license (NOTICE), so no checkout of it is needed. Its cannoli notes (the BL2 copies, the lux calibration)
were the first exploration of this unit.
