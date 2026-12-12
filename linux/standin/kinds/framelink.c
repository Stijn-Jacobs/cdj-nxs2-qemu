/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * framelink: a sub-MCU on Pioneer's subucom_spi driver. The player sends one
 * frame per TX ioctl and reads one frame back; the frame read is the row's
 * idle frame, sealed with a CRC-16/X-25 stored little-endian at crc=, with the
 * changes the host sends on the panel row's port applied.
 *
 * Row args: unit=<n> size=<frame bytes> crc=<offset> idle=<hex bytes>, and
 *   crc_len=<n>     the CRC covers the first n bytes (default: all before crc=)
 *   crc_swap32=1    ... read as byte-swapped 32-bit words, as the i.MX6
 *                   players compute it
 *   crc_be=1        the CRC is stored big-endian, as the CDJ-1500X reads it
 *   period=<us>     the MCU sends a frame every period: the link turns
 *                   readable once a period and a read waits for it, for a
 *                   player that waits for the MCU's frame before it sends
 *                   its own
 *   mcu=<port>      the MCU's own firmware answers, in an emulator on the
 *                   host: each TX frame goes out on this virtio-serial port
 *                   as the SPI wire carries it (a 16-bit word high byte
 *                   first), and the bytes the MCU shifts back meanwhile are
 *                   the next frame read; the idle frame stands until the
 *                   first answer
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
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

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

static void seal(StandinDev *d)
{
    uint8_t swapped[STANDIN_FRAME_MAX];
    const uint8_t *body = d->rx;
    uint16_t crc;

    if (d->crc_swap32) {
        for (unsigned i = 0; i < d->crc_len; i++) {
            swapped[i] = d->rx[(i & ~3u) + 3 - (i & 3)];
        }
        body = swapped;
    }
    crc = crc_x25(body, d->crc_len);

    d->rx[d->crc_at + d->crc_be] = crc & 0xff;
    d->rx[d->crc_at + !d->crc_be] = crc >> 8;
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
 * low bits of the next), w16 a little-endian word, add16 adds to one, f<mask>
 * (f0x30) writes val into the bits of the mask, shifted down to its lowest set
 * bit, and leaves the rest of the byte, for a selector that shares its byte.
 * When the bridge disconnects, the keys it held are
 * released and each unit row's rest= bytes return to their idle values.
 *
 * A framelink row with lamps=<tag>:<offset>:<size> sends the lamps back on the
 * same port: each TX frame's blocks of <size> bytes from <offset>, one per
 * deck, as "<tag><deck> state pnl <hex>", when they change and once a second.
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

static const StandinRow *lamp_row;
static char lamp_tag[16];
static int lamp_at, lamp_size;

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
            seal(d);
        }
    }
    pthread_mutex_unlock(&frame_lock);
}

/* The mask of an f<mask> op, 0 when op is not one. */
static unsigned field_mask(const char *op)
{
    char *end;
    unsigned long mask;

    if (op[0] != 'f' || !op[1]) {
        return 0;
    }
    mask = strtoul(op + 1, &end, 0);
    return *end || mask > 0xff ? 0 : mask;
}

static void put(unsigned unit, unsigned at, long val, const char *op)
{
    unsigned width = strcmp(op, "w10") && strcmp(op, "w16") && strcmp(op, "add16") ? 1 : 2;

    if (unit >= PANEL_UNITS || at + width > STANDIN_FRAME_MAX) {
        return;
    }
    pthread_mutex_lock(&frame_lock);
    for (int fd = 0; fd < STANDIN_MAX_FD; fd++) {
        StandinDev *d = standin_devs[fd];
        uint8_t *f;

        if (!d || d->kind != &standin_framelink || d->unit != unit || at + width > d->crc_len) {
            continue;
        }
        f = d->rx;
        if (!strcmp(op, "hold")) {
            f[at] |= val;
        } else if (!strcmp(op, "rel")) {
            f[at] &= ~(val & ~latch[unit].unseen[at]);
        } else if (!strcmp(op, "w8")) {
            f[at] = val;
        } else if (!strcmp(op, "add8")) {
            f[at] = f[at] + val < 0 ? 0 : f[at] + val > 0xff ? 0xff : f[at] + val;
        } else if (field_mask(op)) {
            unsigned mask = field_mask(op);

            f[at] = (f[at] & ~mask) | ((val * (mask & -mask)) & mask);
        } else if (!strcmp(op, "w10")) {
            f[at] = val & 0xff;
            f[at + 1] = (f[at + 1] & ~3) | ((val >> 8) & 3);
        } else {
            uint16_t v = !strcmp(op, "w16") ? val : (f[at] | f[at + 1] << 8) + val;

            f[at] = v & 0xff;
            f[at + 1] = v >> 8;
        }
        seal(d);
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
        (strcmp(op, "hold") && strcmp(op, "rel") && strcmp(op, "w8") && strcmp(op, "add8") &&
         strcmp(op, "w10") && strcmp(op, "w16") && strcmp(op, "add16") && !field_mask(op))) {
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
                seal(o);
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
        seal(d);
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

static void report_lamps(const uint8_t *setup)
{
    static uint8_t last[2][STANDIN_FRAME_MAX];
    static time_t sent;
    char line[32 + 2 * STANDIN_FRAME_MAX];
    struct timespec now;
    const uint8_t *tx;
    uint32_t len;
    uint64_t buf;
    int stale;

    memcpy(&len, setup + 4, sizeof(len));
    memcpy(&buf, setup + 8, sizeof(buf));
    tx = (const uint8_t *)(uintptr_t)buf;
    clock_gettime(CLOCK_MONOTONIC, &now);
    stale = now.tv_sec != sent;
    pthread_mutex_lock(&panel_lock);
    for (int deck = 0; deck < 2 && panel_fd >= 0 && (uint32_t)(lamp_at + lamp_size * (deck + 1)) <= len; deck++) {
        const uint8_t *block = tx + lamp_at + lamp_size * deck;
        struct pollfd p = { .fd = panel_fd, .events = POLLOUT };
        int n;

        if (!stale && !memcmp(block, last[deck], lamp_size)) {
            continue;
        }
        if (poll(&p, 1, 0) != 1 || p.revents != POLLOUT) {
            break;
        }
        memcpy(last[deck], block, lamp_size);
        n = snprintf(line, sizeof(line), "%s%d state pnl ", lamp_tag, deck + 1);
        for (int i = 0; i < lamp_size; i++) {
            n += sprintf(line + n, "%02x", block[i]);
        }
        line[n++] = '\n';
        if (write(panel_fd, line, n) < 0) {
            break;
        }
    }
    pthread_mutex_unlock(&panel_lock);
    if (stale) {
        sent = now.tv_sec;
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

static long now_ms(void)
{
    struct timespec t;

    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000 + t.tv_nsec / 1000000;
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

    if (row) {
        pthread_create(&t, NULL, panel_thread, (void *)row->path);
        if (keys_load()) {
            pthread_create(&t, NULL, keys_thread, NULL);
        }
    }
}

/* The MCU's frame clock: one byte on the link a period, none while the last
 * is unread. A link that stayed readable would starve the i.MX6 players'
 * PanelComPeerLinux thread, which runs its timers, the panel TX among them,
 * only when its epoll_wait times out. */
static void *frame_clock(void *dev)
{
    StandinDev *d = dev;
    int queued;

    for (;;) {
        usleep(d->period);
        if (ioctl(d->peer, SIOCOUTQ, &queued) == 0 && queued == 0) {
            send(d->peer, "", 1, MSG_DONTWAIT);
        }
    }
    return NULL;
}

/* How long the MCU's emulator may take to shift a frame back: the players
 * send one about every 10 ms. */
#define MCU_REPLY_MS 20

/* One TX frame through the MCU's emulator, and its answer into the frame read.
 * The MCU's SPI answers each word it is clocked with one word, so the answers
 * stay in step with the frames by count: an answer that comes too late is
 * skipped as it arrives, never taken for the start of the next one. */
static void mcu_exchange(StandinDev *d, const uint8_t *setup)
{
    uint8_t wire[STANDIN_FRAME_MAX], late[STANDIN_FRAME_MAX];
    struct pollfd p = { .fd = d->mcu, .events = POLLIN };
    unsigned swap = d->bits_per_word == 16 ? 1 : d->bits_per_word == 32 ? 3 : 0;
    const uint8_t *tx;
    uint32_t len;
    uint64_t buf;
    size_t got = 0;
    long deadline, wait;
    ssize_t n;

    memcpy(&len, setup + 4, sizeof(len));
    memcpy(&buf, setup + 8, sizeof(buf));
    tx = (const uint8_t *)(uintptr_t)buf;
    len = len < d->size ? len & ~swap : d->size & ~swap;
    for (uint32_t i = 0; i < len; i++) {
        wire[i] = tx[i ^ swap];
    }
    n = write(d->mcu, wire, len);
    if (n != (ssize_t)len) {
        if (n > 0) {
            d->mcu_late += n;
        }
        return;
    }
    deadline = now_ms() + MCU_REPLY_MS;
    while (got < len && (wait = deadline - now_ms()) > 0 && poll(&p, 1, wait) == 1) {
        if (d->mcu_late) {
            n = read(d->mcu, late, d->mcu_late < sizeof(late) ? d->mcu_late : sizeof(late));
        } else {
            n = read(d->mcu, wire + got, len - got);
        }
        if (n <= 0) {
            break;
        }
        if (d->mcu_late) {
            d->mcu_late -= n;
        } else {
            got += n;
        }
    }
    if (got < len) {
        static unsigned misses;

        d->mcu_late += len - got;
        if (misses++ < 4) {
            standin_log("standin %s: the MCU answered %zu of %u bytes in time\n", d->row->path, got, len);
        }
        return;
    }
    pthread_mutex_lock(&frame_lock);
    for (uint32_t i = 0; i < len; i++) {
        d->rx[i ^ swap] = wire[i];
    }
    pthread_mutex_unlock(&frame_lock);
}

static void framelink_open(StandinDev *d)
{
    static pthread_once_t panel_once = PTHREAD_ONCE_INIT;
    char idle[2 * STANDIN_FRAME_MAX + 1] = "", lamps[48], mcu[64];

    d->bits_per_word = 8;
    d->mcu = -1;
    d->unit = standin_arg_ul(d->row, "unit", 0);
    d->size = standin_arg_ul(d->row, "size", 0);
    d->crc_at = standin_arg_ul(d->row, "crc", 0);
    d->crc_len = standin_arg_ul(d->row, "crc_len", d->crc_at);
    d->crc_swap32 = standin_arg_ul(d->row, "crc_swap32", 0);
    d->crc_be = standin_arg_ul(d->row, "crc_be", 0) != 0;
    d->period = standin_arg_ul(d->row, "period", 0);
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
    if (standin_arg(d->row, "lamps", lamps, sizeof(lamps)) &&
        sscanf(lamps, "%15[^:]:%i:%i", lamp_tag, &lamp_at, &lamp_size) == 3 &&
        lamp_at >= 0 && lamp_size > 0 && lamp_size <= STANDIN_FRAME_MAX) {
        lamp_row = d->row;
    }
    if (d->period) {
        pthread_t t;

        pthread_create(&t, NULL, frame_clock, d);
    }
    pthread_once(&panel_once, panel_start);
}

static int framelink_ioctl(StandinDev *d, unsigned long req, void *arg)
{
    static const uint8_t tick = 1;
    uint8_t setup[16];

    switch ((uint32_t)req) {
    case 0x40107000:
        /* One TX frame, {u32 0x01000000, u32 len, u64 buf}; each answers one RX. */
        memcpy(setup, arg, sizeof(setup));
        if (d->writes++ < 2) {
            char hex[3 * sizeof(setup) + 1];

            for (size_t i = 0; i < sizeof(setup); i++) {
                sprintf(hex + 3 * i, " %02x", setup[i]);
            }
            standin_log("standin %s tx%s\n", d->row->path, hex);
        }
        if (d->row == lamp_row) {
            report_lamps(setup);
        }
        standin_joglcd_tx(d->unit, setup);
        if (d->mcu >= 0) {
            mcu_exchange(d, setup);
        }
        if (!d->period) {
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
    memcpy(buf, d->rx, n);
    seen(d);
    pthread_mutex_unlock(&frame_lock);
    return n;
}

const StandinKind standin_framelink = {
    .kind = "framelink",
    .open = framelink_open,
    .ioctl = framelink_ioctl,
    .read = framelink_read,
};
