/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Decoder cross-check: every row of a text file with one instruction per line,
 * "hexbytes<TAB>text", against k0r_disas at address 0, by length and text.
 *
 *   format_check rows.txt
 *
 * Meant for the whole format list of the instruction manual (table 5-6) with
 * its operand names filled in, and for a listing from another disassembler.
 */
#include "k0r.h"
#include <string.h>

int main(int argc, char **argv)
{
    char line[256];
    unsigned total = 0, bad = 0;
    FILE *f;

    if (argc < 2 || !(f = fopen(argv[1], "r"))) {
        fprintf(stderr, "usage: %s rows.txt\n", argv[0]);
        return 2;
    }
    while (fgets(line, sizeof(line), f)) {
        uint8_t bytes[K0R_MAX_INSN] = { 0 };
        char text[96] = "", *want = strchr(line, '\t');
        unsigned n = 0, len, b;

        if (!want) {
            continue;
        }
        *want++ = '\0';
        want[strcspn(want, "\n")] = '\0';
        while (n < K0R_MAX_INSN && sscanf(line + 2 * n, "%2x", &b) == 1) {
            bytes[n++] = b;
        }
        len = k0r_disas(bytes, 0, text, sizeof(text), NULL, NULL);
        total++;
        if (len != n || strcmp(text, want)) {
            printf("%s: %u \"%s\", want %u \"%s\"\n", line, len, text, n, want);
            bad++;
        }
    }
    printf("%u rows, %u differ\n", total, bad);
    return bad != 0;
}
