#!/usr/bin/env python3
"""Take an Echo 4th gen (laser, L4S3RE) to TECHO5 Linux in slot B, keeping (rooted) Fire OS in slot A.

    python3 tools/install-laser.py --firebreak ../gamer-firebreak --dry-run
    python3 tools/install-laser.py --firebreak ../gamer-firebreak \\
        --rootfs techo5-laser-rootfs-<version>.tar.gz --wifi "My network" --ssh-key ~/.ssh/id_ed25519.pub

STATUS: SCAFFOLD. This detects the unit, gates on identity/build and prints the plan under --dry-run.
It does NOT yet build or write a TECHO5 image: the on-host hardware bring-up it needs (kernel/DTB from
the unit, the TAS5805M + MT8512-AFE audio fixup, the MT7663 Wi-Fi/BT adopt, the LP5036 LED ring) is not
written yet. A real (non-dry-run) run stops with a clear message pointing at docs/hardware-laser.md.

The Echo 4th gen is eMMC with A/B slots, so the plan mirrors the Echo Dot 5th gen (cannoli): keep Fire
OS in slot A as the way back, put TECHO5 in slot B, built on the host from the unit's own kernel, drivers
and firmware (Amazon's, so never redistributed). The unlock + TWRP-in-slot-B it rides is firebreak's
`unlock --device laser`; the MT8512 loader route is laser-os-builder's, as brownie uses. See
docs/install-laser.md for the full flow and docs/hardware-laser.md for the hardware map.
"""
import argparse
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# --- identity the connected Echo must report (echo-dot-assist devices/laser/device.conf) ---
PRODUCT = "laser"                       # getprop ro.product.device
MODEL = "AEOLS"                         # getprop ro.product.model
MODEL_NUMBER = "L4S3RE"
SOC = "mt8512"
FIRMWARE_ID = "NS6575"                  # the only build worked out against
BUILD = "8349"                          # Fire OS 6.5.7.5
FIRMWARE_FILE = "update-kindle-laser_mt8512-NS6575_user_8349_0013323246980.bin"
FIRMWARE_SHA256 = "a117deba405ba3d8c17f0a1b054e24274ebd14b703150536abc5b0f00f88218f"

FIREBREAK_UNLOCK = ("firebreak", "unlock", "--device", "laser")
NOT_READY = (
    "install-laser is a scaffold: the TECHO5 image build and the slot-B write are not implemented yet.\n"
    "What is still needed is tracked in docs/hardware-laser.md (\"Open questions\") and needs a real\n"
    "laser unit: build-laser-image.py, init-laser, laser_hwfixup (TAS5805M + MT8512 AFE), the MT7663\n"
    "Wi-Fi/BT adopt, update_boot_laser.py and the confirmed DTB / kernel command line.\n"
    "Use --dry-run to see the intended plan without touching the unit."
)


def have(cmd):
    return shutil.which(cmd) is not None


def adb_getprop(prop):
    """Best-effort getprop over adb; None if adb or the unit is not there."""
    if not have("adb"):
        return None
    try:
        out = subprocess.run(["adb", "shell", "getprop", prop], capture_output=True,
                             text=True, timeout=10)
    except (subprocess.TimeoutExpired, OSError):
        return None
    return out.stdout.strip() or None


def detect():
    """Return (found, device, model, build) for whatever is on adb right now."""
    device = adb_getprop("ro.product.device")
    model = adb_getprop("ro.product.model")
    # ro.build.lab126.build is the clean Amazon build number (e.g. 8349); version.serial is a fallback.
    build = adb_getprop("ro.build.lab126.build") or adb_getprop("ro.build.version.serial")
    return (device is not None, device, model, build)


def gate(device, model, build):
    """Check the connected unit is a laser on the supported build. Returns list of problems."""
    problems = []
    if device and device != PRODUCT:
        problems.append(f"ro.product.device is {device!r}, expected {PRODUCT!r} (this is not a laser)")
    if model and model != MODEL:
        problems.append(f"ro.product.model is {model!r}, expected {MODEL!r}")
    if build and BUILD not in str(build):
        problems.append(f"build is {build!r}, expected {BUILD} (NS6575); only {BUILD} is worked out")
    return problems


def print_plan(args):
    print(f"TECHO5 install plan for the Echo 4th gen ({PRODUCT}, {MODEL_NUMBER}, {SOC}), build {BUILD}:")
    steps = [
        "find the unit and what it runs (stock / rooted slot A / TWRP slot B / RAM fastboot)",
        f"gate on identity+build: device={PRODUCT}, model={MODEL}, build NS6575/{BUILD}",
        f"root if needed: {' '.join(FIREBREAK_UNLOCK)} (skipped if rooted + TWRP already in slot B)",
        "back up slot A, slot B, misc and Wi-Fi/BT firmware (reuse firebreak's backup dir)",
        "build slot B image on host: kernel/DTB from the unit's 8349 boot, TECHO5 ramdisk (init-laser),"
        " laser_hwfixup (TAS5805M + AFE), MT7663 payload   [NOT IMPLEMENTED]",
        "ask name / Wi-Fi / Home Assistant key",
        "write boot_b, system_b, then misc's slot-B boot-control block, each read back   [NOT IMPLEMENTED]",
        "boot slot B and wait on the USB console for a healthy boot",
    ]
    for i, s in enumerate(steps, 1):
        print(f"  {i}. {s}")
    print()
    print("Slot A (rooted Fire OS), the LK, the TEEs and userdata are never written.")
    print()
    print("FIRST-BUILD MILESTONE (boot + USB): get U-Boot to boot our ramdisk from slot B and give a")
    print("root shell over USB. Implemented pieces toward it:")
    print("  - tools/update_boot_laser.py : misc boot-control block (select slot B + recovery). TESTED.")
    print("  - tools/linux/init-laser     : bring-up ramdisk, USB-ACM + UART rescue shell. NEEDS A UNIT.")
    print("  Still to build: build-laser-image.py (kernel/DTB from the unit's 8349 boot + this ramdisk).")
    if args.firebreak:
        print(f"\nfirebreak checkout: {args.firebreak}")
    print("\nThis is a dry run / scaffold; nothing was written to the unit.")


def main(argv=None):
    p = argparse.ArgumentParser(description="Install TECHO5 on the Echo 4th gen (laser). SCAFFOLD.")
    p.add_argument("--firebreak", help="path to the firebreak / gamer-firebreak checkout")
    p.add_argument("--laser-os-builder", help="path to the laser-os-builder checkout (loaders)")
    p.add_argument("--rootfs", help="techo5-laser-rootfs-<version>.tar.gz to push into the store")
    p.add_argument("--wifi", help="Wi-Fi SSID (passphrase is asked for, never on the command line)")
    p.add_argument("--ssh-key", help="public SSH key to install for the rescue/root login")
    p.add_argument("--name", help="the unit's name")
    p.add_argument("--serial", help="USB serial, when other devices are on USB")
    p.add_argument("--select-a", action="store_true", help="write only misc's slot-A block (back to Fire OS)")
    p.add_argument("--dry-run", action="store_true", help="detect + gate + print the plan, write nothing")
    args = p.parse_args(argv)

    found, device, model, build = detect()
    if found:
        print(f"On adb now: device={device!r} model={model!r} build={build!r}")
        for problem in gate(device, model, build):
            print(f"  ! {problem}")
    else:
        print("No unit on adb right now (that is fine for --dry-run).")
    print()

    if args.dry_run or not found:
        print_plan(args)
        return 0

    # A real run is gated until the hardware bring-up exists.
    print(NOT_READY, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
