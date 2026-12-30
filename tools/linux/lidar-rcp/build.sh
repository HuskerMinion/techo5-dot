#!/bin/bash
# Builds the Echo Plus Thread RCP (lidar-ot-rcp.gbl) from freely redistributable parts only. Run in
# a container with slc-cli and the Arm toolchain, with the Gecko SDK v4.4.3 at /efr/gsdk, this
# folder at /rcp and lidar-mainline at /work (for its GBL packer).
set -euo pipefail
S=/efr/gsdk; X=$S/extension/lidar; P=lidar-ot-rcp; B=/efr/build/$P; OUT=/rcp/out
D=/efr/build/slc.data
rm -rf "$X" "$B" && mkdir -p "$S/extension" && cp -r /rcp/extension "$X"
mkdir -p "$B" "$OUT/licenses"
slc --daemon -v 1 signature trust --sdk "$S" -data "$D" >/dev/null
slc --daemon -v 1 signature trust --sdk "$S" -extpath "$X" -data "$D" >/dev/null
slc --daemon -v 1 generate -data "$D" --sdk="$S" --project-file="$X/projects/$P.slcp" \
	--output-type=makefile --toolchain=gcc --no-copy --export-destination="$B"

# Leave out the sources and libraries under Silicon Labs' MSLA (crash log, bootloader calls, saved
# settings, memory wrapper, sample main) and build glue.c in their place. The host enters the
# bootloader with the radio's pins, so the firmware needs no hook for it.
cp /rcp/glue.c "$B/"
cd "$B"
OUTSIDE='main|app|btl_interface|btl_interface_storage|faults|crash_handler|diagnostic|sl_malloc|sl_ot_init|nvm3_[a-z_]+|sl_psa_its_nvm3'
grep -vE "^OBJS \+= .*/($OUTSIDE)\.o\$" "$P.project.mak" |
	sed -E 's#[^ ]*lib(nvm3_CM4_gcc|sl_openthread_efr32mg1x_gcc)\.a##g' >free.project.mak
printf '\n$(OUTPUT_DIR)/glue.o: glue.c\n\t@mkdir -p $(@D)\n\t$(CC) $(CFLAGS) -c -o $@ $<\nOBJS += $(OUTPUT_DIR)/glue.o\n' >>free.project.mak
sed "s#$P\.project\.mak#free.project.mak#g" "$P.Makefile" >free.Makefile
make -C "$B" -f free.Makefile -j"$(nproc)" release >"$B/make.log" 2>&1 ||
	{ grep -iE "error|undefined" "$B/make.log" | head -20; exit 1; }
python3 /rcp/check_licenses.py "$B"

cp "$B/build/release/$P.out" "$OUT/$P.elf"
arm-none-eabi-objcopy -O binary "$OUT/$P.elf" "$B/$P.bin"
python3 /work/efr32/mkgbl.py "$B/$P.bin" "$OUT/$P.gbl"
arm-none-eabi-size "$OUT/$P.elf"
cp "$S/util/third_party/openthread/LICENSE" "$OUT/licenses/OpenThread-LICENSE"
cp "$S/util/third_party/mbedtls/LICENSE" "$OUT/licenses/mbedTLS-LICENSE"
cp "$S/License.txt" "$OUT/licenses/GeckoSDK-License.txt"	# holds the zlib text for RAIL
echo RCP-DONE
