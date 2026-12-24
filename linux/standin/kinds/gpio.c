/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * gpio: a GPIO device read in polls. A seek picks the pin; a read
 * returns zeros except its first byte, byte0=<value>, or 0 while a key on that
 * pin is held (the keys pull their pin low). A write's first byte is the
 * pin's output level, kept for the lamps on GPIO pins (framelink's
 * lamps= g<pin>). Settings written by ioctl (a pin's direction, its edge) are
 * taken and dropped.
 *
 * A key's change makes every device open on its pin poll readable until the
 * player reads it, as the driver's edge interrupt does. A release that comes
 * before the player has read the press waits for that read, or the press
 * would be lost.
 *
 * Row args: byte0=<value>
 */
#include <pthread.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

#include "../standin.h"

#define GPIO_PINS 256

static pthread_mutex_t key_lock = PTHREAD_MUTEX_INITIALIZER;
static struct {
    uint8_t down, unseen, release_waits, output;
} pins[GPIO_PINS];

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

/* An edge on the pin: one byte for each device open on it to poll on. */
static void edge(unsigned pin)
{
    for (int fd = 0; fd < STANDIN_MAX_FD; fd++) {
        StandinDev *d = standin_devs[fd];

        if (d && d->kind == &standin_gpio && d->pin == (off_t)pin) {
            send(d->peer, "", 1, MSG_DONTWAIT);
        }
    }
}

void standin_gpio_key(unsigned pin, int down)
{
    if (pin >= GPIO_PINS) {
        return;
    }
    pthread_mutex_lock(&key_lock);
    if (down) {
        pins[pin].down = pins[pin].unseen = 1;
        pins[pin].release_waits = 0;
        edge(pin);
    } else if (pins[pin].unseen) {
        pins[pin].release_waits = 1;
    } else if (pins[pin].down) {
        pins[pin].down = 0;
        edge(pin);
    }
    pthread_mutex_unlock(&key_lock);
    standin_log("standin gpio %u %s\n", pin, down ? "down" : "up");
}

void standin_gpio_release_all(void)
{
    for (unsigned pin = 0; pin < GPIO_PINS; pin++) {
        if (pins[pin].down) {
            standin_gpio_key(pin, 0);
        }
    }
}

static ssize_t gpio_read(StandinDev *d, int fd, void *buf, size_t n)
{
    char edges[16];
    uint8_t value = d->byte0;

    usleep(1000);
    while (recv(fd, edges, sizeof(edges), MSG_DONTWAIT) > 0) {
    }
    if (d->pin >= 0 && d->pin < GPIO_PINS) {
        pthread_mutex_lock(&key_lock);
        if (pins[d->pin].down) {
            value = 0;
        }
        pins[d->pin].unseen = 0;
        if (pins[d->pin].release_waits) {
            pins[d->pin].release_waits = pins[d->pin].down = 0;
            edge(d->pin);
        }
        pthread_mutex_unlock(&key_lock);
    }
    memset(buf, 0, n);
    if (n) {
        ((uint8_t *)buf)[0] = value;
    }
    return n;
}

static ssize_t gpio_write(StandinDev *d, const void *buf, size_t n)
{
    if (n && d->pin >= 0 && d->pin < GPIO_PINS) {
        pins[d->pin].output = *(const uint8_t *)buf != 0;
    }
    return n;
}

int standin_gpio_output(unsigned pin)
{
    return pin < GPIO_PINS ? pins[pin].output : 0;
}

const StandinKind standin_gpio = {
    .kind = "gpio",
    .open = gpio_open,
    .ioctl = gpio_ioctl,
    .read = gpio_read,
    .write = gpio_write,
};
