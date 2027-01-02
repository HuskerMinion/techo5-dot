// Passive USB arrival/removal monitor for macOS 12 or later.
#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/IOKitLib.h>
#include <stdbool.h>
#include <stdio.h>
#include <time.h>

static bool ready;
static double start;

static double seconds(void)
{
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return now.tv_sec + now.tv_nsec / 1e9;
}

static int number(io_service_t device, CFStringRef key)
{
    CFTypeRef value = IORegistryEntryCreateCFProperty(device, key, NULL, 0);
    int result = -1;
    if (value) {
        if (CFGetTypeID(value) == CFNumberGetTypeID())
            CFNumberGetValue(value, kCFNumberIntType, &result);
        CFRelease(value);
    }
    return result;
}

static void report(double elapsed, const char *event, int vendor, int product)
{
    const char *label = "other USB device";
    if (vendor == 0x0e8d && product == 0x2000)
        label = "MediaTek preloader (0e8d:2000)";
    else if (vendor < 0 || product < 0)
        label = "USB device (ID unavailable)";
    printf("+%.3fs %s %s\n", elapsed, event, label);
}

static void drain(void *event, io_iterator_t devices)
{
    io_service_t device;
    while ((device = IOIteratorNext(devices))) {
        if (ready)
            report(seconds() - start, event, number(device, CFSTR("idVendor")),
                   number(device, CFSTR("idProduct")));
        IOObjectRelease(device);
    }
}

int main(void)
{
    setbuf(stdout, NULL);
    IONotificationPortRef port = IONotificationPortCreate(kIOMainPortDefault);
    if (!port) {
        fputs("Cannot create USB notification port.\n", stderr);
        return 1;
    }
    CFRunLoopAddSource(CFRunLoopGetCurrent(), IONotificationPortGetRunLoopSource(port),
                       kCFRunLoopDefaultMode);
    io_iterator_t iterators[2];
    for (int i = 0; i < 2; i++) {
        char *event = i ? "ADD" : "REMOVE";
        kern_return_t status = IOServiceAddMatchingNotification(
            port, i ? kIOFirstPublishNotification : kIOTerminatedNotification,
            IOServiceMatching("IOUSBHostDevice"), drain, event, &iterators[i]);
        if (status != KERN_SUCCESS) {
            fprintf(stderr, "Cannot register %s notification: 0x%x\n", event,
                    (unsigned)status);
            return 1;
        }
        // Drain the initial results to arm notifications without listing devices.
        drain(event, iterators[i]);
    }
    start = seconds();
    ready = true;
    puts("READY - watching USB events (Ctrl-C to stop)");
    CFRunLoopRun();
    return 0;
}
