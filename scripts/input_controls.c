/* Read OP-1 audio class descriptors and Core Audio control availability only.
   No libusb_open, stream, claimed interface, SetPropertyData or output. */
#include <CoreAudio/CoreAudio.h>
#include <CoreFoundation/CoreFoundation.h>
#include <libusb.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>

static int inspect_usb(void) {
    libusb_context *ctx = NULL;
    libusb_device **list = NULL;
    if (libusb_init(&ctx))
        return 1;
    ssize_t count = libusb_get_device_list(ctx, &list);
    if (count < 0) {
        libusb_exit(ctx);
        return 2;
    }
    int matched = 0, errors = 0, controls = 0;
    for (ssize_t i = 0; i < count; i++) {
        struct libusb_device_descriptor dev;
        if (libusb_get_device_descriptor(list[i], &dev) || dev.idVendor != 0x2367 ||
            dev.idProduct != 4)
            continue;
        matched++;
        for (int j = 0; j < dev.bNumConfigurations; j++) {
            struct libusb_config_descriptor *cfg = NULL;
            if (libusb_get_config_descriptor(list[i], j, &cfg)) {
                errors++;
                continue;
            }
            for (int k = 0; k < cfg->bNumInterfaces; k++) {
                const struct libusb_interface *iface = cfg->interface + k;
                for (int a = 0; a < iface->num_altsetting; a++) {
                    const struct libusb_interface_descriptor *d = iface->altsetting + a;
                    if (d->bInterfaceClass != 1 || d->bInterfaceSubClass != 1)
                        continue;
                    controls++;
                    int found = 0;
                    for (int off = 0; off < d->extra_length;) {
                        const unsigned char *f = d->extra + off;
                        if (d->extra_length - off < 3 || f[0] < 3 || f[0] > d->extra_length - off) {
                            errors++;
                            break;
                        }
                        if (f[1] == 0x24) {
                            printf("{\"config\":%d,\"interface\":%d,\"protocol\":%d,\"subtype\":%u,"
                                   "\"descriptor\":\"",
                                   cfg->bConfigurationValue, d->bInterfaceNumber,
                                   d->bInterfaceProtocol, f[2]);
                            for (int b = 0; b < f[0]; b++)
                                printf("%02x", f[b]);
                            puts("\"}");
                            found++;
                        }
                        off += f[0];
                    }
                    if (!found)
                        errors++;
                }
            }
            libusb_free_config_descriptor(cfg);
        }
    }
    libusb_free_device_list(list, 1);
    libusb_exit(ctx);
    return matched == 1 && controls > 0 && !errors ? 0 : 3;
}

static UInt32 count_at(AudioObjectID device, AudioObjectPropertySelector selector,
                       AudioObjectPropertyScope scope, UInt32 elem) {
    AudioObjectPropertyAddress a = {selector, scope, elem};
    UInt32 n = 0;
    if (!AudioObjectHasProperty(device, &a))
        return 0;
    if (AudioObjectGetPropertyDataSize(device, &a, 0, NULL, &n))
        exit(6);
    if (n % sizeof(UInt32))
        exit(7);
    return n / sizeof(UInt32);
}
static UInt32 number_of(AudioObjectID device, AudioObjectPropertySelector selector,
                        AudioObjectPropertyScope scope) {
    return count_at(device, selector, scope, kAudioObjectPropertyElementMain);
}
static UInt32 property(AudioObjectID obj, AudioObjectPropertySelector sel) {
    AudioObjectPropertyAddress a = {sel, kAudioObjectPropertyScopeGlobal,
                                    kAudioObjectPropertyElementMain};
    UInt32 value = 0, n = sizeof(value);
    if (AudioObjectGetPropertyData(obj, &a, 0, NULL, &n, &value) || n != sizeof(value))
        exit(8);
    return value;
}
static void describe_controls(AudioObjectID id) {
    UInt32 count = number_of(id, kAudioObjectPropertyControlList, kAudioObjectPropertyScopeGlobal);
    printf("{\"controls\":%u}\n", count);
    if (!count)
        return;
    AudioObjectID list[128];
    if (count > 128)
        exit(9);
    UInt32 n = count * sizeof(AudioObjectID);
    AudioObjectPropertyAddress a = {kAudioObjectPropertyControlList,
                                    kAudioObjectPropertyScopeGlobal,
                                    kAudioObjectPropertyElementMain};
    if (AudioObjectGetPropertyData(id, &a, 0, NULL, &n, list) || n != count * sizeof(AudioObjectID))
        exit(10);
    for (UInt32 c = 0; c < count; c++) {
        printf("{\"control_class_hex\":\"%08x\",\"base_class_hex\":\"%08x\",\"scope_hex\":\"%08x\","
               "\"element\":%u}\n",
               property(list[c], kAudioObjectPropertyClass),
               property(list[c], kAudioObjectPropertyBaseClass),
               property(list[c], kAudioControlPropertyScope),
               property(list[c], kAudioControlPropertyElement));
    }
}
static int inspect_audio(void) {
    AudioObjectPropertyAddress a = {kAudioHardwarePropertyDevices, kAudioObjectPropertyScopeGlobal,
                                    kAudioObjectPropertyElementMain};
    AudioObjectID devices[256];
    UInt32 len = sizeof(devices);
    if (AudioObjectGetPropertyData(kAudioObjectSystemObject, &a, 0, NULL, &len, devices))
        return 4;
    int matched = 0;
    for (unsigned j = 0; j < len / sizeof(AudioObjectID); j++) {
        a.mSelector = kAudioObjectPropertyName;
        CFStringRef s = NULL;
        UInt32 n = sizeof(s);
        if (AudioObjectGetPropertyData(devices[j], &a, 0, NULL, &n, &s) || !s)
            continue;
        int target = CFEqual(s, CFSTR("OP-1")) || CFEqual(s, CFSTR("OP-1 USB Audio")) ||
                     CFEqual(s, CFSTR("Teenage Engineering OP-1"));
        CFRelease(s);
        if (!target)
            continue;
        matched++;
        describe_controls(devices[j]);
        AudioObjectPropertyScope scopes[] = {kAudioObjectPropertyScopeInput,
                                             kAudioObjectPropertyScopeOutput,
                                             kAudioObjectPropertyScopeGlobal};
        for (int t = 0; t < 3; t++) {
            UInt32 scope = scopes[t];
            AudioObjectID device = devices[j];
            unsigned channel_controls = 0;
            for (unsigned ch = 1; ch <= (t == 0 ? 6u : t == 1 ? 2u : 0u); ch++) {
                channel_controls += count_at(device, kAudioDevicePropertyDataSources, scope, ch);
                channel_controls += count_at(device, kAudioDevicePropertyDataSource, scope, ch);
                channel_controls += count_at(device, kAudioDevicePropertyPlayThru, scope, ch);
            }
            printf("{\"scope\":\"%s\",\"sources\":%u,\"current_source_property\":%u,\"playthrough_"
                   "property\":%u,\"stream_count\":%u,\"channel_controls\":%u}\n",
                   t == 0   ? "input"
                   : t == 1 ? "output"
                            : "global",
                   number_of(device, kAudioDevicePropertyDataSources, scope),
                   number_of(device, kAudioDevicePropertyDataSource, scope),
                   number_of(device, kAudioDevicePropertyPlayThru, scope),
                   number_of(device, kAudioDevicePropertyStreams, scope), channel_controls);
        }
    }
    return matched == 1 ? 0 : 5;
}
int main(void) {
    int rc = inspect_usb();
    if (rc)
        return rc;
    return inspect_audio();
}
