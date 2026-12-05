/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * mem: /dev/mem for a player that maps its SoC's registers. The virtual
 * machine has other devices at those addresses, so each mapping is fresh
 * zeroed memory instead: what the player writes there goes nowhere and its
 * reads see zero.
 */
#include <sys/mman.h>

#include "../standin.h"

static void *mem_mmap(StandinDev *d, void *addr, size_t len, int prot)
{
    standin_log("standin %s mapped as %zu zero bytes\n", d->row->path, len);
    return mmap(addr, len, prot, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
}

const StandinKind standin_mem = {
    .kind = "mem",
    .mmap = mem_mmap,
};
