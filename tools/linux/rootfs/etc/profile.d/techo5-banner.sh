# TECHO5's login banner: which device this is and how it is doing, for an interactive login shell only
# (scp, ssh with a command and scripts get nothing). Reads /proc and /etc; writes nothing.
case $- in *i*) ;; *) return 0 2>/dev/null ;; esac

t5_banner() {
	local c= r= name model ver ip mem disk up load log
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
	ver=$(sed -n 's/.*daemon echod version \([^ ]*\).*/\1/p' /etc/techo5-release 2>/dev/null | head -n 1)
	[ -n "$ver" ] || ver=$(head -n 1 /etc/techo5-release 2>/dev/null)
	ip=$(ip -4 -o addr show scope global 2>/dev/null | awk '{sub("/.*","",$4); print $4; exit}')
	mem=$(awk '/^MemTotal:/{t=$2} /^MemAvailable:/{a=$2} END{if (t) printf "%d MB used, %d MB available of %d MB", (t-a)/1024, a/1024, t/1024}' /proc/meminfo)
	disk=$(df -h /data 2>/dev/null | awk 'NR==2{print $3" used, "$4" free of "$2}')
	up=$(awk '{s=int($1); d=int(s/86400); h=int(s%86400/3600); m=int(s%3600/60); if (d) printf "%dd ", d; printf "%dh %dm", h, m}' /proc/uptime)
	load=$(cut -d' ' -f1-3 /proc/loadavg)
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
	printf '  %-9s %s%s\n' device "$name" "${model:+ ($model)}"
	printf '  %-9s %s\n' version "${ver:-unknown}"
	printf '  %-9s %s\n' address "${ip:-no address}"
	printf '  %-9s %s\n' memory "$mem"
	[ -z "$disk" ] || printf '  %-9s %s\n' storage "$disk"
	printf '  %-9s %s, load %s\n' uptime "$up" "$load"
	printf '  %-9s %s\n' daemon "$log"
	printf '  %-9s the root is read-only; what is kept is on /data; slotctl status for the slots\n\n' notes
}
t5_banner
unset -f t5_banner
