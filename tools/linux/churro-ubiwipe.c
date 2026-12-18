// SPDX-License-Identifier: MIT
// churro-ubiwipe: empty userdata or system_b on the Echo Pop (churro) by unmapping and erasing
// each LEB synchronously (UBI_IOCEBER), without touching raw MTD or the UBI volume table.
//
//   churro-ubiwipe check NAME
//   churro-ubiwipe unmap NAME confirm=NAME
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <mtd/ubi-user.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

static char mtdc[96];

static int read_sysfs(const char *path, char *buf, size_t n)
{
	int fd = open(path, O_RDONLY);
	ssize_t r;

	if (fd < 0)
		return -1;
	r = read(fd, buf, n - 1);
	close(fd);
	if (r < 0)
		return -1;
	buf[r] = 0;
	while (r > 0 && (buf[r - 1] == '\n' || buf[r - 1] == ' '))
		buf[--r] = 0;
	return 0;
}

static long long sysfs_ll(const char *path)
{
	char b[64];
	char *end;
	long long v;

	if (read_sysfs(path, b, sizeof(b)))
		return -1;
	errno = 0;
	v = strtoll(b, &end, 10);
	return (errno || end == b || *end != 0) ? -1 : v;
}

static long long mtdv(const char *attr)
{
	char p[160];

	snprintf(p, sizeof(p), "%s/%s", mtdc, attr);
	return sysfs_ll(p);
}

static int find_vol(const char *want, long long *lebs, long long *leb_size)
{
	DIR *d = opendir("/sys/class/ubi");
	struct dirent *e;
	int found = -1, count = 0;
	char p[320], name[64];

	if (!d)
		return -1;
	while ((e = readdir(d))) {
		int n;
		char tail;

		if (sscanf(e->d_name, "ubi0_%d%c", &n, &tail) != 1 || n < 0)
			continue;
		snprintf(p, sizeof(p), "/sys/class/ubi/%s/name", e->d_name);
		if (read_sysfs(p, name, sizeof(name)))
			continue;
		if (strcmp(name, want) == 0) {
			found = n;
			count++;
		}
	}
	closedir(d);
	if (count != 1)
		return -1;
	snprintf(p, sizeof(p), "/sys/class/ubi/ubi0_%d/type", found);
	if (read_sysfs(p, name, sizeof(name)) || strcmp(name, "dynamic"))
		return -1;
	snprintf(p, sizeof(p), "/sys/class/ubi/ubi0_%d/reserved_ebs", found);
	*lebs = sysfs_ll(p);
	snprintf(p, sizeof(p), "/sys/class/ubi/ubi0_%d/usable_eb_size", found);
	*leb_size = sysfs_ll(p);
	return (*lebs > 0 && *lebs <= INT32_MAX && *leb_size > 0) ? found : -1;
}

struct ctr {
	long long ecc_fail, corr, bad_blocks, bad_peb, max_ec, ro, rsv_bad;
};

static int counters(const char *tag, struct ctr *c)
{
	c->ecc_fail = mtdv("ecc_failures");
	c->corr = mtdv("corrected_bits");
	c->bad_blocks = mtdv("bad_blocks");
	c->bad_peb = sysfs_ll("/sys/class/ubi/ubi0/bad_peb_count");
	c->max_ec = sysfs_ll("/sys/class/ubi/ubi0/max_ec");
	c->ro = sysfs_ll("/sys/class/ubi/ubi0/ro_mode");
	c->rsv_bad = sysfs_ll("/sys/class/ubi/ubi0/reserved_for_bad");
	printf("%s: ecc_failures %lld corrected_bits %lld bad_blocks %lld | ubi bad_peb %lld max_ec %lld "
	       "ro_mode %lld reserved_for_bad %lld\n", tag, c->ecc_fail, c->corr, c->bad_blocks, c->bad_peb,
	       c->max_ec, c->ro, c->rsv_bad);
	fflush(stdout);
	if (c->ecc_fail < 0 || c->corr < 0 || c->bad_blocks < 0 || c->bad_peb < 0 || c->ro < 0) {
		fprintf(stderr, "a counter could not be read: stopping\n");
		return -1;
	}
	return 0;
}

static int worse(const struct ctr *a, const struct ctr *b)
{
	if (b->ecc_fail != a->ecc_fail)
		return fprintf(stderr, "new ECC failures: stopping\n"), 1;
	if (b->bad_peb != a->bad_peb || b->bad_blocks != a->bad_blocks)
		return fprintf(stderr, "new bad PEB/block: stopping\n"), 1;
	if (b->ro != 0)
		return fprintf(stderr, "ubi0 went read-only: stopping\n"), 1;
	return 0;
}

int main(int argc, char **argv)
{
	long long lebs, lsz, l;
	struct ctr c0, c1;
	int id, fd;
	char dev[64], conf[80];
	const char *vol;

	setvbuf(stdout, NULL, _IOLBF, 0);
	if (argc < 3)
		goto usage;
	vol = argv[2];
	if (strcmp(vol, "userdata") && strcmp(vol, "system_b")) {
		fprintf(stderr, "only userdata or system_b: refusing %s\n", vol);
		return 1;
	}
	{
		long long m = sysfs_ll("/sys/class/ubi/ubi0/mtd_num");

		if (m < 0) {
			fprintf(stderr, "ubi0 not attached\n");
			return 1;
		}
		snprintf(mtdc, sizeof(mtdc), "/sys/class/mtd/mtd%lld", m);
	}
	id = find_vol(vol, &lebs, &lsz);
	if (id < 0) {
		fprintf(stderr, "%s not found exactly once as a dynamic volume (or size unknown): refusing\n", vol);
		return 1;
	}
	snprintf(dev, sizeof(dev), "/dev/ubi0_%d", id);
	printf("%s = %s, %lld LEBs x %lld bytes\n", vol, dev, lebs, lsz);
	if (strcmp(argv[1], "check") == 0 && argc == 3)
		return counters("now", &c0) ? 1 : 0;
	snprintf(conf, sizeof(conf), "confirm=%s", vol);
	if (strcmp(argv[1], "unmap") != 0 || argc != 4 || strcmp(argv[3], conf) != 0)
		goto usage;
	if (counters("start", &c0))
		return 1;
	if (c0.ro != 0) {
		fprintf(stderr, "ubi0 is read-only: nothing to do\n");
		return 1;
	}
	fd = open(dev, O_RDWR);
	if (fd < 0)
		return perror("open (in use? unmount it first)"), 1;
	for (l = 0; l < lebs; l++) {
		int32_t ln = (int32_t)l;

		if (ioctl(fd, UBI_IOCEBER, &ln)) {
			fprintf(stderr, "unmap LEB %lld: %s\n", l, strerror(errno));
			close(fd);
			return 1;
		}
	}
	close(fd);
	if (counters("unmapped", &c1) || worse(&c0, &c1))
		return 1;
	printf("UNMAP DONE: %s, %lld LEBs\n", vol, lebs);
	return 0;
usage:
	fprintf(stderr, "usage: churro-ubiwipe check NAME | unmap NAME confirm=NAME   (NAME: userdata or system_b)\n");
	return 2;
}
