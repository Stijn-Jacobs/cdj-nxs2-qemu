/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "cdj_common.h"
#include "cdj_gui_keys.h"
#include "panel.h"
#include "../cdj850/sh7263.h"
/*
 * Pioneer CDJ-350: the CDJ-850's MAIN board (IC103 SH7263, IC301 DSP56371,
 * IC102 32 MB SDRAM, CDJ-350 service manual pp. 15/16/94) behind its own
 * panel CPU (panel.c). The flash is IC101 DYW1792; its ID and sector map are
 * unverified and taken from the CDJ-850's.
 */

static CdjBoardDesc cdj350_board;

/* CDJ-350 panel report bits (panel_buttons in panel.c). */
static const CdjGuiKey cdj350_gui_keys[] = {
    { Q_KEY_CODE_SPC,           0x11, 0x02, "PLAY/PAUSE",   true  },
    { Q_KEY_CODE_C,             0x11, 0x04, "CUE",          true  },
    { Q_KEY_CODE_Q,             0x11, 0x08, "LOOP IN",      true  },
    { Q_KEY_CODE_W,             0x11, 0x10, "LOOP OUT",     true  },
    { Q_KEY_CODE_E,             0x11, 0x20, "RELOOP/EXIT",  true  },
    { Q_KEY_CODE_1,             0x11, 0x40, "LOOP DIVIDE -", true  },
    { Q_KEY_CODE_2,             0x11, 0x80, "LOOP DIVIDE +", true  },
    { Q_KEY_CODE_B,             0x12, 0x01, "BPM LOCK",     true  },
    { Q_KEY_CODE_S,             0x11, 0x01, "USB STOP",     true  },
    { Q_KEY_CODE_M,             0x13, 0x01, "DISPLAY",      true  },
    { Q_KEY_CODE_COMMA,         0x13, 0x02, "TRACK -",      true  },
    { Q_KEY_CODE_DOT,           0x13, 0x04, "TRACK +",      true  },
    { Q_KEY_CODE_BRACKET_LEFT,  0x13, 0x08, "SEARCH -",     true  },
    { Q_KEY_CODE_BRACKET_RIGHT, 0x13, 0x10, "SEARCH +",     true  },
    { Q_KEY_CODE_X,             0x14, 0x01, "EJECT",        true  },
    { Q_KEY_CODE_J,             0x14, 0x02, "VINYL",        true  },
    { Q_KEY_CODE_K,             0x14, 0x04, "MASTER TEMPO", true  },
    { Q_KEY_CODE_P,             0x14, 0x08, "TEMPO",        true  },
    { Q_KEY_CODE_T,             0x15, 0x01, "TIME",         true  },
    { Q_KEY_CODE_ESC,           0x15, 0x02, "BACK",         true  },
    { Q_KEY_CODE_LEFT,          0x15, 0x02, "BACK",         true  },
    { Q_KEY_CODE_BACKSPACE,     0x15, 0x02, "BACK",         true  },
    { Q_KEY_CODE_A,             0x15, 0x04, "PLAYLIST",     true  },
    { Q_KEY_CODE_L,             0x16, 0x04, "COMPUTER",     true  },
    { Q_KEY_CODE_U,             0x16, 0x01, "USB",          true  },
    { Q_KEY_CODE_D,             0x16, 0x02, "DISC",         true  },
    { Q_KEY_CODE_RET,           0x0D, 0x01, "ROTARY PUSH",  true  },
    { Q_KEY_CODE_KP_ENTER,      0x0D, 0x01, "ROTARY PUSH",  true  },
    { Q_KEY_CODE_RIGHT,         0x0D, 0x01, "ROTARY PUSH",  true  },
};

static void cdj350_init(MachineState *machine)
{
    cdj350_board = cdj850_board;
    cdj350_board.name = "cdj350";
    cdj_sh7263_init(machine, &cdj350_board, &cdj350_panel,
                    cdj350_gui_keys, ARRAY_SIZE(cdj350_gui_keys));
}

static void cdj350_machine_init(MachineClass *mc)
{
    mc->desc = "Pioneer CDJ-350 (Renesas SH7263 / SH-2A), bring-up";
    mc->init = cdj350_init;
    mc->default_cpu_type = TYPE_SH2A_CPU;
    mc->default_ram_size = 32 * MiB;
}

DEFINE_MACHINE("cdj350", cdj350_machine_init)
