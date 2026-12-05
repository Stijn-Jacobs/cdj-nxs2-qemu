/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * gpio: a GPIO input device read in polls. A read returns zeros except its
 * first byte, byte0=<value>; writes, and settings written by ioctl (a pin's
 * direction), are taken and dropped.
 */
#include <string.h>
#include <unistd.h>

#include "../standin.h"

static void gpio_open(StandinDev *d)
{
    d->byte0 = standin_arg_ul(d->row, "byte0", 0);
}

static int gpio_ioctl(StandinDev *d, unsigned long req, void *arg)
{
    (void)d;
    (void)arg;
    /* _IOC_WRITE only: the call passes a value in and reads nothing back. */
    return (req >> 30) == 1 ? 0 : -1;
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
    .ioctl = gpio_ioctl,
    .read = gpio_read,
};
