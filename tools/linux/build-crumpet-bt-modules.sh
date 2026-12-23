#!/bin/bash
# build-crumpet-bt-modules.sh — the 2019 Echo Dot 3's Bluetooth stack as kernel modules, for its stock kernel.
#
#   tools/linux/build-crumpet-bt-modules.sh [--source-tarball OUT.tar.xz]
#
# The 2019 Echo Dot 3 (crumpet) runs the 2018 one's 4.4.22 kernel built for 32-bit ARM, also without a
# Bluetooth stack, so the 64-bit modules build-bt-modules.sh makes do not load there. This builds the same
# four for it: cmac.ko, bluetooth.ko, hci_vhci.ko and rfcomm.ko, left in /tmp/techo5-crumpet-kernel/modules.
#
# The kernel checks a module's vermagic only (no MODVERSIONS, no signing), and it has no IKCONFIG: nothing
# there says that a module was built for other types than its own. So the tree and the config here follow what
# the shipped kernel's code does with its structures (task_struct, sock, net, net_device, file, the crypto and
# device ones, module), read out of a unit's own boot image:
#   - Tree: Amazon's for the Echo Input, as for the 2018 Dot 3. It is trimmed to what a 64-bit build
#     needs; the rest (arch/arm above all) comes from mainline 4.4.22, never over a file of Amazon's.
#   - Bluetooth: net/bluetooth, include/net/bluetooth and hci_vhci.c are the Civil Infrastructure Platform's 4.4
#     (CIP), kernel.org's still maintained 4.4 tree, taken whole, as for the 2018 Dot 3 (build-bt-modules.sh). The
#     same three small helpers come with them (bt-modules/compat-4.4.22.h). To bring the code up to date, name a newer
#     CIP tag and its commit in both scripts; tools/test_rootfs.py holds them to the same one.
#   - bt-modules/crumpet.patch: task_struct's ptracer_cred, which the shipped kernel has and the published
#     source does not (it moves the credentials after it, which L2CAP and SCO sockets read), the MT8167 as a
#     32-bit machine, which options of its drivers depend on, and modules that count preemption themselves.
#   - bt-modules/crumpet.fragment: the options in which the shipped kernel differs from cupcake_defconfig.
#
# Runs in WSL or Linux, no root. --source-tarball writes the complete corresponding source of the modules (the
# tree as built, its config, the list of what came from mainline, this script and its three files) for the release.
#
# Debian 13 packages: git curl gcc libc6-dev make bc xz-utils perl.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
SRCTAR=
while [ $# -gt 0 ]; do
	case "$1" in
	--source-tarball) SRCTAR=$(realpath -m "$2"); shift 2;;
	*) echo "unknown argument: $1" >&2; exit 1;;
	esac
done

# Always this directory: the modules' warnings name their sources by the path they were built at, so
# a fixed one keeps the build machine out of them and makes every build of them the same.
W=/tmp/techo5-crumpet-kernel

CUPCAKE=https://github.com/bengris32/android_kernel_amazon_cupcake.git
CUPCAKE_COMMIT=d16134f046e32aee147e8faf59eeacf2a3903aed # "Import from Echo_Input_src-6.5.4.7-20210719"
MAINLINE=https://cdn.kernel.org/pub/linux/kernel/v4.x/linux-4.4.22.tar.xz
MAINLINE_SHA256=629d5661dc3b554fb0214b4635d80bb20f7977c6e814810945de31cfa86d1a0f
CIP=https://git.kernel.org/pub/scm/linux/kernel/git/cip/linux-cip.git
CIP_TAG=v4.4.302-cip116
CIP_COMMIT=e5b7cf3a31a3280485ecbd28e460139ce327210e
TOOLCHAIN=https://android.googlesource.com/platform/prebuilts/gcc/linux-x86/arm/arm-linux-androideabi-4.9/+archive/refs/heads/android10-release.tar.gz

mkdir -p "$W"
cd "$W"

# GCC 4.9, as the stock kernel. The prebuilt's gcc is a python 2 wrapper; the real compiler sits beside it.
if [ ! -x tc/bin/arm-linux-androideabi-gcc-4.9.x ]; then
	mkdir -p tc
	curl -fsSL "$TOOLCHAIN" | tar -xz -C tc
fi
for t in gcc gcc-4.9; do
	ln -sf arm-linux-androideabi-gcc-4.9.x tc/bin/arm-linux-androideabi-$t
done

if [ ! -d src/.git ]; then
	git clone --filter=blob:none --no-checkout "$CUPCAKE" src
fi
git -C src checkout -qf "$CUPCAKE_COMMIT"
# A clean tree each time (Amazon's is trimmed too far for make mrproper).
git -C src clean -fdxq

[ -f linux-4.4.22.tar.xz ] || curl -fsSLo linux-4.4.22.tar.xz "$MAINLINE"
echo "$MAINLINE_SHA256  linux-4.4.22.tar.xz" | sha256sum -c -
[ -d linux-4.4.22 ] || tar -xJf linux-4.4.22.tar.xz
# What Amazon's tree lacks, never over one of its files. Of the drivers, the file systems, the other architectures
# and the like, only what the configuration reads (Kconfig and the makefiles): the rest would make the source
# archive five times the size for nothing. The Bluetooth code is CIP's, below; only its Kconfig files are 4.4.22's.
(cd linux-4.4.22 && find . ! -type d) | LC_ALL=C sort > fill.all
(cd src && find . -path ./.git -prune -o ! -type d -print) | LC_ALL=C sort > fill.have
LC_ALL=C comm -23 fill.all fill.have | awk '
	/^\.\/(net|include\/net)\/bluetooth\// && !/\/Kconfig$/ { next }
	/\/(Kconfig|Kbuild|Makefile)[^\/]*$/ { print; next }
	/^\.\/(Documentation|drivers|firmware|fs|samples|sound|tools)\// { next }
	/^\.\/arch\/arm\/(boot|mach-[^\/]*|plat-[^\/]*)\// || (/^\.\/arch\// && !/^\.\/arch\/arm\//) { next }
	{ print }' > filled
tar -C linux-4.4.22 -cf - -T "$W/filled" | tar -C src --skip-old-files -xf -
git -C src apply "$HERE/bt-modules/crumpet.patch"
# The Bluetooth code, all of it CIP's; the Kconfig files stay.
if [ "$(git -C cip rev-parse -q --verify "$CIP_COMMIT^{commit}" 2>/dev/null)" != "$CIP_COMMIT" ]; then
	rm -rf cip
	git init -q cip
	git -C cip fetch -q --depth 1 "$CIP" "refs/tags/$CIP_TAG"
	[ "$(git -C cip rev-parse 'FETCH_HEAD^{commit}')" = "$CIP_COMMIT" ] || { echo "$CIP_TAG is not $CIP_COMMIT" >&2; exit 1; }
fi
find src/net/bluetooth src/include/net/bluetooth -type f ! -name Kconfig -delete
git -C cip archive "$CIP_COMMIT" net/bluetooth include/net/bluetooth drivers/bluetooth/hci_vhci.c |
	tar -x -C src --exclude=Kconfig
# Three small helpers it calls are newer than 4.4.22.
cp "$HERE/bt-modules/compat-4.4.22.h" src/net/bluetooth/techo5-compat.h
for f in hci_sock l2cap_core hidp/core; do
	echo "CFLAGS_${f##*/}.o += -include \$(srctree)/net/bluetooth/techo5-compat.h" >> "src/net/bluetooth/$(dirname "$f")/Makefile"
done
# A check that the maintained code is what gets built.
grep -q 'endptr - ptr' src/net/bluetooth/l2cap_core.c || { echo "the Bluetooth code is not CIP's" >&2; exit 1; }
# The stock kernel's version is 4.4.22+, the plus for a git tree off a release tag; a module's must
# match it. .scmversion gives the plus to a tree from the source tarball too, which has no git.
echo "+" > src/.scmversion

rm -rf out modules
mkdir -p out modules
# The bfd linker, as the toolchain's ld is gold. The toolchain is Android's: without KCFLAGS it makes
# position-independent code, which a module cannot be.
KMAKE=(make -C src O=../out ARCH=arm CROSS_COMPILE="$W/tc/bin/arm-linux-androideabi-"
	LD="$W/tc/bin/arm-linux-androideabi-ld.bfd" KCFLAGS="-fno-pic -mno-android" HOSTCFLAGS=-fcommon)
# cupcake_defconfig is a 64-bit one: its options are read by the 32-bit Kconfig, the fragment's after them.
cat src/arch/arm64/configs/cupcake_defconfig "$HERE/bt-modules/crumpet.fragment" > out/.config
"${KMAKE[@]}" olddefconfig
while read -r l; do
	case "$l" in
	CONFIG_*) grep -qxF "$l" out/.config || { echo "$l did not stick in the config" >&2; exit 1; };;
	"# CONFIG_"*" is not set") l=${l#\# }; ! grep -q "^${l%% *}=" out/.config || { echo "${l%% *} did not go from the config" >&2; exit 1; };;
	esac
done < "$HERE/bt-modules/crumpet.fragment"

if [ -n "$SRCTAR" ]; then
	extra=(techo5-bt-modules.config techo5-added-from-4.4.22.txt techo5-build-crumpet-bt-modules.sh techo5-crumpet.patch techo5-crumpet.fragment
		techo5-compat-4.4.22.h techo5-bluetooth-from-cip.txt)
	cp out/.config "src/${extra[0]}"
	cp filled "src/${extra[1]}"
	cp "$HERE/build-crumpet-bt-modules.sh" "src/${extra[2]}"
	cp "$HERE/bt-modules/crumpet.patch" "src/${extra[3]}"
	cp "$HERE/bt-modules/crumpet.fragment" "src/${extra[4]}"
	cp "$HERE/bt-modules/compat-4.4.22.h" "src/${extra[5]}"
	echo "net/bluetooth, include/net/bluetooth and drivers/bluetooth/hci_vhci.c: $CIP $CIP_TAG ($CIP_COMMIT)" > "src/${extra[6]}"
	mkdir -p "$(dirname "$SRCTAR")"
	tar -C "$W" --exclude=.git --owner=0 --group=0 --numeric-owner -cJf "$SRCTAR" src
	(cd src && rm "${extra[@]}")
	ls -l "$SRCTAR"
fi

# The modules alone: Amazon's MediaTek drivers do not build for 32-bit from this source, and are not needed.
# Without a vmlinux there is no list of the kernel's symbols, so modpost warns about each one it would find there.
KOS=(crypto/cmac.ko net/bluetooth/bluetooth.ko drivers/bluetooth/hci_vhci.ko net/bluetooth/rfcomm/rfcomm.ko)
# The kernel's own certificate list needs a host tool built against OpenSSL, and nothing here reads it: the option is
# out of the make rules only, and the types still see it.
KMAKE+=(CONFIG_SYSTEM_TRUSTED_KEYRING=)
"${KMAKE[@]}" -j"$(nproc)" modules_prepare
"${KMAKE[@]}" -j"$(nproc)" KBUILD_MODPOST_WARN=1 "${KOS[@]}"

for m in "${KOS[@]}"; do
	cp "out/$m" modules/
	tc/bin/arm-linux-androideabi-strip --strip-debug "modules/${m##*/}"
done
for m in modules/*.ko; do
	v=$(tc/bin/arm-linux-androideabi-objcopy -O binary --only-section=.modinfo "$m" /dev/stdout | tr '\0' '\n' | sed -n 's/^vermagic=//p')
	[ "$v" = "4.4.22+ SMP preempt mod_unload ARMv7 p2v8 " ] || { echo "$m: vermagic '$v' is not the stock kernel's" >&2; exit 1; }
done
ls -l modules
sha256sum modules/*.ko
