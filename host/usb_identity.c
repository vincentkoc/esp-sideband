// macOS registry lookup by exact BSD callout path. Never opens a serial node.
#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/IOKitLib.h>
#include <IOKit/serial/IOSerialKeys.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>

static int number(io_registry_entry_t entry, CFStringRef key, uint32_t *value) {
    CFTypeRef prop = IORegistryEntryCreateCFProperty(entry, key, NULL, 0);
    int ok = prop && CFGetTypeID(prop) == CFNumberGetTypeID()
        && CFNumberGetValue(prop, kCFNumberSInt32Type, value);
    if (prop) CFRelease(prop);
    return ok;
}

static int matches(io_registry_entry_t entry, CFStringRef key, const char *expected) {
    CFTypeRef prop = IORegistryEntryCreateCFProperty(entry, key, NULL, 0);
    CFStringRef text = CFStringCreateWithCString(NULL, expected, kCFStringEncodingUTF8);
    int ok = prop && text && CFEqual(prop, text);
    if (prop) CFRelease(prop);
    if (text) CFRelease(text);
    return ok;
}

int main(int argc, char **argv) {
    if (argc != 3 || strncmp(argv[1], "/dev/cu.usbmodem", 16) ||
        strncmp(argv[2], "/dev/tty.usbmodem", 17) || strcmp(argv[1] + 8, argv[2] + 9))
        return 2;
    CFMutableDictionaryRef query = IOServiceMatching(kIOSerialBSDServiceValue);
    CFStringRef path = CFStringCreateWithCString(NULL, argv[1], kCFStringEncodingUTF8);
    if (!query || !path) return 2;
    const void *keys[] = { CFSTR(kIOCalloutDeviceKey) };
    const void *values[] = { path };
    CFDictionaryRef properties = CFDictionaryCreate(NULL, keys, values, 1,
            &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
    CFDictionarySetValue(query, CFSTR(kIOPropertyMatchKey), properties);
    CFRelease(properties);
    CFRelease(path);

    io_iterator_t iter;
    if (IOServiceGetMatchingServices(kIOMainPortDefault, query, &iter) != KERN_SUCCESS)
        return 1;
    io_service_t node = IOIteratorNext(iter);
    io_service_t extra = IOIteratorNext(iter);
    if (!node || extra || !IOIteratorIsValid(iter)) return 1;
    IOObjectRelease(iter);
    uint64_t entry_id;
    if (IORegistryEntryGetRegistryEntryID(node, &entry_id) != KERN_SUCCESS ||
        !matches(node, CFSTR(kIOCalloutDeviceKey), argv[1]) ||
        !matches(node, CFSTR(kIODialinDeviceKey), argv[2])) return 1;
    while (!IOObjectConformsTo(node, "IOUSBHostDevice")) {
        io_registry_entry_t parent;
        if (IORegistryEntryGetParentEntry(node, kIOServicePlane, &parent) != KERN_SUCCESS)
            return 1;
        IOObjectRelease(node);
        node = parent;
    }
    uint32_t vid, pid, location;
    if (!number(node, CFSTR("idVendor"), &vid) || !number(node, CFSTR("idProduct"), &pid) ||
        !number(node, CFSTR("locationID"), &location)) return 1;
    int esp_sideband = matches(node, CFSTR("USB Product Name"), "ESP-Sideband XIAO Sense");
    IOObjectRelease(node);
    printf("%04" PRIx32 " %04" PRIx32 " 0x%08" PRIx32 " %" PRIu64 " %d\n",
            vid, pid, location, entry_id, esp_sideband);
    return 0;
}
