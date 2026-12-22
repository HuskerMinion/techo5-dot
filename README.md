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
  <a href="#what-happened-to-the-dot">What changed</a> ·
  <a href="#stock-echo-dot-2-vs-techo5-dot">Stock vs TECHO5 Dot</a> ·
  <a href="#installing">Install</a> ·
  <a href="#echo-2nd-gen">Echo 2nd gen</a> ·
  <a href="#echo-dot-3rd-gen">Echo Dot 3rd gen</a> ·
  <a href="#echo-input">Echo Input</a> ·
  <a href="#echo-dot-4th-gen">Echo Dot 4th gen</a> ·
  <a href="#echo-dot-4th-gen-with-clock">Echo Dot 4th gen with clock</a> ·
  <a href="#echo-4th-gen">Echo 4th gen</a> ·
  <a href="#echo-dot-5th-gen">Echo Dot 5th gen</a> ·
  <a href="#echo-pop">Echo Pop</a> ·
  <a href="#credits">Credits</a> ·
  <a href="https://github.com/HuskerMinion/techo5">TECHO5 for the Echo Show 5</a>
</p>

---

TECHO5 Dot replaces Fire OS on the Amazon Echo Dot 2nd generation (2016, codename `biscuit`), the Echo
2nd generation (2017, codename `radar`), the Echo Dot 3rd generation (2018, codename `donut`) and the
Echo Dot 5th generation (2022, codename `cannoli`) with a small Alpine Linux image and one daemon. The
Echo Input (2018, codename `cupcake`) runs on the Echo Dot 3rd gen's image, the Echo Dot 4th generation
(2020, codename `brownie`) runs on two units, the Echo Dot 4th generation with clock (2020, codename
`ganache`) runs its root filesystem with an installer of its own, and the Echo 4th generation (2020,
codename `laser`) is the newest port, working on its first unit. Each becomes a Home Assistant voice
satellite: it hears the wake word on the device, talks to Home Assistant over its encrypted native API, and
sends nothing to Amazon. It still uses the internet for what you'd expect: checking this repo for signed
updates and setting its clock.

|  |  |
|---|---|
| 🐧 **Real Linux, no Fire OS** | Linux boots from the recovery partition and no Android process runs, not even for Wi-Fi. |
| 🚫 **No Alexa, no Amazon account** | Your voice goes to your Home Assistant, over its encrypted API, and nowhere else. |
| 🎙️ **All seven microphones** | Averaged, with echo cancellation, and a wake word heard on the device. |
| 🔊 **A Bluetooth speaker again** | Pair a phone, or send the Dot's audio to a speaker; a Home Assistant Bluetooth proxy on top. |
| 📞 **A speakerphone again** | Calls through your own SIP provider, placed by voice or from Home Assistant, answered with the action button; a help call that alerts your phones and dials people in turn. |
| 🔐 **Locked down** | A firewall that blocks inbound traffic except what the Dot serves (Home Assistant, mDNS, SSH, Sendspin, the setup page, DHCP, ping and DLNA discovery), plus AirPlay and Spotify Connect on Wi-Fi while they are on; SSH is keys-only and starts off, and the setup page answers only while it is open. |
| 🎤 **Record takes of a word** | For training a wake word: a switch under Privacy & Security in Home Assistant, off by default. With it on, the setup page can ask for a recording and the action button starts it. See [TECHO5's training guide](https://github.com/HuskerMinion/techo5/blob/main/docs/training-wake-word.md). |
| 🔄 **Signed updates with rollback** | ed25519-signed releases install into a spare slot and roll back on their own if they don't come up healthy. |

**Built on [EchoLocal](https://github.com/ygelfand/echolocal)** by Yuri Gelfand (MIT), which first
made the Echo Dot 2 an ESPHome-native Home Assistant satellite with one Go daemon on Fire OS. TECHO5
Dot's daemon is that daemon, by way of TECHO5's `echod` (EchoLocal's code vendored and developed
further), and much of it is still EchoLocal's. What this project adds is Linux in place of Fire OS:
the boot image and slots, Wi-Fi without Android, the seven-microphone work, rebuilt Bluetooth, signed
updates and the installer. See [NOTICE](NOTICE).

It's a sibling of [TECHO5](https://github.com/HuskerMinion/techo5), which did the same for the
Echo Show 5. Both run the same daemon source, built per device.

> **Status: in daily use.** Everything marked ✅ below was verified on a bench Echo Dot 2nd gen
> that came from Fire OS 6574.1, and the installer and updates on two more. Expect rough edges, and
> keep your backups. The Echo 2nd gen (one unit), the Echo Dot 3rd gen (two units), the Echo Input (one
> unit), the Echo Dot 5th gen (several units across board revisions), the Echo Dot 4th gen (two units),
> the Echo Dot 4th gen with clock (three units) and the Echo 4th gen (one unit) are supported too; see
> [Echo 2nd gen](#echo-2nd-gen), [Echo Dot 3rd gen](#echo-dot-3rd-gen), [Echo Input](#echo-input),
> [Echo Dot 4th gen](#echo-dot-4th-gen), [Echo Dot 4th gen with clock](#echo-dot-4th-gen-with-clock),
> [Echo 4th gen](#echo-4th-gen) and [Echo Dot 5th gen](#echo-dot-5th-gen).

## What happened to the Dot

- **Fire OS is gone at runtime.** Linux boots from the recovery partition. No Android process
  runs, not even for Wi-Fi: [`cmd/wmtup`](cmd/wmtup) talks to MediaTek's combo chip directly,
  where Amazon's loader used to.
- **All seven microphones work together.** The daemon averages all seven microphones and cancels
  the speaker's own echo from that average. Measured against the center mic alone, the average heard
  speech 1–2.5 dB better, and 2–4 dB better between 1.5 and 4.7 kHz. Steering a delay-and-sum beam
  added nothing on this 72 mm ring, so it isn't the default. The numbers and method are in
  [docs/microphones.md](docs/microphones.md).
- **Bluetooth came back, rebuilt.** Stock Bluetooth belonged to Fire OS. Here the Dot runs:
  - a kernel built from Amazon's GPL source with Bluetooth turned on and **48 upstream security
    fixes** backported (BlueBorne and later);
  - a bridge from the chip's raw HCI channel to BlueZ;
  - bluez-alsa, rebuilt with an upstream crash fix Alpine's package lacks.
- **Updates can't be forged, and a bad one rolls itself back.** Releases are signed (ed25519). An
  update installs into the spare of two root filesystem slots and boots on trial. If it doesn't
  come up healthy, the Dot returns to the previous slot by itself.

## Stock Echo Dot 2 vs TECHO5 Dot

| | Stock Echo Dot 2 (Alexa) | TECHO5 Dot |
|---|---|---|
| Voice assistant | Alexa, in Amazon's cloud | Home Assistant Assist ✅. Wake word on the device (microWakeWord: "Okay Nabu", "Hey Jarvis", "Hey Mycroft", "Alexa", and seven from the community collection — "Computer", "Jarvis", "Hey Friday", "GLaDOS", "HAL", "Marvin", "Home Assistant") ✅. Speech-to-text and replies come from whatever your Home Assistant pipeline uses |
| Where your voice goes | Amazon | Your Home Assistant, over its encrypted native API ✅ |
| Microphones | 7-mic array, Amazon's processing | All 7 averaged, with echo cancellation on the average ✅ |
| Talking over music | Alexa ducks on wake | Ducks on wake, and also for a few seconds after a *near miss*, so the second try is heard ✅. With echo cancellation on, the microphones stay open while the wake sound plays, so you can speak right after the wake word |
| Speaker | Yes | Yes, a Home Assistant media player ✅ |
| Light ring | Alexa's colors | Wake, listening, thinking, replying and error effects, set from Home Assistant ✅. Choose **Follows the Music** in **Ring follows the room** and, while music plays, the ring moves with its level, bass, middle and treble and swells on the beat. The ring is a configuration entity, so Assist doesn't turn it on with the room's lights |
| Voice and call volume | One volume | **Voice volume** (replies and announcements) and **Call volume** (intercom calls) can each sit a few steps above or below the music volume. **Clearer speech** takes the bass down while replies play, off by default. Replies can play on another Home Assistant media player, with the Dot as the fallback. [Details](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md#voice-volume-and-call-volume) |
| Sounds of your own | No | The volume, button, Bluetooth, listening-ended and Drop In sounds can be your own recordings, one at a time or as a sound pack, on the setup page. [Details](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md#sounds-of-your-own) |
| Baby monitor | No | A private link plays the room's sound live in a phone's browser. Off until you turn it on; the light ring pulses amber while someone listens, and the mute button stops it. [Details](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md#the-baby-monitor) |
| Recent voice requests, live log | No | The last 10 voice requests and the Dot's log as it's written, on the setup page. [Details](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md#recent-voice-requests) |
| Buttons (action, volume, mic mute) | Yes | Yes, all four ✅. Mute is the hardware mute line |
| Timers | Yes | Yes (Home Assistant timers) |
| 3.5 mm audio out | Yes | In the daemon (jack detection, headphone path), with an **Audio output** choice on the setup page and in Home Assistant |
| Bluetooth: phone to Dot (Dot as a speaker) | Yes | Yes ✅. Hold the action button for 5 seconds (the ring pulses blue), or turn on **Bluetooth pairing** in Home Assistant, or say "pair Bluetooth" with [this automation](docs/bluetooth-pairing-automation.yaml). Then pick the Dot on your phone; a chime says it worked. Phone volume works, the wake word still works over the music, and whichever started last plays: phone or Home Assistant media |
| Bluetooth: Dot to a speaker or headphones | Yes | Yes ✅. If no phone pairs within 20 s, pairing mode connects the strongest speaker it hears, since there's no screen to choose on |
| Home Assistant Bluetooth proxy | No | Yes ✅, alongside Bluetooth audio. It keeps scanning after Secure Connections restarts the radio |
| Multi-room music | Alexa groups | Sendspin (Music Assistant) client on port 8928. Built in |
| AirPlay and Spotify Connect | Spotify Connect | Both: off until turned on, on the setup page (Sound) or in Home Assistant. The Dot shows up under its own name in the Apple and Spotify apps (Spotify Premium), and an iPhone can group it with other AirPlay 2 speakers |
| Calling | Alexa calling and Drop In | Yes ✅, through your own SIP provider (TLS and SRTP): "call Alex" by voice, a help call that alerts phones and dials people in turn, calls between your own devices. The action button answers and hangs up, and the ring pulses green. Off until Home Assistant signs the Dot in. See [TECHO5's phone.md](https://github.com/HuskerMinion/techo5/blob/main/docs/phone.md) |
| Skills, shopping | Yes | **No.** Those are Alexa cloud services |
| Routines and smart home control | Alexa | Whatever Home Assistant does ✅ |
| Updates | Amazon, automatic | Signed releases from this repo, offered in Home Assistant, A/B slots with automatic rollback ✅ |
| Remote access | None | SSH, keys only, behind a Home Assistant switch that starts off ✅ |
| Something of your own at boot | No | An executable `/data/techo5-linux/rc.local` starts at the end of every boot, in the background, with its output in `rc.local.log`. Nothing runs unless you put it there. [Details](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md#running-something-of-your-own-at-boot) |
| Network exposure | Amazon's | Firewall: inbound only the Home Assistant API, mDNS, SSH, Sendspin, the setup page, DLNA discovery (SSDP), DHCP replies and ping, and on Wi-Fi AirPlay and Spotify Connect (nothing listens there unless they are on) ✅ |
| Changing Wi-Fi | Alexa app | `wifi-set` on the Dot, or `tools/set-wifi.py` from a computer over USB ✅ |
| If it won't boot | Factory reset | Rescue mode (USB console, SSH, firewall) after five bad boots. Fire OS and TWRP are still on the device, one command away ✅ |

Numbers from the bench unit:
- **Memory:** about 445 MB of 481 MB free with everything running, Bluetooth included.
- **Wake word:** about 30% of one core.
- **Root filesystem:** 49 MB.

### Boot time

Timed from a reboot command until Home Assistant's API answers from another machine, on the same
Dot:

| | Reboot to Home Assistant API |
|---|---|
| Fire OS 6 with the daemon as an Android service | 43.6 s |
| TECHO5 Dot v0.2.0 | 45.5–46.4 s (three runs) |

About the same, not faster. By Linux's own clock the Dot is on Wi-Fi at 21 s and listening for the
wake word at 26 s. The other ~19 s come before that clock starts: shutting down, the bootloader, and
loading the kernel. An earlier build waited for Bluetooth before starting the daemon and took 128 s;
now Bluetooth comes up in the background and a paired speaker reconnects when it's ready.

## What you need

- An Echo Dot 2nd gen, **already unlocked** with amonet, with Fire OS 6 in its system slots (6574.1 or 6575.1, which firebreak now installs), and
  sitting in TWRP or running Fire OS with root adb (for example with
  [EchoLocal](https://github.com/ygelfand/echolocal) installed). Unlocking isn't part of this project;
  [Getting started](https://github.com/HuskerMinion/techo5/blob/main/docs/getting-started.md#echo-dot-2nd-gen)
  has every command. For an Echo 2nd gen, see [Echo 2nd gen](#echo-2nd-gen): it's unlocked the same
  way, over wires soldered inside. For an Echo Dot 3rd gen, unlocked with kamakiri-donut, see
  [Echo Dot 3rd gen](#echo-dot-3rd-gen) for what differs. For an Echo Dot 5th gen, unlocked with firebreak,
  see [Echo Dot 5th gen](#echo-dot-5th-gen) and [docs/install-cannoli.md](docs/install-cannoli.md). For an Echo
  Pop, which needs no unlock or rooting first, see [Echo Pop](#echo-pop) and
  [docs/install-churro.md](docs/install-churro.md).
- Two files for the unlock, both linked from the amonet-biscuit XDA thread (see Getting started): the amonet-biscuit release ZIP (it holds `boot-root.zip`) and the Fire OS update file `update-kindle-biscuit_puffin-NS6574_user_7623_0013121734532.bin`. The installer downloads everything else.
- The Dot joined to Wi-Fi once in Fire OS (optional). If it hasn't been, or you pass `--wifi "<network name>"`, the installer asks for the passphrase.
- A Windows, Linux or macOS computer with Python 3, adb and git
  ([setup for each](https://github.com/HuskerMinion/techo5/blob/main/docs/getting-started.md#set-up-your-computer-once)),
  plus Home Assistant. Nothing is compiled.

## Installing

Starting from a stock Dot? [Getting started](https://github.com/HuskerMinion/techo5/blob/main/docs/getting-started.md)
walks through it in order: updating Fire OS, the amonet unlock (linked), this installer, and Home
Assistant.

In German: [chr-braun's guide for the Echo Dot 2](https://github.com/chr-braun/techo5-dot-de), a
community guide kept by its author. Where it and the English docs differ, the English docs are right.

```
git clone https://github.com/HuskerMinion/techo5-dot
cd techo5-dot
python3 tools/install-dot.py --dry-run   # checks, backups, download, boot image; writes nothing
python3 tools/install-dot.py
```

It finds the Dot on its own (asking which, if several are plugged in) and asks what to call it in Home
Assistant when it has no name yet. From a script, pass `--serial <adb serial> --name "Kitchen"` and it
asks nothing.

### Giving it to someone else

Add `--for-someone-else` to install a Dot that is going to another person:

```
python3 tools/install-dot.py --for-someone-else
```

It asks for no Wi-Fi network, name or key, and writes none. It also clears any name, key and saved network an earlier install left, so the new owner starts fresh. The Dot starts its own setup the next time it is powered on: 45 seconds after it starts, its ring pulses teal and it offers Improv over Bluetooth. The new owner presses any of its buttons, gives it their Wi-Fi from Home Assistant or [improv-wifi.com](https://www.improv-wifi.com), and their Home Assistant can then add it with nothing typed. Its first start also clears anything an earlier owner left. Everything else (backups, image, first boot) is the same. It cannot be used with `--name`, `--wifi`, `--wifi-passphrase-file`, `--key-file` or `--ssh-key`.

The installer:
1. Backs up every boot-critical partition to `backups/<serial>/` and checks each copy against the
   device. On TWRP it reads the real bootloader partitions, not amonet's decoys.
2. Downloads the latest signed release (the root filesystem, the Bluetooth kernel and the rescue
   environment's packages). The manifest is only believed once the release key's signature over it
   checks out — the same key the device itself trusts — and every file is checked against the
   checksums it carries. `--release dot-v0.6.0` picks a version instead of the newest — releases here
   are tagged `dot-vX.Y.Z`, so the tag is what goes in, not the bare version; `--rootfs` and `--kernel`
   take your own builds ([docs/building.md](docs/building.md)).
3. Builds this unit's boot image from **its own** recovery backup, with the Bluetooth kernel for its
   board (`--no-bluetooth-kernel` keeps the unit's own, without Bluetooth). No Amazon binary is ever
   downloaded or published.
4. Writes the image to recovery, and the root filesystem into slot a.
5. Keeps an existing Home Assistant name and key, or asks for a name and makes a key.
6. Reboots, then waits on the Dot's USB console until the boot reports healthy.

Home Assistant then finds the Dot as an ESPHome device.

Updates after that come from this repo's releases, through Home Assistant's update card. They carry the
root filesystem only; a Dot installed before the Bluetooth kernel gets it with
`python3 tools/update-boot.py --serial <serial> --address <address>` (SSH switched on in Home Assistant).
If `backups/<serial>/` from the install is gone or on another computer,
`python3 tools/backup-dot.py --serial <serial> --address <address>` takes a fresh set from the running Dot
over SSH first. On Windows, type `python` for `python3`.

### Power cuts during boot

On the Echo Dot 2nd and 3rd gen, each boot counts one try, and the count goes back to zero once the daemon has stayed up for about a
minute and a half. So a power cut in that first minute and a half after power comes back costs a try.
After five such boots in a row, as on a grid with repeated brownouts, the Dot boots no slot and stays
in its rescue environment (USB console, SSH, firewall) until someone looks. The slots are usually
fine then: over SSH, or on the USB console, run

```
techo5-retry
```

It clears the count and reboots to try the slots again.

A cut in the first seconds of a boot, before TECHO5 has asked the bootloader for the next boot, can
land in Fire OS instead (#37). The bootloader clears that request at every boot. On an Echo Dot 2nd or
3rd gen or an Echo 2nd gen whose unlock's bootloader (kaeru) is a build known to keep it (so far
`2.0.0-g7673aa2`, from the September 2026 amonet and kamakiri-donut kits), TECHO5 asks with a request kaeru
keeps, so such a cut comes back to TECHO5 too; other builds get the request they clear (#101). A unit
already installed gets it with `tools/update-boot.py`. Elsewhere TECHO5 asks first thing, so that window is short. To get back, hold
**+** at power-on, which starts TECHO5 (Getting started,
[Going back to TWRP or Fire OS](https://github.com/HuskerMinion/techo5/blob/main/docs/getting-started.md#going-back-to-twrp-or-fire-os)),
or run `adb reboot recovery` if Fire OS has adb and the Dot shows up on USB. Nothing needs reinstalling.
On a Dot 3, see [Back from Fire OS](#echo-dot-3rd-gen) below.

### Echo 2nd gen

<img src="images/radar.png" alt="RADAR" width="90" align="right">

The Echo 2nd gen (2017, model XC56PY, `radar`) has the Dot's SoC and boot chain, so it uses the same release and the
same installer. The installer and the daemon tell the two apart. Supported, tested on one unit so far.
Details are in [docs/hardware-radar.md](docs/hardware-radar.md).

Tested on that unit: the speaker (with the unit's own EQ), the headphone jack (mono), voice with Home
Assistant, Bluetooth (a phone plays to it), Wi-Fi, all seven microphones, the buttons, the light ring
and the light sensor. Not yet: the vendor's own sound tuning files aren't used. It plays without them.

It can also run [LibreEcho](https://github.com/aslater3/LibreEcho-Linux)'s Linux 6.1 kernel instead of
the 3.18 one, opt-in: `--linux-61` on the installer or on `update-boot.py`, and `--linux-318` goes back.
Bluetooth and the headphone jack aren't tested on 6.1 yet. See
[docs/hardware-radar.md](docs/hardware-radar.md#linux-61-optional).

**USB is inside.** There's no USB port on the case, only D+, D- and GND pads on the amplifier board
inside, marked TP15 (D+), TP14 (D-) and TP13 (GND).
1. Open the case. [LibreEcho](https://github.com/aslater3/LibreEcho)'s disassembly guide shows the
   way in.
2. Solder short wires from a USB cable to D+, D- and GND. Leave its red (5 V) wire unconnected: the
   Echo runs from its own barrel-jack supply. A 3D-printed pogo-pin dock was tried and dropped out once
   TWRP started. Soldered wires were steady.

Once it's installed you rarely need USB (updates, SSH and Home Assistant all go over Wi-Fi), so the
wires can come off afterward. Note which pad is which first.

**Unlock** with amonet-radar v1.0.0 ([R0rt1z2's amonet, branch
`mt8163-radar`](https://github.com/R0rt1z2/amonet/tree/mt8163-radar); the release zip `amonet-radar-v1.0.0.zip` is in
[R0rt1z2's XDA thread](https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-2nd-gen-2017-radar.4801290/)):
1. Hold the action button (the dot) while you plug in the power. The ring turns blue, then white:
   that's stock fastboot.
2. Run `fastbrick.ps1` on Windows, or `fastbrick.sh`. It prints `Exploit most likely successful!`.
   If the script never sees the unit, check the wires and try again. With a flaky pogo dock, Windows
   reported "Port Reset Failed" and "Device Descriptor Request Failed".
3. If the ring then stays green for minutes, unplug the power, hold **+** (volume up) and plug it back
   in. A white ring is amonet's TWRP.

Stock fastboot and TWRP both show white, so go by the step you're on, not only the color. Volume down
at power-on gives amonet's fastboot (a rainbow ring). It doesn't support `fastboot boot`, and
`fastboot reboot` from it returns to Fire OS. Until TECHO5 is installed, holding **+** at power-on gets you back to TWRP.
Afterward TECHO5 sits in the recovery partition where TWRP was: `to-twrp` puts TWRP back (Getting
started, "Going back to TWRP or Fire OS").

**Coming from Fire OS 5.** A unit that sat unplugged for years can still be on Fire OS 5 (5.4.2.5 was
seen), and the installer stops and says so: TECHO5 needs Fire OS 6 in both system slots first. From
amonet's TWRP, with an Echo 2nd gen Fire OS 6 update file (`update-kindle-radar_puffin-…`; one owner
used 6575.1, NS65751 build 8888, from [FTVDB](https://ftvdb.com/echo/firmware/com.amazon.radar.android.os/)):

```
adb shell twrp wipe cache
adb shell twrp wipe data
adb push update-kindle-radar_puffin-<build>.bin /sdcard/update.zip
adb shell twrp install /sdcard/update.zip
adb shell 's=$(bcbtool get_active); case $s in a) bcbtool set_active b;; b) bcbtool set_active a;; esac'
adb reboot recovery
adb shell twrp install /sdcard/update.zip
```

The second install, after switching the active slot, puts it in the other slot as well. This is how two
units were brought from 5.4.2.5 to Fire OS 6 and then installed
([techo5-dot#92](https://github.com/HuskerMinion/techo5-dot/issues/92), thanks @PhagoZ). Check the
[amonet-radar XDA thread](https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-2nd-gen-2017-radar.4801290/) first if you are unsure about a build.

**Back up.** The installer backs up every boot partition itself and checks each copy by md5. A full
copy of the eMMC from TWRP is worth having too: the whole disk is about 3.9 GB and took about 30
minutes over the soldered wires.

**Install** from TWRP:

```
python3 tools/install-dot.py --wifi "<network name>"
```

It asks for the Wi-Fi passphrase and a name for Home Assistant. `--ssh-key <file.pub>` adds your SSH
key. From dot-v1.0.19 on, the release carries the Echo 2nd gen's own Bluetooth kernel and the installer
takes it. With an older release the unit keeps its own kernel, without Bluetooth.

On Windows, a PC that has seen other Amazon devices may bind the TECHO5 USB console (`18d1:4ee7`) to
Google's ADB driver instead of a COM port. The install still finished, because Wi-Fi came up. To get
the console, pick **USB Serial Device** for it in Device Manager.

### Echo Dot 3rd gen

<img src="images/donut.png" alt="DONUT" width="90" align="right">

The Echo Dot 3rd gen (2018, model D9N29T, `donut`) is a different machine from the Dot 2: a MediaTek
MT8516, four microphones, and Wi-Fi and Bluetooth on an MT7668. It uses the same release, installer and
update channel, with its own build of the daemon and its own root filesystem. Supported, tested on one
unit so far. Details are in [docs/hardware-donut.md](docs/hardware-donut.md). The 2019 refresh
(C78MP8, `crumpet`) runs the same root filesystem but has no installer yet:
[docs/install-crumpet.md](docs/install-crumpet.md) says how far it is. The model with a clock is another board and isn't
supported.

Tested on that unit: voice with Home Assistant, all four microphones, the speaker, the headphone jack,
the buttons, mute and its light, the light ring, Wi-Fi, Bluetooth (a phone plays to it), the Bluetooth
proxy, and an update to dot-v1.0.31 from Home Assistant. Not yet tried on a Dot 3: `update-boot.py`,
the rescue after five failed boots, and installing on a unit with no saved Wi-Fi network.

It differs from the Dot 2 in a few places:
- **It keeps its own kernel.** The image carries the unit's stock kernel, which loads Amazon's Wi-Fi
  and Bluetooth drivers from the unit's own system partition. The Bluetooth stack that kernel lacks
  ships as modules built from source, and each release carries their complete source.
- **Linux goes in `swdl`.** There's no recovery partition: the unlock boots `swdl` as recovery,
  where the kit put TWRP. The installer keeps TWRP's copy in the store, so `to-twrp` works as on
  the Dot 2.
- **Our own wpa_supplicant.** Alpine's 2.11 can't finish a Wi-Fi handshake with this driver; ours
  carries a one-line fix (see the hardware notes).

**USB is under the base.** There's no USB port on the case. D− and D+ are on test pads TM4 and TM5,
ground on TM1. Solder short wires from a USB cable: white (D−) to TM4, green (D+) to TM5, black to TM1.
Leave the red (5 V) wire unconnected; the Dot runs from its own adapter. Once it's installed you rarely
need USB, since updates, SSH and Home Assistant all go over Wi-Fi.

**Unlock** with the kamakiri-donut v1.0.0 kit from
[its XDA thread](https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-dot-3rd-gen-2018-donut.4801400/):
hold the action (dot) button while you plug in the power to reach the bootrom, and start kamakiri with
the Dot powered off. The kit leaves TWRP in `swdl` and stock Fire OS in both slots. Then flash its
`boot-root.zip` for root adb.

**Install** from Fire OS with root adb, or from TWRP:

```
python3 tools/install-dot.py
```

It backs up every boot partition, including `swdl` with TWRP in it, builds the image on the unit's own
kernel, and puts the root filesystem on userdata. On Windows the TECHO5 console shows up as a USB serial
device (`1d6b:0104`).

**Back from Fire OS.** A failed update or failed boots go to the other slot or to the rescue
environment, never to Fire OS. A Dot 3 that comes up in Fire OS's Alexa setup (orange ring) has lost
the bootloader message that sends it to `swdl`. Without root adb, the way back is the unlock kit's
fastboot route (#69). With the USB wires on, the Dot shows up in fastboot (`0bb4:0c01`). Run the kit's
`fastboot-step.sh`, which puts TWRP back in `swdl` and starts it, then:

```
python3 tools/install-dot.py --dry-run
python3 tools/install-dot.py
```

The backups from the first install are kept, and the installer keeps the Home Assistant identity, its
key, the wake word models and Wi-Fi.

### Echo Input

<img src="images/cupcake.png" alt="CUPCAKE" width="90" align="right">

The Echo Input (2018, model C1125P, `cupcake`) is the Echo Dot 3rd gen's board without a speaker: the
same MediaTek MT8516, kernel, partitions, four microphones and MT7668 Wi-Fi and Bluetooth, with a
3.5 mm line out for a speaker of your own, one RGB LED in place of the ring, and only the action and
mute buttons. So it runs the Echo Dot 3rd gen's release as it is: the same installer, root filesystem,
daemon build and update channel. The installer and the daemon tell the two apart by the device type id
in idme. Details are in [docs/hardware-cupcake.md](docs/hardware-cupcake.md).

> **Working on one unit.** Update Fire OS to 6.5.7.5 (`NS6575/8338`) before installing, by sideloading
> it in TWRP if the unit came on something older: on 6.5.3 the Wi-Fi firmware crashes about two minutes
> after boot and the Echo Input drops off the network. Keep the installer's backups, and please open an
> issue with what worked and what didn't.

This port was worked out from the Echo Dot 3rd gen's, from
[echo-dot-assist](https://github.com/Gamer92000/echo-dot-assist)'s notes on the Echo Input's firmware
(Gamer92000, MIT), where it runs on Fire OS, and from the Echo Input's GPL kernel source that the Dot 3's
Bluetooth modules are already built from.

What differs from the Dot 3, in short:
- **Sound comes from the line out** (or a Bluetooth speaker). There's no speaker, so there's no Audio
  output choice and no Speaker gain: the volume is the line out's.
- **One LED.** It shows the ring's states in one color (each color channel at its brightest
  segment), so what spins or chases on a ring holds still here.
- **No volume keys.** Use Home Assistant, the setup page or the phone's volume over Bluetooth. The
  volume up and down events aren't offered in Home Assistant, and the hold-two-buttons factory reset
  isn't there either.
- **Power and USB share the micro-USB socket.** No opening the case, no soldering. Until the install
  is done the computer's port powers it; if it restarts or drops off USB, put a powered USB hub in
  between.

**Unlock** with the kamakiri-cupcake kit, **by hand, as
[its XDA thread](https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-input-2018-cupcake.4797603/)
says**, and stop once TWRP is running in `swdl` with stock Fire OS in both system slots. Don't let the
Echo Input go online with the Alexa app on the way: it would update itself.

**Install** from TWRP (or from Fire OS with root adb):

```
python3 tools/install-dot.py --dry-run
python3 tools/install-dot.py
```

As on the Dot 3 it backs up every boot partition (`swdl` with TWRP in it too), builds the image on the
unit's own kernel and puts the root filesystem on userdata. Before it writes anything it checks that
`misc`, `swdl`, the system slots and userdata are where the Dot 3's boot scripts look for them, and
stops if they aren't. The console shows up as "Echo Input Linux" (`1d6b:0104`).

### Echo Dot 4th gen

<img src="images/brownie.png" alt="BROWNIE" width="90" align="right">

The Echo Dot 4th gen (2020, model B7W64E, `brownie`), the round one, has the Echo 4th
gen's SoC, a MediaTek MT8512, but SPI NAND under UBI instead of eMMC, with two boot slots, a 32-bit userspace, an
MT7663 for Wi-Fi and Bluetooth, a TAS5805M amplifier, a TLV320ADC5140 microphone converter and an LP5036
LED ring. Fire OS stays in slot A, untouched, as the way back; TECHO5 Linux goes in slot B and starts on
every power-on. The installer unlocks the unit itself through firebreak's Laser (Echo 4th gen) route,
adapted for brownie, so it needs no rooting first; how the board was opened up and mapped, and what
differs from Laser, is in
[the rooting write-up](https://github.com/Gamer92000/echo-dot-assist/discussions/305).

```
python3 tools/install-brownie.py --rootfs techo5-brownie-rootfs-<version>.tar.gz --dry-run
python3 tools/install-brownie.py --rootfs techo5-brownie-rootfs-<version>.tar.gz
```

[docs/install-brownie.md](docs/install-brownie.md) has what you need first (USB wires on the board's
pads, once per unit, or without soldering our 3D-printable
[pogo-pin USB adapter](https://makerworld.com/en/models/3855696-echo-dot-4th-gen-solderless-pogo-pin-usb-adapter), printed and tested on our units), every step, and `--select-a`, which sends
the unit back to Fire OS.

The latest techo5-dot release carries the brownie root filesystem (`techo5-brownie-rootfs-<version>.tar.gz`)
and its `echod-arm-brownie` daemon, so the commands above install straight from the downloaded file, and
afterwards updates come from Home Assistant like the other Dots': A/B with rollback on a Dot running TECHO5
only, or in place with Fire OS kept (replacing the one slot on userdata). A Dot 4 installed from this
release updates in place from Home Assistant with nothing more to do; one installed before it updates
`boot_b` and stages the new release once from a computer — see
[docs/install-brownie.md](docs/install-brownie.md#updates-with-fire-os-kept-in-place)). Bluetooth and the
3.5 mm jack work on [Linux 6.18](docs/install-brownie.md#dot-4-on-linux-618), and on the 4.9 system in releases after dot-v1.0.113.
Tested on two units so far.

- **Works:** the wake word and Assist, the speaker (TAS5805M) with Fire OS's own tuning, the four
  microphones with the wake word's direction and the beam, the LED ring, the buttons, the light sensor
  and Wi-Fi.
- **In releases after dot-v1.0.113:** Bluetooth and the 3.5 mm output, on 4.9 as well as on Linux 6.18.
- **Optional, TECHO5 only:** `--techo5-only` puts TECHO5 in both boot slots instead of keeping Fire OS
  in slot A, so a bad update falls back to TECHO5. Fire OS does not start again after it
  ([docs/install-brownie.md](docs/install-brownie.md)).

> **Working on two units**, on Fire OS NS6575/8349 and NS65751/8888. Before soldering, tape over the
> 12 V pad (TM91) next to the USB pads: 12 V on the USB lines killed the first board. Please open an
> issue with what worked and what didn't.

### Echo Dot 4th gen with clock

The Echo Dot 4th gen with clock (2020, model B7W644, `ganache`) is the Echo Dot 4th gen with a four-digit
LED clock: the same MediaTek MT8512 board family, SPI NAND under UBI with two boot slots, Wi-Fi and audio,
and it runs the Echo Dot 4th gen's root filesystem and daemon. Its installer is that model's with this
one's numbers. Each MT8512 Echo's preloader only takes a U-Boot signed for that product, so the loaders
are built from this model's own U-Boot, out of its own OTA, and slot B boots its own stock kernel and
device tree with TECHO5's ramdisk. Fire OS stays in slot A, untouched, as the way back; TECHO5 Linux goes
in slot B and starts on every power-on. How the port was worked out (FacMak's loaders) is in
[techo5-dot#112](https://github.com/HuskerMinion/techo5-dot/issues/112).

```
python3 tools/install-ganache.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --rootfs techo5-brownie-rootfs-<version>.tar.gz --dry-run
python3 tools/install-ganache.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --rootfs techo5-brownie-rootfs-<version>.tar.gz --wifi "My network" --ssh-key ~/.ssh/id_ed25519.pub
```

[docs/install-ganache.md](docs/install-ganache.md) has what you need first (USB wires on the board's
pads, once per unit, as on the Echo Dot 4th gen), every step, and `--select-a`, which sends the unit back
to Fire OS.

It takes the Echo Dot 4th gen's root filesystem from the latest techo5-dot release
(`techo5-brownie-rootfs-<version>.tar.gz`), and afterwards updates come from Home Assistant as on the Echo
Dot 4th gen: in place with Fire OS kept, A/B with rollback on a Dot running TECHO5 only. The clock is lit by
the daemon, as
[TECHO5's setup guide](https://github.com/HuskerMinion/techo5/blob/main/docs/setup.md#the-clock-on-an-echo-dot-4th-gen-with-clock)
describes: the time, a running timer's time left, and a dot each for a running timer and a set alarm, with
its brightness, adaptive brightness and 12- or 24-hour format in Home Assistant. A root filesystem whose
daemon predates the clock display leaves the clock dark. Bluetooth and the 3.5 mm jack work on the Echo
Dot 4th gen in releases after dot-v1.0.113. The model with clock runs the same root filesystem, but nobody
has tried them on it yet.

- **Works:** the wake word and Assist, the speaker, the microphones and Wi-Fi, and the clock on a board
  with a TI LP5036.
- **Not yet:** Bluetooth, the 3.5 mm output, and the clock on a board whose clock is on another LED chip.
- **Optional, TECHO5 only:** `--techo5-only` puts TECHO5 in both boot slots instead of keeping Fire OS
  in slot A, as on the Echo Dot 4th gen; not reported on this model yet. Fire OS does not start again
  after it ([docs/install-ganache.md](docs/install-ganache.md)).

> **Installed on three units so far.** The USB pads are the Echo Dot 4th gen's: before soldering, tape
> over the 12 V pad (TM91) next to them; 12 V on the USB lines killed an Echo Dot 4th gen's board. Please
> open an issue with what worked and what didn't.

### Echo 4th gen

The Echo 4th gen (2020, `laser`), the larger round one, is the Echo Dot 4th gen's platform on a bigger
board: the same MediaTek MT8512, but eMMC instead of SPI NAND, two tweeters and a woofer on two TAS5805M
amplifiers, six microphones on two TLV320ADC5140 converters and 24 LEDs on two LP5036s. It runs the Echo
Dot 4th gen's image with its own board files and its own daemon build (`echod-arm-laser`). Fire OS stays in
slot A as the way back; TECHO5 Linux goes in slot B and starts on every power-on. The installer loads
firebreak's Laser loader through the preloader's USB window, so it needs no rooting first, and builds the
unit's images itself from the Fire OS update in the same run. It needs
[firebreak](https://github.com/Gamer92000/firebreak) and
[laser-os-builder](https://github.com/Gamer92000/laser-os-builder) checked out beside this repo:

```
python3 tools/install-laser.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --rootfs techo5-laser-rootfs-<version>.tar.gz --dry-run
python3 tools/install-laser.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --rootfs techo5-laser-rootfs-<version>.tar.gz --wifi "My network" --ssh-key ~/.ssh/id_ed25519.pub
```

[docs/install-laser.md](docs/install-laser.md) has what you need first (USB wires on the board's pads, once
per unit), every step, and `--select-a`, which sends the unit back to Fire OS. Its userdata is large
enough for two root filesystem slots, so updates from Home Assistant install into the slot not running and
roll back on their own if the new one does not come up healthy.

- **Works:** the wake word (heard over music at mid volume), the speaker (two tweeters and a woofer)
  with Fire OS's own crossover, EQ, limiters and volume curve, the six microphones with an echo reference
  that carries a tweeter and the woofer, the LED ring, the buttons and Wi-Fi. The light sensor reads
  the room, but on the first unit its interrupt line is stuck and the driver is unbound at boot
  ([docs/install-laser.md](docs/install-laser.md)), so that unit reports no room brightness.
- **Not tried yet:** Assist after the wake word (the unit has not been added to a Home Assistant voice
  pipeline yet), and an update downloaded from Home Assistant (the slots' update and rollback were tried
  with a root filesystem pushed by hand).
- **Not yet:** Bluetooth, the wake word's direction, the 3.5 mm output, the
  Zigbee/Thread radio.

> **Working on one unit**, installed from stock Fire OS 6575.1 (NS65751/8888) in slot A; the installer
> builds slot B from the 8349 update. Please open an issue with what worked and what didn't.

### Echo Dot 5th gen

<img src="images/cannoli.png" alt="CANNOLI" width="90" align="right">

> **Updates (December 2026).** An Echo Dot 5th gen that keeps Fire OS (the usual install) has room for
> only one copy of TECHO5, so updates from Home Assistant on dot-v1.0.103 and earlier stop with "the store
> has no room for the new slot" (nothing is changed; the device stays on the version it has). From the
> release after dot-v1.0.103 updates run in place, after one step from a computer: see
> [Updates with Fire OS kept](docs/install-cannoli.md#updates-with-fire-os-kept-in-place)
> ([#113](https://github.com/HuskerMinion/techo5-dot/issues/113)). From the release after dot-v1.0.110 the
> root filesystem is smaller (about 93 MB unpacked, from 101.8 MB), so an in-place update needs about 110.5 MB
> of room instead of 120.3 MB and a unit that still has Fire OS's preinstalled packs has room to update in
> place too ([#1073](https://github.com/HuskerMinion/techo5/issues/1073); these numbers are the Echo Dot 5th
> gen's). If an update still says there isn't enough room, see
> [The root filesystem's size](docs/install-cannoli.md#the-root-filesystems-size).

The Echo Dot 5th gen (2022, model C2N6L4, `cannoli`) is a different machine: a MediaTek MT8519 with NAND
under UBI, three microphones, and two boot slots. Fire OS stays in slot A, rooted by
[firebreak](https://github.com/Gamer92000/firebreak)'s cannoli route (`uv run firebreak unlock --device cannoli`,
no bundle needed), and starts on every ordinary power-on. TECHO5 Linux goes in slot B and starts when
Volume-Up is held at power-on (about 10 s). Its image is the unit's own signed kernel with TECHO5's
ramdisk, built on your computer from that unit's backup; `cannoli_hwfixup` detects which amplifier
(MAX98396 or TAS2764), microphone converter (TLV320ADC5140 or AK5704) and LED ring (IS31FL3246 or LP5036)
the board carries. The rooted slot A has Fire OS's OTA autostart off.

As installed, a reboot from Linux lands in Fire OS. `tools/cannoli-boot-default.py` can turn the button
around (`techo5`) so the Dot boots TECHO5 by default, reboots stay in Linux, and Fire OS starts when
Volume-Up is held; run over SSH from Linux (`fireos`), it makes Fire OS the default again. An optional
`techo5-only` mode drops Fire OS altogether so no button reaches it and moves the two root filesystem
slots onto Fire OS's old `system_a` and `system_b` UBI volumes ([docs/install-cannoli.md](docs/install-cannoli.md#techo5-only-no-fire-os-and-the-slots-on-its-volumes-optional)).

> **In daily use on several units across board revisions.** TECHO5's slot B is built for Fire OS
> NS6575/8349 and NS65751/8888 (8888 ships 8349's boot chain byte for byte, and its kernel the same
> exported-symbol CRCs, so TECHO5's kernel modules load on both). The first units on 8888, rooted keeping
> 8888, run TECHO5 ([#135](https://github.com/HuskerMinion/techo5-dot/issues/135), TECHO5 discussion
> [#610](https://github.com/HuskerMinion/techo5/discussions/610)). Units on 6574.1 (8149, 8138) already carry 8349's protected
> volumes and unlock directly; older launch builds take a one-way upgrade to 8349 through firebreak after
> asking; a stock 8888 unit whose adb the installer can read stops before firebreak's unlock (which would put
> 8349 in slot A) and is rooted first with firebreak's own route. A locked unit's build can't be read
> before that unlock, so the installer asks for `8349` to be typed (or `--accept-8349`) to accept that
> slot A gets Fire OS 8349; root a locked 8888 unit with firebreak's route first instead. Other newer
> builds stop with nothing written.
> Which builds firebreak's unlock works on is in its
> [cannoli guide](https://github.com/Gamer92000/firebreak/blob/main/docs/cannoli.md). Keep the unit off
> Wi-Fi until it's installed, so it takes no update past the build it is on.

```
python3 tools/install-cannoli.py --serial <serial> --dry-run
python3 tools/install-cannoli.py --serial <serial> --name Kitchen
```

It detects whether the unit is stock, rooted or in TWRP, unlocks it with firebreak when needed, backs up
every UBI volume and the BL2 copies, builds and writes slot B, and waits for a healthy first boot. Once
installed, Home Assistant updates go into the spare root filesystem slot like any other TECHO5 Dot.
[docs/install-cannoli.md](docs/install-cannoli.md) has what you need first (USB connected to the 3×3 test
pads under the rubber foot, without soldering through our 3D-printable
[pogo-pin guide with a pin-depth spacer](https://makerworld.com/en/models/3842885-echo-dot-5th-gen-pogo-pin-pin-depth-spacer), straight into a computer port rather than a hub) and every step. Unlike the
Dots `install-dot.py` installs, it needs more than the release: the build inputs, the patched `wpa_supplicant` and
`cannoli_hwfixup.ko` are built on your computer first (Linux or WSL), as that page's
[Before the first run](docs/install-cannoli.md#before-the-first-run) says.

### Echo Pop

<img src="images/churro.png" alt="CHURRO" width="90" align="right">

The Echo Pop 1st gen (2023, `churro`) is close to the Echo Dot 5th gen inside. It runs TECHO5 on our own
Linux 6.18 kernel from its flash, with every driver in it (Wi-Fi, Bluetooth, the microphones, the speaker
amplifier, the LED bar and buttons) and nothing of Fire OS adopted. It doesn't need rooting first.
The installer works on factory 2023 units; units Fire OS has updated (6562 through 8888) aren't supported
yet. In [techo5-dot#141](https://github.com/HuskerMinion/techo5-dot/issues/141) such a unit entered
Amazon's locked fastboot and the installer stopped before writing anything (which units:
[docs/install-churro.md](docs/install-churro.md)). Slot A's Fire OS boot chain is never written, so
`--select-a` or `--restore` takes the unit back to stock.

The installer takes the unit over USB from stock: it backs up everything read-only first, writes slot B,
reads it back, then installs TECHO5 into both root filesystem slots over Wi-Fi. It needs the release's
three Echo Pop files (`boot-churro-techo5.fit`, `boot-churro-flash.fit` and `techo5-churro-rootfs-<version>.tar.gz`) and
[firebreak](https://github.com/Gamer92000/firebreak),
[laser-os-builder](https://github.com/Gamer92000/laser-os-builder) and
[echo64](https://github.com/b0bs0n/echo64) beside this repository. Rehearse first with `--dry-run`, which
touches no hardware:

```
python3 tools/install-churro.py --firebreak ../firebreak --laser-os-builder ../laser-os-builder \
    --echo64 ../echo64 --boot-fit boot-churro-techo5.fit --ro-fit boot-churro-flash.fit \
    --rootfs techo5-churro-rootfs-v1.0.110.tar.gz --dry-run
```

Then run it again with `--wifi "My network" --ssh-key ~/.ssh/id_ed25519.pub` in place of `--dry-run`, and
follow its three power cycles. Once installed, Home Assistant updates go into the spare root filesystem slot
and roll back by themselves if a new release doesn't come up healthy.
[docs/install-churro.md](docs/install-churro.md) has what you need first (USB on the test pads, udev rules
on Linux) and every step.

For working on its USB test pads without soldering there's a 3D-printable pogo pin guide for the Pop,
[Echo Pop pogo pin guide](https://makerworld.com/en/models/3844095-echo-pop-pogo-pin-guide#profileId-4441507)
on MakerWorld, made by us and printed and tested on our units.

## Where things are

- [docs/porting-plan.md](docs/porting-plan.md): how it was built, milestone by milestone, and what
  each step proved.
- [docs/hardware.md](docs/hardware.md): the board, partitions, kernels, and the Bluetooth kernel's
  security backports.
- [docs/hardware-radar.md](docs/hardware-radar.md): the Echo 2nd gen: its board, audio, kernel,
  unlock and USB.
- [docs/hardware-donut.md](docs/hardware-donut.md): the Echo Dot 3rd gen: its board, partitions,
  boot image, Wi-Fi, audio and Bluetooth modules.
- [docs/hardware-crumpet.md](docs/hardware-crumpet.md): the 2019 Echo Dot 3rd gen: its storage, partitions and
  boot image. [docs/install-crumpet.md](docs/install-crumpet.md): what an install does, updates and the ways back.
- [docs/hardware-cupcake.md](docs/hardware-cupcake.md): the Echo Input: what it shares with the Echo
  Dot 3rd gen, what differs, and what is still to be checked on a unit.
- [docs/hardware-cannoli.md](docs/hardware-cannoli.md): the Echo Dot 5th gen: its board, why it is
  pinned to Fire OS 8349 and 8888, and the other projects and sources it depends on.
- [docs/microphones.md](docs/microphones.md): the array measurements, echo cancellation, and the
  LED whine that turned out to be Fire OS's.
- `tools/`: the installers (`install-dot.py`, `install-cannoli.py`, `install-brownie.py`,
  `install-laser.py`, `install-churro.py`), the Echo Dot 5 boot-default tool
  (`cannoli-boot-default.py`), the Wi-Fi tool, the boot image updater (`update-boot.py`) and SSH backup
  tool (`backup-dot.py`), and `tools/linux/` (initramfs,
  root filesystem overlays, slot tool, firewall, kernel, `cannoli_hwfixup`, `wpa_supplicant` and
  bluez-alsa build scripts and patches).
- `cmd/wmtup` and `cmd/ubiblock`: Wi-Fi chip bring-up without Android (Dot 2 / Echo 2), and UBI block
  management and volume updates (Dot 5).
- [docs/building.md](docs/building.md): building the kernel, modules, `wpa_supplicant`, bluez-alsa, the
  daemon and the root filesystems yourself.
- The daemon's source: [TECHO5](https://github.com/HuskerMinion/techo5), branch `main`, built with
  `-tags dot` (`-tags dot,donut` for the Echo Dot 3rd gen and Echo Input, `-tags dot,cannoli` for the Echo
  Dot 5th gen).

## Credits

See [NOTICE](NOTICE) for the full list.
- The badges: BISCUIT is a homemade Southern buttermilk biscuit with sorghum syrup, photo by
  Georgiabrown24, [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Homemade_Southern_Buttermilk_Biscuit_with_Sorghum_Syrup.jpg),
  [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) (the cropped badge is CC BY-SA 4.0
  too). RADAR is the 30-foot dish of NSSL's first research Doppler weather radar, NOAA Photo Library,
  OAR/ERL/National Severe Storms Laboratory, public domain,
  [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Nssl0026_-_Flickr_-_NOAA_Photo_Library.jpg).
  DONUT is a chocolate-glazed doughnut with sprinkles, photo by Kiran Foster,
  [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Chocolate-glazed_doughnut_with_sprinkles_(7429937320).jpg),
  [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/). CUPCAKE is a hazelnut cupcake with nougat
  frosting, photo by F_A from Ostwestfalen, Germany,
  [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Hazel_cupcakes_with_nugat_frosting,_January_2013_(8409970387).jpg),
  [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/). BROWNIE is a chocolate brownie, photo by Ɱ,
  [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Chocolatebrownie.JPG),
  [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) (the cropped badge is CC BY-SA 3.0
  too). CANNOLI is Sicilian cannoli with pistachio,
  candied orange and chocolate chips, photo by mat's eye,
  [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Cannoli_siciliani_(7472226896).jpg),
  [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/). CHURRO is churros de lazo, looped churros, photo by
  Juan Emilio Prades Bel, [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Churros_de_lazo.jpg),
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). CRUMPET is two crumpets, photo by Joe Nixon from Leeds,
  [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Two_crumpets_copy.jpg),
  [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/). GANACHE is chocolate ganache being poured, photo by
  Luisa Contreras, [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:00_Ganach%C3%A9_de_chocolate.jpg),
  [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/). LASER is the laser guide star of ESO's Very Large
  Telescope pointed at the Milky Way's center, photo by ESO/Yuri Beletsky,
  [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Laser_Towards_Milky_Ways_Centre.jpg),
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- [EchoLocal](https://github.com/ygelfand/echolocal) (MIT, Yuri Gelfand): the Echo Dot 2 daemon this
  project is built on (see above).
- [EchoMuse / emOS](https://github.com/wilbowes/EchoMuse) (MIT, Wil Bowes): the first Linux
  userspace on this hardware. Its notes on the USB gadget, Wi-Fi patch download and the mic array
  saved days.
- amonet and kaeru ([R0rt1z2](https://github.com/R0rt1z2)): the unlock. The Echo Dot 3rd gen's
  kamakiri-donut kit and its
  [XDA thread](https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-dot-3rd-gen-2018-donut.4801400/).
- [firebreak](https://github.com/Gamer92000/firebreak) and
  [twrp_device_amazon_cannoli](https://github.com/Gamer92000/twrp_device_amazon_cannoli) (Gamer92000), and
  [@Gurkengewuerz](https://github.com/Gurkengewuerz) and the contributors in
  [discussion #610](https://github.com/HuskerMinion/techo5/discussions/610): the Echo Dot 5th gen unlock,
  recovery, slot-B Linux bring-up, and board-variant hardware support.
- [echo-dot-assist](https://github.com/Gamer92000/echo-dot-assist) (MIT, Gamer92000): the Echo
  Input's firmware worked out (its microphones, LED, buttons, line out and Wi-Fi driver), which the
  Echo Input port here is built on, and the Dot 3's speaker findings before it. The Echo Input's
  kamakiri-cupcake kit and its
  [XDA thread](https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-input-2018-cupcake.4797603/)
  are [R0rt1z2](https://github.com/R0rt1z2)'s.
- [Pallav Aggarwal's teardown](https://pallavaggarwal.in/2023/01/10/teardown-amazon-echo-dot-3rd-gen/)
  of the Echo Dot 3rd gen.
- [@proffalken](https://github.com/proffalken): the
  [step-by-step install from Linux](https://gist.github.com/proffalken/377ae50146affe1886dddaaacb87926b)
  (the exact Fire OS build, trusting the adb key, byte-safe backups, the Linux serial console lookup)
  that the getting started guide and the cross-platform installer are based on.
- [jxlarrea](https://github.com/jxlarrea/lineageos-echo-show-camera): echo cancellation
  measurements on the Echo Show family.
- [bluez-alsa](https://github.com/arkq/bluez-alsa) (arkq): the upstream fix for the fdk-aac
  capability crash (6ccf455).
- The Linux kernel's Bluetooth developers: every backported fix is listed with its commit.
- [TECHO5](https://github.com/HuskerMinion/techo5): the daemon, the Linux image tooling and the
  root filesystem slot design this project shares.
- Amazon's GPL kernel source releases for the Echo Dot (2nd generation), Echo_Dot_src-6.5.7.1-20251024,
  and the Echo (2nd generation), Echo_v2_src-6.5.7.1-20251024: the kernels the Bluetooth builds
  start from. For the Echo Dot 3rd gen's Bluetooth modules, the Echo Input's
  (Echo_Input_src-6.5.4.7-20210719, as imported in
  [bengris32/android_kernel_amazon_cupcake](https://github.com/bengris32/android_kernel_amazon_cupcake)).
  For the Echo Dot 5th gen's Bluetooth and hardware-fixup modules,
  Echo_Dot_5th_Gen_src-6.5.7.1-20251027 and Echo_Dot_5th_Gen_src-6.5.5.5-20221208. For the Echo Dot 4th
  gen's Bluetooth modules, Echo_Dot_4th_Gen_src-6.5.6.4-20240803.
- [wpa_supplicant](https://w1.fi/wpa_supplicant/) (Jouni Malinen and contributors, BSD): Wi-Fi on
  the Echo Dot 3rd and 5th gen, rebuilt with small patches.
- [Alpine Linux](https://alpinelinux.org/), [BlueZ](https://www.bluez.org/) and BusyBox: the system
  underneath.
- [microWakeWord](https://github.com/kahrendt/microWakeWord) (Kevin Ahrendt) and the
  [ESPHome wake word models](https://github.com/esphome/micro-wake-word-models): the wake word on
  the device.
- [Home Assistant](https://www.home-assistant.io/), [ESPHome](https://esphome.io/) and
  [go-esphome-device](https://github.com/ygelfand/go-esphome-device): the voice pipeline and the API
  the Dot speaks; [Music Assistant](https://www.music-assistant.io/) for Sendspin.

## License

MIT for this project. See [LICENSE](LICENSE) and [NOTICE](NOTICE). The kernel patches in
`tools/linux/kernel-patches` and the bluez-alsa patch keep their upstream licenses (GPL-2.0 and
MIT), and so do the Echo Dot 3rd and 5th gen's wpa_supplicant patches (BSD) and kernel modules
(`cannoli_hwfixup` and the Bluetooth modules, GPL-2.0).

TECHO5 Dot isn't affiliated with Amazon. Echo and Alexa are trademarks of Amazon.com, Inc.
