#!/bin/bash
# build-lidar.sh: everything the Echo Plus 2nd gen (lidar) runs, from pinned sources: U-Boot, Linux 7.3, its
# modules and device tree, and the system image U-Boot starts from system_b. Needs git, curl, Python 3 and
# Docker or Podman; no root.
#
#   build-lidar.sh boot                       U-Boot, kernel, device tree, modules, and their source
#   build-lidar.sh system --daemon echod-arm64-lidar --release v0.0.0-test [--inputs DIR]
#                                             the root filesystem and the system image, on top of `boot`
#   build-lidar.sh lock [--inputs DIR]        write lidar/inputs.sha256 for the packages in DIR
#
# DIR is what fetch-churro-inputs.py fetches (default inputs-churro). `system` also takes from bin/ the radio's
# Thread firmware, lidar-ot-rcp.gbl (lidar-rcp/build.sh), and TECHO5's techo5-librespot,
# techo5-shairport-sync-arm64, techo5-nqptp-arm64 and wake engine helpers (pryon_stream, vendorwake-exec,
# vendorwake.wasm.gz and wasm_exec.js, from its tools/vendorwake/build.sh).
#
# The sources are lidar-mainline (github.com/LeagueRaINi/lidar-mainline: the Echo Plus's files for Linux and
# U-Boot, and its Wi-Fi driver), Linux and U-Boot, each checked against the commit below. On top of them go
# lidar.config and kernel-lidar.fragment, and the patches in lidar/linux-patches and lidar/uboot-patches. The
# build runs in the container lidar/Containerfile describes, without a network, always under the same paths, so
# two builds make the same files. build-lidar.sh boot starts from clean trees every time.
#
# Environment:
#   WORK    sources and build trees (default build/lidar-work, about 12 GB)
#   OUT     what comes out (default build/lidar)
#   JOBS    parallel jobs (default: half the processors)
#   ENGINE  docker or podman (default: the first of the two there is)
#
# OUT gets:
#   lidar-uboot.img                   U-Boot as a boot image, for boot_a
#   Image.gz, mt8516-amazon-lidar.dtb, lidar-modules.cpio.gz
#                                     the kernel, its device tree, and the modules and firmware of the root filesystem
#   kernel.config, u-boot.config      the full configurations
#   techo5-lidar-source.tar.xz        the complete source of all of the above (GPL-2.0)
#   release/                          from `system`: what a release publishes, with SHA256SUMS
#     techo5-lidar-uboot-<version>.img, techo5-lidar-system-<version>.ext4.gz   a first install
#     techo5-lidar-rootfs-<version>.tar.gz                                      an update
#     techo5-lidar-source.tar.xz                                                the source, as above
#     techo5-lidar-inputs-<version>.tar   the Alpine packages and models it used, as Alpine served them
#
# Alpine keeps only the newest build of a package. lidar/inputs.sha256 names every file `system` may use, and it
# stops at any other. When Alpine has moved on, unpack a release's techo5-lidar-inputs into the inputs folder and
# build again; to move to newer packages, change the packages-*.txt lists and run `lock`.
set -euo pipefail
umask 022

LIDAR_REPO=https://github.com/LeagueRaINi/lidar-mainline.git
LIDAR_COMMIT=b4632ac02a9efc5a4104a2ab6a8ace1bf483d90e
LINUX_REPO=https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git
LINUX_TAG=v7.3
LINUX_COMMIT=c03c1a14507dfaf8b856c2608f9ac216021fc222
UBOOT_REPO=https://source.denx.de/u-boot/u-boot.git
UBOOT_TAG=v2026.10
UBOOT_COMMIT=5508406582f6f7120dce0c4b3059819a41788db2
KREL=7.3.0

# The only firmware in the image: the MT7668's ROM patch from linux-firmware (MediaTek's license, for devices with
# its chips) and the wireless rules. Everything else of the radio's is the unit's own, read from its Fire OS.
FW=https://git.kernel.org/pub/scm/linux/kernel/git/firmware/linux-firmware.git/plain
DB=https://git.kernel.org/pub/scm/linux/kernel/git/wens/wireless-regdb.git/plain
FIRMWARE="
465ed634c61b46b34bb21240736f33d3d347fefec7cbfbd1cb6e63334aec4cc9 lib/firmware/mediatek/mt7668pr2h.bin $FW/mediatek/mt7668pr2h.bin?h=20261019
a90d3f66704d85889945fec5525ea77622549da83aced1aac99828383f8f1805 usr/share/licenses/linux-firmware/LICENCE.mediatek $FW/LICENSES/LICENCE.mediatek?h=20261019
5560f4f0fdac7d1bb2adf8d4d083f39e3bee5ba55192feadadc091df55a813eb lib/firmware/regulatory.db $DB/regulatory.db?h=master-2025-10-07
5dd27969661bed1e021ce435f535a53f201705bda14c2dba0db6353d1cdc6fff lib/firmware/regulatory.db.p7s $DB/regulatory.db.p7s?h=master-2025-10-07
"
# The radio's Thread firmware: what lidar-rcp/build.sh made for the release (bin/lidar-ot-rcp.gbl).
THREAD_SHA256=619aff1bc89a229ee415ba99f0f8a9a62ab0c70f08b6d3e3458f3c6b597a6dd2

export KBUILD_BUILD_USER=techo5 KBUILD_BUILD_HOST=lidar-build
export KBUILD_BUILD_TIMESTAMP='2026-12-29 00:00:00 UTC'
SOURCE_DATE_EPOCH=$(date -u -d "$KBUILD_BUILD_TIMESTAMP" +%s)
export SOURCE_DATE_EPOCH LC_ALL=C TZ=UTC PYTHONDONTWRITEBYTECODE=1

HERE=$(cd "$(dirname "$0")" && pwd)
die() { echo "build-lidar.sh: $*" >&2; exit 1; }
# Names sorted, one time, no owners: the same tree always makes the same archive.
same_tar() { tar --sort=name --mtime="@$SOURCE_DATE_EPOCH" --owner=0 --group=0 --numeric-owner --format=gnu "$@"; }

# ---- in the container: /build is WORK, /techo5 this folder, /out OUT ----------------------------------------

config_check() { # config fragment
	python3 -I - "$1" "$2" <<'PY'
import re, sys
have = dict(l.strip().split("=", 1) for l in open(sys.argv[1]) if l.startswith("CONFIG_"))
bad = []
for l in map(str.strip, open(sys.argv[2])):
    off = re.fullmatch(r"# (CONFIG_\w+) is not set", l)
    if off and off[1] in have:
        bad.append("%s=%s, not off" % (off[1], have[off[1]]))
    elif l.startswith("CONFIG_") and have.get(l.split("=", 1)[0]) != l.split("=", 1)[1]:
        bad.append("%s did not take" % l)
if bad:
    sys.exit("%s: %s" % (sys.argv[2], "; ".join(bad)))
PY
}

baseline_check() { # config baseline.json
	python3 -I - "$1" "$2" <<'PY'
import json, sys
have = dict(l.strip().split("=", 1) for l in open(sys.argv[1]) if l.startswith("CONFIG_"))
want = json.load(open(sys.argv[2]))
bad = ["%s is not %s" % (s, v) for s, v in want["required_enabled"].items() if have.get(s) != v]
bad += ["%s is on" % s for s in want["required_disabled"] if s in have]
bad += ["%s is %s: update its exception" % (s, have.get(s, "n")) for s, e in want["documented_exceptions"].items() if have.get(s, "n") != e["actual"]]
if bad:
    sys.exit("%s: %s" % (sys.argv[2], "; ".join(bad)))
PY
}

inside_boot() {
	local T=/build/tree O=/build/obj L=/build/tree/lidar-mainline K=/build/obj/linux M=/build/modules p id
	mkdir "$O" "$M"

	echo "== the Echo Plus's files and the patches"
	cp -R "$L/lidar-linux/." "$T/linux/"
	cp -R "$L/lidar-uboot/." "$T/u-boot/"
	for p in /techo5/lidar/linux-patches/*.patch; do patch -d "$T/linux" -p1 --batch --fuzz=0 --no-backup-if-mismatch < "$p"; done
	for p in /techo5/lidar/uboot-patches/*.patch; do patch -d "$T/u-boot" -p1 --batch --fuzz=0 --no-backup-if-mismatch < "$p"; done

	echo "== U-Boot"
	make -s -C "$T/u-boot" O="$O/u-boot" mt8516_amazon_lidar_defconfig
	make -s -C "$T/u-boot" O="$O/u-boot" -j"$JOBS"
	python3 "$L/tools/lidarboot.py" pack --kernel "$O/u-boot/u-boot.bin" --dtb "$O/u-boot/u-boot.dtb" -o /out/lidar-uboot.img
	cp "$O/u-boot/.config" /out/u-boot.config

	echo "== Linux"
	make -s -C "$T/linux" O="$K" defconfig
	"$T/linux/scripts/kconfig/merge_config.sh" -m -O "$K" "$K/.config" "$L/lidar.config" /techo5/kernel-lidar.fragment > /dev/null
	make -s -C "$T/linux" O="$K" olddefconfig
	config_check "$K/.config" "$L/lidar.config"
	config_check "$K/.config" /techo5/kernel-lidar.fragment
	baseline_check "$K/.config" /techo5/lidar/hardening-baseline.json
	grep -qx 'CONFIG_EXTRA_FIRMWARE=""' "$K/.config" || die "the kernel would have firmware built in"
	cp "$K/.config" /out/kernel.config
	# The number in uname -v tells two kernels apart: it is made from the sources, the patches and the configuration.
	id=$({ echo "$LIDAR_COMMIT $LINUX_COMMIT"; cat /techo5/lidar/linux-patches/*.patch /out/kernel.config; } | sha256sum | cut -c1-8)
	export KBUILD_BUILD_VERSION=$((16#$id % 4000000000 + 1000))
	make -s -C "$T/linux" O="$K" -j"$JOBS" Image.gz mediatek/mt8516-amazon-lidar.dtb modules
	[ "$(cat "$K/include/config/kernel.release")" = "$KREL" ] || die "the kernel is $(cat "$K/include/config/kernel.release"), not $KREL"
	cp "$K/arch/arm64/boot/Image.gz" "$K/arch/arm64/boot/dts/mediatek/mt8516-amazon-lidar.dtb" /out/

	echo "== modules"
	KSRC=$T/linux KOBJ=$K MOBJ=$O/lidar-wifi bash "$L/lidar-wifi/build.sh" modules
	make -s -C "$T/linux" O="$K" INSTALL_MOD_PATH="$M" INSTALL_MOD_STRIP=1 modules_install
	rm -f "$M/lib/modules/$KREL/build" "$M/lib/modules/$KREL/source"
	install -D -m 644 "$O/lidar-wifi/wlan_mt76x8_sdio.ko" "$M/lib/modules/$KREL/extra/wlan_mt76x8_sdio.ko"
	aarch64-linux-gnu-strip --strip-debug "$M/lib/modules/$KREL/extra/wlan_mt76x8_sdio.ko"
	depmod -b "$M" "$KREL"
	python3 /techo5/lidar/trim-modules.py "$M/lib/modules/$KREL" "$L/tools/initramfs-modules.txt"
	depmod -b "$M" "$KREL"
	cp -R /build/firmware/. "$M/"
	# The Wi-Fi driver asks for the same ROM patch by another name.
	ln -s mediatek/mt7668pr2h.bin "$M/lib/firmware/mt7668_patch_e2_hdr.bin"
	find "$M" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
	(cd "$M" && find . | sort | cpio -o -H newc -R 0:0 --reproducible --quiet) | gzip -n -9 > /out/lidar-modules.cpio.gz
}

inside_source() {
	local S=/build/source/techo5-lidar-source
	mkdir -p "$S/techo5"
	mv /build/tree/linux "$S/linux-${LINUX_TAG#v}"
	mv /build/tree/u-boot "$S/u-boot-${UBOOT_TAG#v}"
	mv /build/tree/lidar-mainline "$S/lidar-mainline"
	cp -R /techo5/build-lidar.sh /techo5/kernel-lidar.fragment /techo5/lidar "$S/techo5/"
	cp /out/kernel.config /out/u-boot.config "$S/"
	cat > "$S/README" <<EOF
The source of the U-Boot, Linux kernel and kernel modules in TECHO5's files for the Echo Plus 2nd gen (lidar).

linux-${LINUX_TAG#v}/       Linux $LINUX_TAG (commit $LINUX_COMMIT) with lidar-mainline's files and
                 techo5/lidar/linux-patches applied. GPL-2.0.
u-boot-${UBOOT_TAG#v}/  U-Boot $UBOOT_TAG (commit $UBOOT_COMMIT) with lidar-mainline's files and
                 techo5/lidar/uboot-patches applied. GPL-2.0-or-later.
lidar-mainline/  $LIDAR_REPO, commit $LIDAR_COMMIT: those files, the MT7668
                 Wi-Fi driver (lidar-wifi, built as wlan_mt76x8_sdio.ko; GPL-2.0 or BSD-3-Clause) and its
                 tools. Its LICENSING.md says which license each part is under.
kernel.config, u-boot.config   the configurations of the build.
techo5/          TECHO5's build script (build-lidar.sh), its kernel options, patches and container.

techo5/build-lidar.sh boot builds all of it again from the pinned upstream sources; these trees are what it builds.
EOF
	same_tar --mode='go-w,a+rX' -C /build/source -cf - techo5-lidar-source | xz -T8 -6 > /out/techo5-lidar-source.tar.xz
}

case ${1:-} in
--inside)
	case $2 in
	boot) inside_boot; inside_source ;;
	image)
		# build-lidar-image.sh takes the modules and the firmware from an initramfs.gz beside the kernel.
		mkdir /tmp/kernel
		cp /out/Image.gz /out/mt8516-amazon-lidar.dtb /tmp/kernel/
		cp /out/lidar-modules.cpio.gz /tmp/kernel/initramfs.gz
		exec fakeroot -- bash /techo5/build-lidar-image.sh /build/lidar-rootfs.tar.gz /tmp/kernel /out/release "$3"
		;;
	check) shift 2; exec python3 /techo5/lidar/check-image.py "$@" ;;
	esac
	exit ;;
esac

# ---- on the computer --------------------------------------------------------------------------------------

REPO=$(cd "$HERE/../.." && pwd)
WORK=${WORK:-$REPO/build/lidar-work}
OUT=${OUT:-$REPO/build/lidar}
JOBS=${JOBS:-$((($(nproc) + 1) / 2))}
LOCK=$HERE/lidar/inputs.sha256
CMD=${1:-}
[ $# = 0 ] || shift
DAEMON='' RELEASE='' INPUTS=$REPO/inputs-churro RUN_INPUTS=''
while [ $# -gt 0 ]; do
	case $1 in
	--daemon) DAEMON=$2; shift 2 ;;
	--release) RELEASE=$2; shift 2 ;;
	--inputs) INPUTS=$2; shift 2 ;;
	*) die "unknown argument: $1" ;;
	esac
done

# What the root filesystem is made from in the inputs folder (build-dot-rootfs.py --board lidar).
input_files() {
	(cd "$INPUTS" && find . -type f \( -name 'alpine-minirootfs-*-aarch64.tar.gz' -o -name busybox.static \
		-o -path './apks-*/*.apk' ! -path './apks-brownie-dot/*' -o -path './models/*.tflite' -o -path './models/*.json' \) | sed 's|^\./||' | sort)
}

run() { # stage and its arguments, in the container, offline and as this user
	local user=(-u "$(id -u):$(id -g)")
	[ "$ENGINE" != podman ] || user=(--userns=keep-id)
	"$ENGINE" run --rm --network none "${user[@]}" -e HOME=/tmp -e JOBS="$JOBS" \
		-v "$WORK:/build" -v "$OUT:/out" -v "$REPO:/repo:ro" -v "$HERE:/techo5:ro" \
		${RUN_INPUTS:+-v "$RUN_INPUTS:/inputs:ro"} "$IMAGE" nice -n "$(nice)" ionice -c3 bash /techo5/build-lidar.sh --inside "$@"
}

container() {
	ENGINE=${ENGINE:-$(command -v docker > /dev/null && echo docker || echo podman)}
	command -v "$ENGINE" > /dev/null || die "needs Docker or Podman"
	IMAGE=techo5-lidar-build:$(sha256sum "$HERE/lidar/Containerfile" | cut -c1-12)
	"$ENGINE" image inspect "$IMAGE" > /dev/null 2>&1 ||
		"$ENGINE" build -t "$IMAGE" -f "$HERE/lidar/Containerfile" "$HERE/lidar"
}

source_tree() { # name repository ref commit: WORK/tree/name, exactly that commit's files
	local git=$WORK/src/$1
	[ -d "$git/.git" ] || git init -q "$git"
	git -C "$git" cat-file -e "$4^{commit}" 2> /dev/null || git -C "$git" fetch -q --depth 1 "$2" "$3"
	git -C "$git" cat-file -e "$4^{commit}" 2> /dev/null || die "$2 $3 is not $4"
	mkdir -p "$WORK/tree/$1"
	git -C "$git" -c core.autocrlf=false archive --format=tar "$4" | tar -xf - -C "$WORK/tree/$1"
}

# Only the files this script makes: OUT may be a folder that holds others.
BOOT_FILES='lidar-uboot.img Image.gz mt8516-amazon-lidar.dtb lidar-modules.cpio.gz kernel.config u-boot.config techo5-lidar-source.tar.xz'
sums() { # folder, files
	(cd "$1" && shift && sha256sum "$@" > SHA256SUMS && cat SHA256SUMS)
}

case $CMD in
boot | system) mkdir -p "$WORK/src" "$OUT"; WORK=$(cd "$WORK" && pwd); OUT=$(cd "$OUT" && pwd) ;;
lock) ;;
*) sed -n '2,/^set -e/p' "$0" | sed '$d; s/^# \{0,1\}//'; exit 1 ;;
esac

case $CMD in
boot)
	container
	echo "== sources"
	for d in tree firmware obj modules source; do rm -rf -- "${WORK:?}/$d"; done
	for f in SHA256SUMS $BOOT_FILES; do rm -f -- "${OUT:?}/${f:?}"; done
	rm -rf -- "${OUT:?}/release"
	source_tree lidar-mainline "$LIDAR_REPO" "$LIDAR_COMMIT" "$LIDAR_COMMIT"
	source_tree linux "$LINUX_REPO" "refs/tags/$LINUX_TAG" "$LINUX_COMMIT"
	source_tree u-boot "$UBOOT_REPO" "refs/tags/$UBOOT_TAG" "$UBOOT_COMMIT"
	while read -r sha path url; do
		[ -n "$sha" ] || continue
		cached=$WORK/src/firmware-$sha
		[ -f "$cached" ] || { curl -sSfL "$url" -o "$cached.part" && mv "$cached.part" "$cached"; }
		echo "$sha  $cached" | sha256sum -c --quiet - || die "$url is not the pinned file (delete $cached to fetch it again)"
		install -D -m 644 "$cached" "$WORK/firmware/$path"
	done <<< "$FIRMWARE"
	run boot
	run check boot
	# shellcheck disable=SC2086
	sums "$OUT" $BOOT_FILES
	;;
system)
	[ -f "$DAEMON" ] && [ -n "$RELEASE" ] || die "system needs --daemon FILE and --release VERSION"
	case $RELEASE in *[!0-9A-Za-z.-]*) die "$RELEASE is not a version" ;; esac
	[ -d "$INPUTS" ] || die "no inputs at $INPUTS (tools/linux/fetch-churro-inputs.py)"
	for f in lidar-uboot.img Image.gz mt8516-amazon-lidar.dtb lidar-modules.cpio.gz; do
		[ -f "$OUT/$f" ] || die "no $f in $OUT: run build-lidar.sh boot first"
	done
	INPUTS=$(cd "$INPUTS" && pwd)
	diff <(awk '{ print $2 }' "$LOCK") <(input_files) >&2 || die "$INPUTS does not hold what lidar/inputs.sha256 names (see the top of this script)"
	(cd "$INPUTS" && sha256sum -c --quiet "$LOCK") || die "$INPUTS holds other files than lidar/inputs.sha256 names (see the top of this script)"
	thread=$REPO/bin/lidar-ot-rcp.gbl
	[ -f "$thread" ] || die "no $thread: the radio's Thread firmware (tools/linux/lidar-rcp)"
	echo "$THREAD_SHA256  $thread" | sha256sum -c --quiet - || die "$thread is not the release's Thread firmware"
	# From bin/ only: check-image.py holds the image to these files.
	for f in pryon_stream vendorwake-exec vendorwake.wasm.gz wasm_exec.js; do
		[ -f "$REPO/bin/$f" ] || die "no $f in bin/: TECHO5's tools/vendorwake/build.sh makes it"
	done
	container
	(cd "$OUT" && sha256sum -c --quiet SHA256SUMS) || die "$OUT is not one whole build: run build-lidar.sh boot again"
	rm -rf -- "${OUT:?}/release"
	mkdir "$OUT/release"
	python3 "$HERE/build-dot-rootfs.py" --board lidar --daemon "$DAEMON" --release "$RELEASE" --inputs "$INPUTS" --out "$WORK/lidar-rootfs.tar.gz"
	run image "$RELEASE"
	cp "$DAEMON" "$WORK/daemon"
	RUN_INPUTS=$INPUTS run check system "/out/release/techo5-lidar-rootfs-$RELEASE.tar.gz" "/out/release/techo5-lidar-system-$RELEASE.ext4.gz"
	cp "$OUT/lidar-uboot.img" "$OUT/release/techo5-lidar-uboot-$RELEASE.img"
	cp "$OUT/techo5-lidar-source.tar.xz" "$OUT/release/"
	input_files | same_tar -C "$INPUTS" -cf "$OUT/release/techo5-lidar-inputs-$RELEASE.tar" --no-recursion -T -
	sums "$OUT/release" "techo5-lidar-uboot-$RELEASE.img" "techo5-lidar-system-$RELEASE.ext4.gz" "techo5-lidar-rootfs-$RELEASE.tar.gz" 		techo5-lidar-source.tar.xz "techo5-lidar-inputs-$RELEASE.tar"
	;;
lock)
	[ -d "$INPUTS" ] || die "no inputs at $INPUTS"
	input_files | (cd "$INPUTS" && xargs -d '\n' sha256sum) > "$LOCK"
	echo "$LOCK: $(wc -l < "$LOCK") files"
	;;
esac
