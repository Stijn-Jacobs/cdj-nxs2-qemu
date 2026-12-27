# SPDX-License-Identifier: GPL-2.0-or-later
"""The SH7269's A/D converter (hw/dj/sh7269/sh7269_adc.c), compiled on its own:
how long a scan takes. The DJM-750MK2's handler starts the next scan, so a scan
that is over too soon keeps its CPU in that handler."""

from test_sh7269_ssif import build_and_run, source, without_vmstate

STUBS = r"""
typedef struct Chardev Chardev;
typedef struct { int unused; } CharFrontend;
static int error_fatal;
#define g_autofree
#define g_strdup_printf(...) NULL
#define vmstate_register_any(...) ((void)0)
#define qemu_chr_find(id) ((Chardev *)NULL)
#define qemu_chr_fe_init(...) ((void)0)
#define qemu_chr_fe_set_handlers(...) ((void)0)
#ifndef lduw_le_p
#define lduw_le_p(p) ((p)[0] | (p)[1] << 8)
#endif
typedef struct Sh7269Adc Sh7269Adc;
#define SH7269_P0_HZ 33333333
static void sh7269_irq_ack(unsigned v) { raised[v] = 0; }
static bool timer_pending(QEMUTimer *t) { return t->at >= 0; }
static void timer_mod(QEMUTimer *t, int64_t at) { t->at = at; }
"""

CHECKS = r"""
int main(void)
{
    static MemoryRegion sys;
    Sh7269Adc *s = sh7269_adc_init(&sys);

    /* the DJM-750MK2's: 308 cycles, multi mode, AN0 to AN4 */
    adc_write(s, 0x20, 0x60AC, 2);
    assert(timer_pending(s->done));
    assert(s->done->at >= 5 * 4000 && s->done->at < 5 * 5000);
    adc_done(s);
    assert(adc_read(s, 0x20, 2) == 0xC0AC && raised[223] == 1);

    assert(adc_scan_ns(0x0004) == adc_scan_ns(0x0000));        /* single mode: AN4 alone */
    assert(adc_scan_ns(0x0025) / adc_scan_ns(0x0005) == 2);    /* AN4 and AN5 */
    assert(adc_scan_ns(0x003F) / adc_scan_ns(0x0000) == 8);
    return 0;
}
"""


def test_a_scan_takes_the_time_of_its_channels(tmp_path):
    build_and_run(tmp_path, "adc", STUBS, without_vmstate(source("sh7269", "sh7269_adc.c")), CHECKS)
