/* rcp-exec <root>: the last step of techo5-rcp run (rootfs-laser). It locks itself in <root>, which that
 * script has prepared in a mount namespace of its own, gives up root for good, and becomes Fire OS's
 * ot-rcp. BusyBox has no tool that changes user after a chroot, hence this one.
 *
 * What ot-rcp is left with: user and group 1992 with no other groups, no capabilities, no new privileges,
 * the root it is given, stdin, stdout, stderr and the lock on descriptor 9 (held for as long as it runs).
 * This kernel has no network namespaces, so a seccomp filter refuses it every new socket instead.
 *
 * Static and without a libc: built with the Android NDK's clang for the image, and by the tests with the
 * computer's own compiler. 1992 is from the 1990-1999 TECHO5 keeps for sandboxed helpers (the wake word
 * helpers are 1990 and 1991). */
#include <asm/unistd.h>
#include <linux/audit.h>
#include <linux/filter.h>
#include <linux/prctl.h>
#include <linux/seccomp.h>
#include <stddef.h>

#define RCP_ID 1992
#define LOCK_FD 9
#define PROGRAM "/system/bin/ot-rcp"

#ifdef __arm__
#define ARCH AUDIT_ARCH_ARM
#define NR_SETGROUPS __NR_setgroups32
#define NR_SETRESGID __NR_setresgid32
#define NR_SETRESUID __NR_setresuid32
static long sys(long nr, long a, long b, long c, long d) {
	register long r7 __asm__("r7") = nr;
	register long r0 __asm__("r0") = a;
	register long r1 __asm__("r1") = b;
	register long r2 __asm__("r2") = c;
	register long r3 __asm__("r3") = d;
	register long r4 __asm__("r4") = 0;
	__asm__ volatile("svc 0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2), "r"(r3), "r"(r4) : "memory", "cc");
	return r0;
}
#else /* the tests, on the computer */
#include <errno.h>
#include <unistd.h>
#ifdef __aarch64__
#define ARCH AUDIT_ARCH_AARCH64
#else
#define ARCH AUDIT_ARCH_X86_64
#endif
#define NR_SETGROUPS __NR_setgroups
#define NR_SETRESGID __NR_setresgid
#define NR_SETRESUID __NR_setresuid
static long sys(long nr, long a, long b, long c, long d) {
	long r = syscall(nr, a, b, c, d, 0L);
	return r < 0 ? -errno : r;
}
#endif

static void say(const char *s) {
	long n = 0;
	while (s[n])
		n++;
	sys(__NR_write, 2, (long)s, n, 0);
}

/* fail says what did not work and the kernel's error number for it. */
static int fail(const char *what, long err) {
	char number[] = "000)\n";
	err = -err;
	number[0] += err / 100 % 10;
	number[1] += err / 10 % 10;
	number[2] += err % 10;
	say("rcp-exec: ");
	say(what);
	say(" failed (error ");
	say(number);
	return 1;
}

#define REFUSE(nr) BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, (nr), 0, 1), \
	BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ERRNO | 1 /* EPERM */)

static int run(int argc, char **argv) {
	static const struct sock_filter rules[] = {
		BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, arch)),
		BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, ARCH, 1, 0),
		BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_KILL),
		BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, nr)),
		/* No network, nor any other socket. Android's log looks for its own first, which this root has not. */
		REFUSE(__NR_socket),
		REFUSE(__NR_socketpair),
		/* Nothing a radio program needs, and where kernels have had their holes. */
		REFUSE(__NR_ptrace),
		REFUSE(__NR_bpf),
		REFUSE(__NR_perf_event_open),
		REFUSE(__NR_add_key),
		REFUSE(__NR_request_key),
		REFUSE(__NR_keyctl),
		REFUSE(__NR_userfaultfd),
		BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ALLOW),
	};
	const struct sock_fprog filter = {sizeof(rules) / sizeof(rules[0]), (struct sock_filter *)rules};
	static const unsigned long no_core[2] = {0, 0};
	/* The full path: on a reset over Spinel, ot-rcp starts itself again from its argv[0]. */
	char *const args[] = {(char *)PROGRAM, NULL};
	char *const env[] = {(char *)"LD_LIBRARY_PATH=/standin:/system/lib", (char *)"ANDROID_ROOT=/system",
		(char *)"ANDROID_DATA=/nonexistent", (char *)"PATH=/system/bin", NULL};
	long fd, r;

	if (argc != 2) {
		say("usage: rcp-exec <root>\n");
		return 2;
	}
	for (fd = 3; fd < 1024; fd++)
		if (fd != LOCK_FD)
			sys(__NR_close, fd, 0, 0, 0);
	if ((r = sys(__NR_chroot, (long)argv[1], 0, 0, 0)) < 0 || (r = sys(__NR_chdir, (long)"/", 0, 0, 0)) < 0)
		return fail("chroot", r);
	if ((r = sys(__NR_setrlimit, 4 /* RLIMIT_CORE */, (long)no_core, 0, 0)) < 0)
		return fail("setrlimit", r);
	if ((r = sys(NR_SETGROUPS, 0, 0, 0, 0)) < 0)
		return fail("setgroups", r);
	if ((r = sys(NR_SETRESGID, RCP_ID, RCP_ID, RCP_ID, 0)) < 0)
		return fail("setresgid", r);
	/* Every id at once: the kernel then takes all capabilities away. */
	if ((r = sys(NR_SETRESUID, RCP_ID, RCP_ID, RCP_ID, 0)) < 0)
		return fail("setresuid", r);
	if ((r = sys(__NR_prctl, PR_SET_NO_NEW_PRIVS, 1, 0, 0)) < 0)
		return fail("no_new_privs", r);
	if ((r = sys(__NR_prctl, PR_SET_SECCOMP, SECCOMP_MODE_FILTER, (long)&filter, 0)) < 0)
		return fail("seccomp", r);
	r = sys(__NR_execve, (long)PROGRAM, (long)args, (long)env, 0);
	return fail("starting " PROGRAM, r);
}

#ifdef __arm__
__attribute__((used)) static void start(long *sp) {
	sys(__NR_exit_group, run((int)sp[0], (char **)(sp + 1)), 0, 0, 0);
	__builtin_unreachable();
}
__attribute__((naked, noreturn)) void _start(void) {
	__asm__("mov r0, sp\n\tbic sp, sp, #7\n\tb %0" : : "i"(start));
}
#else
int main(int argc, char **argv) { return run(argc, argv); }
#endif
