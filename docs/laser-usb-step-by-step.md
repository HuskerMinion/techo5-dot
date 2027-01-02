# Echo 4th gen: USB wiring, step by step

This is step 1 of [Putting TECHO5 on an Echo 4th gen](install-laser.md) with pictures. You make a small plug,
wire it to a USB cable and push it into the Echo. Then you go back to that guide for the rest.

You don't have to open the Echo. The pads are in a hole in its cover, behind a small plug that you take out.
Nothing gets soldered to the Echo.

**Unplug the Echo's power first**, and leave the USB cable out of the computer until the last step.

## Pick a plug

| Plug | You need | Soldering |
| --- | --- | --- |
| **Dupont plug** by [wfa001](https://github.com/wfa001) | Three jumper wires with single male Dupont ends | None at the plug |
| **Pogo plug**, ours | Three P100-J pogo pins | A wire on each pin |
| **[Paperclip plug](https://makerworld.com/en/models/3986347-echo-4th-gen-usb-plug-3-paperclips-no-soldering)** by [SergeyAP](https://github.com/SergeyAP) | Three paperclips of 0.8 mm wire and two zip ties | None |
| **[Dock](https://www.printables.com/model/1990771)** by [apnar](https://github.com/apnar), the Echo stands on it | Three P100-B1 pogo pins | A wire on each pin |

New to this? Take the Dupont plug. The pogo pins are springy, so they press on the pads by themselves.

For the paperclip plug or the dock, print it and put it together with the steps on its page. Then come back for
[the multimeter check](#5-check-it-with-the-multimeter). With the dock, skip step 6 after that: it has no cap to push
in or tape. Seat the Echo as the dock's page says, then go on with
[step 2 of the install guide](install-laser.md#step-2-set-up-your-computer).

For all of them you also need a USB-A cable that carries data, a multimeter, and tape. A charge-only cable has no data
wires in it.

## 1. Print the plug

- Dupont plug: [echo_4th_gen_plug_dupont.stl](../hardware/laser/echo_4th_gen_plug_dupont.stl). It's made for metal
  pins 6.5 mm long, so measure yours first. If they differ, change `pin_len` in the
  [OpenSCAD file](../hardware/laser/echo_4th_gen_plug_dupont.scad).
- Pogo plug: [echo_4th_gen_plug.stl](../hardware/laser/echo_4th_gen_plug.stl).

Print it cap down, without supports. We printed ours in PETG with 0.2 mm layers. PLA should work
fine too.

Printed holes often come out a little tight. If a pin doesn't fit, clean the hole with a small drill bit by hand.

## 2. Get the USB cable ready

![A USB-A cable with its other end cut off: green is D+, white is D−, black is ground, and red is not connected](images/laser-usb/02-usb-cable.png)

1. Cut off the end that isn't USB-A.
2. Strip the jacket back and find the four wires.
3. **Cut the red wire back and tape its end.** It carries 5 V from the computer, and the Echo has its own power.
4. Bare a few millimeters of the green, white and black wires.

Wire colors aren't always right. Set the multimeter to continuity and check each wire against the four contacts in
the USB-A end. Red and black go to the two outer contacts. Green and white go to the two inner ones.

Keep the wires short: **under a foot (30 cm)** from the cable's jacket to the Echo. Longer ones made an Echo's slot
B restart over and over ([#188](https://github.com/HuskerMinion/techo5-dot/issues/188)).

## 3. Know your pads

Take the small plug out of the Echo's cover. The pads are in the hole behind it. Keep the plug, so you can put it back
when you're done.

![The hole in the Echo's cover with the notch at the top: D− is TM2 top left, D+ is TM1 bottom left, ground is TM6 bottom middle](images/laser-usb/01-pads.jpg)

You use three of the six pads:

| Pad | Signal | Usual wire |
| --- | --- | --- |
| TM1 | D+ | green |
| TM2 | D− | white |
| TM6 | GND | black |

**Leave TM3, TM4 and TM5 alone.** People have reported about 17.6 V there. We haven't measured it, so treat them as
live whenever the Echo has power. The plug has no holes for them. Don't let a loose wire touch them.

The plug has the same layout. This is its cap with the notch at the top:

![The cap from outside with the notch at the top: D− top left, D+ bottom left, G bottom middle](images/laser-usb/10-cap-face.png)

## 4. Put the plug together

### The Dupont plug

![Cutaway of the Dupont plug: the connectors go in from the cap side until they stop, and 4 mm of each pin sticks out](images/laser-usb/03-dupont-cutaway.png)

1. Cut the far end off each jumper wire and bare it.
2. Join each one to its USB wire: D+ to green, D− to white, G to black. Soldering is best. Slide heat-shrink on
   first.
3. Push the three connectors in from the cap side until they stop. About 4 mm of each pin sticks out.

No soldering iron? A USB-A screw terminal adapter works in place of the cut cable. Check with the multimeter which
screw is which, because the labels on some of them mislead. Leave its 5 V screw empty.

![The finished Dupont plug](images/laser-usb/04-dupont-plug.png)

### The pogo plug

![The plug, the spacer and three P100-J pins](images/laser-usb/06-pogo-parts.png)

**Yes, you can solder to a pogo pin.** Do it before the pin goes into the plastic, because the heat would soften the
print.

![A wire soldered to the back end of a pogo pin, then covered with heat-shrink](images/laser-usb/05-solder-joint.png)

1. Slide a piece of heat-shrink over the wire.
2. Put a little solder on the back end of the pin and on the bare wire.
3. Hold them together and touch them with the iron for a second or two. Too much heat can ruin the spring.
4. Let it cool, and shrink the tubing over the joint. The pins sit 2.7 mm apart, so bare joints can touch.

Keep solder and glue away from the spring tip. It has to move freely.

Now set how far the pins stick out. The tips should be about 3 mm past the end of the plug. You can do that by
eye or with a ruler.

The pictures show a spacer that sets it for you. You don't need it, so it isn't in the print file. If you want one,
set `part = "spacer"` in the [OpenSCAD file](../hardware/laser/echo_4th_gen_plug.scad).

![Cutaway of the plug on the spacer: the pins go in from the cap side until their tips touch the table](images/laser-usb/07-spacer-cutaway.png)

1. Hold the plug cap up. With a spacer, lay the plug on it on a table.
2. Push each pin in from the cap side until its tip is about 3 mm out, or touches the table with a spacer. D+ gets green, D− gets white, G gets black.
3. If a pin slides, put a drop of glue where it enters the cap.

![The finished pogo plug](images/laser-usb/08-pogo-plug.png)

Other ways to get a wire on a pin:

| Way | What to know |
| --- | --- |
| R100 sleeve | A thin tube that a P100 pin slides into. `R100-4S` is made to be soldered, and `R100-4W` takes wrapped wire. The sleeve is 1.67 mm wide and the hole is 1.68 mm, so it should fit. We haven't tried it. |
| Tape | It can work, since the plug stays put. Wrap a few turns of bare wire tightly around the pin, then tape or heat-shrink over them. We haven't tried it. A wire that comes loose during the install can stop a write partway, so tug each one and check it with the multimeter. |

## 5. Check it with the multimeter

Do this before the plug goes anywhere near the Echo.

1. Each tip beeps with its own contact in the USB-A end.
2. No tip beeps with another tip.
3. Nothing beeps with the red wire.

Wiggle the wires while you check. If the beep cuts out, fix that joint now.

## 6. Put it in the Echo

This is for the plugs. The dock has [its own steps](https://www.printables.com/model/1990771).

![The plug above the hole in the cover, with the notch in its cap on the same side as the notch beside the hole](images/laser-usb/09-line-up.png)

1. Turn the Echo so you can see the notch beside the hole.
2. Turn the plug until the notch in its cap is on the same side.
3. Push it in, and tape the cap down firmly.
4. Tape the cable to the Echo too, so a pull on it doesn't move the plug.

Now go on with [step 2 of the install guide](install-laser.md#step-2-set-up-your-computer). Plug the USB
cable into the computer before you run the installer in step 4. It tells you when to plug in the power.

## If the computer doesn't see the Echo

| Try this | Why |
| --- | --- |
| Press on the cap, then tape it tighter | A pin isn't touching its pad. |
| Check that the notches are on the same side | Turned around, the pins sit on the wrong pads. |
| Check green and white with the multimeter | Some cables have them swapped. |
| Shorten the wires and plug in without a hub | Long loose wires garble the data. |
