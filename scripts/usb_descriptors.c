/* Optional read-only check. This deliberately never opens a device or claims an interface. */
#include <libusb-1.0/libusb.h>
#include <stdio.h>
int main(void) {
    libusb_context *ctx;
    libusb_device **list;
    if (libusb_init(&ctx)) return 1;
    ssize_t count = libusb_get_device_list(ctx, &list);
    if (count < 0) { libusb_exit(ctx); return 2; }
    int found = 0;
    for (ssize_t i = 0; i < count; i++) {
        struct libusb_device_descriptor d;
        if (libusb_get_device_descriptor(list[i], &d) || d.idVendor != 0x2367 || d.idProduct != 4)
            continue;
        found++;
        printf("USB %04x:%04x revision %04x configurations %u\n",
               d.idVendor, d.idProduct, d.bcdDevice, d.bNumConfigurations);
        for (int j = 0; j < d.bNumConfigurations; j++) {
            struct libusb_config_descriptor *cfg;
            int ret = libusb_get_config_descriptor(list[i], j, &cfg);
            if (ret) { printf("configuration index %d: %s\n", j, libusb_error_name(ret)); continue; }
            for (int k = 0; k < cfg->bNumInterfaces; k++) {
                const struct libusb_interface *iface = &cfg->interface[k];
                for (int a = 0; a < iface->num_altsetting; a++) {
                    const struct libusb_interface_descriptor *s = &iface->altsetting[a];
                    printf("config=%u interface=%u alt=%u class=%02x subclass=%02x protocol=%02x",
                           cfg->bConfigurationValue, s->bInterfaceNumber, s->bAlternateSetting,
                           s->bInterfaceClass, s->bInterfaceSubClass, s->bInterfaceProtocol);
                    for (int e = 0; e < s->bNumEndpoints; e++) {
                        const struct libusb_endpoint_descriptor *ep = &s->endpoint[e];
                        printf(" endpoint=%02x/%u", ep->bEndpointAddress, ep->wMaxPacketSize);
                    }
                    puts("");
                }
            }
            libusb_free_config_descriptor(cfg);
        }
    }
    libusb_free_device_list(list, 1);
    libusb_exit(ctx);
    return found == 1 ? 0 : 3;
}
