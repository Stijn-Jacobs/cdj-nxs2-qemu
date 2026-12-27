/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * What the browser page reads from the CDJ-850 and CDJ-350 beyond
 * common/cdj_web.c: the DSP's progress, under the name the NXS2 page reads.
 */
#include "qemu/osdep.h"
#include "dsp56300.h"
#include <emscripten.h>

/* DSP instructions run so far: the ESAI slots served, each worth the
 * instruction budget of one slot. */
EMSCRIPTEN_KEEPALIVE double cdj_wasm_dsp_cycles(void)
{
    return dsp56300_instructions();
}

/* 1 once the DSP runs its program. */
EMSCRIPTEN_KEEPALIVE int cdj_wasm_dsp_booted(void)
{
    return dsp56300_running();
}
