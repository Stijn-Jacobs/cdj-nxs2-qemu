/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "c66x_ais.h"

#include <string.h>

enum {
    OP_SECTION_LOAD  = 0x58535901,
    OP_REQUEST_CRC   = 0x58535902,
    OP_ENABLE_CRC    = 0x58535903,
    OP_DISABLE_CRC   = 0x58535904,
    OP_JUMP          = 0x58535905,
    OP_JUMP_CLOSE    = 0x58535906,
    OP_SET           = 0x58535907,
    OP_SECTION_FILL  = 0x5853590A,
    OP_FUNCTION_EXEC = 0x5853590D,
};

static uint32_t rd32(const uint8_t *p)
{
    return p[0] | (p[1] << 8) | (p[2] << 16) | ((uint32_t)p[3] << 24);
}

long c66x_ais_find(const uint8_t *buf, size_t len)
{
    for (size_t p = 0; p + 4 <= len; p += 4)
        if (rd32(buf + p) == C66X_AIS_MAGIC)
            return p;
    return -1;
}

int c66x_ais_parse(c66x_ais *ais, const uint8_t *buf, size_t len)
{
    size_t p = 4;

    memset(ais, 0, sizeof(*ais));
    if (len < 4 || rd32(buf) != C66X_AIS_MAGIC)
        return -1;
    while (p + 4 <= len && ais->ncmds < 64) {
        uint32_t op = rd32(buf + p);
        c66x_ais_cmd *c = &ais->cmds[ais->ncmds];
        size_t left;

        p += 4;
        left = len - p;
        switch (op) {
        case OP_ENABLE_CRC:
        case OP_DISABLE_CRC:
            continue;
        case OP_REQUEST_CRC:
            if (left < 8)
                return -1;
            ais->crc_requests++;
            p += 8;
            continue;
        case OP_JUMP:
        case OP_JUMP_CLOSE:
            if (left < 4)
                return -1;
            ais->entry = rd32(buf + p);
            return 0;
        case OP_SECTION_LOAD:
            if (left < 8)
                return -1;
            c->kind = C66X_AIS_LOAD;
            c->addr = rd32(buf + p);
            c->size = rd32(buf + p + 4);
            if (c->size > left - 8)
                return -1;
            c->data = buf + p + 8;
            p += 8 + ((c->size + 3) & ~(size_t)3);
            break;
        case OP_SECTION_FILL:
            if (left < 16)
                return -1;
            c->kind = C66X_AIS_FILL;
            c->addr = rd32(buf + p);
            c->size = rd32(buf + p + 4);
            c->arg[0] = rd32(buf + p + 8);
            c->arg[1] = rd32(buf + p + 12);
            c->nargs = 2;
            p += 16;
            break;
        case OP_SET:
            if (left < 16)
                return -1;
            c->kind = C66X_AIS_SET;
            c->arg[0] = rd32(buf + p);
            c->addr = rd32(buf + p + 4);
            c->arg[1] = rd32(buf + p + 8);
            c->arg[2] = rd32(buf + p + 12);
            c->nargs = 3;
            p += 16;
            break;
        case OP_FUNCTION_EXEC:
            if (left < 4)
                return -1;
            c->kind = C66X_AIS_EXEC;
            c->addr = rd32(buf + p) & 0xFFFF;
            c->nargs = rd32(buf + p) >> 16;
            if (c->nargs > 8 || 4 + 4 * c->nargs > left)
                return -1;
            for (unsigned i = 0; i < c->nargs; i++)
                c->arg[i] = rd32(buf + p + 4 + 4 * i);
            p += 4 + 4 * c->nargs;
            break;
        default:
            return -1;
        }
        ais->ncmds++;
    }
    return -1;
}
