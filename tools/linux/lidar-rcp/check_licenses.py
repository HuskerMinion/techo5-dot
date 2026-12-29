#!/usr/bin/env python3
"""Fails if the linked firmware holds SDK source or libraries that are not freely redistributable.

    check_licenses.py BUILD_FOLDER

It takes what went into the firmware from the linker map, and what each object was compiled from from its .d
file. A source needs a free license in its header. An SDK header under Silicon Labs' own license may only give
names and constants to this firmware: a function or a macro with statements from one, used by a source, would
put that license's code into it. (An inline function nothing calls leaves nothing behind.)
"""
import glob
import os
import re
import sys

# newlib and the GCC runtime from the toolchain, and RAIL from librail_release (zlib), by full path
LIBS = re.compile(r"/arm-none-eabi/(\S+/)?(libc_nano|libgcc)\.a$|/librail_release/librail_efr32xg12_gcc_release\.a$")
FREE = re.compile(r"SPDX-License-Identifier:\s*(Zlib|BSD-3-Clause|Apache-2\.0|MIT)\b"
                  r"|Redistribution and use in source and binary|Licensed under the Apache License")
MSLA = re.compile(r"Master\s+Software\s+License|\bMSLA\b")
# slc writes these two from its templates without a license line: the calls and pin settings of this project
GENERATED = ("autogen/sl_event_handler.c", "autogen/sl_uartdrv_init.c")
OURS = ("glue.c",)
FUNCTION = re.compile(r"\b(\w+)\s*\([^;{}()]*(?:\([^;{}()]*\)[^;{}()]*)*\)\s*\{")
MACRO = re.compile(r"^[ \t]*#[ \t]*define[ \t]+(\w+)\([^)]*\)[^\n]*[;{]", re.M)


def read(path):
    with open(path, errors="replace") as f:
        return f.read()


def without_comments(text):
    return re.sub(r"/\*.*?\*/|//[^\n]*", " ", text, flags=re.S)


def code_names(text):
    """The functions and the macros with statements a header defines."""
    text = without_comments(text).replace("\\\n", " ")
    return (set(FUNCTION.findall(text)) | set(MACRO.findall(text))) - {"if", "for", "while", "switch"}


def linked(build):
    """The objects and libraries with content in the firmware, by path."""
    maps = glob.glob(build + "/build/release/*.map")
    if len(maps) != 1:
        sys.exit("want one linker map in %s/build/release" % build)
    text = read(maps[0])
    text = text[text.find("Linker script and memory map"):]
    return {m.group(2) for m in re.finditer(r"0x[0-9a-f]+\s+0x([0-9a-f]+)\s+(\S+\.(?:o\b|a\([^)]*\)))", text)
            if int(m.group(1), 16)}


def check(build):
    bad, sources, headers = set(), 0, set()
    for item in linked(build):
        if ".a(" in item:
            lib = os.path.normpath(os.path.join(build, item.split("(")[0]))
            if not LIBS.search(lib):
                bad.add("library " + lib)
            continue
        if "/arm-none-eabi/" in item:  # the toolchain's crt files, like libgcc
            continue
        dep = os.path.join(build, item[:-2] + ".d")
        if not os.path.isfile(dep):
            bad.add("no .d file for " + item)
            continue
        rule = read(dep).replace("\\\n", " ").split("\n")[0].split(":", 1)[1].split()
        found = [w for w in rule if w.endswith((".c", ".cpp", ".s", ".S"))]
        if not found:
            bad.add("no source for " + item)
        texts = {}
        for name in rule:
            path = os.path.normpath(os.path.join(build, name))
            texts[path] = read(path)
        for path, text in texts.items():
            if not path.endswith((".c", ".cpp", ".s", ".S")):
                headers.add(path)
                names = code_names(text) if MSLA.search(text) else ()
                for other, body in texts.items() if names else ():
                    for used in names & set(re.findall(r"\w+", without_comments(body))) if other != path else ():
                        bad.add("%s from %s, used in %s" % (used, path, other))
                continue
            sources += 1
            # MSLA 9.1: third-party code Silicon Labs passes on follows its own license (Arm's startup file)
            third = "Third Party Software" in text and "SPDX-License-Identifier: Apache-2.0" in text
            own = os.path.relpath(path, build) in GENERATED + OURS
            if (MSLA.search(text) and not third) or not (FREE.search(text) or own):
                bad.add("source " + path)
    return bad, sources, len(headers)


if __name__ == "__main__":
    bad, sources, headers = check(os.path.abspath(sys.argv[1]))
    if bad or sources < 50:
        sys.exit("license check FAILED (%d sources checked):\n  %s" % (sources, "\n  ".join(sorted(bad))))
    print("license check passed: %d sources, %d headers" % (sources, headers))
