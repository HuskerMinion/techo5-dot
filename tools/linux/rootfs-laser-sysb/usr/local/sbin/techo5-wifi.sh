#!/bin/sh
# techo5-wifi.sh - bring up the MT7663 Wi-Fi on the Alpine (laser) system.
#
# Adopts Amazon's gen4m driver + firmware from Fire OS system_a (mmcblk0p13) the first time (the
# blobs are Amazon's and are never shipped in this repo), loads the modules, then associates with
# the configured network and runs DHCP.
#
# Wi-Fi needs the PATCHED wpa_supplicant (tools/linux/build-wpa-supplicant.sh, with
# wpa-patches/0100-donut-no-wmm-replay-counters.patch). Stock Alpine wpa_supplicant 2.11 advertises
# 16 PTKSA replay counters in its RSNE whenever the AP carries WMM; Amazon's driver injects its own
# RSNE with RSN Capabilities 0, so the AP sees two different RSNEs and drops the station right after
# EAPOL-Key msg 2/4 (reason 2), which wpa_supplicant mislabels "pre-shared key may be incorrect".
#
# Note: this gen4m driver cannot ASSOCIATE with the SAE AKM on this 4.9 kernel (nl80211 assoc
# -EINVAL), so WPA3/SAE is out; WPA2-PSK (incl. on a WPA3-transition AP, PMF optional) works.
KREL=$(uname -r)
MODDIR=/lib/modules/$KREL
FWDIR=/lib/firmware
SYSA=/dev/mmcblk0p13
CONF=/etc/wpa_supplicant/wpa_supplicant.conf

log() { echo "techo5-wifi: $*" > /dev/kmsg 2>/dev/null; echo "techo5-wifi: $*"; }

# 1. Adopt driver + firmware from Fire OS system_a if not already present on this rootfs.
if [ ! -f "$MODDIR/wlan_mt76x3_sdio.ko" ]; then
	log "adopting MT7663 driver + firmware from system_a"
	mkdir -p /mnt/sysa "$MODDIR" "$FWDIR" /vendor/firmware
	mount -t ext4 -o ro "$SYSA" /mnt/sysa 2>/dev/null || mount -o ro "$SYSA" /mnt/sysa
	for m in mac80211.ko wlan_mt76x3_sdio_prealloc.ko wlan_mt76x3_sdio.ko; do
		cp -f "/mnt/sysa/system/lib/modules/$m" "$MODDIR/" 2>/dev/null || true
	done
	# TxPwrLimit_MT76x3.dat is optional, but WITHOUT it insmod blocks ~120s on the dead
	# udev firmware-helper fallback. The kernel cmdline sets firmware_class.path=/vendor/firmware.
	for f in EEPROM_MT7663.bin WIFI_RAM_CODE_MT7663.bin mt7663_patch_e2_hdr.bin TxPwrLimit_MT76x3.dat; do
		cp -f "/mnt/sysa/system/vendor/firmware/$f" "$FWDIR/" 2>/dev/null || true
		cp -f "$FWDIR/$f" /vendor/firmware/ 2>/dev/null || true
	done
	umount /mnt/sysa 2>/dev/null || true
fi

# 2. Load the stack (cfg80211 is built into the kernel). Order matters.
if ! grep -q '^wlan_mt76x3_sdio ' /proc/modules 2>/dev/null; then
	insmod "$MODDIR/mac80211.ko" 2>/dev/null || true
	insmod "$MODDIR/wlan_mt76x3_sdio_prealloc.ko" 2>/dev/null || true
	insmod "$MODDIR/wlan_mt76x3_sdio.ko" || { log "wlan module load failed"; exit 0; }
fi

# 3. Wait for wlan0, set regdomain, bring it up.
i=0; while [ ! -d /sys/class/net/wlan0 ] && [ $i -lt 15 ]; do sleep 1; i=$((i + 1)); done
[ -d /sys/class/net/wlan0 ] || { log "wlan0 did not appear"; exit 0; }
iw reg set US 2>/dev/null || true
ip link set wlan0 up 2>/dev/null || true

# 4. Associate + DHCP, only if a network is configured.
if [ -s "$CONF" ] && grep -q 'ssid=' "$CONF"; then
	pkill wpa_supplicant 2>/dev/null || true; sleep 1
	wpa_supplicant -B -i wlan0 -D nl80211 -c "$CONF" >/dev/null 2>&1 \
		|| { log "wpa_supplicant failed to start"; exit 0; }
	i=0; state=
	while [ $i -lt 20 ]; do
		state=$(wpa_cli -i wlan0 status 2>/dev/null | sed -n 's/^wpa_state=//p')
		[ "$state" = "COMPLETED" ] && break
		sleep 1; i=$((i + 1))
	done
	if [ "$state" = "COMPLETED" ]; then
		udhcpc -i wlan0 -n -q >/dev/null 2>&1 \
			&& log "wlan0 up: $(ip -o -4 addr show wlan0 | awk '{print $4}')"
	else
		log "wlan0 association did not complete (state=$state)"
	fi
else
	log "no network configured in $CONF; wlan0 is up but idle"
fi
exit 0
