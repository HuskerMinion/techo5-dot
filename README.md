<p align="center">
  <img src="https://raw.githubusercontent.com/HuskerMinion/techo5/main/logo/TECHO5_logo.png" alt="TECHO5" width="200">
</p>

<p align="center">
  <img src="images/biscuit.png" alt="BISCUIT" width="110">&nbsp;&nbsp;<img src="images/radar.png" alt="RADAR" width="110">&nbsp;&nbsp;<img src="images/laser.png" alt="LASER" width="110">&nbsp;&nbsp;<img src="images/donut.png" alt="DONUT" width="110">&nbsp;&nbsp;<img src="images/crumpet.png" alt="CRUMPET" width="110">&nbsp;&nbsp;<img src="images/cupcake.png" alt="CUPCAKE" width="110">&nbsp;&nbsp;<img src="images/brownie.png" alt="BROWNIE" width="110">&nbsp;&nbsp;<img src="images/ganache.png" alt="GANACHE" width="110">&nbsp;&nbsp;<img src="images/cannoli.png" alt="CANNOLI" width="110">&nbsp;&nbsp;<img src="images/churro.png" alt="CHURRO" width="110">
</p>

<h1 align="center">TECHO5 Dot</h1>

<h3 align="center">Your Echo Dot, minus Amazon's cloud. Linux inside, Home Assistant in charge.</h3>

<p align="center">
  <a href="https://github.com/HuskerMinion/techo5-dot/releases/latest"><img src="https://img.shields.io/github/v/release/HuskerMinion/techo5-dot?label=release&color=e9a23b" alt="Latest release"></a>
  <img src="https://img.shields.io/badge/Linux-Alpine-0D597F?logo=alpinelinux&logoColor=white" alt="Alpine Linux">
  <img src="https://img.shields.io/badge/Fire%20OS-none-3a2c22" alt="No Fire OS">
  <img src="https://img.shields.io/badge/Alexa-none-3a2c22" alt="No Alexa">
  <img src="https://img.shields.io/badge/Home%20Assistant-ESPHome%20API-41BDF5?logo=homeassistant&logoColor=white" alt="Home Assistant">
  <img src="https://img.shields.io/badge/updates-signed-2ea44f" alt="Signed updates">
  <a href="https://awesome.alexgaoth.com/#q=techo5-dot"><img src="https://img.shields.io/badge/listed%20in-awesome--reverse--engineered-ffb000?labelColor=0e0f0d" alt="Listed in Awesome Reverse-Engineered"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT license"></a>
</p>

<p align="center">
  <a href="#supported-devices">Supported devices</a> ·
  <a href="#what-you-need">What you need</a> ·
  <a href="#installing">Installing</a> ·
  <a href="#device-notes">Devices</a> ·
  <a href="#stock-echo-dot-2-vs-techo5-dot">Stock vs TECHO5 Dot</a> ·
  <a href="#where-things-are">Where things are</a> ·
  <a href="#credits">Credits</a> ·
  <a href="https://github.com/HuskerMinion/techo5">TECHO5 for the Echo Show 5</a>
</p>

---

TECHO5 Dot replaces Fire OS and Alexa on ten Amazon Echo speakers (Dots, Echos, the Input and the Pop) with a small Alpine Linux system and one daemon, `echod`. Each becomes a local Home Assistant voice satellite: it hears the wake word on the device, talks to Home Assistant over its encrypted native API, and sends nothing to Amazon. It uses the internet only to check this repo for ed25519-signed updates and set its clock. It's a sibling of [TECHO5](https://github.com/HuskerMinion/techo5), which does the same for the Echo Show 5; both run the same daemon source, built per device.

TECHO5 Dot's daemon began as [EchoLocal](https://github.com/ygelfand/echolocal)'s Echo Dot 2 daemon by Yuri Gelfand (MIT), which first made the Echo Dot 2 an ESPHome-native Home Assistant satellite. It has grown a great deal since, as TECHO5's `echod`. Most of EchoLocal's original code is still in it, including the wake word engine, the audio client and the service framework. See [NOTICE](NOTICE) for the full attribution.

I plan to support it for a long time. Expect a few rough edges, and keep your backups.

## Supported devices

| Device | Model | Codename | Status | Install guide |
|---|---|---|---|---|
| [Echo Dot 2nd gen](#echo-dot-2nd-gen) (2016) | RS03QR | `biscuit` | In daily use, bench unit plus two more | [Getting started](https://github.com/HuskerMinion/techo5/blob/main/docs/getting-started.md#echo-dot-2nd-gen) |
| [Echo 2nd gen](#echo-2nd-gen) (2017) | XC56PY | `radar` | Working on one unit | [Echo 2nd gen](#echo-2nd-gen) |
| [Echo Dot 3rd gen, 2018](#echo-dot-3rd-gen) | D9N29T | `donut` | Working on two units | [Echo Dot 3rd gen](#echo-dot-3rd-gen) |
| [Echo Dot 3rd gen, 2019 refresh](#echo-dot-3rd-gen-2019) | C78MP8 | `crumpet` | Working on four units; Bluetooth audio since dot-v1.0.114 | [install-crumpet.md](docs/install-crumpet.md) |
| [Echo Input](#echo-input) (2018) | C1125P | `cupcake` | Working on one unit | [Echo Input](#echo-input) |
| [Echo Dot 4th gen](#echo-dot-4th-gen) (2020) | B7W64E | `brownie` | Working on two units | [install-brownie.md](docs/install-brownie.md) |
| [Echo Dot 4th gen with clock](#echo-dot-4th-gen-with-clock) (2020) | B7W644 | `ganache` | Working on four units | [install-ganache.md](docs/install-ganache.md) |
| [Echo 4th gen](#echo-4th-gen) (2020) | L4S3RE | `laser` | Working on one unit | [install-laser.md](docs/install-laser.md) |
| [Echo Dot 5th gen](#echo-dot-5th-gen) (2022) | C2N6L4 | `cannoli` | In daily use on several units across board revisions | [install-cannoli.md](docs/install-cannoli.md) |
| [Echo Pop](#echo-pop) (2023) | C2H4R9 | `churro` | Working on one unit; factory 2023 units only | [install-churro.md](docs/install-churro.md) |

The Echo Dot 3rd gen with clock is a different board and isn't supported.

## What you need

- An Echo Dot 2nd gen, already unlocked with amonet. Unlocking isn't part of this project; [Getting started](https://github.com/HuskerMinion/techo5/blob/main/docs/getting-started.md#echo-dot-2nd-gen) has every command.
- Fire OS 6 in the Dot's system slots: 6574.1 or 6575.1, which firebreak now installs.
- The Dot sitting in TWRP, or running Fire OS with root `adb`, for example with [EchoLocal](https://github.com/ygelfand/echolocal) installed.
- Two files for the Dot 2 unlock, both linked from the amonet-biscuit XDA thread in Getting started: the amonet-biscuit release ZIP, which holds `boot-root.zip`, and `update-kindle-biscuit_puffin-NS6574_user_7623_0013121734532.bin`. The installer downloads everything else.
- A Windows, Linux or macOS computer with Python 3, `adb` and `git`. [Getting started](https://github.com/HuskerMinion/techo5/blob/main/docs/getting-started.md#set-up-your-computer-once) has the setup for each. Nothing is compiled for `install-dot.py` devices.
- Home Assistant.
- Wi-Fi joined once in Fire OS is optional. If it hasn't been, or if you pass `--wifi "<network name>"`, the installer asks for the passphrase.

For the other models, see [Device notes](#device-notes). The Echo Dot 4th gen, Echo Dot 4th gen with clock, Echo 4th gen and Echo Pop don't need rooting first.

## Installing

Starting from a stock Dot? [Getting started](https://github.com/HuskerMinion/techo5/blob/main/docs/getting-started.md) walks through every step in order: updating Fire OS, the amonet unlock, this installer and Home Assistant. A community guide in German is at [chr-braun's guide for the Echo Dot 2](https://github.com/chr-braun/techo5-dot-de); where it and the English docs differ, the English docs are right.

For the Echo Dot 2nd gen, Echo 2nd gen, Echo Dot 3rd gen (2018) and Echo Input:

1. Clone this repo and rehearse with `--dry-run`. It runs the checks, takes backups, downloads the release and builds the boot image without writing anything:

```
git clone https://github.com/HuskerMinion/techo5-dot
cd techo5-dot
python3 tools/install-dot.py --dry-run
```

On Windows, type `python` for `python3`.

2. Run the installer:

```
python3 tools/install-dot.py
```

It finds the Dot on its own. If several are plugged in, it asks which one. If the Dot has no name yet, it asks what to call it in Home Assistant. From a script, pass `--serial <adb serial> --name "Kitchen"` and it asks nothing.

3. Wait for the first healthy boot. The installer backs up the Dot to `backups/<serial>/`, downloads and verifies the release, builds and flashes this unit's boot image and root filesystem, reboots, and watches the USB console until the boot reports healthy. Keep the `backups/<serial>/` folder it creates.

4. Add the Dot in Home Assistant, where it shows up as an ESPHome device.

What the installer does in step 3:

- Backs up every boot-critical partition to `backups/<serial>/` and verifies each copy against the device. In TWRP it reads the real bootloader partitions, not amonet's decoys.
- Downloads the latest ed25519-signed release: the root filesystem, the Bluetooth kernel and the rescue packages. It checks the manifest signature and every checksum against the same key the device trusts.
- Builds this unit's boot image from its own recovery backup with the board's Bluetooth kernel. No Amazon binary is ever downloaded or published.
- Writes the boot image to `recovery` and the root filesystem to slot `a`, and keeps an existing Home Assistant name and key or creates new ones.

Useful flags:

- `--release dot-v0.6.0`: pick a specific release tag. Use the full `dot-vX.Y.Z` tag, not the bare version.
- `--rootfs` and `--kernel`: use your own builds ([docs/building.md](docs/building.md)).
- `--no-bluetooth-kernel`: keep the unit's own kernel without Bluetooth.

After install, updates come from this repo's releases through Home Assistant's update card. Those updates carry the root filesystem only.

To add the Bluetooth kernel to a Dot installed before it existed, turn on SSH in Home Assistant and run `python3 tools/update-boot.py --serial <serial> --address <address>`. If `backups/<serial>/` is gone or on another computer, run `python3 tools/backup-dot.py --serial <serial> --address <address>` first to take a fresh set over SSH.

| Device | Installer | Guide |
|---|---|---|
| Echo Dot 2nd gen, Echo 2nd gen, Echo Dot 3rd gen (2018), Echo Input | `tools/install-dot.py` | Steps above and [Device notes](#device-notes) |
| Echo Dot 3rd gen, 2019 refresh | `tools/setup-crumpet.py` from the start, or `tools/install-crumpet.py` once unlocked | [docs/setup-crumpet.md](docs/setup-crumpet.md), [docs/install-crumpet.md](docs/install-crumpet.md) |
| Echo Dot 4th gen | `tools/install-brownie.py` | [docs/install-brownie.md](docs/install-brownie.md) |
| Echo Dot 4th gen with clock | `tools/install-ganache.py` | [docs/install-ganache.md](docs/install-ganache.md) |
| Echo 4th gen | `tools/install-laser.py` | [docs/install-laser.md](docs/install-laser.md) |
| Echo Dot 5th gen | `tools/install-cannoli.py` | [docs/install-cannoli.md](docs/install-cannoli.md) |
| Echo Pop | `tools/install-churro.py` | [docs/install-churro.md](docs/install-churro.md) |

### Giving it to someone else

Add `--for-someone-else` when installing a Dot for another person:

```
python3 tools/install-dot.py --for-someone-else
```

Backups, image and first boot work the same way. The installer asks for no Wi-Fi network, name or key, and writes none. It clears any name, key and saved network from an earlier install, and the Dot's first start clears anything an earlier owner left.

When the new owner powers on the Dot:

1. Wait 45 seconds. The ring pulses teal and offers Improv over Bluetooth.
2. Press any button on the Dot.
3. Enter Wi-Fi details from Home Assistant or [improv-wifi.com](https://www.improv-wifi.com). Home Assistant then adds the Dot with nothing typed.

You can't combine `--for-someone-else` with `--name`, `--wifi`, `--wifi-passphrase-file`, `--key-file` or `--ssh-key`.

### Power cuts during boot

On the Echo Dot 2nd and 3rd gen, each boot counts as one try. The count resets once the daemon stays up for about a minute and a half. A power cut during that window costs a try.

After five bad boots in a row, the Dot skips both slots and stays in rescue mode with a USB console, SSH and firewall. The slots are usually fine. Over SSH or the USB console, run:

```
techo5-retry
```

That clears the count and reboots to try the slots again.

A cut in the first seconds of a boot, before TECHO5 asks the bootloader for the next boot, can land in Fire OS instead (#37). That happens because the bootloader clears the boot request on every boot.

Some kaeru builds keep that request instead. So far that is `2.0.0-g7673aa2`, from the September 2026 amonet and kamakiri-donut kits. On an Echo Dot 2nd or 3rd gen or an Echo 2nd gen with that kaeru build, TECHO5 uses the request kaeru keeps, so even an early cut comes back to TECHO5. Other builds get the request they clear (#101). Existing installs pick this up with `tools/update-boot.py`.

If the device lands in Fire OS, you don't need to reinstall:

- Hold **+** at power-on. See [Going back to TWRP or Fire OS](https://github.com/HuskerMinion/techo5/blob/main/docs/getting-started.md#going-back-to-twrp-or-fire-os) in Getting started.
- Or run `adb reboot recovery` if Fire OS has adb over USB.
- On a Dot 3, see [Echo Dot 3rd gen](#echo-dot-3rd-gen).

## Device notes

### Echo Dot 2nd gen

<img src="images/biscuit.png" alt="BISCUIT" width="90" align="right">

The Echo Dot 2nd gen is the 2016 model RS03QR (`biscuit`, MediaTek MT8163) and the original target. It's in daily use on my bench unit, which came from Fire OS 6574.1. The installer and updates were verified on two more.

What works:

- Home Assistant Assist and the on-device wake word
- All seven microphones averaged with echo cancellation
- The speaker and the 3.5 mm jack
- All four buttons, hardware mute and the light ring
- Bluetooth audio and the Bluetooth proxy
- Sendspin, AirPlay 2, Spotify Connect and SIP calls
- Signed A/B updates with rollback

Averaging all seven mics heard speech 1–2.5 dB better than the center mic alone, and 2–4 dB better between 1.5 and 4.7 kHz. Steering a delay-and-sum beam added nothing on this 72 mm ring, so it isn't the default. See [docs/microphones.md](docs/microphones.md).

What doesn't yet: Alexa skills and shopping, which are Amazon cloud services.

What's different:

- It uses the outside micro-USB port, so you don't open the case or solder anything.
- Linux boots from `recovery` with no Android processes running, not even for Wi-Fi. [`cmd/wmtup`](cmd/wmtup) talks to MediaTek's combo chip directly.
- Bluetooth runs on a 3.18 kernel rebuilt from Amazon's GPL source with Bluetooth enabled and 48 upstream security fixes backported, covering BlueBorne and later.
- A bridge links the chip's raw HCI channel to BlueZ, and `bluez-alsa` is rebuilt with an upstream crash fix Alpine's package lacks.

Details are in [docs/hardware.md](docs/hardware.md), [docs/microphones.md](docs/microphones.md) and [Getting started](https://github.com/HuskerMinion/techo5/blob/main/docs/getting-started.md#echo-dot-2nd-gen).

### Echo 2nd gen

<img src="images/radar.png" alt="RADAR" width="90" align="right">

The Echo 2nd gen is the 2017 model XC56PY (`radar`). It shares the Dot 2's SoC, boot chain, release and `install-dot.py` installer, and the installer and daemon tell the two apart. Supported, tested on one unit so far.

What works:

- The speaker with the unit's own EQ and the mono headphone jack
- Voice with Home Assistant and all seven microphones
- Wi-Fi and Bluetooth, with a phone playing to it
- The buttons, light ring and light sensor
- Optional Linux 6.1 from [LibreEcho](https://github.com/aslater3/LibreEcho-Linux) with `--linux-61` on `install-dot.py` or `update-boot.py`, and `--linux-318` to go back ([details](docs/hardware-radar.md#linux-61-optional))

What doesn't yet:

- The vendor's sound tuning files aren't used; it plays without them.
- Bluetooth and the headphone jack aren't tested on Linux 6.1 yet.

USB wiring:

Leave the red 5 V wire off; the Echo runs from its own barrel supply.

1. Open the case using [LibreEcho](https://github.com/aslater3/LibreEcho)'s disassembly guide.
2. Find the USB pads on the amplifier board: TP15 (D+), TP14 (D-) and TP13 (GND).
3. Solder short wires from a USB cable to those three pads. A pogo-pin dock dropped out once TWRP started, while soldered wires were steady and can come off afterward.

Unlocking with amonet-radar v1.0.0 from [R0rt1z2's amonet, branch `mt8163-radar`](https://github.com/R0rt1z2/amonet/tree/mt8163-radar) (zip in [R0rt1z2's XDA thread](https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-2nd-gen-2017-radar.4801290/)):

1. Hold the action button while plugging in power to reach stock fastboot. The ring turns blue, then white.
2. Run `fastbrick.ps1` on Windows or `fastbrick.sh` until it prints `Exploit most likely successful!`.
3. If the ring stays green for minutes, unplug power and hold **+** at power-on for TWRP. TWRP also shows a white ring.

Holding volume down at power-on enters amonet's fastboot with a rainbow ring. There is no `fastboot boot`, and `fastboot reboot` returns to Fire OS. After TECHO5 replaces TWRP in `recovery`, `to-twrp` puts TWRP back.

A unit still on Fire OS 5 (5.4.2.5 was seen) needs Fire OS 6 in both slots first. Get an Echo 2nd gen Fire OS 6 update file named `update-kindle-radar_puffin-…`. Fire OS 6575.1, NS65751 build 8888 from [FTVDB](https://ftvdb.com/echo/firmware/com.amazon.radar.android.os/) was used in [techo5-dot#92](https://github.com/HuskerMinion/techo5-dot/issues/92), thanks @PhagoZ. From amonet's TWRP, run:

```
adb shell twrp wipe cache
adb shell twrp wipe data
adb push update-kindle-radar_puffin-<build>.bin /sdcard/update.zip
adb shell twrp install /sdcard/update.zip
adb shell 's=$(bcbtool get_active); case $s in a) bcbtool set_active b;; b) bcbtool set_active a;; esac'
adb reboot recovery
adb shell twrp install /sdcard/update.zip
```

The installer backs up every boot partition with md5 checks. A full eMMC backup from TWRP (~3.9 GB, ~30 minutes over soldered wires) is worth keeping too.

Install from TWRP with:

```
python3 tools/install-dot.py --wifi "<network name>"
```

Add `--ssh-key <file.pub>` for your SSH key. From dot-v1.0.19 on, the release includes the Echo 2nd gen's Bluetooth kernel; older releases keep the unit's own kernel without Bluetooth. On Windows, if the TECHO5 USB console (`18d1:4ee7`) binds to Google's ADB driver, pick **USB Serial Device** in Device Manager.

Details are in [docs/hardware-radar.md](docs/hardware-radar.md).

### Echo Dot 3rd gen

<img src="images/donut.png" alt="DONUT" width="90" align="right">

The Echo Dot 3rd gen is the 2018 model D9N29T (`donut`). It uses a MediaTek MT8516, four microphones, and an MT7668 for Wi-Fi and Bluetooth. It shares the release, `install-dot.py` installer and update channel, with its own daemon build and root filesystem. Tested on two units.

What works:

- Voice with Home Assistant and all four microphones
- The speaker and headphone jack
- The buttons, mute and its light, and the light ring
- Wi-Fi, Bluetooth with a phone playing to it, and the Bluetooth proxy
- Home Assistant updates, tested to dot-v1.0.31

What doesn't yet: `update-boot.py`, rescue after five failed boots, and installing on a unit with no saved Wi-Fi network haven't been tried yet.

What's different:

- It keeps its stock kernel, which loads Amazon's Wi-Fi and Bluetooth drivers from the unit's system partition.
- The Bluetooth stack ships as modules built from source, with complete source in every release.
- Linux goes into `swdl` where TWRP sat. Running `to-twrp` still restores TWRP.
- It uses our patched `wpa_supplicant` because Alpine's 2.11 can't finish a Wi-Fi handshake with this driver.

USB, unlock and install:

Leave the red 5 V wire off.

1. Find the USB pads under the base and solder white (D−) to TM4, green (D+) to TM5 and black to TM1.
2. Unlock with kamakiri-donut v1.0.0 ([XDA thread](https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-dot-3rd-gen-2018-donut.4801400/)). Start kamakiri with the Dot powered off, then hold the action button while plugging in power for the bootrom.
3. Flash `boot-root.zip` for root adb.
4. Install from Fire OS with root adb, or from TWRP, using `python3 tools/install-dot.py`.

On Windows, the console shows as USB serial device `1d6b:0104`.

If a Dot 3 comes up in Fire OS's Alexa setup with an orange ring, it lost the bootloader message that sends it to `swdl` (#69). To recover:

1. Attach the USB wires. The Dot shows up in fastboot (`0bb4:0c01`).
2. Run the kit's `fastboot-step.sh` to put TWRP back in `swdl`.
3. Run `python3 tools/install-dot.py --dry-run`, then `python3 tools/install-dot.py`.

Backups, Home Assistant identity, key, wake word models and Wi-Fi are kept.

Details are in [docs/hardware-donut.md](docs/hardware-donut.md).

### Echo Dot 3rd gen, 2019

<img src="images/crumpet.png" alt="CRUMPET" width="90" align="right">

The 2019 refresh of the Echo Dot 3rd gen is model C78MP8 (`crumpet`). It runs on four units, installed by hand. `tools/install-crumpet.py` does the same in one run, and has been run on one of them.

What works:

- The Dot 3 (`arm-donut`) root filesystem (`etc/techo5/boards/crumpet`) and daemon running from `system_b` as UBIFS
- The speaker, four microphones and echo reference
- The light ring and buttons
- Wi-Fi and delta updates
- Bluetooth with a phone playing to it, the Bluetooth proxy and Wi-Fi setup over Bluetooth, since dot-v1.0.114 (tried on one unit)

What doesn't yet:

- Not yet tested: Spotify Connect, AirPlay, playing to a Bluetooth speaker and on-unit rollback

What's different:

- It has 256 MB RAM instead of 512 MB, raw NAND under UBI instead of eMMC, and a 32-bit 4.4.22 kernel.
- You unlock it over its USB test points with Devily0204's [echo-mt8167-installer](https://github.com/Devily0204/echo-mt8167-installer).
- `tools/linux/build-crumpet-image.py` builds the boot image for `boot_b`. Fire OS stays in `boot_a` and `system_a`.

Details are in [docs/install-crumpet.md](docs/install-crumpet.md) and [docs/hardware-crumpet.md](docs/hardware-crumpet.md).

### Echo Input

<img src="images/cupcake.png" alt="CUPCAKE" width="90" align="right">

The Echo Input is the 2018 model C1125P (`cupcake`). It is the Echo Dot 3rd gen's board without a speaker: MT8516, four microphones, MT7668 Wi-Fi and Bluetooth, a 3.5 mm line out, one RGB LED, and only the action and mute buttons. It runs the Dot 3 release and `install-dot.py` unchanged; the installer and daemon tell the two apart by the device type id in idme. Working on one unit, built from [echo-dot-assist](https://github.com/Gamer92000/echo-dot-assist)'s firmware notes by Gamer92000 (MIT) and the Echo Input's GPL kernel source.

What works:

- The 3.5 mm line out and four microphones
- Wake word and Assist
- The action and mute buttons, and the RGB LED
- Wi-Fi and Bluetooth `hci0`

What doesn't yet:

- There's no built-in speaker, so there's no Audio output choice or Speaker gain.
- There are no volume keys. Use Home Assistant, the setup page or Bluetooth phone volume instead. Volume button events and the hold-two-buttons factory reset aren't available.
- Still to check on a unit: the LED's colors per state, Bluetooth pairing and proxy, and Home Assistant updates.

What's different:

The micro-USB socket carries both power and data, so there's no opening or soldering. Use a powered USB hub if it drops off USB.

1. Unlock by hand following [the kamakiri-cupcake XDA thread](https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-input-2018-cupcake.4797603/). Stop once TWRP is in `swdl`, without letting the Alexa app update it.
2. In TWRP, update Fire OS to 6.5.7.5 (`NS6575/8338`). On 6.5.3 the Wi-Fi firmware crashes about two minutes after boot.
3. Run `python3 tools/install-dot.py --dry-run`, then `python3 tools/install-dot.py`. The installer checks the partition layout first and stops if anything differs.

The console shows up as "Echo Input Linux" (`1d6b:0104`).

Details are in [docs/hardware-cupcake.md](docs/hardware-cupcake.md).

### Echo Dot 4th gen

<img src="images/brownie.png" alt="BROWNIE" width="90" align="right">

The Echo Dot 4th gen is the 2020 model B7W64E (`brownie`). It uses a MediaTek MT8512, SPI NAND under UBI and a 32-bit userspace, with an MT7663 for Wi-Fi and Bluetooth, a TAS5805M amplifier, a TLV320ADC5140 microphone converter and an LP5036 LED ring. Working on two units, on Fire OS NS6575/8349 and NS65751/8888.

What works:

- Wake word and Assist
- The speaker (TAS5805M) with Fire OS's own tuning
- Four microphones with wake word direction and beam
- The LED ring, buttons, light sensor and Wi-Fi
- Bluetooth and the 3.5 mm jack on [Linux 6.18](docs/install-brownie.md#dot-4-on-linux-618), and on the 4.9 system since dot-v1.0.114

What doesn't yet:

- On 4.9, playing to a Bluetooth speaker and the Bluetooth proxy are untested.
- With Fire OS kept, Home Assistant updates replace the running slot in place instead of A/B rollback. Passing `--techo5-only` puts TECHO5 in both boot slots for A/B rollback, after which Fire OS does not start again.

What's different:

- `tools/install-brownie.py` unlocks the unit itself through firebreak's Laser route, with no rooting first. See the write-up in [echo-dot-assist discussion #305](https://github.com/Gamer92000/echo-dot-assist/discussions/305).
- Fire OS stays untouched in slot A, and `--select-a` goes back.
- TECHO5 runs in slot B from `techo5-brownie-rootfs-<version>.tar.gz` and `echod-arm-brownie`.

Tape over the 12 V pad (TM91) first: 12 V on the USB lines killed the first board. Then connect USB to the board pads once, or use our 3D-printable [pogo-pin USB adapter](https://makerworld.com/en/models/3855696-echo-dot-4th-gen-solderless-pogo-pin-usb-adapter), and run:

```
python3 tools/install-brownie.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --rootfs techo5-brownie-rootfs-<version>.tar.gz --dry-run
python3 tools/install-brownie.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --rootfs techo5-brownie-rootfs-<version>.tar.gz --wifi "My network" --ssh-key ~/.ssh/id_ed25519.pub
```

Details, including [in-place updates](docs/install-brownie.md#updates-with-fire-os-kept-in-place) and `--techo5-only`, are in [docs/install-brownie.md](docs/install-brownie.md).

### Echo Dot 4th gen with clock

<img src="images/ganache.png" alt="GANACHE" width="90" align="right">

The Echo Dot 4th gen with clock is the 2020 model B7W644 (`ganache`), an Echo Dot 4th gen with a four-digit LED clock. Installed on four units so far, using FacMak's loaders ([techo5-dot#112](https://github.com/HuskerMinion/techo5-dot/issues/112)).

What works:

- Wake word and Assist
- The speaker, microphones and Wi-Fi
- The clock on boards with a TI LP5036. It shows the time, a running timer's time left, and dots for a running timer and a set alarm. Brightness, adaptive brightness and 12- or 24-hour format are set in Home Assistant ([TECHO5's setup guide](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md#the-clock-on-an-echo-dot-4th-gen-with-clock)).
- Music from a phone over Bluetooth, playing to a Bluetooth speaker, and the 3.5 mm jack, since dot-v1.0.114

What doesn't yet:

- The clock on a board whose clock uses another LED chip.
- The Bluetooth proxy is untested.

What's different:

- It runs the Echo Dot 4th gen's root filesystem (`techo5-brownie-rootfs-<version>.tar.gz`) and daemon.
- It needs its own installer, `tools/install-ganache.py`, because each MT8512 preloader only accepts a U-Boot signed for that product.
- Fire OS stays in slot A, and `--select-a` goes back. Passing `--techo5-only` drops Fire OS for A/B rollback.

Tape over the 12 V pad (TM91) first; this board uses the same USB pads as the Dot 4. Then connect USB and run:

```
python3 tools/install-ganache.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --rootfs techo5-brownie-rootfs-<version>.tar.gz --dry-run
python3 tools/install-ganache.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --rootfs techo5-brownie-rootfs-<version>.tar.gz --wifi "My network" --ssh-key ~/.ssh/id_ed25519.pub
```

Details are in [docs/install-ganache.md](docs/install-ganache.md).

### Echo 4th gen

<img src="images/laser.png" alt="LASER" width="90" align="right">

The Echo 4th gen is the 2020 model L4S3RE (`laser`). It uses the same MediaTek MT8512 as the Dot 4, with eMMC instead of SPI NAND, two tweeters and a woofer on two TAS5805M amplifiers, six microphones on two TLV320ADC5140 converters, and 24 LEDs on two LP5036s. Working on one unit, installed from stock Fire OS 6575.1 (NS65751/8888) in slot A with slot B built from the 8349 update.

What works:

- The wake word, heard over music at mid volume
- The speaker with Fire OS's crossover, EQ, limiters and volume curve
- Six microphones with an echo reference carrying a tweeter and the woofer
- The LED ring, buttons and Wi-Fi
- Two root filesystem slots on userdata

What doesn't yet:

- Bluetooth, wake word direction, the 3.5 mm output, and the Zigbee/Thread radio
- Not yet tried: Assist after the wake word, and an update downloaded through Home Assistant. A/B update and rollback were tried with a root filesystem pushed by hand.
- On the first unit, the light sensor's interrupt line is stuck, so its driver is unbound at boot and no room brightness is reported.

What's different:

- It runs its own board files and daemon build: `echod-arm-laser` and `techo5-laser-rootfs-<version>.tar.gz`.
- `tools/install-laser.py` needs no rooting first and keeps Fire OS in slot A. Pass `--select-a` to go back.

Check out [firebreak](https://github.com/Gamer92000/firebreak) and [laser-os-builder](https://github.com/Gamer92000/laser-os-builder) beside this repo, then run:

```
python3 tools/install-laser.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --rootfs techo5-laser-rootfs-<version>.tar.gz --dry-run
python3 tools/install-laser.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --rootfs techo5-laser-rootfs-<version>.tar.gz --wifi "My network" --ssh-key ~/.ssh/id_ed25519.pub
```

Details are in [docs/install-laser.md](docs/install-laser.md).

### Echo Dot 5th gen

<img src="images/cannoli.png" alt="CANNOLI" width="90" align="right">

The Echo Dot 5th gen is the 2022 model C2N6L4 (`cannoli`). It uses a MediaTek MT8519 with NAND under UBI, three microphones and two boot slots. In daily use on several units across board revisions.

What works:

- Wake word and Assist
- The speaker, which auto-detects MAX98396 or TAS2764 via `cannoli_hwfixup`
- Three microphones: TLV320ADC5140 or AK5704
- The LED ring: IS31FL3246 or LP5036
- Wi-Fi, Bluetooth and Home Assistant updates

What's different:

- Fire OS stays in slot A, rooted by [firebreak](https://github.com/Gamer92000/firebreak)'s cannoli route (`uv run firebreak unlock --device cannoli`, no bundle needed) with OTA autostart off.
- TECHO5 goes in slot B and boots when Volume-Up is held at power-on for about 10 seconds.
- `tools/cannoli-boot-default.py` flips that default to `techo5` or back to `fireos`.
- Optional `techo5-only` drops Fire OS and moves the two A/B slots onto `system_a` and `system_b` ([guide](docs/install-cannoli.md#techo5-only-no-fire-os-and-the-slots-on-its-volumes-optional)).

Keep the unit off Wi-Fi until installed. Firebreak's [cannoli guide](https://github.com/Gamer92000/firebreak/blob/main/docs/cannoli.md) lists which builds unlock. Slot B is pinned to Fire OS NS6575/8349 and NS65751/8888 ([#135](https://github.com/HuskerMinion/techo5-dot/issues/135), TECHO5 discussion [#610](https://github.com/HuskerMinion/techo5/discussions/610)):

- Units on 6574.1 (8149, 8138) unlock directly.
- Older launch builds take a one-way upgrade to 8349 through firebreak after asking.
- A stock 8888 unit stops before firebreak's unlock and must be rooted first with firebreak's own route to keep 8888.
- A locked unit whose build can't be read asks for `8349`, or `--accept-8349`.
- Other newer builds stop with nothing written.

Updates with Fire OS kept (December 2026):

- dot-v1.0.103 and earlier run out of room for a second slot.
- Releases after dot-v1.0.103 update in place after one step from a computer ([Updates with Fire OS kept](docs/install-cannoli.md#updates-with-fire-os-kept-in-place), [#113](https://github.com/HuskerMinion/techo5-dot/issues/113)).
- Releases after dot-v1.0.110 shrank the root filesystem from 101.8 MB to about 93 MB unpacked, lowering the room needed from 120.3 MB to about 110.5 MB so units with Fire OS's preinstalled packs fit too ([#1073](https://github.com/HuskerMinion/techo5/issues/1073), [The root filesystem's size](docs/install-cannoli.md#the-root-filesystems-size)).

To install:

1. Unlike `install-dot.py` devices, build the inputs, the patched `wpa_supplicant` and `cannoli_hwfixup.ko` on Linux or WSL before the first run ([Before the first run](docs/install-cannoli.md#before-the-first-run)).
2. Connect USB straight to a computer port, not a hub, on the 3×3 test pads under the rubber foot. Without soldering, use our 3D-printable [pogo-pin guide with a pin-depth spacer](https://makerworld.com/en/models/3842885-echo-dot-5th-gen-pogo-pin-pin-depth-spacer).
3. Run the installer:

```
python3 tools/install-cannoli.py --serial <serial> --dry-run
python3 tools/install-cannoli.py --serial <serial> --name Kitchen
```

Details are in [docs/install-cannoli.md](docs/install-cannoli.md) and [docs/hardware-cannoli.md](docs/hardware-cannoli.md).

### Echo Pop

<img src="images/churro.png" alt="CHURRO" width="90" align="right">

The Echo Pop 1st gen is the 2023 model C2H4R9 (`churro`). Inside, it is close to the Echo Dot 5th gen. Working on one unit.

What works:

- Our own Linux 6.18 (arm64) kernel from flash, with every driver included and nothing adopted from Fire OS: Wi-Fi, Bluetooth, microphones, speaker amplifier, LED bar and buttons
- A/B root filesystem slots that roll back on their own if a release doesn't come up healthy
- Music over AirPlay, since dot-v1.0.114 (tried on one unit)

What doesn't yet:

- Spotify Connect is in dot-v1.0.114, but not tried on a Pop yet.
- Only factory 2023 units are supported.
- Units updated by Fire OS (6562 through 8888) aren't supported yet. In [techo5-dot#141](https://github.com/HuskerMinion/techo5-dot/issues/141) such a unit entered Amazon's locked fastboot and the installer stopped before writing anything.

What's different:

- It doesn't need rooting first.
- Slot A's Fire OS boot chain is never written, so `--select-a` or `--restore` returns to stock.
- `tools/install-churro.py` takes a read-only backup, writes and reads back slot B, then installs both root filesystem slots over Wi-Fi across three power cycles.

To install:

1. Download the release's three Echo Pop files: `boot-churro-techo5.fit`, `boot-churro-flash.fit` and `techo5-churro-rootfs-<version>.tar.gz`. You also need [firebreak](https://github.com/Gamer92000/firebreak), [laser-os-builder](https://github.com/Gamer92000/laser-os-builder) and [echo64](https://github.com/b0bs0n/echo64) beside this repo.
2. Connect USB. Without soldering, use our 3D-printable [Echo Pop pogo pin guide](https://makerworld.com/en/models/3844095-echo-pop-pogo-pin-guide#profileId-4441507).
3. Rehearse with `--dry-run`:

```
python3 tools/install-churro.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --echo64 ../echo64 --boot-fit boot-churro-techo5.fit --ro-fit boot-churro-flash.fit \
    --rootfs techo5-churro-rootfs-v1.0.110.tar.gz --dry-run
```

4. Run it again with `--wifi "My network" --ssh-key ~/.ssh/id_ed25519.pub` in place of `--dry-run`, and follow its three power cycles.

Details are in [docs/install-churro.md](docs/install-churro.md).

## Stock Echo Dot 2 vs TECHO5 Dot

Everything marked ✅ below was verified on the bench Echo Dot 2nd gen (`biscuit`), which came from Fire OS 6574.1.

| Feature | Stock Echo Dot 2 (Alexa) | TECHO5 Dot (Dot 2 bench unit) |
|---|---|---|
| Voice assistant | Alexa, in Amazon's cloud | Home Assistant Assist ✅. On-device microWakeWord: "Okay Nabu", "Hey Jarvis", "Hey Mycroft", "Alexa", and seven community models ("Computer", "Jarvis", "Hey Friday", "GLaDOS", "HAL", "Marvin", "Home Assistant") ✅. STT and replies use your Home Assistant pipeline |
| Where your voice goes | Amazon | Your Home Assistant, over its encrypted native API ✅ |
| Microphones | 7-mic array, Amazon's processing | All 7 averaged, with echo cancellation on the average ✅ |
| Talking over music | Ducks on wake | Ducks on wake and after a near miss ✅. With echo cancellation on, the mics stay open during the wake sound so you can speak right away |
| Speaker | Yes | Home Assistant media player ✅ |
| Light ring | Alexa's colors | Wake, listening, thinking, replying and error effects from Home Assistant ✅. Choose Follows the Music in Ring follows the room to move with level, bass, middle, treble and beat. Configuration entity, so Assist won't turn it on with room lights |
| Voice and call volume | One volume | Voice volume and Call volume can sit a few steps above or below music volume. Clearer speech lowers bass during replies, off by default. Replies can play on another Home Assistant media player with the Dot as fallback. [Details](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md#voice-volume-and-call-volume) |
| Sounds of your own | No | Upload your own volume, button, Bluetooth, listening-ended and Drop In sounds, singly or as a sound pack, on the setup page. [Details](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md#sounds-of-your-own) |
| Baby monitor | No | Private link plays room sound live in a phone browser. Off by default; ring pulses amber while listening and mute stops it. [Details](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md#the-baby-monitor) |
| Recent voice requests, live log | No | Last 10 voice requests and live log on the setup page. [Details](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md#recent-voice-requests) |
| Training a wake word | No | Switch under Privacy & Security in Home Assistant, off by default. When on, the setup page asks for a recording and the action button starts it. [TECHO5's training guide](https://github.com/HuskerMinion/techo5/blob/main/docs/training-wake-word.md) |
| Buttons (action, volume, mic mute) | Yes | All four ✅. Mute is the hardware mute line |
| Timers | Yes | Home Assistant timers |
| 3.5 mm audio out | Yes | Jack detection, headphone path, and an Audio output choice on the setup page and in Home Assistant |
| Bluetooth: phone to Dot | Yes | Yes ✅. Hold action for 5 s (ring pulses blue), toggle Bluetooth pairing in Home Assistant, or say "pair Bluetooth" with [this automation](docs/bluetooth-pairing-automation.yaml). Phone volume and wake word over music both work; whichever started last plays |
| Bluetooth: Dot to speaker | Yes | Yes ✅. If no phone pairs in 20 s, pairing mode connects the strongest speaker it hears |
| Home Assistant Bluetooth proxy | No | Yes ✅, alongside Bluetooth audio. Keeps scanning after Secure Connections restarts the radio |
| Multi-room music | Alexa groups | Sendspin (Music Assistant) client on port 8928, built in |
| AirPlay and Spotify Connect | Spotify Connect | Both, off by default, on the setup page (Sound) or in Home Assistant. Shows under its own name (Spotify Premium); iPhone can group with other AirPlay 2 speakers |
| Calling | Alexa calling and Drop In | Yes ✅, over your own SIP provider (TLS and SRTP): "call Alex" by voice, help calls that alert phones and dial in turn, intercom calls. Action button answers and hangs up; ring pulses green. Off until Home Assistant signs in. [TECHO5's phone.md](https://github.com/HuskerMinion/techo5/blob/main/docs/phone.md) |
| Skills, shopping | Yes | No. Those are Alexa cloud services |
| Routines and smart home control | Alexa | Whatever Home Assistant does ✅ |
| Updates | Amazon, automatic | ed25519-signed releases in Home Assistant, A/B slots with automatic rollback ✅ |
| Remote access | None | SSH, keys only, behind a Home Assistant switch that starts off ✅ |
| Something of your own at boot | No | Executable `/data/techo5-linux/rc.local` runs in the background at boot end, output in `rc.local.log`. Nothing runs unless you add it. [Details](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md#running-something-of-your-own-at-boot) |
| Network exposure | Amazon's | Firewall allows inbound Home Assistant API, mDNS, SSH, Sendspin, the setup page (only while open), DLNA discovery (SSDP), DHCP replies and ping, plus AirPlay and Spotify Connect on Wi-Fi while on ✅ |
| Changing Wi-Fi | Alexa app | `wifi-set` on the Dot, or `tools/set-wifi.py` from a computer over USB ✅ |
| If it won't boot | Factory reset | Rescue mode (USB console, SSH, firewall) after five bad boots. Fire OS and TWRP stay one command away ✅ |

Dot 2 bench numbers:

| Metric | Value |
|---|---|
| Memory | About 445 MB of 481 MB free with everything running, Bluetooth included |
| Wake word | About 30% of one core |
| Root filesystem | 49 MB |

### Boot time

Timed on the bench Echo Dot 2 from a reboot command until Home Assistant's API answered from another machine:

| Build | Reboot to Home Assistant API |
|---|---|
| Fire OS 6 with the daemon as an Android service | 43.6 s |
| TECHO5 Dot v0.2.0 | 45.5–46.4 s (three runs) |

About the same, not faster. By Linux's own clock, the Dot is on Wi-Fi at 21 s and listening for the wake word at 26 s. The other ~19 s are shutdown, the bootloader and loading the kernel. An earlier build waited for Bluetooth before starting the daemon and took 128 s. Now Bluetooth starts in the background and a paired speaker reconnects when it's ready.

## Where things are

- [docs/porting-plan.md](docs/porting-plan.md): how the Dot 2 port was built, milestone by milestone.
- [docs/hardware.md](docs/hardware.md): Echo Dot 2nd gen board, partitions, kernels and the Bluetooth kernel's security backports.
- [docs/hardware-radar.md](docs/hardware-radar.md): Echo 2nd gen board, audio, kernel, unlock and USB.
- [docs/hardware-donut.md](docs/hardware-donut.md): Echo Dot 3rd gen board, partitions, boot image, Wi-Fi, audio and Bluetooth modules.
- [docs/hardware-crumpet.md](docs/hardware-crumpet.md) and [docs/install-crumpet.md](docs/install-crumpet.md): 2019 Echo Dot 3rd gen storage, partitions, boot image, install, updates and ways back.
- [docs/hardware-cupcake.md](docs/hardware-cupcake.md): Echo Input differences from the Echo Dot 3rd gen and open checks.
- [docs/install-brownie.md](docs/install-brownie.md): Echo Dot 4th gen install, in-place updates, Linux 6.18 and `--techo5-only`.
- [docs/install-ganache.md](docs/install-ganache.md): Echo Dot 4th gen with clock install, clock display and `--techo5-only`.
- [docs/install-laser.md](docs/install-laser.md): Echo 4th gen install, A/B slots and limits.
- [docs/hardware-cannoli.md](docs/hardware-cannoli.md) and [docs/install-cannoli.md](docs/install-cannoli.md): Echo Dot 5th gen board, Fire OS 8349/8888 pinning, dependencies, build and install.
- [docs/install-churro.md](docs/install-churro.md): Echo Pop install, Linux 6.18 layout and recovery.
- [docs/microphones.md](docs/microphones.md): array measurements, echo cancellation and the LED whine that turned out to be Fire OS's.
- [docs/building.md](docs/building.md): building the kernel, modules, `wpa_supplicant`, `bluez-alsa`, the daemon and the root filesystems yourself.
- `tools/`: the device installers (`install-dot.py`, `install-cannoli.py`, `install-brownie.py`, `install-ganache.py`, `install-laser.py`, `install-churro.py`), plus `cannoli-boot-default.py`, `set-wifi.py`, `update-boot.py` and `backup-dot.py`.
- `tools/linux/`: initramfs, root filesystem overlays, slot tool, firewall, kernel, and build scripts and patches for `cannoli_hwfixup`, `wpa_supplicant` and `bluez-alsa`.
- `cmd/wmtup`: Wi-Fi chip bring-up without Android, for the Dot 2 and Echo 2.
- `cmd/ubiblock`: UBI block management and volume updates, for the Dot 5.
- Daemon source: [TECHO5](https://github.com/HuskerMinion/techo5), branch `main`, built with `-tags dot`. Other targets use:
  - `-tags dot,donut` for Echo Dot 3rd gen and Echo Input
  - `-tags dot,cannoli` for Echo Dot 5th gen
  - `-tags dot,cannoli,brownie` for Echo Dot 4th gen and with clock
  - `-tags dot,cannoli,brownie,laser` for Echo 4th gen

## Credits

See [NOTICE](NOTICE) for the full list.

Codename badges are photos from Wikimedia Commons:

| Badge | Subject and photographer | License |
|---|---|---|
| BISCUIT | Homemade Southern buttermilk biscuit with sorghum syrup, photo by Georgiabrown24, [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Homemade_Southern_Buttermilk_Biscuit_with_Sorghum_Syrup.jpg) | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) (the cropped badge is CC BY-SA 4.0 too) |
| RADAR | 30-foot dish of NSSL's first research Doppler weather radar, NOAA Photo Library, OAR/ERL/National Severe Storms Laboratory, [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Nssl0026_-_Flickr_-_NOAA_Photo_Library.jpg) | Public domain |
| DONUT | Chocolate-glazed doughnut with sprinkles, photo by Kiran Foster, [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Chocolate-glazed_doughnut_with_sprinkles_(7429937320).jpg) | [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) |
| CUPCAKE | Hazelnut cupcake with nougat frosting, photo by F_A from Ostwestfalen, Germany, [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Hazel_cupcakes_with_nugat_frosting,_January_2013_(8409970387).jpg) | [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) |
| BROWNIE | Chocolate brownie, photo by Ɱ, [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Chocolatebrownie.JPG) | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) (the cropped badge is CC BY-SA 3.0 too) |
| CANNOLI | Sicilian cannoli with pistachio, candied orange and chocolate chips, photo by mat's eye, [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Cannoli_siciliani_(7472226896).jpg) | [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) |
| CHURRO | Churros de lazo, looped churros, photo by Juan Emilio Prades Bel, [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Churros_de_lazo.jpg) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| CRUMPET | Two crumpets, photo by Joe Nixon from Leeds, [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Two_crumpets_copy.jpg) | [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) |
| GANACHE | Chocolate ganache being poured, photo by Luisa Contreras, [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:00_Ganach%C3%A9_de_chocolate.jpg) | [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) |
| LASER | Laser guide star of ESO's Very Large Telescope pointed at the Milky Way's center, photo by ESO/Yuri Beletsky, [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Laser_Towards_Milky_Ways_Centre.jpg) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |

- [EchoLocal](https://github.com/ygelfand/echolocal) (MIT, Yuri Gelfand): where TECHO5 Dot's daemon began, first making the Echo Dot 2 an ESPHome-native Home Assistant satellite; see the opening and [NOTICE](NOTICE).
- [EchoMuse / emOS](https://github.com/wilbowes/EchoMuse) (MIT, Wil Bowes): the first Linux userspace on this hardware. Its notes on the USB gadget, Wi-Fi patch download and mic array saved days.
- amonet and kaeru ([R0rt1z2](https://github.com/R0rt1z2)): the unlock. Also the Echo Dot 3rd gen's kamakiri-donut kit and its [XDA thread](https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-dot-3rd-gen-2018-donut.4801400/).
- [echo-mt8167-installer](https://github.com/Devily0204/echo-mt8167-installer) (Devily0204): the unlock for the 2019 Echo Dot 3rd gen (`crumpet`).
- [firebreak](https://github.com/Gamer92000/firebreak) and [twrp_device_amazon_cannoli](https://github.com/Gamer92000/twrp_device_amazon_cannoli) (Gamer92000), plus [@Gurkengewuerz](https://github.com/Gurkengewuerz) and the contributors in [discussion #610](https://github.com/HuskerMinion/techo5/discussions/610): the Echo Dot 5th gen unlock, recovery, slot-B Linux bring-up and board-variant hardware support.
- [echo-dot-assist](https://github.com/Gamer92000/echo-dot-assist) (MIT, Gamer92000): the Echo Input's firmware worked out (microphones, LED, buttons, line out and Wi-Fi driver) and the Dot 3's speaker findings before it. The Echo Input's kamakiri-cupcake kit and its [XDA thread](https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-input-2018-cupcake.4797603/) are [R0rt1z2](https://github.com/R0rt1z2)'s.
- [Pallav Aggarwal's teardown](https://pallavaggarwal.in/2023/01/10/teardown-amazon-echo-dot-3rd-gen/) of the Echo Dot 3rd gen.
- [@proffalken](https://github.com/proffalken): the [step-by-step install from Linux](https://gist.github.com/proffalken/377ae50146affe1886dddaaacb87926b) (exact Fire OS build, trusting the adb key, byte-safe backups, Linux serial console lookup) behind Getting started and the cross-platform installer.
- [jxlarrea](https://github.com/jxlarrea/lineageos-echo-show-camera): echo cancellation measurements on the Echo Show family.
- [bluez-alsa](https://github.com/arkq/bluez-alsa) (arkq): the upstream fix for the fdk-aac capability crash (6ccf455).
- The Linux kernel's Bluetooth developers: every backported fix is listed with its commit.
- [TECHO5](https://github.com/HuskerMinion/techo5): the daemon, Linux image tooling and root filesystem slot design this project shares.
- Amazon's GPL kernel source releases: Echo_Dot_src-6.5.7.1-20251024 (Echo Dot 2nd gen) and Echo_v2_src-6.5.7.1-20251024 (Echo 2nd gen) for the Bluetooth kernels; Echo_Input_src-6.5.4.7-20210719 as imported in [bengris32/android_kernel_amazon_cupcake](https://github.com/bengris32/android_kernel_amazon_cupcake) for the Echo Dot 3rd gen's Bluetooth modules; Echo_Dot_5th_Gen_src-6.5.7.1-20251027 and Echo_Dot_5th_Gen_src-6.5.5.5-20221208 for the Echo Dot 5th gen's Bluetooth and hardware-fixup modules; and Echo_Dot_4th_Gen_src-6.5.6.4-20240803 for the Echo Dot 4th gen's Bluetooth modules.
- [wpa_supplicant](https://w1.fi/wpa_supplicant/) (Jouni Malinen and contributors, BSD): Wi-Fi on the Echo Dot 3rd and 5th gen, rebuilt with small patches.
- [Alpine Linux](https://alpinelinux.org/), [BlueZ](https://www.bluez.org/) and BusyBox: the system underneath.
- [microWakeWord](https://github.com/kahrendt/microWakeWord) (Kevin Ahrendt) and the [ESPHome wake word models](https://github.com/esphome/micro-wake-word-models): the on-device wake word.
- [Home Assistant](https://www.home-assistant.io/), [ESPHome](https://esphome.io/) and [go-esphome-device](https://github.com/ygelfand/go-esphome-device): the voice pipeline and the API the Dot speaks; [Music Assistant](https://www.music-assistant.io/) for Sendspin.

## License

MIT for this project. See [LICENSE](LICENSE) and [NOTICE](NOTICE). The kernel patches in `tools/linux/kernel-patches` and the `bluez-alsa` patch keep their upstream licenses (GPL-2.0 and MIT), and so do the Echo Dot 3rd and 5th gen's `wpa_supplicant` patches (BSD) and kernel modules (`cannoli_hwfixup` and the Bluetooth modules, GPL-2.0).

TECHO5 Dot isn't affiliated with Amazon. Echo and Alexa are trademarks of Amazon.com, Inc.
