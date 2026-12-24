/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The stand-in's patch kind on the host, for tests/launcher/test_launcher_mods.py:
 *
 *   standin_patch <word before> <word at> <row args...>
 *
 * puts the two words on a page of their own, runs one patch row with at= the
 * second word and the args given, and prints the word at the site after it,
 * and those a run of new= words wrote behind it.
 */
#include <stdarg.h>
#include <stdio.h>

#include "../../linux/standin/kinds/patch.c"

StandinRow standin_rows[STANDIN_MAX_ROWS];
int standin_nrows;

void standin_log(const char *fmt, ...)
{
    va_list ap;

    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
}

int standin_arg(const StandinRow *row, const char *key, char *buf, size_t len)
{
    size_t klen = strlen(key);

    for (const char *p = row->args; *p; ) {
        size_t n = strcspn(p, " ");

        if (n > klen && !strncmp(p, key, klen) && p[klen] == '=') {
            snprintf(buf, len, "%.*s", (int)(n - klen - 1), p + klen + 1);
            return 1;
        }
        p += n;
        p += strspn(p, " ");
    }
    return 0;
}

unsigned long standin_arg_ul(const StandinRow *row, const char *key, unsigned long dflt)
{
    char v[32];

    return standin_arg(row, key, v, sizeof(v)) ? strtoul(v, NULL, 0) : dflt;
}

int main(int argc, char **argv)
{
    uint32_t *page = mmap(NULL, sysconf(_SC_PAGESIZE), PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    StandinRow *row = &standin_rows[standin_nrows++];
    int n;

    if (argc < 3 || page == MAP_FAILED) {
        return 2;
    }
    page[0] = strtoul(argv[1], NULL, 0);
    page[1] = strtoul(argv[2], NULL, 0);
    snprintf(row->name, sizeof(row->name), "test");
    snprintf(row->kind, sizeof(row->kind), "patch");
    n = snprintf(row->args, sizeof(row->args), "at=%#lx", (unsigned long)&page[1]);
    for (int i = 3; i < argc; i++) {
        n += snprintf(row->args + n, sizeof(row->args) - n, " %s", argv[i]);
    }
    standin_patch_all();
    printf("%#x", page[1]);
    for (uint32_t *p = &page[2]; *p; p++) {
        printf(" %#x", *p);
    }
    printf("\n");
    return 0;
}
