# TECHO5's login banner: which device this is and how it is doing, for an interactive login shell only
# (scp, ssh with a command and scripts get nothing). Reads /proc and /etc; writes nothing.
case $- in *i*) ;; *) return 0 2>/dev/null ;; esac

t5_banner() {
	local c= r= name model ver ip mem disk up load log kern temp slot muted trial state z
	if [ -t 1 ] && [ "${TERM:-dumb}" != dumb ]; then c='\033[38;5;214m'; r='\033[0m'; fi
	# The codename, as the project calls the board: the daemon's (it writes /run/techo5/board as it
	# starts), else the device tree's amzn,<codename>, else the panel named on the kernel command line,
	# else the chip.
	model=$(head -n 1 /run/techo5/board 2>/dev/null)
	[ -n "$model" ] || model=$(tr '\0' '\n' < /proc/device-tree/compatible 2>/dev/null | sed -n 's/^amzn,\([a-z0-9]*\).*/\1/p' | head -n 1)
	[ -n "$model" ] || model=$(tr ' ' '\n' < /proc/cmdline | sed -n 's/^lcm=.*_\(checkers\|cronos\|crown\|rook\|biscuit\|radar\)_.*/\1/p' | head -n 1)
	[ -n "$model" ] || model=$(tr -d '\0' < /proc/device-tree/model 2>/dev/null)
	[ -n "$model" ] || model=$(sed -n 's/^Hardware[[:space:]]*: *//p' /proc/cpuinfo 2>/dev/null | head -n 1)
	name=$(cat /data/misc/techo5/name /data/misc/echolocal/name 2>/dev/null | head -n 1)
	[ -n "$name" ] || name=$(hostname)
	# Set from Home Assistant: no control characters reach the terminal (an escape sequence in a name).
	name=$(printf %s "$name" | tr -d '\000-\037\177')
	ver=$(sed -n 's/.*daemon echod version \([^ ]*\).*/\1/p' /etc/techo5-release 2>/dev/null | head -n 1)
	[ -n "$ver" ] || ver=$(head -n 1 /etc/techo5-release 2>/dev/null)
	ip=$(ip -4 -o addr show scope global 2>/dev/null | awk '{sub("/.*","",$4); print $4; exit}')
	mem=$(awk '/^MemTotal:/{t=$2} /^MemAvailable:/{a=$2} END{if (t) printf "%d MB used, %d MB available of %d MB", (t-a)/1024, a/1024, t/1024}' /proc/meminfo)
	disk=$(df -h /data 2>/dev/null | awk 'NR==2{print $3" used, "$4" free of "$2}')
	up=$(awk '{s=int($1); d=int(s/86400); h=int(s%86400/3600); m=int(s%3600/60); if (d) printf "%dd ", d; printf "%dh %dm", h, m}' /proc/uptime)
	load=$(cut -d' ' -f1-3 /proc/loadavg)
	kern=$(uname -r)
	# The CPU's own zone where the kernel names one (Amazon's mtktscpu, mainline's cpu-thermal), else none.
	for z in /sys/class/thermal/thermal_zone*; do
		case $(cat "$z/type" 2>/dev/null) in
		mtktscpu|cpu-thermal|cpu_thermal|cpu0-thermal|soc-thermal|soc_thermal|soc_max) temp=$(awk '{printf "%d", $1/1000}' "$z/temp" 2>/dev/null); break ;;
		esac
	done
	slot=$(cat /run/techo5/slot 2>/dev/null)
	# The daemon's own record of the microphones' mute (state.json "microphone": {"muted": true}), which
	# follows the button on every board, rather than one board's latch file. The Dots keep their state in
	# /data/misc/echolocal (the same file in both builds, so the Dot's is looked for first).
	state=/data/misc/techo5/state.json
	[ -r /data/misc/echolocal/state.json ] && state=/data/misc/echolocal/state.json
	muted=$(awk '/"microphone"[[:space:]]*:/{m=1; next} m && /^[[:space:]]*}/{exit} m && /"muted"[[:space:]]*:[[:space:]]*true/{print "yes"; exit}' \
		"$state" 2>/dev/null)
	# A trial boot of a new kernel: the trial init writes its boot-slot restore state here, and nothing
	# writes it on a normal boot. Pending, restored or already-original go back to the unit's own kernel
	# by themselves; a FAILED restore holds the unit up instead.
	[ -e /run/boot-slot-state ] && trial=$(head -n 1 /run/boot-slot-state 2>/dev/null)
	[ -z "$trial" ] && [ -e /run/boot-slot-state ] && trial=unknown
	log="techo5, its log /data/techo5-linux/techo5.log"
	[ -e /data/techo5-linux/echod.log ] && log="echod, its log /data/techo5-linux/echod.log"
	printf "$c"
	cat <<'LOGO'
  _____ ___ ___ _  _  ___  ___
 |_   _| __/ __| || |/ _ \| __|
   | | | _| (__| __ | (_) |__ \
   |_| |___\___|_||_|\___/|___/
LOGO
	printf "$r"
	case $trial in
	'') ;;
	pending|restored|already-original)
		printf "$c"
		printf '  TRIAL BOOT: this kernel goes back to the unit'"'"'s own by itself.\n'
		printf '  touch /run/stay to keep it up, touch /run/trial-exit to leave now.\n'
		printf "$r\n" ;;
	*)
		printf "$c"
		printf '  TRIAL BOOT, boot slot not restored (%s): the unit stays up on this kernel.\n' "$trial"
		printf "$r\n" ;;
	esac
	printf '  %-9s %s%s\n' device "$name" "${model:+ ($model)}"
	printf '  %-9s %s\n' version "${ver:-unknown}"
	printf '  %-9s %s\n' kernel "$kern"
	printf '  %-9s %s\n' address "${ip:-no address}"
	printf '  %-9s %s\n' memory "$mem"
	[ -z "$disk" ] || printf '  %-9s %s\n' storage "$disk"
	printf '  %-9s %s, load %s%s\n' uptime "$up" "$load" "${temp:+, CPU $temp C}"
	[ -z "$muted" ] || printf '  %-9s muted (the button on the unit turns them back on)\n' mics
	printf '  %-9s %s\n' daemon "$log"
	case $slot in
	a|b) printf '  %-9s the root is read-only (slot %s); what is kept is on /data; slotctl status for the slots\n\n' notes "$slot" ;;
	'') printf '  %-9s the root is read-only; what is kept is on /data\n\n' notes ;;
	*) printf '  %-9s the root is read-only (slot %s); what is kept is on /data\n\n' notes "$slot" ;;
	esac
}
t5_banner
unset -f t5_banner
