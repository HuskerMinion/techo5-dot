# techo5-fsck.sh - userdata ext4 check at boot for the Echo Dot 2, Echo 2nd gen, Echo Dot 3rd gen, and
# Echo Input (sourced by boot.sh before /data is mounted). Busybox sh.

type say >/dev/null 2>&1 || say() { echo "techo5-dot boot: $*"; }

t5_ext4_sb_errors() {
	_t5_r=${T5_RUN:-/run/techo5}
	[ -d "$_t5_r" ] || mkdir -p -m 0700 "$_t5_r" 2>/dev/null
	_t5_sb="$_t5_r/ext4.sb"
	dd if="$1" bs=512 skip=2 count=1 of="$_t5_sb" 2>/dev/null || { rm -f "$_t5_sb"; return 1; }
	set -- $(od -An -tu1 -j 56 -N 3 "$_t5_sb" 2>/dev/null)
	if [ $# -ne 3 ] || [ "$1" != 83 ] || [ "$2" != 239 ]; then
		rm -f "$_t5_sb"
		return 1
	fi
	if [ $(( $3 & 2 )) -ne 0 ]; then
		rm -f "$_t5_sb"
		return 0
	fi
	set -- $(od -An -tu1 -j 404 -N 4 "$_t5_sb" 2>/dev/null)
	rm -f "$_t5_sb"
	[ $# -eq 4 ] && [ "$1$2$3$4" != "0000" ]
}

_t5_e2fsck() {
	if command -v timeout >/dev/null 2>&1; then
		timeout "${T5_FSCK_TIMEOUT:-90}" e2fsck "$@"
	else
		e2fsck "$@"
	fi
}

_t5_is_mounted() {
	_t5_mf=${T5_MOUNTS:-/proc/mounts}
	[ -r "$_t5_mf" ] || return 1
	_t5_real=$(readlink -f "$1" 2>/dev/null || echo "$1")
	while read -r _t5_src _t5_rest; do
		if [ "$_t5_src" = "$1" ] || [ "$_t5_src" = "$_t5_real" ]; then
			return 0
		fi
		# A source mounted through a link (by-name/userdata) is the same device under another name.
		case "$_t5_src" in /dev/*)
			[ "$(readlink -f "$_t5_src" 2>/dev/null)" = "$_t5_real" ] && return 0 ;;
		esac
	done < "$_t5_mf"
	return 1
}

t5_fsck_dev() {
	[ -n "${1:-}" ] || return 0
	[ -b "$1" ] || { [ -n "${T5_FSCK_ALLOW_FILE:-}" ] && [ -f "$1" ]; } || return 0
	command -v e2fsck >/dev/null 2>&1 || return 0
	_t5_is_mounted "$1" && return 0
	_t5_d=$1
	_t5_force=${2:-}
	_t5_run=${T5_RUN:-/run/techo5}
	[ -d "$_t5_run" ] || mkdir -p -m 0700 "$_t5_run" 2>/dev/null
	_t5_body="$_t5_run/fsck.body"
	_t5_why=
	_t5_keep=0
	_t5_rc=0
	if [ "$_t5_force" = force ]; then
		_t5_why="scheduled check"
		_t5_keep=1
		_t5_e2fsck -fy "$_t5_d" > "$_t5_body" 2>&1 || _t5_rc=$?
	elif t5_ext4_sb_errors "$_t5_d"; then
		_t5_why="superblock has errors"
		_t5_keep=1
		_t5_e2fsck -fy "$_t5_d" > "$_t5_body" 2>&1 || _t5_rc=$?
	else
		_t5_e2fsck -p "$_t5_d" > "$_t5_body" 2>&1 || _t5_rc=$?
		if [ $_t5_rc -ne 0 ]; then
			_t5_keep=1
		fi
		if [ $_t5_rc -lt 64 ] && [ $(( $_t5_rc & 8 )) -eq 0 ] && [ $(( $_t5_rc & 4 )) -ne 0 ]; then
			_t5_why="preen left uncorrected errors (rc=$_t5_rc)"
			_t5_keep=1
			_t5_rc=0
			_t5_e2fsck -fy "$_t5_d" >> "$_t5_body" 2>&1 || _t5_rc=$?
		fi
	fi
	case $_t5_rc in
	0)
		if [ "$_t5_why" = "superblock has errors" ]; then
			_t5_st=repaired
		elif [ "$_t5_keep" = 1 ]; then
			_t5_st=checked
		else
			_t5_st=clean
		fi
		;;
	1|2|3)
		_t5_st=repaired
		_t5_keep=1
		;;
	*)
		_t5_st="failed (rc=$_t5_rc)"
		_t5_keep=1
		;;
	esac
	printf '%s\n' "$_t5_st" > "$_t5_run/fsck-status"
	: > "$_t5_run/fsck-ran"
	: > "$_t5_run/fsck-capable"
	if [ "$_t5_keep" = 1 ]; then
		_t5_up=$(cut -d' ' -f1 /proc/uptime 2>/dev/null || echo 0)
		{
			printf '=== boot fsck %s: %s%s (rc=%d, uptime=%ss) ===\n' \
				"$_t5_d" "$_t5_st" "${_t5_why:+, $_t5_why}" "$_t5_rc" "$_t5_up"
			tail -c 32768 "$_t5_body" 2>/dev/null
		} >> "$_t5_run/fsck.out"
		say "fsck $_t5_d: $_t5_st${_t5_why:+ ($_t5_why)} (rc=$_t5_rc)"
	fi
	rm -f "$_t5_body"
	case $_t5_rc in 0|1|2|3) return 0 ;; *) return 1 ;; esac
}

t5_fsck_flush_log() {
	_t5_ld=${1:-/data/techo5-linux}
	_t5_run=${T5_RUN:-/run/techo5}
	[ -s "$_t5_run/fsck.out" ] || return 0
	if [ -L "$_t5_ld" ]; then
		return 0
	fi
	mkdir -p -m 0700 "$_t5_ld" 2>/dev/null || return 0
	for _t5_f in "$_t5_ld/fsck.log" "$_t5_ld/fsck.log.1"; do
		if [ -L "$_t5_f" ]; then
			rm -f "$_t5_f"
		fi
	done
	if [ -f "$_t5_ld/fsck.log" ]; then
		_t5_sz=$(wc -c < "$_t5_ld/fsck.log" 2>/dev/null | tr -d ' ')
		if [ "${_t5_sz:-0}" -gt 65536 ] 2>/dev/null; then
			mv -f "$_t5_ld/fsck.log" "$_t5_ld/fsck.log.1" 2>/dev/null || true
		fi
	fi
	if (umask 077; cat "$_t5_run/fsck.out" >> "$_t5_ld/fsck.log" 2>/dev/null); then
		rm -f "$_t5_run/fsck.out"
	fi
	chmod 600 "$_t5_ld/fsck.log" 2>/dev/null || true
	if [ -f "$_t5_ld/fsck.log.1" ]; then
		chmod 600 "$_t5_ld/fsck.log.1" 2>/dev/null || true
	fi
}
