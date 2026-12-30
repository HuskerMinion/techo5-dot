# The 2019 Echo Dot 3rd gen, step by step

For somebody who has not done this before. `tools/setup-crumpet.py` takes an Echo Dot 3rd gen of 2019 (C78MP8,
`crumpet`) as Amazon sold it, unlocks it, puts TECHO5 on it, and asks for one thing at a time. If you know your way
around, [install-crumpet.md](install-crumpet.md) has the same steps one by one.

**Nobody has taken a Dot through the whole script yet.** It was tried against a made-up Dot, and its way through the
unlock against that project's own program with the parts that write replaced. What it does before the Dot is
connected was tried on a Mac with an Apple chip and on Linux (Debian, on ARM and on Intel). The installer it ends with has
been run on a real Dot.

## Before you start

- **It can kill the Dot.** The unlock changes the part of the memory the Dot starts from. If the power goes in those
  seconds, nobody can bring it back. The script says so again, and waits for you to type `UNLOCK`.
- **Alexa goes away.** The Dot becomes a speaker and microphone for [Home Assistant](https://www.home-assistant.io/),
  which you need to have running at home.
- **You have to solder three wires**, or print the [pogo-pin adapter](install-crumpet.md#the-pogo-pin-adapter) and use it
  instead. There is no USB socket on this Dot.

## Is it the right Dot?

It says **C78MP8** in small print underneath, and has no clock in its front. The one with a clock looks the same and is
another board; the script stops if it finds one.

## What you need

- The Dot and **its own power adapter**.
- A USB cable that carries data, which you are going to cut. Many cheap ones only charge.
- A soldering iron with a fine tip, and thin solder.
- A Mac (macOS 15 or newer, if it has an Apple chip) or a computer with Linux, with 2 GB free. Windows does not work yet.
- Your Wi-Fi's name and passphrase.
- About an hour with the computer, most of it waiting.

## 1. The three wires

Unplug the Dot. Take off the rubber base and the bottom of the case, so that you see the underside of the board. Cut the
USB cable, keep the end that goes in the computer, and strip its wires. The
[photo in echo-mt8167-installer's guide](https://github.com/Devily0204/echo-mt8167-installer#3-connect-usb--enter-fastboot)
shows the three points:

| Wire | Point on the board |
|---|---|
| Green | `TM5` |
| White | `TM4` |
| Black | `TM1` |
| **Red** | **Nothing.** Cut it short and cover it: the Dot takes its power from its own adapter |

Pull each wire gently when it is cold. Hold the cable to the case with tape, so that the solder does not carry its weight.

## 2. Get the script

**On a Mac, get Python first**, from [python.org/downloads](https://www.python.org/downloads/): the big yellow button, open
what arrives, and say yes to everything. The one Apple has is too old for the unlock.

Then open the Terminal (on a Mac: Applications, Utilities) and paste these lines, one at a time:

```
curl -L https://github.com/HuskerMinion/techo5-dot/archive/refs/heads/main.tar.gz | tar -xz
```
```
cd techo5-dot-main
```
```
python3 tools/setup-crumpet.py
```

The script gets the rest by itself, asking first where there are terms to accept. With `--prepare` at the end of that last
line it only does that part, and you can do it before the Dot is open.

## 3. Do what it asks

It tells you when to touch the Dot, and what the ring should look like. You will need to do these:

1. **Hold the button while you plug it in**, until the ring stays green. This happens twice: once for the unlock, once for
   the install.
2. **Type `UNLOCK`**, after reading the warning. It copies the whole Dot to the `backups` folder first. That copy has the
   Wi-Fi passwords and the account that were in the Dot: keep it, and do not share it.
3. **Give it a name and your Wi-Fi.**
4. **Type `ERASE`**, to put TECHO5 in.
5. **Unplug it and plug it in**, with no button held. The first start takes some minutes.

Until TECHO5 is in, keep the Dot off the internet. If it was ever on your Wi-Fi, turn that Wi-Fi off meanwhile: an update
of Amazon's can undo the unlock.

If the script stops, read what it says and run it again. It looks at the Dot and goes on from where it is.
**If it says not to unplug the Dot, do not**, and leave the computer on too: the Dot can still be saved.

On some Dots, Fire OS runs from the place TECHO5 needs. Then it asks you to let Fire OS start once from its other copy, and
to say whether it did.

## 4. Before you close it

- Home Assistant shows the new device under Settings, Devices & services. Add it within 30 minutes of its first start.
- Say the wake word, and listen to the answer.
- Unplug it, plug it in again, and see that it comes back by itself.

Then cut the wires off, or fold them in, and close the case. The way back to Fire OS needs them, so do not hurry.

## When it does not work

| What you see | What to try |
|---|---|
| The ring never stays green | Hold the button before you plug it in, and keep holding |
| Green ring, and the script keeps waiting | Green and white are the wrong way round, or a wire is loose. Or the cable only charges. If the wires are right, try a USB 2.0 hub between the Dot and the computer: it was the cure for one Dot |
| Linux: "does not let you use the Dot" | Paste the three lines it shows |
| "the unlock does not know this Dot, or the version of Fire OS in it" | It stops there on purpose, with nothing written. Ask at [echo-mt8167-installer](https://github.com/Devily0204/echo-mt8167-installer/issues) with what it said |
| The release "was not made for this Dot" | Wait for the next one. Your Dot has not been touched |
| It is not in Home Assistant | Look at the Wi-Fi name and passphrase first. `tools/set-wifi.py` changes them over the wires |

For anything else, open an issue here with what the script said. Take out names, passwords and serial numbers first.
