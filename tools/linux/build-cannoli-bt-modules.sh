#!/bin/bash
# build-cannoli-bt-modules.sh — the Bluetooth stack as modules for the Echo Dot 5th gen's stock 5.4.86
# kernel (Fire OS NS6575/8349), which is built without it (CONFIG_BT is off). Run inside WSL/Linux; no root.
#
#   FILL=<6.5.5.5 drop>/kernel/mediatek/5.4 tools/linux/build-cannoli-bt-modules.sh \
#       [--source-tarball OUT.tar.xz] <6.5.7.1 drop>/platform.tar <stock boot.img> <stock module>...
#
# The radio's side stays Amazon's: the stock btmtksdio.ko (MediaTek's vendor driver, WMT inside, no
# dependency on a Bluetooth stack) makes /dev/stpbt, raw H4. btbridge turns that into hci0 through
# hci_vhci, as on the Echo Dot 3rd gen with its stock kernel (build-bt-modules.sh). Built here:
# bluetooth.ko, hci_vhci.ko, rfcomm.ko, and what BT selects that the stock kernel has as no built-in
# (ecdh_generic.ko and ecc.ko for LE Secure Connections).
#
# The tree, its config, the compiler and the CRC check: cannoli-kernel.sh. Environment as there, and
# OUTDIR (default build/cannoli-bt-modules). --source-tarball writes the complete corresponding source of
# the modules for a release (the tree as built, its config, what came from FILL, the GCC 4.9 attribute
# header, these scripts and the GPL), as build-bt-modules.sh does for the Echo Dot 3rd gen. It is
# cannoli_hwfixup.ko's too (techo5-cannoli-hwfixup/), which the release carries beside them.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
SRCTAR=
if [ "${1:-}" = --source-tarball ]; then
	SRCTAR=$(realpath -m "${2:?--source-tarball needs a file}")
	shift 2
fi
PLATFORM=${1:?usage: $0 <platform.tar> <stock boot.img> <stock module>...}
BOOTIMG=${2:?usage: $0 <platform.tar> <stock boot.img> <stock module>...}
shift 2
STOCK_MODULES=("$@")
OUTDIR=${OUTDIR:-$(cd "$HERE/../.." && pwd)/build/cannoli-bt-modules}
. "$HERE/cannoli-kernel.sh"
cannoli_init
cannoli_tree
cannoli_config
cannoli_build
[ -f "$O/net/bluetooth/bluetooth.ko" ] || { echo "no bluetooth.ko: the build failed" >&2; exit 1; }

# What ours depend on, depth first, each module after its dependencies: take is the load order.
WANT="net/bluetooth/bluetooth.ko drivers/bluetooth/hci_vhci.ko net/bluetooth/rfcomm/rfcomm.ko"
declare -A KO
while read -r k; do KO[$(basename "$k" .ko)]=$k; done < <(cd "$O" && find . -name '*.ko' | sed 's|^\./||')
declare -A STATE
take=()
visit() {
	local m=$1 k deps d
	case "${STATE[$m]:-}" in done) return;; busy) echo "a dependency loop at $m" >&2; exit 1;; esac
	STATE[$m]=busy
	k=${KO[$m]:-${KO[${m//_/-}]:-}}
	[ -n "$k" ] || { echo "no module $m in the build" >&2; exit 1; }
	deps=$("${CROSS_COMPILE}objcopy" -O binary --only-section=.modinfo "$O/$k" /dev/stdout | tr '\0' '\n' | sed -n 's/^depends=//p')
	for d in ${deps//,/ }; do visit "$d"; done
	STATE[$m]=done
	take+=("$k")
}
for k in $WANT; do visit "$(basename "$k" .ko)"; done

rm -rf "$OUTDIR"; mkdir -p "$OUTDIR"
for k in "${take[@]}"; do
	cp "$O/$k" "$OUTDIR/"
	"${CROSS_COMPILE}strip" --strip-debug "$OUTDIR/$(basename "$k")"
done
cannoli_check_imports "$OUTDIR"
cannoli_check_vermagic "$OUTDIR"
for k in "${take[@]}"; do basename "$k" .ko; done > "$OUTDIR/load-order"

if [ -n "$SRCTAR" ]; then
	cp "$O/.config" "$SRC/techo5-bt-modules.config"
	cp "$WORK/FILLED" "$SRC/techo5-filled-from-6.5.5.5.txt" 2>/dev/null || : > "$SRC/techo5-filled-from-6.5.5.5.txt"
	cp "$GCC4" "$SRC/techo5-gcc49-attributes.h"
	cp "$0" "$SRC/techo5-build-cannoli-bt-modules.sh"
	cp "$HERE/cannoli-kernel.sh" "$SRC/techo5-cannoli-kernel.sh"
	# cannoli_hwfixup.ko's too: it is built against the same tree (build-cannoli-hwfixup.sh).
	rm -rf "$SRC/techo5-cannoli-hwfixup"; mkdir "$SRC/techo5-cannoli-hwfixup"
	cp "$HERE/cannoli-hwfixup/cannoli_hwfixup.c" "$HERE/cannoli-hwfixup/ring_id.h" "$HERE/cannoli-hwfixup/Kbuild" \
		"$HERE/build-cannoli-hwfixup.sh" "$SRC/techo5-cannoli-hwfixup/"
	tar -C "$(dirname "$SRC")" --exclude=.git --owner=0 --group=0 --numeric-owner -cJf "$SRCTAR" "$(basename "$SRC")"
	rm "$SRC/techo5-bt-modules.config" "$SRC/techo5-filled-from-6.5.5.5.txt" "$SRC/techo5-gcc49-attributes.h" \
		"$SRC/techo5-build-cannoli-bt-modules.sh" "$SRC/techo5-cannoli-kernel.sh"
	rm -r "$SRC/techo5-cannoli-hwfixup"
	ls -l "$SRCTAR"
fi
cat "$OUTDIR/load-order"
ls -l "$OUTDIR"
sha256sum "$OUTDIR"/*.ko
