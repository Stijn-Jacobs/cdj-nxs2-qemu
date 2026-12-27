/* SPDX-License-Identifier: GPL-2.0-or-later */
/* A C674x DSP's SPI slave boot ROM. See imxrt_dsprom.h. */
#include "imxrt_dsprom.h"

#include <string.h>

#define AIS_MAGIC  0x41504954u
#define SYNC       0x5853u
#define SYNC_REPLY 0x5253u
#define OP_PING    0x5853590Bu

enum {
    OP_LOAD = 0x58535901, OP_REQUEST_CRC = 0x58535902, OP_ENABLE_CRC = 0x58535903, OP_DISABLE_CRC = 0x58535904,
    OP_JUMP = 0x58535905, OP_JUMP_CLOSE = 0x58535906, OP_SET = 0x58535907, OP_FILL = 0x5853590A, OP_EXEC = 0x5853590D,
};

enum { S_SYNC, S_PING, S_COUNT, S_ECHO, S_COMMAND, S_OPERANDS, S_STARTED, S_LOST };

static uint32_t le32(const uint8_t *p)
{
    return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24;
}

int imxrt_dsprom_init(imxrt_dsprom *r, const uint8_t *flash, size_t size)
{
    memset(r, 0, sizeof(*r));
    for (size_t at = 0; at + 8 <= size; at += 4) {
        if (le32(flash + at) == AIS_MAGIC && le32(flash + at + 4) >> 8 == 0x585359) {
            r->ais = flash + at;
            r->len = size - at;
            imxrt_dsprom_reset(r);
            return 0;
        }
    }
    return -1;
}

void imxrt_dsprom_reset(imxrt_dsprom *r)
{
    r->at = 4;
    r->state = S_SYNC;
    r->need = 2;
    r->have = r->nreply = r->replied = 0;
}

int imxrt_dsprom_started(const imxrt_dsprom *r)
{
    return r->state == S_STARTED;
}

static void reply32(imxrt_dsprom *r, uint32_t v)
{
    const uint8_t b[4] = { v >> 8, v, v >> 24, v >> 16 };

    memcpy(r->reply + r->nreply, b, sizeof(b));
    r->nreply += sizeof(b);
}

/* The operand bytes the master sends after the opcode at r->at, or -1 for
 * one the script format has not. */
static int64_t operand_bytes(const imxrt_dsprom *r, uint32_t op)
{
    const uint8_t *arg = r->ais + r->at + 4;
    size_t left = r->len - r->at - 4;

    switch (op) {
    case OP_LOAD:        return left < 8 ? -1 : 8 + (((int64_t)le32(arg + 4) + 3) & ~(int64_t)3);
    case OP_SET:
    case OP_FILL:        return 16;
    case OP_EXEC:        return left < 4 ? -1 : 4 + 4 * (int64_t)(le32(arg) >> 16);
    case OP_JUMP:
    case OP_JUMP_CLOSE:  return 4;
    case OP_REQUEST_CRC: return left < 8 ? -1 : 0;
    case OP_ENABLE_CRC:
    case OP_DISABLE_CRC: return 0;
    }
    return -1;
}

static void command(imxrt_dsprom *r, uint32_t op)
{
    int64_t n = r->at + 4 <= r->len && op == le32(r->ais + r->at) ? operand_bytes(r, op) : -1;

    if (n < 0 || r->at + 4 + (uint64_t)n > r->len) {
        r->state = S_LOST;
        return;
    }
    reply32(r, (op & 0x00FFFFFF) | 0x52000000);
    if (op == OP_REQUEST_CRC) {
        /* The script goes on past the CRC and the offset back to its section. */
        reply32(r, le32(r->ais + r->at + 4));
        r->at += 12;
        return;
    }
    r->at += 4 + n;
    r->operands = n;
    r->last = op == OP_JUMP || op == OP_JUMP_CLOSE;
    r->state = n ? S_OPERANDS : S_COMMAND;
}

static void word(imxrt_dsprom *r, uint32_t v)
{
    switch (r->state) {
    case S_SYNC:
        if (v != SYNC) {
            break;
        }
        r->reply[r->nreply++] = SYNC_REPLY >> 8;
        r->reply[r->nreply++] = SYNC_REPLY & 0xFF;
        r->state = S_PING;
        r->need = 4;
        return;
    case S_PING:
        if (v != OP_PING) {
            break;
        }
        reply32(r, 0x52000000 | (OP_PING & 0x00FFFFFF));
        r->state = S_COUNT;
        return;
    case S_COUNT:
        reply32(r, v);
        r->count = v;
        r->state = v ? S_ECHO : S_COMMAND;
        return;
    case S_ECHO:
        reply32(r, v);
        r->state = --r->count ? S_ECHO : S_COMMAND;
        return;
    case S_COMMAND:
        command(r, v);
        return;
    }
    r->state = S_LOST;
}

uint8_t imxrt_dsprom_clock(imxrt_dsprom *r, uint8_t out)
{
    /* What the master clocks out while it reads an answer is filler. */
    if (r->replied < r->nreply) {
        uint8_t back = r->reply[r->replied++];

        if (r->replied == r->nreply) {
            r->replied = r->nreply = 0;
        }
        return back;
    }
    if (r->state == S_OPERANDS) {
        if (!--r->operands) {
            r->state = r->last ? S_STARTED : S_COMMAND;
        }
        return 0;
    }
    if (r->state == S_LOST || r->state == S_STARTED) {
        return 0;
    }
    r->in[r->have++] = out;
    if (r->have == r->need) {
        r->have = 0;
        word(r, r->need == 2 ? (uint32_t)(r->in[0] << 8 | r->in[1])
                             : (uint32_t)r->in[2] << 24 | r->in[3] << 16 | r->in[0] << 8 | r->in[1]);
    }
    return 0;
}
