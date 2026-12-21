# Sourced by boot.sh (every Dot variant) for the clock's time servers and the long-running ntpd. One copy,
# so the variants cannot drift apart. $BB is boot.sh's busybox; the T5_* names are for the tests.
#
# t5_ntp_ip: whether $1 is an address a time server can have: four decimal octets, 0-255, no leading
# zeros; not 0/8, 127/8, or 224.0.0.0 and above (multicast, reserved, broadcast). The DHCP scripts and the
# setup page's reader (feature/timezone DHCPServers) apply the same rule.
t5_ntp_ip() {
	case "$1" in "" | *[!0-9.]* | .* | *. | *..*) return 1 ;; esac
	_t5_ifs=$IFS; IFS=.
	set -- $1
	IFS=$_t5_ifs
	[ $# -eq 4 ] || return 1
	_t5_first=$1
	for _t5_o in "$@"; do
		case "$_t5_o" in 0) continue ;; 0* | ????*) return 1 ;; esac
		[ "$_t5_o" -le 255 ] || return 1
	done
	[ "$_t5_first" -ne 0 ] && [ "$_t5_first" -ne 127 ] && [ "$_t5_first" -lt 224 ]
}

# t5_ntp_peers prints ntpd's -p arguments in the order they are asked: the server set on the setup page
# (echod feature/timezone) if there is one; otherwise the servers the network offered over DHCP (option 42,
# kept in RAM by the udhcpc script, one address a line), which only count when the page sets none; then the
# internet's, which stay the fallback, and the gateway for networks that serve time locally. Only
# characters an address or name is made of reach ntpd's command line, and the DHCP list is four at most,
# since a network's answer is not trusted to be only addresses.
t5_ntp_peers() {
	_t5_own=$($BB head -n 1 "${T5_NTP_OWN:-/data/misc/echolocal/ntp-server}" 2>/dev/null | $BB tr -cd 'A-Za-z0-9.:-')
	_t5_dhcp=
	if [ -z "$_t5_own" ]; then
		# Anything but digits and dots becomes a blank, so it cannot join two lines into an address; the
		# valid addresses are counted, so a bad one does not use up one of the four.
		_t5_n=0
		for _t5_a in $($BB head -n 16 "${T5_RUN:-/run/techo5}/ntp-dhcp" 2>/dev/null | $BB tr -c '0-9.' ' '); do
			t5_ntp_ip "$_t5_a" || continue
			_t5_dhcp="$_t5_dhcp $_t5_a"
			_t5_n=$((_t5_n + 1))
			[ $_t5_n -lt 4 ] || break
		done
	fi
	for _t5_s in $_t5_own $_t5_dhcp time.cloudflare.com time.google.com 0.pool.ntp.org 1.pool.ntp.org $gw; do
		printf ' -p %s' "$_t5_s"
	done
}

# t5_ntp_keep runs ntpd for good, and starts it again when the servers the network offers change while no
# server is set on the setup page: ntpd takes its servers on its command line, and nothing else on a Dot
# restarts it (the daemon's own DHCP client writes the list but does not know about ntpd). It also starts
# again if ntpd ever exits. The check is a read of a RAM file every T5_NTP_POLL seconds, so it costs no
# flash writes. Run it in the background.
t5_ntp_keep() {
	while :; do
		_t5_sig=$($BB cat "${T5_RUN:-/run/techo5}/ntp-dhcp" 2>/dev/null)
		$BB ntpd -n -S /etc/techo5/ntp-event.sh $(t5_ntp_peers) > /dev/null 2>&1 &
		_t5_pid=$!
		while kill -0 $_t5_pid 2>/dev/null; do
			$BB sleep ${T5_NTP_POLL:-30}
			# the page's server counts as t5_ntp_peers reads it (its first line, name characters only), so a
			# file of blanks does not stop the DHCP list from being followed
			[ -n "$($BB head -n 1 "${T5_NTP_OWN:-/data/misc/echolocal/ntp-server}" 2>/dev/null | $BB tr -cd 'A-Za-z0-9.:-')" ] && continue
			[ "$($BB cat "${T5_RUN:-/run/techo5}/ntp-dhcp" 2>/dev/null)" = "$_t5_sig" ] || { kill $_t5_pid 2>/dev/null; break; }
		done
		wait $_t5_pid 2>/dev/null
		$BB sleep ${T5_NTP_RESTART:-5}
	done
}
