/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * i2creg: a chip on an i2c-dev bus read as a register file. A one-byte write
 * sets the register pointer; a read returns the registers from there, zero
 * past the last, and moves the pointer on. Choosing the chip's address
 * (I2C_SLAVE, I2C_SLAVE_FORCE) is taken.
 *
 * wait_ms holds the first read of each open that long. The XDJ-RX's player
 * starts the thread that reads its authentication chip before it publishes
 * the object that thread's first report is stored in (a race the unit's CPU
 * never loses): an emulated CPU that stalls the publishing thread for longer
 * than the chip's reset and reads take crashes the player. A stop-gap for
 * the emulated CPU's stalls.
 *
 * Row args: regs=<hex bytes from register 0> [wait_ms=<ms>]
 */
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#include "../standin.h"

#define I2C_SLAVE 0x0703
#define I2C_SLAVE_FORCE 0x0706

static void i2creg_open(StandinDev *d)
{
    char regs[2 * STANDIN_FRAME_MAX + 1] = "";

    standin_arg(d->row, "regs", regs, sizeof(regs));
    while (d->nregs < STANDIN_FRAME_MAX && regs[2 * d->nregs] && regs[2 * d->nregs + 1]) {
        sscanf(regs + 2 * d->nregs, "%2hhx", &d->regs[d->nregs]);
        d->nregs++;
    }
    d->read_wait_us = standin_arg_ul(d->row, "wait_ms", 0) * 1000;
}

static int i2creg_ioctl(StandinDev *d, unsigned long req, void *arg)
{
    (void)d;
    (void)arg;
    return req == I2C_SLAVE || req == I2C_SLAVE_FORCE ? 0 : -1;
}

static ssize_t i2creg_read(StandinDev *d, int fd, void *buf, size_t n)
{
    (void)fd;
    if (d->read_wait_us) {
        usleep(d->read_wait_us);
        d->read_wait_us = 0;
    }
    for (size_t i = 0; i < n; i++, d->reg++) {
        ((uint8_t *)buf)[i] = d->reg < d->nregs ? d->regs[d->reg] : 0;
    }
    return n;
}

static ssize_t i2creg_write(StandinDev *d, const void *buf, size_t n)
{
    if (n) {
        d->reg = *(const uint8_t *)buf;
    }
    return n;
}

const StandinKind standin_i2creg = {
    .kind = "i2creg",
    .open = i2creg_open,
    .ioctl = i2creg_ioctl,
    .read = i2creg_read,
    .write = i2creg_write,
};
