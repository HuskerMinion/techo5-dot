<p align="center">
  <img src="https://raw.githubusercontent.com/HuskerMinion/techo5/main/logo/TECHO5_logo.png" alt="TECHO5" width="200">
</p>

<p align="center">
  <img src="images/biscuit.png" alt="BISCUIT" width="110">&nbsp;&nbsp;<img src="images/radar.png" alt="RADAR" width="110">&nbsp;&nbsp;<img src="images/laser.png" alt="LASER" width="110">&nbsp;&nbsp;<img src="images/donut.png" alt="DONUT" width="110">&nbsp;&nbsp;<img src="images/crumpet.png" alt="CRUMPET" width="110">&nbsp;&nbsp;<img src="images/pascal.png" alt="PASCAL" width="110">&nbsp;&nbsp;<img src="images/cupcake.png" alt="CUPCAKE" width="110">&nbsp;&nbsp;<img src="images/lidar.png" alt="LIDAR" width="110">&nbsp;&nbsp;<img src="images/brownie.png" alt="BROWNIE" width="110">&nbsp;&nbsp;<img src="images/ganache.png" alt="GANACHE" width="110">&nbsp;&nbsp;<img src="images/cannoli.png" alt="CANNOLI" width="110">&nbsp;&nbsp;<img src="images/churro.png" alt="CHURRO" width="110">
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

TECHO5 Dot replaces Fire OS and Alexa on twelve Amazon Echo speakers (Dots, Echos, the Echo Plus, the Input and the Pop) with a small Alpine Linux system and one daemon, `echod`. Each becomes a local Home Assistant voice satellite: it hears the wake word on the device, talks to Home Assistant over its encrypted native API, and sends nothing to Amazon. It uses the internet only to check this repo for ed25519-signed updates and set its clock. It's a sibling of [TECHO5](https://github.com/HuskerMinion/techo5), which does the same for the Echo Show 5; both run the same daemon source, built per device.

TECHO5 Dot's daemon began as [EchoLocal](https://github.com/ygelfand/echolocal)'s Echo Dot 2 daemon by Yuri Gelfand (MIT), which first made the Echo Dot 2 an ESPHome-native Home Assistant satellite. It has grown a great deal since, as TECHO5's `echod`. Most of EchoLocal's original code is still in it, including the wake word engine, the audio client and the service framework. See [NOTICE](NOTICE) for the full attribution.

I plan to support it for a long time. Keep your backups.

## Supported devices

| Device | Model | Codename | Status | Install guide |
|---|---|---|---|---|
| [Echo Dot 2nd gen](#echo-dot-2nd-gen) (2016) | RS03QR | `biscuit` | In daily use | [install-biscuit.md](docs/install-biscuit.md) |
| [Echo 2nd gen](#echo-2nd-gen) (2017) | XC56PY | `radar` | Working on several units | [install-radar.md](docs/install-radar.md) |
| [Echo Dot 3rd gen, 2018](#echo-dot-3rd-gen) | D9N29T | `donut` | Working on several units | [install-donut.md](docs/install-donut.md) |
| [Echo Dot 3rd gen, 2019 refresh](#echo-dot-3rd-gen-2019) | C78MP8 | `crumpet` | Working on ten units; Bluetooth audio since dot-v1.0.114 | [install-crumpet.md](docs/install-crumpet.md) |
| [Echo 3rd gen](#echo-3rd-gen) (2019) | R9P2A5 | `pascal` | New, run on one unit; needs a release newer than dot-v1.0.122 | [install-pascal.md](docs/install-pascal.md) |
| [Echo Input](#echo-input) (2018) | C1125P | `cupcake` | Working on several units | [install-cupcake.md](docs/install-cupcake.md) |
| [Echo Plus 2nd gen](#echo-plus-2nd-gen) (2018) | L9D29R | `lidar` | New, run on two units | [install-lidar.md](docs/install-lidar.md) |
| [Echo Dot 4th gen](#echo-dot-4th-gen) (2020) | B7W64E | `brownie` | Working on several units | [install-brownie.md](docs/install-brownie.md) |
| [Echo Dot 4th gen with clock](#echo-dot-4th-gen-with-clock) (2020) | B7W644 | `ganache` | Working on several units | [install-ganache.md](docs/install-ganache.md) |
| [Echo 4th gen](#echo-4th-gen) (2020) | L4S3RE | `laser` | Working on three units | [install-laser.md](docs/install-laser.md) |
| [Echo Dot 5th gen](#echo-dot-5th-gen) (2022) | C2N6L4 | `cannoli` | In daily use on several units across board revisions | [install-cannoli.md](docs/install-cannoli.md) |
| [Echo Dot 5th gen with clock](#echo-dot-5th-gen) (2022) | C4E8S3 | `cheesecake` | New, run on very few units | [install-cannoli.md](docs/install-cannoli.md) |
| [Echo Pop](#echo-pop) (2023) | C2H4R9 | `churro` | Working on a few units; one that Fire OS has updated needs `--flash-boot` | [install-churro.md](docs/install-churro.md) |

The Echo Dot 3rd gen with clock is a different board and isn't supported.

## What you need

- One of the devices above, and a USB data cable. Some need wires soldered or pads connected inside.
- A computer with Python 3, `git` and, for most devices, `adb`. Your device's guide says which system works.
- Home Assistant.

The Dots and Echos that use `install-dot.py` need unlocking first. So do the 2019 Dot 3rd gen, the Echo 3rd gen, the Echo Plus 2nd gen and the Dot 5th gen. Their guides say what to use. The Echo Dot 4th gen, Echo Dot 4th gen with clock, Echo 4th gen and Echo Pop don't need rooting first.

## Installing

Pick your device in the [table above](#supported-devices) and follow its guide. It takes you all the way to Home Assistant.

Want to talk to Claude, ChatGPT, Gemini or a model of your own after that? See [Talking to an AI on your Echo](https://github.com/HuskerMinion/techo5/blob/main/docs/ai-quick-start.md).

The Echo Dot 2nd gen, Echo 2nd gen, Echo Dot 3rd gen (2018) and Echo Input use the same installer, `install-dot.py`. They share their flags, recovery and boot image updates in [docs/dot-details.md](docs/dot-details.md). A community guide in German is at [chr-braun's guide for the Echo Dot 2](https://github.com/chr-braun/techo5-dot-de); where it and the English docs differ, the English docs are right.

### Coming from Fire OS 5

TECHO5 needs Fire OS 6 first. On an Echo 2nd gen, follow [Coming from Fire OS 5](docs/install-radar.md#coming-from-fire-os-5). On an Echo Dot 2nd gen, [step 2 of its guide](docs/install-biscuit.md#step-2-put-fire-os-6-on-both-slots) puts Fire OS 6 on.

### Giving it to someone else

`install-dot.py` and `install-cannoli.py` take `--for-someone-else`. It puts no Wi-Fi, name or key on the device, and the new owner sets it up. See [for the `install-dot.py` devices](docs/dot-details.md#giving-it-to-someone-else) or the [Dot 5th gen guide](docs/install-cannoli.md).

### Power cuts during boot

After five bad starts in a row, an `install-dot.py` device stays in rescue. `techo5-retry` tries again. See [Power cuts during boot](docs/dot-details.md#power-cuts-during-boot).

## Device notes

### Echo Dot 2nd gen

<img src="images/biscuit.png" alt="BISCUIT" width="90" align="right">

The 2016 model RS03QR (`biscuit`, MediaTek MT8163) and the original target. It's in daily use on my bench unit, which came from Fire OS 6574.1. Several others run it too.

What works:

- Home Assistant Assist and the on-device wake word
- All seven microphones averaged, with echo cancellation ([measurements](docs/microphones.md))
- The speaker and the 3.5 mm jack
- All four buttons, hardware mute and the light ring
- Bluetooth audio and the Bluetooth proxy
- Sendspin, AirPlay 2, Spotify Connect and SIP calls
- Signed A/B updates with rollback

What doesn't: Alexa skills and shopping, which are Amazon cloud services.

What's different:

- It uses the outside micro-USB port, so you don't open the case or solder anything.
- Linux boots from `recovery` with no Android processes. [`cmd/wmtup`](cmd/wmtup) brings up MediaTek's combo chip directly.
- Bluetooth runs on a 3.18 kernel rebuilt from Amazon's GPL source, with 48 security fixes backported ([hardware.md](docs/hardware.md)).

Install: [docs/install-biscuit.md](docs/install-biscuit.md).

### Echo 2nd gen

<img src="images/radar.png" alt="RADAR" width="90" align="right">

The 2017 model XC56PY (`radar`). It shares the Dot 2's chip, boot chain, release and installer. Working on several units.

What works:

- The speaker, with Amazon's own tuning read from the unit's files, and the mono headphone jack
- Voice with Home Assistant and all seven microphones
- Wi-Fi and Bluetooth, with a phone playing to it
- The buttons, light ring and light sensor
- Optional Linux 6.1 from [LibreEcho](https://github.com/aslater3/LibreEcho-Linux) ([how](docs/dot-details.md#linux-61-on-the-echo-2nd-gen)). Bluetooth works on it with the kernel in releases after dot-v1.0.119. The headphone jack isn't tested there yet.

What's different: there's no USB socket. You open the case and solder to pads inside, or print [apnar's dock](https://www.printables.com/model/1990774), which reaches contacts under the base.

Install: [docs/install-radar.md](docs/install-radar.md). Board: [docs/hardware-radar.md](docs/hardware-radar.md).

### Echo Dot 3rd gen

<img src="images/donut.png" alt="DONUT" width="90" align="right">

The 2018 model D9N29T (`donut`): a MediaTek MT8516, four microphones and an MT7668 for Wi-Fi and Bluetooth. It takes the same release and installer, with its own daemon build and root filesystem. Working on several units.

What works:

- Voice with Home Assistant and all four microphones
- The speaker and headphone jack
- The buttons, mute and its light, and the light ring
- Wi-Fi, Bluetooth with a phone playing to it, and the Bluetooth proxy
- Home Assistant updates, tested to dot-v1.0.31

Not tried yet: `update-boot.py`, rescue after five failed boots, and installing on a unit with no saved Wi-Fi network.

What's different:

- It keeps its stock kernel, which loads Amazon's Wi-Fi and Bluetooth drivers from the unit's system partition. The Bluetooth stack ships as modules, with complete source in every release.
- USB is on test pads under the base. You solder three wires to them or use our [pogo-pin adapter](https://makerworld.com/en/models/3908421-echo-dot-3rd-gen-2018-09-usb-pogo-pin-adapter).
- It uses our patched `wpa_supplicant`, because Alpine's 2.11 can't finish a Wi-Fi handshake with this driver.

Install: [docs/install-donut.md](docs/install-donut.md). Board: [docs/hardware-donut.md](docs/hardware-donut.md).

### Echo Dot 3rd gen, 2019

<img src="images/crumpet.png" alt="CRUMPET" width="90" align="right">

The 2019 refresh of the Echo Dot 3rd gen is model C78MP8 (`crumpet`). It runs on ten units. `tools/install-crumpet.py` installs it in one run, and has been used on seven of them. The others were installed by hand.

What works:

- The Dot 3 (`arm-donut`) root filesystem (`etc/techo5/boards/crumpet`) and daemon running from `system_b` as UBIFS
- The speaker, four microphones and echo reference
- The light ring and buttons
- Wi-Fi and delta updates
- Bluetooth with a phone playing to it, the Bluetooth proxy and Wi-Fi setup over Bluetooth, since dot-v1.0.114
- Playing to a Bluetooth speaker, AirPlay, and Spotify Connect through Music Assistant (tried on one or two units)

What doesn't yet:

- Not yet tested: a rollback on the unit itself

What's different:

- It has 256 MB RAM instead of 512 MB, raw NAND under UBI instead of eMMC, and a 32-bit 4.4.22 kernel.
- You unlock it over its USB test points with Devily0204's [echo-mt8167-installer](https://github.com/Devily0204/echo-mt8167-installer). Our [pogo-pin adapter](https://makerworld.com/en/models/3908421-echo-dot-3rd-gen-2018-09-usb-pogo-pin-adapter) saves you the soldering.
- `tools/linux/build-crumpet-image.py` builds the boot image for `boot_b`. Fire OS stays in `boot_a` and `system_a`.

Details are in [docs/install-crumpet.md](docs/install-crumpet.md) and [docs/hardware-crumpet.md](docs/hardware-crumpet.md).

### Echo 3rd gen

<img src="images/pascal.png" alt="PASCAL" width="90" align="right">

The small round tower from 2019, model R9P2A5 (`pascal`). It has the 2019 Dot 3's chip, kernel and storage, with seven microphones and a woofer and tweeter. It runs the Dot 3's root filesystem with its own daemon (`arm-pascal`). New, run on one unit. It needs a release newer than dot-v1.0.122.

What works:

- Voice with Home Assistant, the on-device wake word and all seven microphones
- The woofer and tweeter, with Amazon's own tuning read from the unit
- The 3.5 mm jack, as an output and as a line in
- The buttons, hardware mute, light ring and light sensor
- Wi-Fi, Bluetooth music and Music Assistant
- Updates and **Roll back** from Home Assistant

What's different:

- There's no USB socket. You take off the rubber foot and connect three wires to pads under it, with a [3D-printed plug](docs/install-pascal.md#the-plug-i-use) or solder. The case stays closed.
- It needs unlocking first, with [echo-mt8167-installer](https://github.com/Devily0204/echo-mt8167-installer). That tool's support for this Echo isn't in one of its releases yet, so the guide shows how to build it.
- Fire OS stays in slot A, and TECHO5 goes in slot B.

Install: [docs/install-pascal.md](docs/install-pascal.md). Board: [docs/hardware-pascal.md](docs/hardware-pascal.md).

### Echo Input

<img src="images/cupcake.png" alt="CUPCAKE" width="90" align="right">

The 2018 model C1125P (`cupcake`) is the Echo Dot 3rd gen's board without a speaker. It runs the Dot 3 release and `install-dot.py` unchanged. Working on several units, built from [echo-dot-assist](https://github.com/Gamer92000/echo-dot-assist)'s firmware notes by Gamer92000 (MIT) and the Echo Input's GPL kernel source.

What works:

- The 3.5 mm line out and four microphones
- Wake word and Assist
- The action and mute buttons, and the RGB LED
- Wi-Fi and Bluetooth `hci0`

Still to check on a unit: the LED's colors per state, Bluetooth pairing and proxy, and Home Assistant updates.

What's different:

- No speaker, so there's no Audio output choice or Speaker gain.
- No volume keys. Use Home Assistant, the setup page or a phone over Bluetooth. Volume button events and the two-button factory reset aren't available.
- One micro-USB socket carries power and data, so there's nothing to open or solder.

Install: [docs/install-cupcake.md](docs/install-cupcake.md). It needs Fire OS 6.5.7.5 first. Board: [docs/hardware-cupcake.md](docs/hardware-cupcake.md).

### Echo Plus 2nd gen

<img src="images/lidar.png" alt="LIDAR" width="90" align="right">

The 2018 model L9D29R (`lidar`): a small round tower with a temperature sensor and a Zigbee radio. It's new, and it runs on two units so far.

What works:

- The wake word, spoken replies and all seven microphones. Amazon's own wake word engine works too, from the unit's Fire OS
- Fire OS's own speaker tuning, with Speaker EQ, Clearer speech, Bass and Treble
- Music, Bluetooth audio, AirPlay, the 3.5 mm jack and the line in
- The light ring and the buttons
- Wi-Fi, and the light and temperature sensors
- Updates from Home Assistant, and going back to Fire OS
- The radio, for Home Assistant. ZHA connects to it for Zigbee, and an OpenThread border router did for Thread. No Zigbee or Thread device has been paired through it yet. See [its guide](https://github.com/HuskerMinion/techo5/blob/main/docs/echo-plus-2-radio.md)

What doesn't yet:

- There's no wake word direction and no room brightness in lux.

What's different: it runs Linux 7.3 (arm64) from [lidar-mainline](https://github.com/LeagueRaINi/lidar-mainline). You unlock it first, and connect USB wires to pads on its board. Fire OS stays in slot A, because TECHO5 reads its Wi-Fi firmware and speaker tuning from there.

Install: [docs/install-lidar.md](docs/install-lidar.md).

### Echo Dot 4th gen

<img src="images/brownie.png" alt="BROWNIE" width="90" align="right">

The 2020 model B7W64E (`brownie`): a MediaTek MT8512, SPI NAND under UBI, an MT7663 for Wi-Fi and Bluetooth, a TAS5805M amplifier, a TLV320ADC5140 microphone converter and an LP5036 LED ring. Working on several units. The first two came from Fire OS NS6575/8349 and NS65751/8888.

What works:

- Wake word and Assist
- The speaker with Fire OS's own tuning
- Four microphones with wake word direction and beam
- The LED ring, buttons, light sensor and Wi-Fi
- Bluetooth and the 3.5 mm jack, on Linux 6.18 and on the 4.9 system since dot-v1.0.114

What doesn't yet:

- The Bluetooth proxy is untested. So is playing to a Bluetooth speaker on 4.9. It works on 6.18.
- With Fire OS kept, updates replace the running slot instead of A/B rollback. `--techo5-only` gives you A/B, and Fire OS doesn't start again.

What's different:

- The installer unlocks the unit itself through firebreak's Laser route. See the write-up in [echo-dot-assist discussion #305](https://github.com/Gamer92000/echo-dot-assist/discussions/305).
- Fire OS stays untouched in slot A, and `--select-a` goes back.
- **Tape over the 12 V pad (TM91) before you connect USB.** 12 V on the USB lines killed the first board.

It can also move to Linux 6.18, over Wi-Fi, since dot-v1.0.114. That's optional: [Dot 4 on Linux 6.18](docs/install-brownie.md#dot-4-on-linux-618).

Install: [docs/install-brownie.md](docs/install-brownie.md).

### Echo Dot 4th gen with clock

<img src="images/ganache.png" alt="GANACHE" width="90" align="right">

The 2020 model B7W644 (`ganache`) is an Echo Dot 4th gen with a four-digit LED clock. Working on several units, using FacMak's loaders ([techo5-dot#112](https://github.com/HuskerMinion/techo5-dot/issues/112)).

What works:

- Wake word and Assist
- The speaker, microphones and Wi-Fi
- The clock on boards with a TI LP5036: time, a running timer, and dots for a timer and an alarm ([setup](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md#the-clock-on-an-echo-dot-4th-gen-with-clock))
- Music from a phone over Bluetooth, playing to a Bluetooth speaker, and the 3.5 mm jack, since dot-v1.0.114

What doesn't yet: the clock on a board whose clock uses another LED chip. The Bluetooth proxy is untested.

What's different:

- It runs the Dot 4's root filesystem and daemon, with its own installer, because each preloader only accepts a U-Boot signed for that product.
- Fire OS stays in slot A, and `--select-a` goes back. `--techo5-only` drops Fire OS for A/B rollback.
- **Tape over the 12 V pad (TM91) before you connect USB.** It uses the same USB pads as the Dot 4.

It can also move to Linux 6.18, over Wi-Fi, since dot-v1.0.116. Tried there on one unit: sound, the wake word, the clock, a Bluetooth speaker and the buttons. That's optional: [Linux 6.18](docs/install-ganache.md#linux-618).

Install: [docs/install-ganache.md](docs/install-ganache.md).

### Echo 4th gen

<img src="images/laser.png" alt="LASER" width="90" align="right">

The 2020 model L4S3RE (`laser`): the Dot 4's MediaTek MT8512 with eMMC, two tweeters and a woofer, six microphones and 24 LEDs. Working on three units, all installed from stock Fire OS 6575.1 (NS65751/8888) in slot A.

What works:

- The wake word, heard over music at mid volume
- The speaker with Fire OS's crossover, EQ, limiters and volume curve
- Six microphones with an echo reference
- The LED ring, buttons and Wi-Fi
- Assist, Music Assistant, Spotify Connect and AirPlay, tried on one of them
- Music from a phone over Bluetooth, since dot-v1.0.117, tried on one
- The 3.5 mm jack, since dot-v1.0.117, tried on one. Headphones just work, and the speaker goes quiet while they're plugged in. For an AUX cable from another device, see [Line in](docs/install-laser.md#line-in)
- The Zigbee and Thread radio, for Home Assistant, since dot-v1.0.117. It's new and off until you turn it on. See [its guide](https://github.com/HuskerMinion/techo5/blob/main/docs/zigbee-thread.md)
- Two root filesystem slots. An update from the setup page worked on one unit, and a rollback on another

What doesn't yet:

- Wake word direction
- Playing to a Bluetooth speaker and the Bluetooth proxy are untested
- The light sensor. Its interrupt line was stuck on both units checked, so there's no room brightness

What's different: no rooting first, and Fire OS stays in slot A. `--select-a` goes back.

USB is on pads under a small opening in the cover. [hardware/laser](hardware/laser) has a plug you can print that holds pogo pins on them.

Install: [docs/install-laser.md](docs/install-laser.md).

### Echo Dot 5th gen

<img src="images/cannoli.png" alt="CANNOLI" width="90" align="right">

The 2022 model C2N6L4 (`cannoli`): a MediaTek MT8519 with NAND, three microphones and two boot slots. In daily use on several units across board revisions.

What works:

- Wake word and Assist
- The speaker, MAX98396 or TAS2764, detected on its own
- Three microphones, TLV320ADC5140 or AK5704, with wake word direction and beam. Requests over music are understood better since dot-v1.0.117
- The LED ring: IS31FL3246 or LP5036
- Wi-Fi, Bluetooth both ways, the Bluetooth proxy, and Home Assistant updates

The one with a clock (C4E8S3, `cheesecake`) runs the same build. Its dot display shows the time, timers, the volume and words you send it.

What's different:

- Fire OS stays in slot A, rooted by [firebreak](https://github.com/Gamer92000/firebreak). TECHO5 goes in slot B, and you choose which starts by default.
- You connect USB to pads under the rubber foot.
- Which Fire OS you have matters ([#135](https://github.com/HuskerMinion/techo5-dot/issues/135), TECHO5 discussion [#610](https://github.com/HuskerMinion/techo5/discussions/610)). Keep the unit off Wi-Fi until it's installed.

Install: [docs/install-cannoli.md](docs/install-cannoli.md). Board: [docs/hardware-cannoli.md](docs/hardware-cannoli.md).

### Echo Pop

<img src="images/churro.png" alt="CHURRO" width="90" align="right">

The 2023 model C2H4R9 (`churro`). Inside, it is close to the Echo Dot 5th gen. Working on a few units.

What works:

- Our own Linux 6.18 (arm64) kernel from flash, with every driver included and nothing adopted from Fire OS: Wi-Fi, Bluetooth, microphones, speaker amplifier, LED bar and buttons
- A/B root filesystem slots that roll back on their own
- Amazon's own wake word engine, since dot-v1.0.122. [How to turn it on](docs/churro-details.md#amazons-wake-word-engine)
- Music over AirPlay, since dot-v1.0.114 (tried on one unit)
- Units updated by Fire OS (6562 through 8888), with the installer's `--flash-boot` ([techo5-dot#143](https://github.com/HuskerMinion/techo5-dot/pull/143), tried on three units)

What doesn't yet:

- Spotify Connect is in dot-v1.0.114, but not tried on a Pop yet.
- Units with a Macronix flash chip aren't supported yet.

What's different: no rooting first. Slot A's Fire OS boot chain is never written, so `--select-a` starts Fire OS again (`--select-a --flash-boot` on a unit Fire OS has updated).

Install: [docs/install-churro.md](docs/install-churro.md).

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

- Install guides are in the [device table](#supported-devices). The rest of what each one covers is in [dot-details.md](docs/dot-details.md), [dot4-details.md](docs/dot4-details.md), [laser-details.md](docs/laser-details.md), [cannoli-details.md](docs/cannoli-details.md) and [churro-details.md](docs/churro-details.md).
- [docs/porting-plan.md](docs/porting-plan.md): how the Dot 2 port was built, milestone by milestone.
- [docs/hardware.md](docs/hardware.md): Echo Dot 2nd gen board, partitions, kernels and the Bluetooth kernel's security backports.
- [docs/hardware-radar.md](docs/hardware-radar.md): Echo 2nd gen board, audio, kernel, unlock and USB.
- [docs/hardware-donut.md](docs/hardware-donut.md): Echo Dot 3rd gen board, partitions, boot image, Wi-Fi, audio and Bluetooth modules.
- [docs/hardware-crumpet.md](docs/hardware-crumpet.md): 2019 Echo Dot 3rd gen storage, partitions and boot image.
- [docs/hardware-pascal.md](docs/hardware-pascal.md): Echo 3rd gen board, USB pads, audio and boot.
- [docs/hardware-cupcake.md](docs/hardware-cupcake.md): Echo Input differences from the Echo Dot 3rd gen and open checks.
- [docs/hardware-cannoli.md](docs/hardware-cannoli.md): Echo Dot 5th gen board.
- [docs/microphones.md](docs/microphones.md): array measurements, echo cancellation and the LED whine that turned out to be Fire OS's.
- [docs/building.md](docs/building.md): building the kernel, modules, `wpa_supplicant`, `bluez-alsa`, the daemon and the root filesystems yourself.
- `tools/`: the device installers (`install-dot.py`, `install-crumpet.py`, `install-pascal.py`, `install-lidar.py`, `install-cannoli.py`, `install-brownie.py`, `install-ganache.py`, `install-laser.py`, `install-churro.py`), plus `cannoli-boot-default.py`, `set-wifi.py`, `update-boot.py` and `backup-dot.py`.
- `tools/linux/`: initramfs, root filesystem overlays, slot tool, firewall, kernel, and build scripts and patches for `cannoli_hwfixup`, `wpa_supplicant` and `bluez-alsa`.
- `hardware/laser/`: two printable plugs for the Echo 4th gen's USB pads, for pogo pins or jumper wires.
- `cmd/wmtup`: Wi-Fi chip bring-up without Android, for the Dot 2 and Echo 2.
- `cmd/ubiblock`: UBI block management and volume updates, for the Dot 5.
- Daemon source: [TECHO5](https://github.com/HuskerMinion/techo5), branch `main`, built with `-tags dot`. Other targets use:
  - `-tags dot,donut` for Echo Dot 3rd gen and Echo Input
  - `-tags dot,donut,pascal` for Echo 3rd gen
  - `-tags dot,lidar` for Echo Plus 2nd gen, built for arm64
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
| LIDAR | A San Francisco street crossing as an Ouster OS1-64 lidar sees it, by Daniel L. Lu, [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Ouster_OS1-64_lidar_point_cloud_of_intersection_of_Folsom_and_Dore_St,_San_Francisco.png) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| BROWNIE | Chocolate brownie, photo by Ɱ, [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Chocolatebrownie.JPG) | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) (the cropped badge is CC BY-SA 3.0 too) |
| CANNOLI | Sicilian cannoli with pistachio, candied orange and chocolate chips, photo by mat's eye, [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Cannoli_siciliani_(7472226896).jpg) | [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) |
| CHURRO | Churros de lazo, looped churros, photo by Juan Emilio Prades Bel, [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Churros_de_lazo.jpg) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| CRUMPET | Two crumpets, photo by Joe Nixon from Leeds, [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Two_crumpets_copy.jpg) | [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) |
| PASCAL | The calculator Blaise Pascal built in 1642, at the Musée des Arts et Métiers in Paris, photo by Tieum512, [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Machine_a_Calculer_Blaise_Pascale_1642_-_Mus%C3%A9e_des_arts_et_m%C3%A9tiers.jpg) | [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/) |
| GANACHE | Chocolate ganache being poured, photo by Luisa Contreras, [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:00_Ganach%C3%A9_de_chocolate.jpg) | [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) |
| LASER | Laser guide star of ESO's Very Large Telescope pointed at the Milky Way's center, photo by ESO/Yuri Beletsky, [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Laser_Towards_Milky_Ways_Centre.jpg) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |

- [EchoLocal](https://github.com/ygelfand/echolocal) (MIT, Yuri Gelfand): where TECHO5 Dot's daemon began, first making the Echo Dot 2 an ESPHome-native Home Assistant satellite; see the opening and [NOTICE](NOTICE).
- [EchoMuse / emOS](https://github.com/wilbowes/EchoMuse) (MIT, Wil Bowes): the first Linux userspace on this hardware. Its notes on the USB gadget, Wi-Fi patch download and mic array saved days.
- amonet and kaeru ([R0rt1z2](https://github.com/R0rt1z2)): the unlock. Also the Echo Dot 3rd gen's kamakiri-donut kit and its [XDA thread](https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-dot-3rd-gen-2018-donut.4801400/).
- [echo-mt8167-installer](https://github.com/Devily0204/echo-mt8167-installer) (Devily0204): the unlock for the 2019 Echo Dot 3rd gen (`crumpet`) and the Echo 3rd gen (`pascal`).
- [lidar-mainline](https://github.com/LeagueRaINi/lidar-mainline) (LeagueRaINi): the Linux kernel, U-Boot and most of what's known about the Echo Plus 2nd gen's board. Its unlock is [echo-plus-2-unlock](https://github.com/davidwatters/echo-plus-2-unlock) by [davidwatters](https://github.com/davidwatters).
- [firebreak](https://github.com/Gamer92000/firebreak) and [twrp_device_amazon_cannoli](https://github.com/Gamer92000/twrp_device_amazon_cannoli) (Gamer92000), plus [@Gurkengewuerz](https://github.com/Gurkengewuerz) and the contributors in [discussion #610](https://github.com/HuskerMinion/techo5/discussions/610): the Echo Dot 5th gen unlock, recovery, slot-B Linux bring-up and board-variant hardware support.
- [echo-dot-assist](https://github.com/Gamer92000/echo-dot-assist) (MIT, Gamer92000): the Echo Input's firmware worked out (microphones, LED, buttons, line out and Wi-Fi driver) and the Dot 3's speaker findings before it. The Echo Input's kamakiri-cupcake kit and its [XDA thread](https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-input-2018-cupcake.4797603/) are [R0rt1z2](https://github.com/R0rt1z2)'s.
- [Pallav Aggarwal's teardown](https://pallavaggarwal.in/2023/01/10/teardown-amazon-echo-dot-3rd-gen/) of the Echo Dot 3rd gen.
- [@proffalken](https://github.com/proffalken): the [step-by-step install from Linux](https://gist.github.com/proffalken/377ae50146affe1886dddaaacb87926b) (exact Fire OS build, trusting the adb key, byte-safe backups, Linux serial console lookup) behind the [Echo Dot 2nd gen guide](docs/install-biscuit.md) and the cross-platform installer.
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
