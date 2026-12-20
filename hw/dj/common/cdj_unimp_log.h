/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Logs the first accesses to registers a device does not model, then goes
 * quiet: a firmware that polls one would otherwise fill the log.
 */
#ifndef CDJ_UNIMP_LOG_H
#define CDJ_UNIMP_LOG_H

#include "qemu/osdep.h"
#include "qemu/log.h"
#include "exec/hwaddr.h"

static inline void cdj_log_unimp(const char *dev, uint32_t *count, uint32_t cap,
                                 bool is_write, hwaddr off, uint64_t val,
                                 unsigned size)
{
    if (*count >= cap) {
        return;
    }
    (*count)++;
    if (is_write) {
        qemu_log_mask(LOG_UNIMP, "%s: unimplemented write +0x%04" HWADDR_PRIx
                      " size=%u val=0x%" PRIx64 "\n", dev, off, size, val);
    } else {
        qemu_log_mask(LOG_UNIMP, "%s: unimplemented read  +0x%04" HWADDR_PRIx
                      " size=%u\n", dev, off, size);
    }
}

#endif
