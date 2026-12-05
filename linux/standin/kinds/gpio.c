/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * gpio: a GPIO input device read in polls. A read returns zeros except its
 * first byte, byte0=<value>; writes are taken and dropped.
 */
#include <string.h>
#include <unistd.h>

#include "../standin.h"

static void gpio_open(StandinDev *d)
{
    d->byte0 = standin_arg_ul(d->row, "byte0", 0);
}

static ssize_t gpio_read(StandinDev *d, int fd, void *buf, size_t n)
{
    (void)fd;
    usleep(1000);
    memset(buf, 0, n);
    if (n) {
        ((uint8_t *)buf)[0] = d->byte0;
    }
    return n;
}

const StandinKind standin_gpio = {
    .kind = "gpio",
    .open = gpio_open,
    .read = gpio_read,
};
