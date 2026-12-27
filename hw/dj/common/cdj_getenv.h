/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef CDJ_GETENV_H
#define CDJ_GETENV_H
#include "qemu/notify.h"

const char *cdj_getenv(const char *name);
bool cdj_report_enabled(void);
void cdj_add_exit_report(Notifier *n);
void cdj_thread_prefer_fast_core(void);

/* Route getenv() through the CDJ_ENVCACHE cache in cdj_env.c. */
#define getenv(name) cdj_getenv(name)

#endif
