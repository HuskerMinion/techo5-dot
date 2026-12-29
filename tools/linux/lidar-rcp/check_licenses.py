#!/usr/bin/env python3
"""Fails if the linked firmware holds SDK source or libraries that are not freely redistributable."""
import glob, os, re, sys

B = sys.argv[1]
tail = open(glob.glob(B + "/build/release/*.map")[0]).read()
tail = tail[tail.find("Linker script and memory map"):]
used = {m.group(2) for m in re.finditer(r"0x[0-9a-f]+\s+0x([0-9a-f]+)\s+(\S+\.(?:o\b|a\([^)]*\)))", tail)
        if int(m.group(1), 16)}
deps = {}
for d in glob.glob(B + "/**/*.d", recursive=True):
    deps[os.path.basename(d)[:-2]] = open(d).read().replace("\\\n", " ").split()[1:]
# newlib, the GCC runtime (runtime library exception) and RAIL from librail_release (zlib)
LIBS = re.compile(r"(libc_nano|libgcc|librail_efr32xg12_gcc_release)\.a$")
bad, count = [], 0
for u in used:
    if ".a(" in u:
        lib = u.split("(")[0]
        if not LIBS.search(lib) or ("librail" in lib and "librail_release" not in os.path.join(B, lib) and "librail_release" not in tail):
            bad.append("library " + os.path.basename(lib))
        continue
    if "arm-none-eabi" in u:
        continue
    base = os.path.basename(u)[:-2]
    for src in (w for w in deps.get(base, []) if w.endswith((".c", ".cpp", ".s", ".S"))):
        path = os.path.normpath(os.path.join(B, src))
        head = open(path, errors="replace").read(5000)
        ours = base == "glue" or path.startswith(B + "/autogen/")
        free = re.search(r"SPDX-License-Identifier:\s*(Zlib|BSD-3-Clause|Apache-2\.0|MIT)\b", head) \
            or "Redistribution and use in source and binary" in head or "Apache License" in head
        # MSLA 9.1: third-party code Silicon Labs passes on follows its own license (Arm's startup file)
        third = "Third Party Software" in head and "SPDX-License-Identifier: Apache-2.0" in head
        if (("Master Software License" in head or "MSLA" in head) and not third) or not (free or ours):
            bad.append("source " + path)
        count += 1
        break
if bad or count < 50:
    sys.exit("license check FAILED (%d sources checked):\n  %s" % (count, "\n  ".join(sorted(set(bad)))))
print("license check passed: %d sources" % count)
