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
  block to select slot B and set the recovery trigger. **Implemented, `--self-test` passes, and its
  `select-b` output verified byte-identical to firebreak's `misc_image("b", recovery=True)` and to
  the block actually flashed on hardware.** (Layout: magic `0x42424100` at `0x360`, then slot B byte
  at `0x365`, slot A byte at `0x366`; active = `0xBE`, inactive = `0xBF`.)
- [`tools/linux/init-laser`](../tools/linux/init-laser) — a bring-up ramdisk: it brings up the USB-ACM
  console (and a UART shell), prints what the kernel gave it (UDC, eMMC partitions, cmdline),
  and stays as a rescue shell. It does **not** `switch_root` and never writes a slot, so a first boot
  can't brick or loop. **Exercised on hardware 2026-12-19 — boots to a root shell over USB.**
- [`tools/linux/build-laser-image.py`](../tools/linux/build-laser-image.py) — takes the unit's own boot
  FIT and swaps `ramdisk-1` for ours, recomputing the sha256 `hash-1` and leaving the signed kernel +
  FDTs byte-for-byte (the ramdisk is unsigned, so the config signature still verifies — TWRP's trick).
  **Implemented, `--self-test` passes, and verified against a real `boot_a` dump** (kernel/fdt-7
  preserved, ramdisk+hash swapped, recovery config intact, `dtc` re-reads the output).

### First-build status

1. ✅ **32-bit ARM `busybox.static`** (the kernel is `arch=arm`) in `tools/linux/rootfs-laser/bin/`,
   fetched by `fetch-laser-busybox.sh` (Alpine v3.24 armv7 `busybox-static-1.37.0-r32`, the same
   Alpine branch/arch the 32-bit boards use). Third-party binary, **not committed** — regenerated on
   demand; the fetcher pins apk sha256 `dc99b8af…` and verifies the result is `ELF 32-bit ARM`.
2. ✅ **`boot_b.fit` assembled and validated** (not yet flashed). Built with
   `build-laser-image.py --template <boot_a dump> --ramdisk-dir rootfs-laser/ --out boot_b.fit`.
   Verified against the unit's own `boot_a`: all 8 FDTs and the 6.6 MB signed `kernel-1` are
   **byte-identical**; the `configurations` subtree (rsa2048 sigs) is **untouched**; only
   `ramdisk-1` is swapped (3.3 MB Amazon → 630 KB ours) with a recomputed, matching `sha256`;
   `dtc` re-parses the image; the embedded ramdisk unpacks to `/init` + `/bin/busybox.static`.
   The FIT lives outside the repo (`…/laser/build-laser/boot_b.fit`) — it embeds Amazon's signed
   kernel, so it must not be committed/redistributed.
3. ✅ **Flashed and booted (2026-12-19, unit `<your-unit>`).** From rooted Fire OS over adb:
   `boot_b.fit` → `boot_b` (mmcblk0p11) and `misc_image("b", recovery=True)` → `misc` (mmcblk0p8),
   both read back and verified, then power-cycled. U-Boot read slot B's FIT, verified Amazon's signed
   kernel + fdt-7, honored the `boot-recovery` trigger, ran the `laser-mt8512-recovery` config and
   loaded **our ramdisk**. The USB-ACM console came up (`1d6b:0104`, iProduct `Laser-TECHO5 console`,
   `/dev/ttyACM0`) with a **root shell** (`uid=0`). `/proc/cmdline` confirms `slot_suffix=_b`,
   `init=/init`, `root=/dev/ram0` on the stock `4.9.77+ armv7l` kernel; the eMMC enumerates fully
   (DG4008 7.28 GiB, `mmcblk0p1`–`p17`). **First-build goal — boot + USB — met.**
4. ✅ **Alpine on system_b + `switch_root` (2026-12-19).** [`build-laser-sysb.sh`](../tools/linux/build-laser-sysb.sh)
   builds an Alpine armv7 (armhf) root filesystem as a populated ext4 image sized to `system_b`
   (`mmcblk0p14`, 1000 MiB), under `fakeroot` so files are root-owned, with a console-first
   [`inittab`](../tools/linux/rootfs-laser-sysb/etc/inittab) (root shell on `ttyGS0`/`ttyS0`, no
   OpenRC yet) and an `/etc/techo5-ready` marker. `init-laser` now `switch_root`s into `system_b`
   **only** when it mounts as ext4, has `/sbin/init`, and carries that marker — otherwise it stays
   the bring-up shell, so a bad/half-written `system_b` can't brick or loop. Flashed via Fire OS adb
   (`dd` image → `p14`, new `boot_b.fit` → `p11`, select-B+recovery → `p8`, all read back and
   verified), power-cycled. Result on the console: `/` is **`/dev/mmcblk0p14` ext4 (rw)**, Alpine
   3.24.4, hostname `laser-techo5`, PID 1 = busybox `init`, writable, `apk-tools 3.0.9` present.
   **Milestone — real OS on slot B — met.**
5. ✅ **Networking over USB-RNDIS (2026-12-19).** The stock kernel builds `CONFIG_USB_CONFIGFS_RNDIS`
   (not ECM/NCM), so `init-laser` adds an `rndis.usb0` function to the console gadget (fixed MACs
   `02:1a:11:00:00:0{1,2}`); the device side is `rndis0`. On the Alpine side,
   [`rootfs-laser-sysb/usr/local/sbin/techo5-net.sh`](../tools/linux/rootfs-laser-sysb/usr/local/sbin/techo5-net.sh)
   (run from `inittab` sysinit, self-healing: it adds `rndis` to a console-only gadget and rebinds if
   needed) gives `rndis0` `10.55.0.2/24`, a default route via the host `10.55.0.1`, and a one-shot NTP
   sync — the unit has **no battery-backed RTC**, the clock starts at the epoch, and TLS fails until
   it's set. The host gives its RNDIS iface `10.55.0.1/24` (pinned via a NetworkManager profile, since
   NM otherwise DHCPs and clears it) and NATs `10.55.0.0/24` to its uplink. Verified: ping to the
   internet, DNS, and `apk update`/`apk add` over **HTTPS** (27 123 packages; installed `htop`,
   `curl`, `chrony`, `ca-certificates`). **Milestone — internet + working package manager — met.**
   **Wi-Fi (MT7663) — working.** [`rootfs-laser-sysb/usr/local/sbin/techo5-wifi.sh`](../tools/linux/rootfs-laser-sysb/usr/local/sbin/techo5-wifi.sh)
   (also run from `inittab` sysinit) adopts the gen4m driver + firmware from Fire OS **system_a**
   (`mmcblk0p13`, mounted ro): modules `mac80211.ko`, `wlan_mt76x3_sdio_prealloc.ko`,
   `wlan_mt76x3_sdio.ko` into `/lib/modules/$(uname -r)/` (cfg80211 is built into the kernel), and
   firmware `EEPROM_MT7663.bin`, `WIFI_RAM_CODE_MT7663.bin`, `mt7663_patch_e2_hdr.bin`,
   `TxPwrLimit_MT76x3.dat` into `/lib/firmware` **and** `/vendor/firmware` (the kernel cmdline sets
   `firmware_class.path=/vendor/firmware`; without the `TxPwrLimit` file the `insmod` blocks ~120 s on
   the dead udev firmware-helper fallback). It then associates with wpa_supplicant and runs `udhcpc`.
   Two hard-won gotchas: (1) **you must use the patched wpa_supplicant** from
   [`build-wpa-supplicant.sh`](../tools/linux/build-wpa-supplicant.sh) (with
   `wpa-patches/0100-donut-no-wmm-replay-counters.patch`) — stock Alpine 2.11 advertises 16 PTKSA
   replay counters in its RSNE, which collides with the gen4m driver's own injected RSNE (RSN
   Capabilities 0); the AP then drops the station right after EAPOL-Key msg 2/4 (reason 2) and
   wpa_supplicant mislabels it "pre-shared key may be incorrect". The build is armv7/musl, so the
   donut binary drops straight onto laser. (2) **WPA2-PSK only** — this gen4m driver cannot ASSOCIATE
   with the SAE AKM on the 4.9 kernel (`nl80211` assoc `-EINVAL`), so WPA3/SAE is out; WPA2-PSK works,
   including on a WPA3-transition AP (`[WPA2-PSK+SAE]`, PMF optional). **Verified: joined the test AP,
   DHCP lease, ping + DNS over `wlan0`.**

**Audio (TAS5805M speaker + TLV320ADC5140 mic array) — working.**
[`rootfs-laser-sysb/usr/local/sbin/techo5-audio.sh`](../tools/linux/rootfs-laser-sysb/usr/local/sbin/techo5-audio.sh)
(OpenRC service `techo5-audio`, backgrounded like Wi-Fi) brings the card up at boot. The machine driver
(`mt8512-laser`) was deferring forever — `snd_soc_register_card fail -517`, `CPU DAI FE_HOSTLESS_VA not
registered` — because the **audio DSP never booted**: `dsp_firmware.bin` is pulled in by a built-in
one-shot initcall at ~0.5 s, and on a slot-B boot our rootfs isn't mounted yet, so the request fails
(`-ENOENT`). The script (1) adopts `dsp_firmware.bin` + `dsp_hal.ko`/`mt8512-dsp-hal-pcm.ko` from
system_a, (2) re-triggers the load by **reading** `/sys/devices/platform/dsp_fw_load/reload` (now the blob
is reachable → "HIFIxDSP start to run now", "DSP FW Ver 12.0.0 Init Success"), (3) binds the deferred
`adsp_pcm` platform device to `mt8512-adf-pcm` (`echo adsp_pcm > .../mt8512-adf-pcm/bind`), which finally
registers `FE_HOSTLESS_VA`. The card (`mtsndcard`) then registers; the TAS5805M (`0-002d`) and both
ADC5140s (`2-004c`/`2-004e`, on the DSP's `i2c-ipi` bus) bind. The script also creates the `/dev/snd/*`
nodes (no udev/mdev hotplug under our init) and sets a default speaker route + mic gains.
- **Output:** `aplay -D hw:0,1 foo.wav` → DL2 → ETDM2-out → amp. Verified by ear (real WAV playback).
- **Mics:** `arecord -D hw:0,8 -f S32_LE -c 8 -r 96000` taps the array raw via the static DAPM route
  `ETDM1 Capture → UL8`; ch0-3 are codec A's four mics. Two gotchas: the **`ADC Reset` control releases
  reset at `0`** (asserts at `1` — opposite of Fire OS's mixer_paths default); and ETDM1-in is **fixed at
  96 kHz / 8ch / 32-bit (DSP_A)** in the DT, so capture must be `-r 96000 -f S32_LE` or the memif read is
  rate-misaligned and riddled with full-scale glitches. Verified: a tune played across the room showed
  **+17 to +25 dB** at its exact note frequencies vs. the silent baseline. The stock beamformed/denoised
  capture (DSP: ADC → GASRC → capture-manager) and codec B's other 3 mics are a later milestone.

### Known rough edges (fix before the next milestone)

- **`init-laser` sets no `PATH` and installs no busybox applet symlinks**, so the interactive shell
  needs the full `/bin/busybox.static <applet>` until you run `busybox.static --install -s /bin`.
  Add `busybox --install -s` and `export PATH` to `init-laser`.
- **No `/dev/block/by-name`** in our minimal ramdisk (no vendor ueventd/fstab). Partitions are
  reachable by number (`/dev/mmcblk0p13`=system_a, `p14`=system_b, `p8`=misc, `p10`/`p11`=boot_a/b).
  The installer should map names from the GPT itself, not rely on `by-name`.

### Getting back to Fire OS

Writing the backed-up misc (`misc.full.pre-techo5.img`, selects slot A, no recovery) to `mmcblk0p8`
and power-cycling returns the unit to rooted Fire OS. Slot A was never touched; firebreak can also
restore slot B (TWRP) from `boot_b.pre-techo5.img`.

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
