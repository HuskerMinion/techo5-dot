# Echo 3rd gen — `pascal`

The 2019 Echo 3rd gen has the storage, kernel and boot of the [2019 Echo Dot 3rd gen](hardware-crumpet.md), with
seven microphones and a woofer and tweeter like the Echo Plus 2nd gen. TECHO5 runs on it with its own daemon
(`-tags dot,donut,pascal`) and the Dot 3's root filesystem. Everything here was read off one unit on Fire OS build 8888,
in January 2027. [install-pascal.md](install-pascal.md) says what goes where.

## Identity

| Item | Value |
|---|---|
| Model (on the label) | R9P2A5 (2019) |
| Fire OS product | `pascal` |
| `/proc/idme/device_type_id` | `A3FX4UWTP28V1P` (what the ramdisk and the daemon go by) |
| Loader (LK) | `6f7225e-20230407_015438` |
| Fastboot | USB `0bb4:0c01`: hold the Action button at power-on; the ring turns green once USB has connected |
| TECHO5's USB console | `1d6b:0104`, about 14 seconds after power-on |

## Board

| Item | Value |
|---|---|
| SoC | MediaTek MT8516, four cores; the kernel's drivers are `mt8167`'s, its sound card is `mt8516-soc-pascal-card` |
| Memory | 256 MB (about 232 MB seen by Linux, about 190 MB available with TECHO5 running) |
| Storage | 512 MB raw SLC NAND (Micron MT29F4G08ABAFAH4) with 256 KiB erase blocks, UBI over it. There's no eMMC |
| Kernel | Amazon's **4.4.22+, 32-bit**; no Bluetooth stack of its own |
| Speaker | TI TLV320AIC32x4 codec (I2C `2-0018`) and an amplifier: a woofer and a tweeter, with the crossover in the codec |
| Microphones | 7, on four TI TLV320AIC3101 converters (I2C `0-0018` to `0-001b`), 16 kHz |
| Echo reference | the playback loopback, `DL1_AWB_Record` |
| 3.5 mm jack | an output or a line in, with plug detection |
| Ring | 12 RGB LEDs on an ISSI IS31FL3236 (I2C `0-003f`) |
| Light sensor | TSL2540 (I2C `0-0039`) |
| Buttons | volume up and down, Action, and a hardware microphone mute |
| Mute latch | its state is on GPIO 18, active high. The 2019 Dot 3's is GPIO 108, active low |
| Wi-Fi and Bluetooth | MediaTek MT7668, with `wlan_mt76x8_sdio_prealloc.ko`, `wlan_mt76x8_sdio.ko` and `btmtksdio.ko` from the unit's own Fire OS |

## USB pads

They're behind the small window in the base, under the rubber foot.

| Pad | Signal |
|---|---|
| TM4 | D+ |
| TM5 | D− |
| TM37 | Ground |
| TM33 | Leave alone. It carries about 17 V on the Echo Plus 2nd gen, which has the same pads. Not measured here. |

On my unit, high speed USB (480M) dropped out with `error -71` until the pads were clean and the cable was good. So
TECHO5's kernel options have `musb_hdrc.speed=0`, which keeps USB at 12M.

## Audio

- **The crossover has to be loaded.** The codec's filters are in Fire OS's `mixer_paths.xml`. TECHO5 copies that file from
  the unit at its first start. Without it the speaker stays muted, because the tweeter would get the bass.
- **The tuning is Amazon's**, also read from the unit. The chain is the Echo Plus 2nd gen's.
- **The speaker is on the codec's LO outputs and the jack on HP.** `Audio_DacMux_Setting` is on for the speaker. It has to be
  off for the jack, as an output and as a line in, or both are silent.
- **The amplifier is unmuted 500 ms after the sound starts.** The codec is still starting before that, and it pops. The pop
  was there at 150 ms and gone at 300 ms (measured 2027-01-02).
- **Line in** is capture device 2, `MultiMedia1_Capture`, in 32 bits. With nothing plugged in, its noise is −85 dBFS.

## Partitions

The same as the [2019 Dot 3's](hardware-crumpet.md#partitions), with TECHO5 in `system_b` and `boot_b`.

The unlock enlarges both boot slots in the partition table, which is 12 bytes in `brhgptpl_0`. The loader reads past the end
of an ordinary slot to start our image, and refuses it otherwise. The enlarged slots lie over `tee2`, `persist` and
`userdata`, so **never flash or erase a boot slot from fastboot**. An image may be 15,990,784 bytes at most, the size of the
ordinary slot.

## Boot

- The loader gives the kernel its own command line, for Fire OS. Our boot image puts TECHO5's over it in memory.
  `tools/linux/build-pascal-image.py` makes the image and checks it.
- The image is made for the loader on the unit, so the installer reads that loader first. It keeps no copy.
- The ring fades up to solid blue at every power-on. Solid blue that stays is fastboot waiting for USB.
- The ramdisk is the 2019 Dot 3's. It knows this Echo by its product ID.
- The 2019 Dot 3's Bluetooth modules load on this kernel as they are.
