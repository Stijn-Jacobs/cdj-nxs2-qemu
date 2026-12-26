/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "../cdj2000/sh7763.h"
#include "exec/icount.h"
#include "qemu/timer.h"
#include "display_m16c.h"
/*
 * Pioneer CDJ-900 MAIN board (Renesas SH7764, R5S77641) -- bring-up.
 *
 * Its MAIN (update v4.32) is the CDJ-2000's (v4.33) rebuilt for this deck:
 * the same flash layout, entry, memory map and peripheral addresses, and the
 * same two C6727 images byte for byte at 0x04001000. So the board is the
 * CDJ-2000's; what differs is where the linker put the firmware's globals.
 * The GUI processor is an M16C/63, not the CDJ-2000's BF531 (display_m16c.c):
 * it shares SCIF2 with the panel, and MAIN does not start unless
 * CDJ_M16C_GUI names its flash image.
 */

/* MAIN's exchange routine (0x04247F44) addresses device 0 by clearing bits 4
 * and 2 of the latch register at +0x48 (and the display driver at 0x0424A976
 * clears bit 2 the same way), and device 1, the panel, by setting bit 4; each
 * deselects by setting its own chip-select bit again. */
#define LATCH_LINK  0x48
#define LINK_PANEL  (1u << 4)
#define LINK_GUI_CS (1u << 2)

static bool cdj900_gui_selected(void)
{
    return !(cdj2000_latch_get(LATCH_LINK) & (LINK_PANEL | LINK_GUI_CS));
}

/* The chip reads the same wire on its P6 bit 4: high while MAIN has not
 * selected it, which is when its link restart (0x0CDFD0 in the GUI image)
 * re-arms the receive and transmit DMA for the next frame. */
bool cdj900_gui_link_idle(void)
{
    return cdj2000_latch_get(LATCH_LINK) & LINK_GUI_CS;
}

/* MAIN's answer handler (0x0421543x) reads the chip's answer-valid output as
 * bit 3 of the same latch register. */
#define LINK_GUI_ANSWER (1u << 3)

static void cdj900_latch_watch(unsigned off)
{
    if (off == LATCH_LINK) {
        cdj900_gui_link_end();
        cdj900_gui_sync();
    }
}

static const Cdj2000Display cdj900_display = {
    .init = cdj900_gui_init,
    .link_selected = cdj900_gui_selected,
    .link_byte = cdj900_gui_link_byte,
};

/*
 * The display chip runs on the virtual clock, and MAIN's link timeouts count
 * its kernel ticks there too. With the host's clock as the virtual clock, a
 * MAIN that falls behind (a busy or slow host) clocks its link frames 20-40 ms
 * apart instead of about 2.5 ms, the chip never sends its first requests, and
 * the deck shows WAIT for good after the USB key.
 *
 * Under -icount sleep=off (MODEL_MAIN_ICOUNT) the virtual clock is MAIN's
 * instruction count, so every clock on the board slows with MAIN. The DMA-end
 * interrupts must follow it as well: raised from a bottom half they come at
 * host time, and a slowed MAIN still hung on WAIT with them. This timer then
 * holds the virtual clock to the host's, so a host that keeps up runs the
 * deck, and its sound, in real time. It only ever waits: time MAIN falls
 * behind beyond PACE_MAXLAG_NS is forgiven, not raced back.
 *
 * It waits with the BQL held, a period at most, like the DSP's slack timer:
 * stopping the machine waits for the running timers holding the BQL.
 */
#define PACE_NS         (1 * SCALE_MS)
#define PACE_MAXLAG_NS  (250 * SCALE_MS)

static QEMUTimer *pace_timer;
static int64_t pace_base;

static void cdj900_pace(void *opaque)
{
    int64_t virt = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    int64_t ahead = virt - (qemu_clock_get_ns(QEMU_CLOCK_REALTIME) - pace_base);

    /* Armed first: with the guest running, MAIN goes on while this waits. */
    timer_mod(pace_timer, virt + PACE_NS);
    if (ahead < -PACE_MAXLAG_NS) {
        pace_base += -PACE_MAXLAG_NS - ahead;
    } else if (ahead > 0) {
        g_usleep(MIN(ahead, PACE_NS) / SCALE_US);
    }
}

static void cdj900_clock_init(void)
{
    if (!icount_enabled()) {
        return;
    }
    cdj_dmac_dei_clocked();
    pace_base = qemu_clock_get_ns(QEMU_CLOCK_REALTIME) -
                qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    pace_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, cdj900_pace, NULL);
    timer_mod(pace_timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + PACE_NS);
}

/* The CDJ-2000's board with its flash sector tables at 0x040697AC and
 * 0x040698C8 (the same 71 sectors); only the SR seed slot moved,
 * and the launcher finds that. Its clock mode is the CDJ-2000's for the same
 * reason: MAIN picks the tick from FRQCR at 0x0426346A and gives TMU4 and
 * TMU5 the same fixed counts at 0x042A269C. */
static CdjBoardDesc cdj900_board;

static void cdj900_init(MachineState *machine)
{
    cdj900_board = cdj2000_board;
    cdj900_board.name = "cdj900";
    cdj2000_latch_watch(cdj900_latch_watch);
    cdj2000_latch_answer_pin(cdj900_gui_answer_valid, LINK_GUI_ANSWER);
    sh7763_board_init(machine, &cdj900_board,
                      cdj_c6727_init,
                      &cdj900_display, false);
    cdj900_clock_init();
}

static void cdj900_machine_init(MachineClass *mc)
{
    mc->desc = "Pioneer CDJ-900 (Renesas SH7764), bring-up";
    mc->init = cdj900_init;
    mc->default_cpu_type = TYPE_SH7785_CPU;
    mc->default_ram_size = 64 * MiB;
}

DEFINE_MACHINE("cdj900", cdj900_machine_init)
