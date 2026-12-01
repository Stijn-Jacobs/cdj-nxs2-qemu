/* SPDX-License-Identifier: GPL-2.0-or-later */
/* The SH7263 MAIN board, for the machines that put their own panel CPU on it. */
#ifndef CDJ850_SH7263_H
#define CDJ850_SH7263_H
#include "cdj_common.h"
#include "cdj_gui_keys.h"
#include "xc/panel_peer.h"

extern const CdjBoardDesc cdj850_board;

void cdj_sh7263_init(MachineState *machine, const CdjBoardDesc *desc,
                     const CdjPanelDesc *panel,
                     const CdjGuiKey *keys, unsigned n_keys);
#endif
