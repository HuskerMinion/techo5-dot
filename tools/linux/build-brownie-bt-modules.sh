#!/bin/bash
# build-brownie-bt-modules.sh — the modules for the Echo Dot 4th gen's stock 4.9.77+ kernel: the Bluetooth
# stack, which it is built without (CONFIG_BT is off), and t5_dsphold. Linux, no root; run it in a container.
#
#   tools/linux/build-brownie-bt-modules.sh [--source-tarball OUT.tar.xz] --clock-boot <ganache boot.img> \
#       --laser-boot <laser boot.img> <stock boot.img> <stock module>...
#
# --clock-boot is the stock boot.img of the Echo Dot 4th gen with clock (install-ganache.py takes it out of the
# OTA: ganache-work/img/boot.img). It runs the same root filesystem on its own build of the kernel, so every
# import is compared with that kernel too. --laser-boot is the Echo 4th gen's (install-laser.py:
# laser-work/img/boot.img), whose image carries all of these modules as well.
#
# --source-tarball writes the complete corresponding source of the modules (the tree as built, its config, the
# list of what came from mainline, these scripts) for the release: the modules are GPL-2.0.
#
# The radio's side stays MediaTek's: the stock btmtksdio.ko makes /dev/stpbt, raw H4, and btbridge turns
# that into hci0 through hci_vhci, as on the Echo Dots 3rd and 5th gen. Built here: bluetooth.ko,
# hci_vhci.ko and rfcomm.ko. The crypto they need (AES, ECB, CMAC, SHA-256) and CRC16 are built into the
# stock kernel.
#
# t5_dsphold.ko (dsphold/) holds the audio DSP in reset over a restart. boot.sh loads it by name, early, on the
# Dot with clock and on the Echo 4th gen; it is not in load-order, which is the Bluetooth stack's. To build it alone
# from the source tarball, once that tree is built: make -C src O=../out M=$PWD/src/techo5-dsphold \
#   LDFLAGS_MODULE=--build-id=none modules
#
# The kernel has MODVERSIONS: it refuses a module whose imports carry CRCs other than its own. The CRCs
# hash the types behind each symbol, so the whole tree is built and every CRC our modules import is
# compared with the shipped kernel's, read out of its boot.img (kcrc.py). One that differs stops the
# build; nothing here edits a CRC or a vermagic.
#
# The tree: kernel/mediatek/4.9 in the platform.tar of Amazon's GPL source release for this model,
# AMZ_TARBALL, Echo_Dot_4th_Gen_src-6.5.6.4-20240803 (URL and SHA-256 below; its MD5 is the bucket's ETag).
# It is trimmed to what Amazon compiled, so what it lacks (net/bluetooth, scripts/config, ...) comes from
# mainline 4.9.77 (MAINLINE, the kernel.org tarball), never over a file Amazon's tree has.
#
# That release is older than the shipped kernel, which has two of upstream's security fixes that it does
# not, each changing a type the CRCs hash (SHIPPED_FIXES below makes the same two changes to the headers):
#   - CVE-2020-12826 (d1e7fd6462ca, "signal: Extend exec_id to 64bits"): task_struct's parent_exec_id and
#     self_exec_id are u64. Seen in the shipped code too: task_struct's later fields sit 12 bytes on.
#   - CVE-2019-11478 (f070ef2ac667, "tcp: tcp_fragment() should apply sane memory limits"): one more TCP
#     counter, TCPWqueueTooBig, a string the shipped kernel has; the counters' size is in struct net's CRC.
# Without them 135 of our 252 imports differ, with the first alone 66. A newer release from Amazon should
# have both, and then the edits are skipped.
#
# The Bluetooth code itself (net/bluetooth, include/net/bluetooth, hci_vhci.c) is not 4.9.77's, which
# has every remote hole found since January 2018 (BleedingTooth, KNOB, BIAS, ...), but that of 4.9.337, the
# last 4.9 release (STABLE, the kernel.org tarball), taken whole. Nothing outside those folders is taken
# from it but kref_read(), an inline it calls: the rest has to stay as the shipped kernel was built. The branch ended in January 2023, so
# fixes made after that are not in it.
#
# The config is the shipped kernel's own (IKCONFIG in boot.img), Bluetooth as modules on top.
# The compiler is the shipped kernel's own: Linaro GCC 4.9-2017.01 (TOOLCHAIN, its unpacked folder).
#
# Environment: AMZ_TARBALL, MAINLINE, STABLE, TOOLCHAIN (all required), WORK (default /tmp/techo5-brownie-kernel), OUTDIR
# (default build/brownie-bt-modules, where build-dot-rootfs.py --board brownie looks), KEEP_MISMATCH=1 to leave modules that fail the CRC check in
# WORK/rejected for study (they are never put in OUTDIR).
#
# Debian 13 packages: gcc libc6-dev make bc python3 xz-utils bzip2 perl bison flex libssl-dev file cpio kmod lzop.
# About 3 GB in WORK and 3 minutes on 12 cores. The build needs no network.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
SRCTAR=
if [ "${1:-}" = --source-tarball ]; then
	SRCTAR=$(realpath -m "${2:?--source-tarball needs a file}")
	shift 2
fi
[ "${1:-}" = --clock-boot ] || { echo "give the clock model's kernel too: --clock-boot <ganache boot.img>" >&2; exit 1; }
CLOCKIMG=$(realpath "${2:?--clock-boot needs a file}"); shift 2
[ "${1:-}" = --laser-boot ] || { echo "give the Echo 4th gen's kernel too: --laser-boot <laser boot.img>" >&2; exit 1; }
LASERIMG=$(realpath "${2:?--laser-boot needs a file}"); shift 2
BOOTIMG=$(realpath "${1:?usage: $0 <stock boot.img> <stock module>...}"); shift
[ $# -gt 0 ] || { echo "give at least one stock module" >&2; exit 1; }
STOCK=(); for m in "$@"; do STOCK+=("$(realpath "$m")"); done
: "${AMZ_TARBALL:?}" "${MAINLINE:?}" "${STABLE:?}" "${TOOLCHAIN:?}"
WORK=${WORK:-/tmp/techo5-brownie-kernel}
OUTDIR=${OUTDIR:-$HERE/../../build/brownie-bt-modules}
KCRC=$HERE/kcrc.py
# https://fireos-audio-src.s3.amazonaws.com/JKQOQfiXSPcNNaEQTxzZMjWtOi/Echo_Dot_4th_Gen_src-6.5.6.4-20240803.tar.bz2
AMZ_SHA256=${AMZ_SHA256:-0c6cd7c3e658f450068b8c820016b8baa5d3bf158b6bdadbcfca60114489fb9c}
# https://cdn.kernel.org/pub/linux/kernel/v4.x/linux-4.9.77.tar.xz
MAINLINE_SHA256=7c29bc3fb96f1e23d98f664e786dddd53a1599f56431b9b7fdfba402a4b3705c
# https://cdn.kernel.org/pub/linux/kernel/v4.x/linux-4.9.337.tar.xz
STABLE_SHA256=5385aaec55c766e3f462511453f5c63d7898b2d0e9ea74f22a23ebbedab0b3c6
SRC=$WORK/src O=$WORK/out NEW=$WORK/modules
export ARCH=arm CROSS_COMPILE=$TOOLCHAIN/bin/arm-linux-gnueabihf-
"${CROSS_COMPILE}gcc" --version | head -1
"${CROSS_COMPILE}gcc" --version | grep -q 'Linaro GCC 4.9-2017.01' || { echo "not the shipped kernel's compiler" >&2; exit 1; }

# The tree, and what it lacks from mainline.
if [ ! -f "$WORK/FILLED" ]; then
	rm -rf "$SRC" "$WORK/linux-4.9.77"; mkdir -p "$SRC"
	printf '%s  %s\n' "$AMZ_SHA256" "$AMZ_TARBALL" "$MAINLINE_SHA256" "$MAINLINE" "$STABLE_SHA256" "$STABLE" | sha256sum -c -
	tar -C "$WORK" -xJf "$MAINLINE"
	tar -xOjf "$AMZ_TARBALL" platform.tar | tar -C "$SRC" --strip-components=3 -xf - kernel/mediatek/4.9
	(cd "$WORK/linux-4.9.77" && find . ! -type d) | LC_ALL=C sort > "$WORK/fill.all"
	(cd "$SRC" && find . ! -type d) | LC_ALL=C sort > "$WORK/fill.have"
	LC_ALL=C comm -23 "$WORK/fill.all" "$WORK/fill.have" > "$WORK/FILLED.tmp"
	tar -C "$WORK/linux-4.9.77" -cf - -T "$WORK/FILLED.tmp" | tar -C "$SRC" --skip-old-files -xf -
	# The Bluetooth code, all of it from the last stable release; the Kconfig files stay.
	rm -rf "$WORK/linux-4.9.337"
	tar -C "$WORK" --exclude=Kconfig -xJf "$STABLE" linux-4.9.337/net/bluetooth linux-4.9.337/include/net/bluetooth \
		linux-4.9.337/drivers/bluetooth/hci_vhci.c
	find "$SRC/net/bluetooth" "$SRC/include/net/bluetooth" -type f ! -name Kconfig -delete
	cp -r "$WORK/linux-4.9.337/." "$SRC/"
	# It reads a reference count with kref_read(), an inline that 4.9 got after 4.9.77 (4.9.337's, word for word).
	h=$SRC/include/linux/kref.h
	grep -q 'kref_read' "$h" || sed -i '0,/^#endif \/\* _KREF_H_ \*\/$/s//static inline int kref_read(const struct kref *kref)\n{\n\treturn atomic_read(\&kref->refcount);\n}\n\n&/' "$h"
	grep -q 'kref_read' "$h" || { echo "no place for kref_read in $h" >&2; exit 1; }
	# SHIPPED_FIXES
	h=$SRC/include/linux/sched.h
	sed -i -E 's/^([[:space:]]+)u32 ((parent|self)_exec_id;)/\1u64 \2/' "$h"
	[ "$(grep -cE '^[[:space:]]+u64 (parent|self)_exec_id;' "$h")" = 2 ] || { echo "no exec_id pair in $h" >&2; exit 1; }
	h=$SRC/include/uapi/linux/snmp.h
	grep -q LINUX_MIB_TCPWQUEUETOOBIG "$h" ||
		sed -i 's/^\t__LINUX_MIB_MAX$/\tLINUX_MIB_TCPWQUEUETOOBIG,\t\t\/* TCPWqueueTooBig *\/\n&/' "$h"
	grep -q LINUX_MIB_TCPWQUEUETOOBIG "$h" || { echo "no counters' end in $h" >&2; exit 1; }
	mv "$WORK/FILLED.tmp" "$WORK/FILLED"
	echo "filled $(wc -l < "$WORK/FILLED") files from mainline"
fi
# The shipped release is 4.9.77+, the plus of a git tree off a tag.
echo "+" > "$SRC/.scmversion"

mkdir -p "$O"
python3 -I - "$KCRC" "$BOOTIMG" "$O/.config.new" <<'EOF'
import gzip, importlib.util, sys
spec = importlib.util.spec_from_file_location("kcrc", sys.argv[1]); k = importlib.util.module_from_spec(spec)
spec.loader.exec_module(k)
img = k.image(sys.argv[2]); i = img.find(b"IKCFG_ST")
if i < 0: sys.exit("the stock kernel has no IKCONFIG")
open(sys.argv[3], "wb").write(gzip.decompress(img[i + 8:img.index(b"IKCFG_ED", i)]))
EOF
cp "$O/.config.new" "$O/.config.stock"
# Modules only. No HID, BNEP, high speed or debugfs: techo5-bt runs bluetoothd without them. Amazon's
# verity certificate is not in the source, and nothing here is signed.
bash "$SRC/scripts/config" --file "$O/.config.new" \
	-m BT -e BT_BREDR -e BT_LE -m BT_RFCOMM -e BT_RFCOMM_TTY -m BT_HCIVHCI \
	-d BT_HS -d BT_LEDS -d BT_HIDP -d BT_BNEP -d BT_6LOWPAN -d BT_SELFTEST -d BT_DEBUGFS \
	--set-str SYSTEM_TRUSTED_KEYS ""
KMAKE=(make -C "$SRC" O="$O" HOSTCFLAGS="-fcommon -w")
if ! cmp -s "$O/.config.new" "$O/.config.src"; then
	cp "$O/.config.new" "$O/.config.src"; cp "$O/.config.new" "$O/.config"
	"${KMAKE[@]}" -s olddefconfig
fi
grep -q '^CONFIG_BT=m' "$O/.config" && grep -q '^CONFIG_BT_HCIVHCI=m' "$O/.config" || { echo "Bluetooth did not stick in the config" >&2; exit 1; }
# Anything else that moved is a difference from the shipped kernel: show it.
diff <(grep -E '^(CONFIG|# CONFIG)' "$O/.config.stock" | sort) <(grep -E '^(CONFIG|# CONFIG)' "$O/.config" | sort) > "$WORK/config.diff" || true
echo "config against the shipped kernel's:"; cat "$WORK/config.diff"

"${KMAKE[@]}" -s -j"$(nproc)" vmlinux modules > "$WORK/build.log" 2>&1 || { tail -60 "$WORK/build.log" >&2; exit 1; }
[ "$(cat "$O/include/config/kernel.release")" = 4.9.77+ ] || { echo "kernel release $(cat "$O/include/config/kernel.release"), not 4.9.77+" >&2; exit 1; }

# t5_dsphold, outside the tree, against the tree just built. No build id: it hashes the debug paths, and without it
# the module is the same whatever WORK is.
rm -rf "$WORK/dsphold"; mkdir -p "$WORK/dsphold"
cp "$HERE/dsphold/t5_dsphold.c" "$HERE/dsphold/Makefile" "$WORK/dsphold/"
"${KMAKE[@]}" -s M="$WORK/dsphold" LDFLAGS_MODULE=--build-id=none modules > "$WORK/dsphold.log" 2>&1 || { tail -60 "$WORK/dsphold.log" >&2; exit 1; }

rm -rf "$NEW"; mkdir -p "$NEW"
for k in "$O"/net/bluetooth/bluetooth.ko "$O"/drivers/bluetooth/hci_vhci.ko "$O"/net/bluetooth/rfcomm/rfcomm.ko \
	"$WORK/dsphold/t5_dsphold.ko"; do
	cp "$k" "$NEW/"; "${CROSS_COMPILE}strip" --strip-debug "$NEW/${k##*/}"
done
modinfo() { "${CROSS_COMPILE}objcopy" -O binary --only-section=.modinfo "$1" /dev/stdout | tr '\0' '\n' | sed -n "s/^$2=//p"; }
want=$(modinfo "${STOCK[0]}" vermagic)
for k in "$NEW"/*.ko; do
	echo "${k##*/}: depends '$(modinfo "$k" depends)', vermagic '$(modinfo "$k" vermagic)'"
	[ "$(modinfo "$k" vermagic)" = "$want" ] || { echo "not the stock modules' '$want'" >&2; exit 1; }
	for d in $(modinfo "$k" depends | tr , ' '); do
		[ -f "$NEW/$d.ko" ] || { echo "${k##*/} needs $d, which is not here" >&2; exit 1; }
	done
done

# Every import from outside our modules: its CRC against the shipped kernels', and their vermagic in each.
rc=0
for img in "$BOOTIMG" "$CLOCKIMG" "$LASERIMG"; do
echo "against $img:"
python3 -I - "$KCRC" "$NEW" "$img" "$want" "${STOCK[@]}" <<'EOF' || rc=$?
import importlib.util, os, subprocess, sys
kcrc, new, boot, magic, stock = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5:]
spec = importlib.util.spec_from_file_location("kcrc", kcrc); k = importlib.util.module_from_spec(spec)
spec.loader.exec_module(k)
if magic.encode() + b'\0' not in k.image(boot): sys.exit("%s: its kernel's vermagic is not '%s'" % (boot, magic))
kos = sorted(f for f in os.listdir(new) if f.endswith('.ko'))
def exports(f):
    d = open(os.path.join(new, f), 'rb').read()
    return {s[len(b'__ksymtab_'):].decode() for s in d.split(b'\0') if s.startswith(b'__ksymtab_')}
own = set().union(*map(exports, kos))
ours = {}
for f in kos:
    for n, c in k.versions(os.path.join(new, f)).items():
        if n not in own: ours[n] = c
checks = [a for m in stock for a in ('--check', m)]
missing = []
while True:
    r = subprocess.run([sys.executable, '-I', kcrc, *checks, boot, *[n for n in sorted(ours) if n not in missing]], capture_output=True, text=True)
    if r.returncode == 0: break
    if not r.stderr.strip().splitlines()[-1].startswith('not found: '): sys.exit(r.stderr)
    missing += r.stderr.strip().splitlines()[-1][11:].split()
shipped = {l.split()[1]: int(l.split()[0], 16) for l in r.stdout.splitlines()}
with open(os.path.join(new, 'imports.txt'), 'w') as o:
    for n in sorted(ours): o.write('%s ours %08x shipped %s\n' % (n, ours[n], '%08x' % shipped[n] if n in shipped else 'absent'))
bad = [n for n in sorted(ours) if shipped.get(n) != ours[n]]
for n in bad: print('MISMATCH %s ours %08x shipped %s' % (n, ours[n], '%08x' % shipped[n] if n in shipped else 'not exported'))
print('%d imports, %d the shipped kernel\'s, %d not' % (len(ours), len(ours) - len(bad), len(bad)))
sys.exit(1 if bad else 0)
EOF
done
if [ $rc != 0 ]; then
	[ -n "${KEEP_MISMATCH:-}" ] && { rm -rf "$WORK/rejected"; mv "$NEW" "$WORK/rejected"; }
	echo "nothing installed: these modules do not match the shipped kernel" >&2
	exit 1
fi
printf 'bluetooth\nhci_vhci\nrfcomm\n' > "$NEW/load-order"
rm -rf "$OUTDIR"; mkdir -p "$(dirname "$OUTDIR")"; cp -r "$NEW" "$OUTDIR"
if [ -n "$SRCTAR" ]; then
	extra=(techo5-bt-modules.config techo5-filled-from-4.9.77.txt techo5-build-brownie-bt-modules.sh techo5-kcrc.py)
	cp "$O/.config" "$SRC/${extra[0]}"
	cp "$WORK/FILLED" "$SRC/${extra[1]}"
	cp "$HERE/build-brownie-bt-modules.sh" "$SRC/${extra[2]}"
	cp "$KCRC" "$SRC/${extra[3]}"
	rm -rf "$SRC/techo5-dsphold"; cp -r "$HERE/dsphold" "$SRC/techo5-dsphold"
	mkdir -p "$(dirname "$SRCTAR")"
	XZ_OPT=${XZ_OPT:--T0} tar -C "$WORK" --exclude=.git --owner=0 --group=0 --numeric-owner -cJf "$SRCTAR" "$(basename "$SRC")"
	(cd "$SRC" && rm -r "${extra[@]}" techo5-dsphold)
	ls -l "$SRCTAR"
fi
(cd "$OUTDIR" && sha256sum *.ko && cat load-order)
