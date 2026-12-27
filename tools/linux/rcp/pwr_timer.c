/* Stands in for Fire OS's libpwr_timer: its timers only wake a suspended system, and TECHO5 never suspends.
 * Built by build-dot-rootfs.py --board laser (radio_programs). */
int pwr_timer_new(void) { return 0; }
int pwr_timer_start(void) { return 0; }
int pwr_timer_stop(void) { return 0; }
int pwr_timer_delete(void) { return 0; }
