/* TECHO5 (MIT): startup code and stand-ins for the SDK services this firmware leaves out. */
#include <stdlib.h>
#include <openthread/instance.h>
#include <openthread/ncp.h>
#include <openthread/tasklet.h>
#include "openthread-system.h"
#include "reset_util.h"
#include "sl_system_init.h"
#include "sl_system_process_action.h"

extern void otAppNcpInit(otInstance *aInstance);
static otInstance *instance;

void sl_ot_init(void)
{
    instance = otInstanceInitSingle();
    otAppNcpInit(instance);
}

/* no crash log, no bootloader calls, no saved settings */
void sl_ot_crash_handler_init(void) {}
int bootloader_init(void) { return 0; }
unsigned long nvm3_initDefault(void) { return 0; }

void *sl_malloc(size_t n) { return malloc(n); }
void *sl_calloc(size_t c, size_t n) { return calloc(c, n); }
void *sl_realloc(void *p, size_t n) { return realloc(p, n); }
void sl_free(void *p) { free(p); }

int main(void)
{
    sl_system_init();
    OT_SETUP_RESET_JUMP(argv);
    for (;;) {
        sl_system_process_action();
        otTaskletsProcess(instance);
        otSysProcessDrivers(instance);
    }
}

/* crash reporting is left out */
void sl_openthread_init(void) {}
unsigned char halGetResetInfo(void) { return 0; }
unsigned short halGetExtendedResetInfo(void) { return 0; }
const char *halGetResetString(void) { return "unknown"; }
const char *halGetExtendedResetString(void) { return "unknown"; }
void halPrintCrashSummary(unsigned char port) { (void)port; }
void halPrintCrashDetails(unsigned char port) { (void)port; }
void halPrintCrashData(unsigned char port) { (void)port; }
