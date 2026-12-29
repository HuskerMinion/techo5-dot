/* Stands in for Fire OS's libpwrsvc, which ot-rcp takes wake locks from through Fire OS's power manager,
 * and waits for forever when that isn't running. TECHO5 never suspends, so a wake lock has nothing to do.
 * Built by build-dot-rootfs.py --board laser (radio_programs). */
static int lock;
void *pwr_res_open(const char *name, int type) { (void)name; (void)type; return &lock; }
int pwr_res_acquire(void *r, int ms) { (void)r; (void)ms; return 0; }
int pwr_res_release(void *r) { (void)r; return 0; }
int pwr_res_close(void *r) { (void)r; return 0; }
