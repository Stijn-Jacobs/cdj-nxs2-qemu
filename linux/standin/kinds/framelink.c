/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * framelink: a sub-MCU on Pioneer's subucom_spi driver. The player sends one
 * frame per TX ioctl and reads one frame back; the frame read is the row's
 * idle frame, sealed with a CRC-16/X-25 stored little-endian at crc=, with the
 * changes the host sends on the panel row's port applied. The link turns
 * readable at each TX, with period= once a period, with mcu= at each answer
 * that differs from the last, with on_change=1 at each change.
 *
 * Row args: unit=<n> size=<frame bytes> crc=<offset> idle=<hex bytes>, and
 *   crc_len=<n>     the CRC covers the first n bytes (default: all before crc=)
 *   crc_swap32=1    ... read as byte-swapped 32-bit words, as the i.MX6
 *                   players compute it
 *   crc_be=1        the CRC is stored big-endian, as the CDJ-1500X reads it
 *   period=<us>     the MCU sends a frame every period and a read waits for
 *                   it, for a player that waits for the MCU's frame before
 *                   it sends its own
 *   on_change=1     the link turns readable when the panel port changes the
 *                   frame and at no other time, for an MCU that reports only
 *                   changes to a player that sends it nothing
 *   mcu=<port>      the MCU's own firmware answers, in an emulator on the
 *                   host: each TX frame goes out on this virtio-serial port
 *                   as the SPI wire carries it (a 16-bit word high byte
 *                   first), and the bytes the MCU shifts back meanwhile are
 *                   the next frame read; the idle frame stands until the
 *                   first answer
 *   wire=<bytes>    with mcu=, the length of a transfer when the MCU's link
 *                   clocks more than the frame read back: each way that many
 *                   bytes cross, the player's TX frame as long as it is, and
 *                   the read takes the first size= of the MCU's
 *   controls=<port> with mcu=, the frame the panel port's changes make (the
 *                   controls the user has set, in the layout the MCU answers
 *                   in) goes out on this virtio-serial port at the player's
 *                   TX when it has changed and once a second, for the host to
 *                   hand the MCU as its own panel's input; the player reads
 *                   the MCU's answer
 *   mculamps=<tag>:<size>:<n>  with controls=, the lamp frames the MCU sends
 *                   its panel come back on that port: the first n bytes of
 *                   each are published as mixpanel.c's lamps= are
 *   hold=<crc>:<deck>:<at>+<len>,<at>&<bits>,.../...  with mcu=, for a player
 *                   that fills in part of a deck's frame, such as its play
 *                   position, only in the first one after each audio block:
 *                   when all these fields and bits are 0, those of the last
 *                   frame of the same deck that had any, the high four bits of
 *                   the byte at <deck>, go in, and the frame's CRC at <crc> is
 *                   made again. After a / follow those the player fills in on
 *                   their own. After 32 audio blocks without any, or half a
 *                   second without audio, 0 goes out as 0
 *   events=<crc>:<flags>:<at>+<len>,...  with mcu=, for a player that tells
 *                   the MCU of a change in one frame only: a bit of the byte
 *                   at <flags> for each field, from bit 0, says that it is
 *                   new. A frame replaced before it went out leaves its new
 *                   fields to the next one
 *   queue=<crc>:<at>+<len>  with mcu=, for longer data the player cuts up,
 *                   such as artwork: a block at this offset whose first byte
 *                   is not 0 is a piece, in one frame only. Every piece goes
 *                   out, in order, one in each frame on the wire. With
 *                   :<count> after it, for a player that repeats a piece until
 *                   the next: a piece is new when the two bytes at <count>,
 *                   its number, change, and it goes out again while there is
 *                   no newer one
 *   touch=<x>:<y>:<step>  the frame carries the touch panel's counts, two
 *                   little-endian words (big-endian with touch_be=1) at
 *                   these offsets, 0 while nothing
 *                   presses it: the virtual machine's tablet, by tsc.c's
 *                   screen=, x=, y= and min_down=. A press slides to where
 *                   the tablet is by at most step counts a frame, for a
 *                   player that takes a longer jump as the finger lifted
 */
#define _GNU_SOURCE
#include <fcntl.h>
#include <linux/input.h>
#include <linux/sockios.h>
#include <poll.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/epoll.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#include "../frame_op.h"
#include "../standin.h"

static uint16_t crc_x25(const uint8_t *p, size_t n)
{
    uint16_t crc = 0xffff;

    while (n--) {
        crc ^= *p++;
        for (int i = 0; i < 8; i++) {
            crc = (crc & 1) ? (crc >> 1) ^ 0x8408 : crc >> 1;
        }
    }
    return ~crc;
}

static uint16_t frame_crc(const StandinDev *d, const uint8_t *frame, unsigned len)
{
    uint8_t swapped[STANDIN_FRAME_MAX];

    if (!d->crc_swap32) {
        return crc_x25(frame, len);
    }
    for (unsigned i = 0; i < len; i++) {
        swapped[i] = frame[(i & ~3u) + 3 - (i & 3)];
    }
    return crc_x25(swapped, len);
}

static void seal(StandinDev *d)
{
    uint16_t crc = frame_crc(d, d->rx, d->crc_len);

    d->rx[d->crc_at + d->crc_be] = crc & 0xff;
    d->rx[d->crc_at + !d->crc_be] = crc >> 8;
}

/* A frame the panel port changed: sealed, and with on_change= announced. */
static void announce(StandinDev *d)
{
    static const uint8_t tick = 1;

    seal(d);
    if (d->on_change) {
        send(d->peer, &tick, 1, MSG_DONTWAIT);
    }
}

/*
 * The panel port: lines from the host, each applied to the frame every open
 * device of the unit returns.
 *
 *   <unit> <byte> <bit> <0|1>     one bit
 *   <tag> <field>:<val>:<op>      a controller bridge's change: the tag's last
 *                                 digit is the deck (1 left, 2 right), the
 *                                 field a letter and a byte offset in the
 *                                 unit the panel row's arg of that letter
 *                                 names (the XDJ-AZ's e<off>, d<off>, m<off>),
 *                                 or g<pin>, a key on a GPIO input pin (hold
 *                                 and rel only)
 *
 * Panel row args, one per field letter the player's fields use:
 *   <unit>                    one unit for both decks
 *   <left>:<right>            a unit per deck
 *   <unit>:<left>:<right>     one unit, with each deck's bytes from its offset
 *
 * Ops: hold/rel set and clear the bits of val, w8 assigns a byte, add8 adds to
 * one and stops at 0 and 0xff, w10 a 10-bit field (the low byte, then the two
 * low bits of the next), w16 a little-endian word, w16be a big-endian one,
 * add16 adds to one,
 * add16be adds to a big-endian one, f<mask> (f0x30) writes val into the bits
 * of the mask, shifted down to its lowest set bit, and leaves the rest of the
 * byte, for a selector that shares its byte.
 * When the bridge disconnects, the keys it held are
 * released and each unit row's rest= bytes return to their idle values.
 *
 * A framelink row with lamps=<tag>:<offset>:<size> sends the lamps back on the
 * same port: each TX frame's blocks of <size> bytes from <offset>, one per
 * deck, as "<tag><deck> state pnl <hex>", when they change and once a second.
 * Each ,<offset>:<size> after it adds bytes the decks share, the mixer's
 * lamps, to the end of both decks' blocks, and each ,u<unit>:<offset>:<size>
 * a block of each deck's own from another unit's TX frame (the deck's <size>
 * bytes from <offset>, one deck after the other), for lamps that MCU carries.
 * With an MCU a deck, ,u<left>+<right>:<offset>:<size> takes the same bytes of
 * each deck's own unit. A :<step> after the size says how far on the right
 * deck's bytes are, below 0 for a frame that has them first. ,g<pin>+<pin>...
 * adds a byte a GPIO output pin, 0 or 1, for lamps the player drives itself.
 * A deck's line goes out at most 30 times a second: a level meter changes with
 * every frame, the screen that shows it does not.
 */
#define PANEL_UNITS 8

/* The frames are written by the panel thread and read by the player's. */
static pthread_mutex_t frame_lock = PTHREAD_MUTEX_INITIALIZER;

/*
 * Per unit, the bits a bridge holds down, those the player has not read since
 * they were set, and their releases waiting for that read: the player sees a
 * key only as a change between two frames, so a press released before its
 * next read would be lost.
 */
static struct {
    uint8_t held[STANDIN_FRAME_MAX], unseen[STANDIN_FRAME_MAX], deferred[STANDIN_FRAME_MAX];
} latch[PANEL_UNITS];

static int panel_fd = -1;
static pthread_mutex_t panel_lock = PTHREAD_MUTEX_INITIALIZER;

#define LAMPS_MS 33
#define LAMP_PIN (-2)

static const StandinRow *lamp_row;
static char lamp_tag[16];
static int lamp_at, lamp_size;
static struct {
    int unit[2], at, size, step;        /* a unit per deck; -1: this row's frame, LAMP_PIN: the GPIO pin `at` */
} lamp_shared[24];
static int lamp_shared_n;

/* The bytes the lamp block takes from the TX frames: its own, the shared
 * ranges and every unit's range, so the block keeps one size from the start. */
static int lamp_total;

/* Each unit's last TX frame, copied under frame_lock. */
static uint8_t unit_tx[PANEL_UNITS][STANDIN_FRAME_MAX];
static uint32_t unit_tx_len[PANEL_UNITS];

static void set_bit(unsigned unit, unsigned byte, unsigned bit, unsigned on)
{
    pthread_mutex_lock(&frame_lock);
    for (int fd = 0; fd < STANDIN_MAX_FD; fd++) {
        StandinDev *d = standin_devs[fd];

        if (d && d->kind == &standin_framelink && d->unit == unit && byte < d->crc_len) {
            if (on) {
                d->rx[byte] |= 1 << bit;
            } else {
                d->rx[byte] &= ~(1 << bit);
            }
            announce(d);
        }
    }
    pthread_mutex_unlock(&frame_lock);
}

static void put(unsigned unit, unsigned at, long val, const char *op)
{
    unsigned width = frame_op_width(op);

    if (unit >= PANEL_UNITS || at + width > STANDIN_FRAME_MAX) {
        return;
    }
    if (standin_mixpanel_put(unit, at, val, op)) {
        return;
    }
    pthread_mutex_lock(&frame_lock);
    for (int fd = 0; fd < STANDIN_MAX_FD; fd++) {
        StandinDev *d = standin_devs[fd];

        if (!d || d->kind != &standin_framelink || d->unit != unit || at + width > d->crc_len) {
            continue;
        }
        frame_op(d->rx + at, val, op, latch[unit].unseen[at]);
        announce(d);
    }
    if (!strcmp(op, "hold")) {
        latch[unit].held[at] |= val;
        latch[unit].unseen[at] |= val;
        latch[unit].deferred[at] &= ~val;
    } else if (!strcmp(op, "rel")) {
        latch[unit].held[at] &= ~val;
        latch[unit].deferred[at] |= val & latch[unit].unseen[at];
    }
    pthread_mutex_unlock(&frame_lock);
}

int standin_frame_byte(unsigned unit, unsigned at)
{
    int v = -1;

    pthread_mutex_lock(&frame_lock);
    for (int fd = 0; fd < STANDIN_MAX_FD && v < 0; fd++) {
        StandinDev *d = standin_devs[fd];

        if (d && d->kind == &standin_framelink && d->unit == unit && at < d->crc_len) {
            v = d->rx[at];
        }
    }
    pthread_mutex_unlock(&frame_lock);
    return v;
}

/* The unit a field letter names for one deck, moving `at` to that deck's bytes. */
static int field_unit(char field, int right, int *at)
{
    const StandinRow *row = standin_row("panel");
    char key[2] = { field, 0 }, v[32];
    int n[3];

    if (!row || !standin_arg(row, key, v, sizeof(v))) {
        return -1;
    }
    switch (sscanf(v, "%i:%i:%i", &n[0], &n[1], &n[2])) {
    case 1:
        return n[0];
    case 2:
        return n[right];
    case 3:
        *at += n[1 + right];
        return n[0];
    }
    return -1;
}

static void panel_line(const char *line)
{
    unsigned unit, byte, bit, on;
    char tag[16], field, op[8];
    int at, u;
    long val;

    if (sscanf(line, "%u %u %u %u", &unit, &byte, &bit, &on) == 4) {
        if (bit <= 7) {
            set_bit(unit, byte, bit, on);
            standin_log("standin panel %u %u %u %u\n", unit, byte, bit, on);
        }
        return;
    }
    if (sscanf(line, "%15s %c%i:%li:%7s", tag, &field, &at, &val, op) != 5 || at < 0 ||
        !frame_op_known(op)) {
        standin_log("standin panel: bad line '%s'\n", line);
        return;
    }
    if (field == 'g') {
        if (!strcmp(op, "hold") || !strcmp(op, "rel")) {
            standin_gpio_key(at, op[0] == 'h');
        }
        return;
    }
    u = field_unit(field, tag[strlen(tag) - 1] == '2', &at);
    if (u >= 0) {
        put(u, at, val, op);
    }
}

/* What the player has now read of a unit's presses, and the releases waiting for it. */
static void seen(StandinDev *d)
{
    uint8_t released = 0;

    if (d->unit >= PANEL_UNITS) {
        return;
    }
    for (unsigned i = 0; i < d->crc_len; i++) {
        released |= latch[d->unit].deferred[i];
    }
    if (released) {
        for (int fd = 0; fd < STANDIN_MAX_FD; fd++) {
            StandinDev *o = standin_devs[fd];

            if (o && o->kind == &standin_framelink && o->unit == d->unit) {
                for (unsigned i = 0; i < o->crc_len; i++) {
                    o->rx[i] &= ~latch[d->unit].deferred[i];
                }
                announce(o);
            }
        }
    }
    memset(latch[d->unit].unseen, 0, sizeof(latch[d->unit].unseen));
    memset(latch[d->unit].deferred, 0, sizeof(latch[d->unit].deferred));
}

/* The rest= bytes of a unit row, back to its idle frame. */
static void rest(StandinDev *d)
{
    char list[64], idle[2 * STANDIN_FRAME_MAX + 1] = "";
    char *p = list;

    if (!standin_arg(d->row, "rest", list, sizeof(list))) {
        return;
    }
    standin_arg(d->row, "idle", idle, sizeof(idle));
    while (*p) {
        unsigned long at = strtoul(p, &p, 0);
        unsigned v = 0;

        if (at < d->crc_len) {
            if (strlen(idle) >= 2 * at + 2) {
                sscanf(idle + 2 * at, "%2x", &v);
            }
            d->rx[at] = v;
        }
        if (*p++ != ',') {
            break;
        }
    }
}

/* The bridge went away, perhaps with a release still in flight. */
static void release_all(void)
{
    pthread_mutex_lock(&frame_lock);
    for (int fd = 0; fd < STANDIN_MAX_FD; fd++) {
        StandinDev *d = standin_devs[fd];

        if (!d || d->kind != &standin_framelink || d->unit >= PANEL_UNITS) {
            continue;
        }
        for (unsigned i = 0; i < d->crc_len; i++) {
            d->rx[i] &= ~(latch[d->unit].held[i] & ~latch[d->unit].unseen[i]);
        }
        rest(d);
        announce(d);
    }
    for (int u = 0; u < PANEL_UNITS; u++) {
        for (int i = 0; i < STANDIN_FRAME_MAX; i++) {
            latch[u].deferred[i] |= latch[u].held[i] & latch[u].unseen[i];
        }
        memset(latch[u].held, 0, sizeof(latch[u].held));
    }
    pthread_mutex_unlock(&frame_lock);
    standin_gpio_release_all();
}

void standin_panel_post(const char *line)
{
    struct pollfd p = { .events = POLLOUT };

    pthread_mutex_lock(&panel_lock);
    p.fd = panel_fd;
    if (panel_fd >= 0 && poll(&p, 1, 0) == 1 && p.revents == POLLOUT) {
        if (write(panel_fd, line, strlen(line)) < 0) {
            /* The host side went away; its reader reconnects. */
        }
    }
    pthread_mutex_unlock(&panel_lock);
}

static long now_ms(void)
{
    struct timespec t;

    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000 + t.tv_nsec / 1000000;
}

/* Lamps out of another MCU's frame, which go dark one report late, and only if
 * they still are by then: the player clears its table of lamps before it fills
 * it again, and a frame made in between has some off for a few milliseconds. */
static void put_unit_lamps(uint8_t *to, const uint8_t *now, const uint8_t *shown, int n, uint8_t *late)
{
    int dark = 0;

    for (int i = 0; i < n; i++) {
        dark |= shown[i] & ~now[i];
    }
    *late = dark && !*late;
    memcpy(to, *late ? shown : now, n);
}

static void report_lamps(const uint8_t *setup)
{
    static uint8_t late[2][sizeof(lamp_shared) / sizeof(lamp_shared[0])];
    static uint8_t last[2][STANDIN_FRAME_MAX];
    static long last_ms[2] = { -LAMPS_MS, -LAMPS_MS };
    static time_t sent;
    char line[32 + 2 * STANDIN_FRAME_MAX];
    const uint8_t *tx;
    uint32_t len;
    uint64_t buf;
    long ms = now_ms();
    int stale = ms / 1000 != sent;

    memcpy(&len, setup + 4, sizeof(len));
    memcpy(&buf, setup + 8, sizeof(buf));
    tx = (const uint8_t *)(uintptr_t)buf;
    pthread_mutex_lock(&panel_lock);
    for (int deck = 0; deck < 2 && panel_fd >= 0 && (uint32_t)(lamp_at + lamp_size * (deck + 1)) <= len; deck++) {
        uint8_t block[STANDIN_FRAME_MAX];
        struct pollfd p = { .fd = panel_fd, .events = POLLOUT };
        int n, size = lamp_size;

        memset(block, 0, lamp_total);
        memcpy(block, tx + lamp_at + lamp_size * deck, lamp_size);
        for (int i = 0; i < lamp_shared_n; i++) {
            int u = lamp_shared[i].unit[deck], n = lamp_shared[i].size;
            int at = lamp_shared[i].at + lamp_shared[i].step * deck;

            if (u == LAMP_PIN) {
                block[size] = standin_gpio_output(at);
            } else if (u < 0) {
                if ((uint32_t)(at + n) <= len) {
                    memcpy(block + size, tx + at, n);
                }
            } else {
                pthread_mutex_lock(&frame_lock);
                if ((uint32_t)(at + n) <= unit_tx_len[u]) {
                    put_unit_lamps(block + size, unit_tx[u] + at, last[deck] + size, n, &late[deck][i]);
                }
                pthread_mutex_unlock(&frame_lock);
            }
            size += n;
        }
        size = lamp_total;
        /* The player's next frame brings a change that comes too soon. */
        if (!stale && (!memcmp(block, last[deck], size) || ms - last_ms[deck] < LAMPS_MS)) {
            continue;
        }
        if (poll(&p, 1, 0) != 1 || p.revents != POLLOUT) {
            break;
        }
        memcpy(last[deck], block, size);
        last_ms[deck] = ms;
        n = snprintf(line, sizeof(line), "%s%d state pnl ", lamp_tag, deck + 1);
        for (int i = 0; i < size; i++) {
            n += sprintf(line + n, "%02x", block[i]);
        }
        line[n++] = '\n';
        if (write(panel_fd, line, n) < 0) {
            break;
        }
    }
    pthread_mutex_unlock(&panel_lock);
    if (stale) {
        sent = ms / 1000;
    }
}

static void *panel_thread(void *path)
{
    char line[128];
    size_t used = 0;

    for (;;) {
        int fd = open(path, O_RDWR);
        int connected = 0;
        ssize_t n;

        if (fd < 0) {
            sleep(1);
            continue;
        }
        pthread_mutex_lock(&panel_lock);
        panel_fd = fd;
        pthread_mutex_unlock(&panel_lock);
        /* Reads 0 while nothing is connected on the host side. */
        while ((n = read(fd, line + used, sizeof(line) - 1 - used)) > 0) {
            char *end;

            connected = 1;
            used += n;
            line[used] = 0;
            while ((end = strchr(line, '\n'))) {
                *end = 0;
                panel_line(line);
                used -= end + 1 - line;
                memmove(line, end + 1, used + 1);
            }
            if (used == sizeof(line) - 1) {
                used = 0;
            }
        }
        pthread_mutex_lock(&panel_lock);
        panel_fd = -1;
        pthread_mutex_unlock(&panel_lock);
        close(fd);
        if (connected) {
            release_all();
            standin_log("standin panel: the host side closed; held keys released\n");
        }
        used = 0;
        usleep(100000);
    }
    return NULL;
}

/*
 * The keyboard: the virtual machine's keyboard, taken from X, plays the panel.
 * The launcher writes the player's key table (midi/cdj_actions.py key_table)
 * to KEYS_TABLE, one line per datagram:
 *
 *   <[shift+]code> <down|up|held> <tag> <field>:<val>:<op>
 *
 * The last two words are a panel port line. down lines go on a press and its
 * repeats, up lines on the release, held lines on the press and every
 * KEY_TICK_MS while the key is down. A key with shift+ lines takes those
 * while Shift is down, its plain ones otherwise.
 */
#define KEYS_TABLE "/etc/cdj-keys.tbl"
#define KEYS_MAX 256
/* midi/cdj_actions.py NUDGE_TICK_MS: a held key's datagrams are one tick's. */
#define KEY_TICK_MS 40

static struct {
    unsigned code;
    int shift;
    char when[8];
    char line[64];
} keys[KEYS_MAX];
static int nkeys;

static void key_row(const char *row)
{
    int shift = !strncmp(row, "shift+", 6);
    char code[16];

    if (nkeys < KEYS_MAX &&
        sscanf(row + 6 * shift, "%15s %7s %63[^\n]", code, keys[nkeys].when, keys[nkeys].line) == 3) {
        keys[nkeys].code = strtoul(code, NULL, 0);
        keys[nkeys].shift = shift;
        nkeys++;
    }
}

static int keys_load(void)
{
    FILE *f = fopen(KEYS_TABLE, "r");
    char row[128];

    if (!f) {
        return 0;
    }
    while (fgets(row, sizeof(row), f)) {
        key_row(row);
    }
    fclose(f);
    return nkeys;
}

static void key_send(unsigned code, const char *when, int shift)
{
    int shifted = 0;

    for (int i = 0; i < nkeys && shift && !shifted; i++) {
        shifted = keys[i].code == code && keys[i].shift;
    }
    for (int i = 0; i < nkeys; i++) {
        if (keys[i].code == code && keys[i].shift == shifted && !strcmp(keys[i].when, when)) {
            panel_line(keys[i].line);
        }
    }
}

static struct {
    uint8_t down[KEY_MAX];
    int shift, held;
} kbd;

/* One key event: value 1 a press, 2 its repeat, 0 the release. */
static void key_event(unsigned code, int value)
{
    if (code >= KEY_MAX) {
        return;
    }
    if (code == KEY_LEFTSHIFT || code == KEY_RIGHTSHIFT) {
        kbd.shift = value != 0;
    } else if (value == 0) {
        kbd.down[code] = 0;
        key_send(code, "up", kbd.shift);
    } else {
        key_send(code, "down", kbd.shift);
        if (value == 1) {
            kbd.down[code] = 1;
            key_send(code, "held", kbd.shift);
        }
    }
    kbd.held = 0;
    for (unsigned c = 0; c < KEY_MAX; c++) {
        kbd.held |= kbd.down[c];
    }
}

static void keys_tick(void)
{
    for (unsigned c = 0; c < KEY_MAX; c++) {
        if (kbd.down[c]) {
            key_send(c, "held", kbd.shift);
        }
    }
}

/* The first event device with letter keys, which the tablet has not. */
static int keyboard_open(void)
{
    for (int n = 0; n < 32; n++) {
        unsigned long bits[KEY_MAX / (8 * sizeof(long)) + 1] = { 0 };
        char path[32];
        int fd;

        snprintf(path, sizeof(path), "/dev/input/event%d", n);
        fd = open(path, O_RDONLY);
        if (fd < 0) {
            continue;
        }
        if (ioctl(fd, EVIOCGBIT(EV_KEY, sizeof(bits)), bits) >= 0 &&
            bits[KEY_A / (8 * sizeof(long))] & (1UL << KEY_A % (8 * sizeof(long)))) {
            /* X would otherwise hand the keys to the player too. */
            ioctl(fd, EVIOCGRAB, 1);
            standin_log("standin keys: %s, %d table lines\n", path, nkeys);
            return fd;
        }
        close(fd);
    }
    return -1;
}

static void *keys_thread(void *unused)
{
    long tick = 0;
    int fd;

    while ((fd = keyboard_open()) < 0) {
        sleep(1);
    }
    for (;;) {
        struct pollfd p = { .fd = fd, .events = POLLIN };
        struct input_event e;
        long wait = kbd.held ? tick - now_ms() : -1;

        if (kbd.held && wait <= 0) {
            keys_tick();
            tick = now_ms() + KEY_TICK_MS;
            continue;
        }
        if (poll(&p, 1, wait) <= 0) {
            continue;
        }
        if (read(fd, &e, sizeof(e)) != sizeof(e)) {
            break;
        }
        if (e.type == EV_KEY) {
            if (e.value == 1) {
                tick = now_ms() + KEY_TICK_MS;
            }
            key_event(e.code, e.value);
        }
    }
    standin_log("standin keys: the keyboard went away\n");
    close(fd);
    return unused;
}

static void panel_start(void)
{
    const StandinRow *row = standin_row("panel");
    pthread_t t;

    standin_mixpanel_start();
    if (row) {
        pthread_create(&t, NULL, panel_thread, (void *)row->path);
        if (keys_load()) {
            pthread_create(&t, NULL, keys_thread, NULL);
        }
    }
}

/* The MCU's frame clock: one byte on the link a period, none while the last
 * is unread, and none while an MCU of its own answers (mcu=), whose new answers
 * are announced as they come. A link that stayed readable would starve the i.MX6 players'
 * PanelComPeerLinux thread, which runs its timers, the panel TX among them,
 * only when its epoll_wait times out. */
#define CLOCK_REST_US 100000

static void *frame_clock(void *dev)
{
    StandinDev *d = dev;
    int queued, answered;

    for (;;) {
        pthread_mutex_lock(&frame_lock);
        answered = d->answered;
        pthread_mutex_unlock(&frame_lock);
        usleep(answered ? CLOCK_REST_US : d->period);
        if (!answered && ioctl(d->peer, SIOCOUTQ, &queued) == 0 && queued == 0) {
            send(d->peer, "", 1, MSG_DONTWAIT);
        }
    }
    return NULL;
}

/*
 * The i.MX6 players' threads for these links (InterCpuCom::run) wait 2 ms for a
 * frame and then make the next one all the same. The MCU takes no more than one
 * in 4 ms, and making twice as many costs the emulated player the time its
 * screen needs, so such a thread's wait lasts that long here.
 */
#define LINK_WAIT_MS 4

static pthread_once_t link_once = PTHREAD_ONCE_INIT;
static pthread_key_t link_thread;
static int link_threads;

static void link_key(void)
{
    link_threads = !pthread_key_create(&link_thread, NULL);
}

/* The calling thread runs a link whose MCU has a program of its own. */
static void link_waits(void)
{
    pthread_once(&link_once, link_key);
    if (link_threads) {
        pthread_setspecific(link_thread, &link_thread);
    }
}

int epoll_wait(int epfd, struct epoll_event *events, int most, int timeout)
{
    static int (*real)(int, struct epoll_event *, int, int);

    if (!real) {
        real = standin_real("epoll_wait");
    }
    if (timeout > 0 && timeout < LINK_WAIT_MS && link_threads && pthread_getspecific(link_thread)) {
        timeout = LINK_WAIT_MS;
    }
    return real(epfd, events, most, timeout);
}

/* The player's driver waits this long for the MCU's ready line before it
 * tries again. */
#define MCU_READY_MS 750
/* Its pause between two frames on a row without period=. The players there set
 * their timer to 1 ms, but each frame costs the host time that the player's
 * audio and screen need. With 3 ms the XDJ-AZ starts as fast as with fewer
 * exchanges, and five in six of the 205 new frames a second it makes for a
 * deck go out. */
#define MCU_GAP_MS 3
/* An MCU that has sent nothing for this long owes no more answers. */
#define MCU_QUIET_MS 100
/* After this long without an answer the MCU counts as gone. */
#define MCU_LOST_S 2

/* Whether the MCU's port reads within ms; not once the player has closed the
 * link. */
static int mcu_reads(StandinDev *d, int ms)
{
    struct pollfd p[2] = { { .fd = d->mcu, .events = POLLIN }, { .fd = d->peer } };

    return poll(p, 2, ms) > 0 && !p[1].revents;
}

/* The CRC in a player's frame covers the whole 32-bit words before it. */
static int sealed(const StandinDev *d, const uint8_t *frame, unsigned crc_at)
{
    uint16_t crc = frame_crc(d, frame, crc_at & ~3u);

    return frame[crc_at] == (crc & 0xff) && frame[crc_at + 1] == crc >> 8;
}

static void seal_tx(const StandinDev *d, uint8_t *frame, unsigned crc_at)
{
    uint16_t crc = frame_crc(d, frame, crc_at & ~3u);

    frame[crc_at] = crc & 0xff;
    frame[crc_at + 1] = crc >> 8;
}

static void mcu_drain(StandinDev *d)
{
    uint8_t owed[STANDIN_FRAME_MAX];

    while (mcu_reads(d, MCU_QUIET_MS) && read(d->mcu, owed, sizeof(owed)) > 0) {
    }
}

/*
 * The driver's thread, on a link whose MCU runs in an emulator. A TX ioctl
 * only leaves the newest frame; this thread clocks it, whole, when the MCU is
 * ready for one, and again until there is a newer one, then without what the
 * player says only once (events=, queue=). The emulated SPI holds
 * a frame until the MCU is ready, so waiting for each answer before the next
 * frame keeps the two in step, however slow the MCU is. Its answers carry no
 * mark of where they start, so once one did not come in time, or more came
 * than was asked for, what the MCU still owes is dropped before the next.
 * An MCU that is gone leaves the player the stand-in's own frame, with the
 * controls set on the panel port, until it answers again.
 */
static void *mcu_link(void *dev)
{
    StandinDev *d = dev;
    struct pollfd closed = { .fd = d->peer };
    struct timespec now, heard;
    int late = 0;

    clock_gettime(CLOCK_MONOTONIC, &heard);
    mcu_drain(d);
    while (poll(&closed, 1, d->period ? d->period / 1000 : MCU_GAP_MS) == 0) {
        static const uint8_t tick = 1;
        unsigned swap = d->bits_per_word == 16 ? 1 : d->bits_per_word == 32 ? 3 : 0;
        uint8_t frame[STANDIN_FRAME_MAX], wire[STANDIN_FRAME_MAX];
        uint32_t len, got = 0;
        int changed, whole, piece, sent;
        ssize_t n;

        clock_gettime(CLOCK_MONOTONIC, &now);
        if (d->answered && now.tv_sec - heard.tv_sec > MCU_LOST_S) {
            standin_log("standin %s: the MCU stopped answering; the stand-in's own frame answers\n", d->row->path);
            pthread_mutex_lock(&frame_lock);
            d->answered = 0;
            pthread_mutex_unlock(&frame_lock);
            send(d->peer, &tick, 1, MSG_DONTWAIT);
        }
        if (mcu_reads(d, 0)) {
            mcu_drain(d);
        }
        pthread_mutex_lock(&frame_lock);
        len = d->mcu_len;
        memcpy(frame, d->mcu_tx, len);
        whole = d->queue_len && len == d->size && sealed(d, frame, d->queue_crc);
        piece = whole && d->pieces_in != d->pieces_out;
        if (piece || (whole && d->queue_count)) {
            memcpy(frame + d->queue_at, d->pieces[(d->pieces_out - !piece) % STANDIN_PIECES], d->queue_len);
            seal_tx(d, frame, d->queue_crc);
        }
        for (uint32_t i = 0; i < len; i++) {
            wire[i] = frame[i ^ swap];
        }
        /* The port takes a frame whole, or none of it when its queue is full
         * or the host's end is not connected. */
        sent = write(d->mcu, wire, len) == (ssize_t)len;
        if (sent) {
            d->pieces_out += piece;
            if (d->events && d->mcu_tx[d->events_at] && sealed(d, d->mcu_tx, d->events_crc)) {
                d->mcu_tx[d->events_at] = 0;
                seal_tx(d, d->mcu_tx, d->events_crc);
            }
        }
        pthread_mutex_unlock(&frame_lock);
        if (!sent) {
            continue;
        }
        while (got < len && mcu_reads(d, MCU_READY_MS) && (n = read(d->mcu, wire + got, len - got)) > 0) {
            got += n;
        }
        if (got < len) {
            static unsigned misses;

            if (misses++ < 4) {
                standin_log("standin %s: the MCU answered %u of %u bytes in time\n", d->row->path, got, len);
            }
            late = 1;
            continue;
        }
        clock_gettime(CLOCK_MONOTONIC, &heard);
        if (late) {
            mcu_drain(d);
            late = 0;
            continue;
        }
        pthread_mutex_lock(&frame_lock);
        changed = !d->answered;
        for (uint32_t i = 0; i < len; i++) {
            changed |= d->answer[i ^ swap] != wire[i];
            d->answer[i ^ swap] = wire[i];
        }
        d->answered = 1;
        pthread_mutex_unlock(&frame_lock);
        if (changed) {
            send(d->peer, &tick, 1, MSG_DONTWAIT);
        }
    }
    return NULL;
}

/* The player fills its snapshot of a deck once per audio block and sends it
 * whenever the MCU is ready, so often an empty one, and by chance several in a
 * row: at 512 frames for nearly twenty blocks. A filled frame counts at once,
 * so the limit only delays the frames of a deck that has no position any
 * more. With no audio written, half a second ends it. */
#define HOLD_BLOCKS 32
#define HOLD_MS 500

/* Whether the group has any of its bits set in from; with to, copies them. */
static int hold_bits(const StandinDev *d, unsigned group, const uint8_t *from, uint8_t *to)
{
    int any = 0;

    for (unsigned i = 0; i < d->holds; i++) {
        for (unsigned at = d->hold[i].at; d->hold[i].group == group && at < d->hold[i].at + d->hold[i].len; at++) {
            uint8_t bits = from[at] & d->hold[i].mask;

            any |= bits;
            if (to) {
                to[at] |= bits;
            }
        }
    }
    return any;
}

static void hold_fields(StandinDev *d, uint8_t *frame)
{
    unsigned deck = frame[d->hold_deck] >> 4 & 7;
    unsigned block = __atomic_load_n(&standin_blocks, __ATOMIC_RELAXED);
    struct timespec now;

    clock_gettime(CLOCK_MONOTONIC, &now);
    for (unsigned group = 0; group < STANDIN_HOLD_GROUPS; group++) {
        uint8_t *last = d->held[deck][group].frame;
        struct timespec *sent = &d->held[deck][group].sent;

        if (hold_bits(d, group, frame, NULL)) {
            memcpy(last, frame, d->size);
            *sent = now;
            d->held[deck][group].block = block;
        } else if (block - d->held[deck][group].block <= HOLD_BLOCKS &&
                   (now.tv_sec - sent->tv_sec) * 1000 + (now.tv_nsec - sent->tv_nsec) / 1000000 < HOLD_MS) {
            hold_bits(d, group, last, frame);
        }
    }
    seal_tx(d, frame, d->hold_crc);
}

static void hold_open(StandinDev *d)
{
    char arg[96], *p = arg;
    unsigned group = 0;

    if (!standin_arg(d->row, "hold", arg, sizeof(arg))) {
        return;
    }
    d->hold_crc = strtoul(p, &p, 0);
    d->hold_deck = strtoul(p + 1, &p, 0);
    for (; *p && d->holds < sizeof(d->hold) / sizeof(d->hold[0]); d->holds++) {
        group += *p == '/';
        d->hold[d->holds].group = group;
        d->hold[d->holds].at = strtoul(p + 1, &p, 0);
        d->hold[d->holds].len = 1;
        d->hold[d->holds].mask = 0xff;
        if (*p == '&') {
            d->hold[d->holds].mask = strtoul(p + 1, &p, 0);
        } else {
            d->hold[d->holds].len = strtoul(p + 1, &p, 0);
        }
    }
}

static void events_open(StandinDev *d)
{
    char arg[96], *p = arg;

    if (!standin_arg(d->row, "events", arg, sizeof(arg))) {
        return;
    }
    d->events_crc = strtoul(p, &p, 0);
    d->events_at = strtoul(p + 1, &p, 0);
    while (*p && d->events < sizeof(d->event) / sizeof(d->event[0])) {
        d->event[d->events].at = strtoul(p + 1, &p, 0);
        d->event[d->events++].len = strtoul(p + 1, &p, 0);
    }
}

/* What the frame before this one still had to say, unless this one says it
 * anew; with frame_lock held. */
static void carry_events(StandinDev *d, uint8_t *frame)
{
    unsigned left = d->mcu_tx[d->events_at] & ~frame[d->events_at];

    if (!left || !sealed(d, d->mcu_tx, d->events_crc)) {
        return;
    }
    for (unsigned i = 0; i < d->events; i++) {
        if (left >> i & 1) {
            memcpy(frame + d->event[i].at, d->mcu_tx + d->event[i].at, d->event[i].len);
        }
    }
    frame[d->events_at] |= left;
    seal_tx(d, frame, d->events_crc);
}

/* Takes the piece out of a frame; with frame_lock held. While the MCU takes
 * none, the oldest go. */
static void queue_piece(StandinDev *d, uint8_t *frame)
{
    const uint8_t *last = d->pieces[(d->pieces_in - 1) % STANDIN_PIECES];

    if (d->queue_count ? !memcmp(frame + d->queue_count, last + d->queue_count - d->queue_at, 2)
                       : !frame[d->queue_at]) {
        return;
    }
    if (d->pieces_in - d->pieces_out == STANDIN_PIECES) {
        d->pieces_out++;
        if (!d->pieces_lost) {
            d->pieces_lost = 1;
            standin_log("standin framelink: unit %u's MCU is %u pieces behind, the oldest are lost\n", d->unit,
                        STANDIN_PIECES);
        }
    }
    memcpy(d->pieces[d->pieces_in++ % STANDIN_PIECES], frame + d->queue_at, d->queue_len);
    memset(frame + d->queue_at, 0, d->queue_len);
    seal_tx(d, frame, d->queue_crc);
}

static void mcu_send(StandinDev *d, const uint8_t *setup)
{
    unsigned swap = d->bits_per_word == 16 ? 1 : d->bits_per_word == 32 ? 3 : 0;
    uint8_t tx[STANDIN_FRAME_MAX];
    uint32_t len;
    uint64_t buf;

    memcpy(&len, setup + 4, sizeof(len));
    memcpy(&buf, setup + 8, sizeof(buf));
    len = (len < d->wire ? len : d->wire) & ~swap;
    memcpy(tx, (const uint8_t *)(uintptr_t)buf, len);
    if (d->holds && len == d->size && sealed(d, tx, d->hold_crc)) {
        hold_fields(d, tx);
    }
    pthread_mutex_lock(&frame_lock);
    if (d->events && len == d->size && sealed(d, tx, d->events_crc)) {
        carry_events(d, tx);
    }
    if (d->queue_len && len == d->size && sealed(d, tx, d->queue_crc)) {
        queue_piece(d, tx);
    }
    memcpy(d->mcu_tx, tx, len);
    if (d->mcu_len || !pthread_create(&d->mcu_thread, NULL, mcu_link, d)) {
        d->mcu_len = len;
    }
    pthread_mutex_unlock(&frame_lock);
}

/* How long the host may take to make room for the rest of a controls frame. */
#define CONTROLS_MS 20

/* The controls frame to the host, whole: a frame cut short would shift the
 * host's view of every later one. */
static void send_controls(StandinDev *d)
{
    uint8_t frame[STANDIN_FRAME_MAX];
    struct timespec now;
    size_t done;
    ssize_t n;

    clock_gettime(CLOCK_MONOTONIC, &now);
    pthread_mutex_lock(&frame_lock);
    memcpy(frame, d->rx, d->size);
    seen(d);
    pthread_mutex_unlock(&frame_lock);
    /* The host may connect after the first frame. */
    if (now.tv_sec == d->controls_at && !memcmp(frame, d->controls_sent, d->size)) {
        return;
    }
    d->controls_at = now.tv_sec;
    memcpy(d->controls_sent, frame, d->size);
    n = write(d->controls, frame, d->size);
    for (done = n > 0 ? n : d->size; done < d->size; done += n) {
        struct pollfd p = { .fd = d->controls, .events = POLLOUT };

        if (poll(&p, 1, CONTROLS_MS) != 1 || (n = write(d->controls, frame + done, d->size - done)) <= 0) {
            break;
        }
    }
}

/* Into the frame the player is about to read; with frame_lock held. */
static void put_touch(StandinDev *d)
{
    uint8_t sample[STANDIN_TOUCH_SAMPLE];
    uint16_t to[2];

    standin_touch_sample(sample);
    memcpy(to, sample + 2, sizeof(to));
    if (sample[0] && !d->touched) {
        memcpy(d->finger, to, sizeof(to));
    }
    /* A release waits until the finger is where the tablet let go. */
    d->touched = sample[0] || (d->touched && memcmp(d->finger, to, sizeof(to)));
    for (int i = 0; i < 2; i++) {
        int by = to[i] - d->finger[i];

        d->finger[i] += by > d->touch_step ? d->touch_step : by < -d->touch_step ? -d->touch_step : by;
        d->rx[d->touch[i] + d->touch_be] = d->touched ? d->finger[i] & 0xff : 0;
        d->rx[d->touch[i] + !d->touch_be] = d->touched ? d->finger[i] >> 8 : 0;
    }
    seal(d);
}

static void put_lamps(int left, int right, int at, int size, int step)
{
    lamp_shared[lamp_shared_n].unit[0] = left;
    lamp_shared[lamp_shared_n].unit[1] = right;
    lamp_shared[lamp_shared_n].at = at;
    lamp_shared[lamp_shared_n].size = size;
    lamp_shared[lamp_shared_n++].step = step;
}

/* Adds one range of a lamps= list, or its GPIO pins; returns its bytes, 0 if
 * it is not one or does not fit in `room`. */
static int add_lamps(const char *text, int room)
{
    const int most = sizeof(lamp_shared) / sizeof(lamp_shared[0]);
    int left = -1, right = -1, at, size, step = 0, used = 0, n = 0;

    if (text[0] == 'g') {
        while (n < room && lamp_shared_n < most && sscanf(++text, "%i%n", &at, &used) == 1 && at >= 0) {
            put_lamps(LAMP_PIN, LAMP_PIN, at, 1, 0);
            n++;
            text += used;
            if (*text != '+') {
                break;
            }
        }
        return n;
    }
    if (text[0] == 'u') {
        if (sscanf(++text, "%i%n", &left, &used) != 1) {
            return 0;
        }
        text += used;
        right = left;
        if (text[0] == '+' && sscanf(++text, "%i%n", &right, &used) == 1) {
            text += used;
        }
        if (*text++ != ':' || left < 0 || left >= PANEL_UNITS || right < 0 || right >= PANEL_UNITS) {
            return 0;
        }
    }
    if (sscanf(text, "%i:%i%n", &at, &size, &used) != 2) {
        return 0;
    }
    if (left >= 0 && left == right) {
        step = size;
    }
    if (text[used] == ':' && sscanf(text + used + 1, "%i", &step) != 1) {
        return 0;
    }
    if (at < 0 || at + step < 0 || size <= 0 || size > room || lamp_shared_n == most) {
        return 0;
    }
    put_lamps(left, right, at, size, step);
    return size;
}

static void framelink_open(StandinDev *d)
{
    static pthread_once_t panel_once = PTHREAD_ONCE_INIT;
    char idle[2 * STANDIN_FRAME_MAX + 1] = "", lamps[192], mcu[64], controls[64], touch[24], queue[24];
    char mculamps[64] = "";

    d->bits_per_word = 8;
    d->mcu = d->controls = -1;
    d->unit = standin_arg_ul(d->row, "unit", 0);
    d->size = standin_arg_ul(d->row, "size", 0);
    d->crc_at = standin_arg_ul(d->row, "crc", 0);
    d->crc_len = standin_arg_ul(d->row, "crc_len", d->crc_at);
    d->crc_swap32 = standin_arg_ul(d->row, "crc_swap32", 0);
    d->crc_be = standin_arg_ul(d->row, "crc_be", 0) != 0;
    d->period = standin_arg_ul(d->row, "period", 0);
    d->on_change = standin_arg_ul(d->row, "on_change", 0);
    d->wire = standin_arg_ul(d->row, "wire", d->size);
    if (d->wire < d->size || d->wire > STANDIN_FRAME_MAX) {
        d->wire = d->size;
    }
    if (d->size > STANDIN_FRAME_MAX || d->crc_at + 2 > d->size || d->crc_len > d->crc_at) {
        standin_log("standin %s: frame size 0x%x with its CRC at 0x%x over 0x%x bytes does not fit\n",
                    d->row->path, d->size, d->crc_at, d->crc_len);
        d->size = d->crc_at = d->crc_len = 0;
        return;
    }
    standin_arg(d->row, "idle", idle, sizeof(idle));
    for (unsigned i = 0; i < d->crc_len && idle[2 * i] && idle[2 * i + 1]; i++) {
        sscanf(idle + 2 * i, "%2hhx", &d->rx[i]);
    }
    seal(d);
    if (standin_arg(d->row, "mcu", mcu, sizeof(mcu))) {
        d->mcu = open(mcu, O_RDWR | O_NONBLOCK | O_CLOEXEC);
        standin_log("standin %s: MCU on %s%s\n", d->row->path, mcu, d->mcu < 0 ? ", which does not open" : "");
    }
    hold_open(d);
    events_open(d);
    if (standin_arg(d->row, "queue", queue, sizeof(queue)) &&
        sscanf(queue, "%i:%i+%i:%i", &d->queue_crc, &d->queue_at, &d->queue_len, &d->queue_count) >= 3 &&
        d->queue_len > (int)sizeof(d->pieces[0])) {
        d->queue_len = 0;
    }
    if (d->mcu >= 0 && standin_arg(d->row, "controls", controls, sizeof(controls))) {
        standin_arg(d->row, "mculamps", mculamps, sizeof(mculamps));
        standin_lamps_open(&d->lamps, mculamps);
        d->controls = open(controls, (d->lamps.size ? O_RDWR : O_WRONLY) | O_NONBLOCK | O_CLOEXEC);
        standin_log("standin %s: controls to %s%s\n", d->row->path, controls,
                    d->controls < 0 ? ", which does not open" : "");
    }
    if (standin_arg(d->row, "lamps", lamps, sizeof(lamps)) &&
        sscanf(lamps, "%15[^:]:%i:%i", lamp_tag, &lamp_at, &lamp_size) == 3 &&
        lamp_at >= 0 && lamp_size > 0 && lamp_size <= STANDIN_FRAME_MAX) {
        int size = lamp_size;

        for (const char *p = strchr(lamps, ','); p; p = strchr(p + 1, ',')) {
            size += add_lamps(p + 1, STANDIN_FRAME_MAX - size);
        }
        lamp_total = size;
        lamp_row = d->row;
    }
    if (standin_arg(d->row, "touch", touch, sizeof(touch)) &&
        sscanf(touch, "%i:%i:%i", &d->touch[0], &d->touch[1], &d->touch_step) == 3) {
        d->touch_be = standin_arg_ul(d->row, "touch_be", 0) != 0;
        standin_touch_start(d->row);
    }
    if (d->period) {
        pthread_t t;

        if (d->mcu >= 0) {
            link_waits();
        }
        pthread_create(&t, NULL, frame_clock, d);
    }
    pthread_once(&panel_once, panel_start);
}

static void framelink_close(StandinDev *d)
{
    uint32_t linked;

    pthread_mutex_lock(&frame_lock);
    linked = d->mcu_len;
    pthread_mutex_unlock(&frame_lock);
    if (linked) {
        shutdown(d->peer, SHUT_RDWR);
        pthread_join(d->mcu_thread, NULL);
    }
    if (d->mcu >= 0) {
        close(d->mcu);
    }
    if (d->controls >= 0) {
        close(d->controls);
    }
}

static int framelink_ioctl(StandinDev *d, unsigned long req, void *arg)
{
    static const uint8_t tick = 1;
    uint8_t setup[16];
    int answered;

    switch ((uint32_t)req) {
    case 0x40107000:
        /* One TX frame, {u32 0x01000000, u32 len, u64 buf}; each answers one RX,
         * until an MCU's own answers do. */
        memcpy(setup, arg, sizeof(setup));
        if (d->writes++ < 2) {
            char hex[3 * sizeof(setup) + 1];

            for (size_t i = 0; i < sizeof(setup); i++) {
                sprintf(hex + 3 * i, " %02x", setup[i]);
            }
            standin_log("standin %s tx%s\n", d->row->path, hex);
        }
        if (d->unit < PANEL_UNITS) {
            uint64_t buf;
            uint32_t len;

            memcpy(&len, setup + 4, sizeof(len));
            memcpy(&buf, setup + 8, sizeof(buf));
            len = len < STANDIN_FRAME_MAX ? len : STANDIN_FRAME_MAX;
            pthread_mutex_lock(&frame_lock);
            memcpy(unit_tx[d->unit], (const uint8_t *)(uintptr_t)buf, len);
            unit_tx_len[d->unit] = len;
            pthread_mutex_unlock(&frame_lock);
        }
        if (d->row == lamp_row) {
            report_lamps(setup);
        }
        standin_joglcd_tx(d->unit, setup);
        if (d->mcu >= 0) {
            mcu_send(d, setup);
        }
        if (d->controls >= 0) {
            send_controls(d);
            if (d->lamps.size) {
                standin_lamps_read(&d->lamps, d->controls);
            }
        }
        pthread_mutex_lock(&frame_lock);
        answered = d->answered;
        pthread_mutex_unlock(&frame_lock);
        if (!d->period && !d->on_change && !answered) {
            send(d->peer, &tick, 1, MSG_DONTWAIT);
        }
        return 0;
    case 0x80017006:
        /* Asked after every frame read, before the TX; the MCU never flags anything. */
        *(uint8_t *)arg = 0;
        return 0;
    case 0x80017001:
        *(uint8_t *)arg = d->timer_status;
        return 0;
    case 0x40017001:
        d->timer_status = *(uint8_t *)arg;
        standin_log("standin %s timer_status %u\n", d->row->path, d->timer_status);
        return 0;
    case 0x80047002:
        *(uint32_t *)arg = d->reg2;
        return 0;
    case 0x40047002:
        d->reg2 = *(uint32_t *)arg;
        standin_log("standin %s reg2 %u\n", d->row->path, d->reg2);
        return 0;
    case 0x80027003:
        *(uint16_t *)arg = d->bits_per_word;
        return 0;
    case 0x40027003:
        d->bits_per_word = *(uint16_t *)arg;
        standin_log("standin %s bits_per_word %u\n", d->row->path, d->bits_per_word);
        return 0;
    case 0x80047004:
        *(uint32_t *)arg = d->reg4;
        return 0;
    case 0x40047004:
        d->reg4 = *(uint32_t *)arg;
        standin_log("standin %s reg4 %u\n", d->row->path, d->reg4);
        return 0;
    }
    return -1;
}

static ssize_t framelink_read(StandinDev *d, int fd, void *buf, size_t n)
{
    uint8_t drain[64];

    if (d->period) {
        struct pollfd p = { .fd = fd, .events = POLLIN };

        poll(&p, 1, -1);
    }
    while (recv(fd, drain, sizeof(drain), MSG_DONTWAIT) > 0) {
    }
    if (n > d->size) {
        n = d->size;
    }
    pthread_mutex_lock(&frame_lock);
    if (d->touch[0]) {
        put_touch(d);
    }
    memcpy(buf, d->answered ? d->answer : d->rx, n);
    /* With controls= the presses are the host's to read, and it has them
     * once send_controls() has sent the frame. */
    if (d->controls < 0) {
        seen(d);
    }
    pthread_mutex_unlock(&frame_lock);
    return n;
}

const StandinKind standin_framelink = {
    .kind = "framelink",
    .open = framelink_open,
    .close = framelink_close,
    .ioctl = framelink_ioctl,
    .read = framelink_read,
};
