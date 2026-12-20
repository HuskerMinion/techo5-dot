#!/bin/sh
# techo5-audio.sh - bring up the laser sound card (TAS5805M speaker amp + 7-mic
# TLV320ADC5140 array, via the MT8512 AFE and the audio DSP) on the Alpine system.
#
# Why this is needed on our boot:
#   The laser ASoC machine driver (mt8512-laser) needs the DSP front-end DAI
#   FE_HOSTLESS_VA, which is registered by the mt8512-adf-pcm component once the
#   audio DSP is running. The DSP is booted from dsp_firmware.bin by a *built-in*
#   driver whose firmware request is a one-shot initcall at ~0.5s of boot. On a
#   Fire OS boot the system partition is already the root then, so the blob is
#   found; on our boot we are still in the bring-up ramdisk at that point, the
#   request fails (-ENOENT), the DSP never runs, adf-pcm defers forever, and the
#   card never registers (snd_soc_register_card -517, "FE_HOSTLESS_VA not
#   registered"). The mic ADCs sit on the DSP's own I2C bus (i2c-ipi), so they
#   only answer once the DSP is up, too.
#
# What we do, after switch_root (rootfs now present):
#   1. Adopt dsp_firmware.bin + the DSP HAL modules from Fire OS system_a (the
#      blobs are Amazon's and are never shipped in this repo).
#   2. Load dsp_hal.ko (+ mt8512-dsp-hal-pcm.ko, to match Fire OS).
#   3. Re-trigger the DSP firmware load via /sys/.../dsp_fw_load/reload (reading
#      it kicks mt8512_dsp_fw_reload; the blob is found now).
#   4. Bind the (deferred) adsp_pcm platform device to mt8512-adf-pcm, which
#      registers FE_HOSTLESS_VA; the card then finds the TAS5805M + ADC5140s and
#      registers (card 0, "mtsndcard").
#   5. Create the /dev/snd/* nodes (no udev/mdev hotplug running) and set a sane
#      default speaker route (DL2 -> ETDM2-out -> TAS5805M) + amp volume.
KREL=$(uname -r)
MODDIR=/lib/modules/$KREL
FWDIR=/lib/firmware
SYSA=/dev/mmcblk0p13
FWLOAD=/sys/devices/platform/dsp_fw_load/reload
ADFDRV=/sys/bus/platform/drivers/mt8512-adf-pcm

log() { echo "techo5-audio: $*" > /dev/kmsg 2>/dev/null; echo "techo5-audio: $*"; }

# Already up? (idempotent / re-run safe)
if grep -q 'mtsndcard' /proc/asound/cards 2>/dev/null && [ -c /dev/snd/pcmC0D1p ]; then
	log "sound card already up"
	exit 0
fi

# 1. Adopt DSP firmware + HAL modules from system_a if not already present.
if [ ! -f "$FWDIR/dsp_firmware.bin" ] || [ ! -f "$MODDIR/dsp_hal.ko" ]; then
	log "adopting DSP firmware + HAL modules from system_a"
	mkdir -p /mnt/sysa "$MODDIR" "$FWDIR" /vendor/firmware
	mount -t ext4 -o ro "$SYSA" /mnt/sysa 2>/dev/null || mount -o ro "$SYSA" /mnt/sysa
	cp -f /mnt/sysa/system/vendor/firmware/dsp_firmware.bin "$FWDIR/" 2>/dev/null || true
	cp -f "$FWDIR/dsp_firmware.bin" /vendor/firmware/ 2>/dev/null || true
	for m in dsp_hal.ko mt8512-dsp-hal-pcm.ko; do
		cp -f "/mnt/sysa/system/lib/modules/$m" "$MODDIR/" 2>/dev/null || true
	done
	umount /mnt/sysa 2>/dev/null || true
fi

# 2. Load the DSP HAL (provides the IPC the adf-pcm component uses to talk to the DSP).
if ! grep -q '^dsp_hal ' /proc/modules 2>/dev/null; then
	insmod "$MODDIR/dsp_hal.ko" 2>/dev/null || { log "dsp_hal load failed"; exit 0; }
fi
if ! grep -q '^mt8512_dsp_hal_pcm ' /proc/modules 2>/dev/null; then
	insmod "$MODDIR/mt8512-dsp-hal-pcm.ko" 2>/dev/null || true
fi

# 3. (Re)boot the audio DSP now that the firmware is reachable on the rootfs.
if [ -r "$FWLOAD" ]; then
	cat "$FWLOAD" > /dev/null 2>&1 || true
	# Give the HIFIxDSP a moment to boot and the ADF main app to init.
	i=0; while [ $i -lt 10 ]; do
		dmesg 2>/dev/null | grep -q 'DSP FW Load Complete' && break
		sleep 1; i=$((i + 1))
	done
	log "DSP firmware load triggered"
else
	log "warning: $FWLOAD not present"
fi

# 4. Bind the deferred adsp_pcm device so adf-pcm registers FE_HOSTLESS_VA.
if [ -d "$ADFDRV" ] && [ ! -e "$ADFDRV/adsp_pcm" ]; then
	echo adsp_pcm > "$ADFDRV/bind" 2>/dev/null || true
fi

# 5. Wait for the card, then create /dev/snd nodes and set a default route.
i=0; while [ $i -lt 15 ]; do
	grep -q 'mtsndcard' /proc/asound/cards 2>/dev/null && break
	sleep 1; i=$((i + 1))
done
if ! grep -q 'mtsndcard' /proc/asound/cards 2>/dev/null; then
	log "sound card did not register"
	exit 0
fi

mkdir -p /dev/snd
for s in /sys/class/sound/*/dev; do
	[ -f "$s" ] || continue
	d=$(dirname "$s"); name=${d##*/}
	case "$name" in
	pcmC*|controlC*|hwC*)
		mm=$(cat "$s"); maj=${mm%%:*}; min=${mm##*:}
		[ -e "/dev/snd/$name" ] || mknod "/dev/snd/$name" c "$maj" "$min"
		;;
	esac
done

# Default speaker route: DL2 -> interconnect I40/I41 -> ETDM2-out -> TAS5805M.
# Best-effort; the controls exist only once the card is registered.
amixer -c0 sset "Master TAS5805m Playback Volume A" 90 >/dev/null 2>&1 || true
amixer -c0 sset "Master TAS5805m Playback Volume B" 90 >/dev/null 2>&1 || true
amixer -c0 sset "O04 I40" on >/dev/null 2>&1 || true
amixer -c0 sset "O05 I41" on >/dev/null 2>&1 || true
amixer -c0 sset "PCM_DL2_IO" on >/dev/null 2>&1 || true
amixer -c0 sset "BE_DL2_IO" on >/dev/null 2>&1 || true

# Mic array (TLV320ADC5140 x2 on the DSP's i2c-ipi bus). The ADCs stream onto the
# ETDM1-in TDM only once reset is DE-asserted (the "ADC Reset" control asserts reset
# at 1 and releases it at 0 -- note that is the opposite of what Fire OS's mixer_paths
# default suggests). Set a moderate analog gain + digital capture volume.
# Raw capture: the codec feeds a *static* DAPM route "ETDM1 Capture -> UL8", so
#   arecord -D hw:0,8 -f S32_LE -c 8 -r 96000
# taps the array directly (ch0-3 = codec A's four mics). ETDM1-in is fixed at
# 96 kHz / 8ch / 32-bit (DSP_A) in the DT, so the capture MUST be -r 96000 -f S32_LE
# or the memif read is rate-misaligned and full of full-scale glitches. (This is the
# raw per-mic tap; the stock beamformed/denoised path runs through the DSP instead.)
amixer -c0 sset "ADC Reset A" 0 >/dev/null 2>&1 || true
amixer -c0 sset "ADC Reset B" 0 >/dev/null 2>&1 || true
for c in 1 2 3; do
	amixer -c0 sset "Ch$c Gain A" 20 >/dev/null 2>&1 || true
	amixer -c0 sset "Ch$c Gain B" 20 >/dev/null 2>&1 || true
	amixer -c0 sset "Ch$c Digital Capture Vol A" 201 >/dev/null 2>&1 || true
	amixer -c0 sset "Ch$c Digital Capture Vol B" 201 >/dev/null 2>&1 || true
done

log "sound card up: $(sed -n 's/^ *0 \[\([^ ]*\).*/\1/p' /proc/asound/cards) (aplay -D hw:0,1 speaker / arecord -D hw:0,8 -f S32_LE -c8 -r96000 mics)"
exit 0
