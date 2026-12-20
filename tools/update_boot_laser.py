#!/usr/bin/env python3
"""The Echo 4th gen (laser) misc boot-control block: decode it, and set the active slot.

laser is eMMC with A/B slots; the LK picks the slot from a boot-control block near the end of misc's
first 0x368 bytes, and enters recovery (TWRP in slot B) when the standard bootloader-message command
field at the very start of misc holds "boot-recovery". This module reads and writes both, on a misc
image dumped from the unit (firebreak backs misc up), so slot selection can be built and tested on the
host before anything is written back.

Boot-control block (firebreak misc_image() in firebreak/devices-laser laser.py, verified on a live
unit 2026-12-19):
  - a magic 0x42424100 (at misc offset 0x360, little-endian), an init byte (0x364 = 1), then one
    flags byte per slot in the order B (0x365), then A (0x366) — B FIRST.
  - each slot's flags byte: low nibble = priority, INVERTED (0xE selected, 0xF not);
    bits 4-6 = tries remaining; bit 7 = slot marked successful.
  - to boot a slot: its nibble 0xE, three tries, both slots marked successful; the other slot 0xF.

  So a selected+successful slot with three tries is 0x80|0x30|0x0E = 0xBE, and the other slot is
  0x80|0x30|0x0F = 0xBF.

NOTE: the bit math below is exactly as firebreak specifies and is covered by --self-test. The *offset*
of the block inside misc is found by scanning the first 0x368 bytes for the magic (both byte orders),
rather than hard-coded, so this works whatever the exact struct packing is. If the magic is not found,
confirm against a real misc dump (see docs/hardware-laser.md "Open questions").
"""
import argparse
import struct
import sys

BCB_REGION = 0x368               # the LK reads the block from within misc's first 0x368 bytes
BOOTCTRL_MAGIC = 0x42424100
CMD_OFFSET = 0                   # bootloader_message.command (char[32]) at the very start of misc
CMD_LEN = 32
RECOVERY_CMD = b"boot-recovery"

# flags-byte fields
PRIO_MASK = 0x0F
TRIES_SHIFT = 4
TRIES_MASK = 0x70
SUCCESS_BIT = 0x80
PRIO_SELECTED = 0xE              # inverted low nibble: 0xE selected
PRIO_UNSELECTED = 0xF            # 0xF not selected
DEFAULT_TRIES = 3


def encode_slot(selected, tries=DEFAULT_TRIES, successful=True):
    """Build one slot's flags byte."""
    nibble = PRIO_SELECTED if selected else PRIO_UNSELECTED
    byte = (nibble & PRIO_MASK) | ((tries << TRIES_SHIFT) & TRIES_MASK)
    if successful:
        byte |= SUCCESS_BIT
    return byte


def decode_slot(byte):
    """Return (selected, tries, successful) for one slot's flags byte."""
    nibble = byte & PRIO_MASK
    tries = (byte & TRIES_MASK) >> TRIES_SHIFT
    successful = bool(byte & SUCCESS_BIT)
    return (nibble == PRIO_SELECTED, tries, successful)


def find_bootctrl(misc):
    """Find the boot-control block in misc's first 0x368 bytes. Return (offset, '<' or '>') or None."""
    region = misc[:BCB_REGION]
    for order in ("<", ">"):
        needle = struct.pack(order + "I", BOOTCTRL_MAGIC)
        i = region.find(needle)
        if i != -1:
            return (i, order)
    return None


def read_block(misc):
    """Decode the boot-control block. Returns dict or raises ValueError."""
    found = find_bootctrl(misc)
    if not found:
        raise ValueError("boot-control magic 0x42424100 not found in misc's first 0x368 bytes")
    off, order = found
    # magic(4) init(1) slotB(1) slotA(1)  -- B first, per firebreak misc_image()
    _, init_byte, flag_b, flag_a = struct.unpack_from(order + "IBBB", misc, off)
    return {
        "offset": off, "order": order, "init": init_byte,
        "slot_a": decode_slot(flag_a), "slot_b": decode_slot(flag_b),
        "raw_a": flag_a, "raw_b": flag_b,
    }


def set_active_slot(misc, slot, recovery=None):
    """Return a modified copy of misc with the given slot ('a'/'b') selected.

    recovery: True forces the boot-recovery command on, False clears it, None leaves it to the default
    (on for slot b, off for slot a — slot b holds TWRP/recovery)."""
    if slot not in ("a", "b"):
        raise ValueError("slot must be 'a' or 'b'")
    found = find_bootctrl(misc)
    if not found:
        raise ValueError("boot-control magic not found; confirm misc layout against a real dump")
    off, order = found
    out = bytearray(misc)

    flag_a = encode_slot(selected=(slot == "a"))
    flag_b = encode_slot(selected=(slot == "b"))
    # after magic(4)+init(1): slot B byte (0x365) then slot A byte (0x366), per firebreak misc_image()
    struct.pack_into(order + "BB", out, off + 5, flag_b, flag_a)

    want_recovery = (slot == "b") if recovery is None else recovery
    cmd = RECOVERY_CMD if want_recovery else b""
    out[CMD_OFFSET:CMD_OFFSET + CMD_LEN] = cmd.ljust(CMD_LEN, b"\x00")
    return bytes(out)


def _self_test():
    # Build a synthetic misc the firebreak way: magic at 0x360, init=1, then B byte (0x365),
    # A byte (0x366). Start with slot A active -> 0x365=0xBF (B off), 0x366=0xBE (A on), as a
    # freshly-rooted unit reads (verified on hardware 2026-12-19).
    MAGIC_OFF = 0x360
    misc = bytearray(0x80000)
    struct.pack_into("<IB", misc, MAGIC_OFF, BOOTCTRL_MAGIC, 1)
    misc[0x365] = encode_slot(False)  # slot B not selected
    misc[0x366] = encode_slot(True)   # slot A selected
    assert misc[MAGIC_OFF:MAGIC_OFF + 4] == bytes([0x00, 0x41, 0x42, 0x42])  # 0x42424100 LE

    b = read_block(bytes(misc))
    assert b["offset"] == MAGIC_OFF and b["order"] == "<", b
    assert b["slot_a"][0] is True and b["slot_b"][0] is False, b
    assert b["raw_a"] == 0xBE and b["raw_b"] == 0xBF, (hex(b["raw_a"]), hex(b["raw_b"]))

    # select B, expect recovery command on and the on-disk bytes to match firebreak exactly:
    # 0x365 (B) = 0xBE active, 0x366 (A) = 0xBF, command = boot-recovery.
    m2 = set_active_slot(bytes(misc), "b")
    b2 = read_block(m2)
    assert b2["slot_b"][0] is True and b2["slot_a"][0] is False, b2
    assert b2["raw_b"] == 0xBE and b2["raw_a"] == 0xBF
    assert m2[0x365] == 0xBE and m2[0x366] == 0xBF, (hex(m2[0x365]), hex(m2[0x366]))
    assert m2[:len(RECOVERY_CMD)] == RECOVERY_CMD, m2[:16]

    # select A, recovery cleared
    m3 = set_active_slot(m2, "a")
    assert read_block(m3)["slot_a"][0] is True
    assert m3[CMD_OFFSET:CMD_OFFSET + CMD_LEN] == b"\x00" * CMD_LEN

    # bit round-trip for every field
    for sel in (True, False):
        for tries in range(0, 8):
            for ok in (True, False):
                assert decode_slot(encode_slot(sel, tries, ok)) == (sel, tries, ok)
    print("self-test OK")


def main(argv=None):
    p = argparse.ArgumentParser(description="Read/write the laser misc boot-control block.")
    sub = p.add_subparsers(dest="cmd")
    pd = sub.add_parser("decode", help="decode a misc image")
    pd.add_argument("misc")
    for name in ("select-a", "select-b"):
        ps = sub.add_parser(name, help=f"write misc selecting slot {name[-1].upper()}")
        ps.add_argument("misc")
        ps.add_argument("out", nargs="?", help="output file (default: overwrite in place)")
    p.add_argument("--self-test", action="store_true", help="run the built-in checks and exit")
    args = p.parse_args(argv)

    if args.self_test:
        _self_test()
        return 0
    if not args.cmd:
        p.print_help()
        return 1

    with open(args.misc, "rb") as f:
        misc = f.read()

    if args.cmd == "decode":
        b = read_block(misc)
        print(f"boot-control block at offset 0x{b['offset']:x} ({b['order']}-endian), init={b['init']}")
        for name, s in (("A", b["slot_a"]), ("B", b["slot_b"])):
            sel, tries, ok = s
            print(f"  slot {name}: {'SELECTED' if sel else 'not selected'}, tries={tries}, "
                  f"{'successful' if ok else 'not successful'} (0x{(b['raw_a'] if name=='A' else b['raw_b']):02x})")
        cmd = misc[CMD_OFFSET:CMD_OFFSET + CMD_LEN].split(b"\x00")[0]
        print(f"  command field: {cmd!r}" + (" (recovery)" if cmd == RECOVERY_CMD else ""))
        return 0

    slot = args.cmd[-1]
    out = set_active_slot(misc, slot)
    dest = args.out or args.misc
    with open(dest, "wb") as f:
        f.write(out)
    print(f"wrote {dest}: slot {slot.upper()} selected"
          + (", boot-recovery set" if slot == "b" else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
