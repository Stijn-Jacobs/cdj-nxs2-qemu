/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "cdj_common.h"
#include "exec/gdbstub.h"
#include "gdbstub/helpers.h"
/*
 * Registers for TCG plugins. QEMU's SH-4 target has no GDB core description,
 * so qemu_plugin_get_registers() is empty and a plugin cannot read any
 * register. This feature names r0-r15 and pr for them, read-only:
 * scripts/cache/sh_cache.c needs Rn of the cache instructions. Without a core
 * XML the GDB stub advertises no features, so GDB clients see no change.
 *
 * By FruityLemonade, first for the CDJ-850's board.
 */
static GDBFeature cdj_plugin_regs;

static int cdj_plugin_reg_get(CPUState *cs, GByteArray *buf, int n)
{
    CPUSH4State *env = cpu_env(cs);

    if (n < 16) {
        /* R0-R7 have two banks; gregs[] holds both. */
        bool bank1 = n < 8 && (env->sr & (1u << SR_MD)) && (env->sr & (1u << SR_RB));

        return gdb_get_reg32(buf, env->gregs[bank1 ? n + 16 : n]);
    }
    return gdb_get_reg32(buf, env->pr);
}

static int cdj_plugin_reg_set(CPUState *cs, uint8_t *buf, int n)
{
    return 0;
}

void cdj_plugin_regs_init(SuperHCPU *cpu)
{
    /* The builder keeps these pointers: static storage. */
    static const char *const names[] = {
        "r0", "r1", "r2", "r3", "r4", "r5", "r6", "r7", "r8", "r9", "r10",
        "r11", "r12", "r13", "r14", "r15", "pr",
    };
    GDBFeatureBuilder b;

    gdb_feature_builder_init(&b, &cdj_plugin_regs, "org.qemu.cdj.regs",
                             "cdj-regs.xml", CPU(cpu)->gdb_num_regs);
    for (int n = 0; n < ARRAY_SIZE(names); n++) {
        gdb_feature_builder_append_reg(&b, names[n], 32, n, "uint32", NULL);
    }
    gdb_feature_builder_end(&b);
    gdb_register_coprocessor(CPU(cpu), cdj_plugin_reg_get, cdj_plugin_reg_set,
                             &cdj_plugin_regs);
}
