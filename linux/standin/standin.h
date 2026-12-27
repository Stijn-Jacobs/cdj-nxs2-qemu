/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef STANDIN_H
#define STANDIN_H

#include <pthread.h>
#include <time.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

#define STANDIN_MAX_FD 1024
#define STANDIN_MAX_ROWS 128
#define STANDIN_FRAME_MAX 0x100
/* Two whole loads of the XDJ-AZ, with room to spare: it sends about 370 pieces
 * for a track, its waveform and its artwork, once and in about two seconds,
 * and the MCU's emulator may stand still that long. A power of two. */
#define STANDIN_PIECES 1024
#define STANDIN_HOLD_GROUPS 2

/* One row of /etc/cdj-standin.tbl: name path kind key=value... */
typedef struct {
    char name[32];
    char path[64];
    char kind[16];
    char args[512];
} StandinRow;

/*
 * The lamp frames an MCU answers its panel with, as the host's mixer panel
 * program sends them back on the controls port (kinds/mixpanel.c):
 * <tag>:<size>:<n>, the first n bytes of each <size>-byte frame published on
 * the panel port as "<tag> state pnl <hex>", when they change and once a second.
 */
typedef struct StandinLamps {
    char tag[32];
    unsigned size, n, have;
    int got;
    uint8_t pending[2 * STANDIN_FRAME_MAX], latest[STANDIN_FRAME_MAX], shown[STANDIN_FRAME_MAX];
    time_t at;
} StandinLamps;

typedef struct StandinDev StandinDev;

/* Hooks a kind leaves NULL: ioctls fail, reads return end of file, writes are taken and logged. */
typedef struct {
    const char *kind;
    void (*open)(StandinDev *d);
    void (*close)(StandinDev *d);
    int (*ioctl)(StandinDev *d, unsigned long req, void *arg);
    ssize_t (*read)(StandinDev *d, int fd, void *buf, size_t n);
    ssize_t (*write)(StandinDev *d, const void *buf, size_t n);
    void *(*mmap)(StandinDev *d, void *addr, size_t len, int prot);
    /* A chip on the MDIO bus of the network interface the row's path names:
     * SIOCGMIIREG/SIOCSMIIREG on any socket, with the ifreq in arg. */
    int (*mii)(const StandinRow *row, unsigned long req, void *arg);
} StandinKind;

#define SIOCGMIIREG 0x8948
#define SIOCSMIIREG 0x8949

/* An open stand-in device: the player holds one end of a socket pair, so
 * close, poll and fcntl behave; a byte queued on the peer end makes it poll
 * readable. */
struct StandinDev {
    const StandinRow *row;
    const StandinKind *kind;
    int peer;
    unsigned reads, writes;

    /* framelink */
    unsigned unit, size, crc_at, crc_len, crc_swap32, crc_be, period, on_change;
    unsigned wire;              /* the bytes an MCU's transfer clocks each way */
    int mcu, controls;
    StandinLamps lamps;         /* mcu's, off the controls port; size 0 without */
    uint8_t controls_sent[STANDIN_FRAME_MAX];
    time_t controls_at;
    int touch[2], touch_step, touch_be;   /* where the frame carries the touch panel's x and y, 0 for none */
    uint16_t finger[2];         /* the counts it carries now */
    int touched;
    pthread_t mcu_thread;       /* runs from the player's first TX frame, mcu_len then set */
    uint8_t mcu_tx[STANDIN_FRAME_MAX]; /* that frame or the newest since */
    uint32_t mcu_len;
    unsigned hold_crc, hold_deck, holds;
    struct {                    /* hold='s fields, mask the bits that count */
        unsigned at, len, group;
        uint8_t mask;
    } hold[8];
    struct {                    /* each deck's last frame that had any of a group */
        uint8_t frame[STANDIN_FRAME_MAX];
        struct timespec sent;
        unsigned block;
    } held[8][STANDIN_HOLD_GROUPS];
    unsigned events_crc, events_at, events;
    struct {                    /* events='s fields */
        unsigned at, len;
    } event[8];
    int queue_crc, queue_at, queue_len, queue_count;
    uint8_t pieces[STANDIN_PIECES][72]; /* queue='s pieces the MCU has yet to get */
    unsigned pieces_in, pieces_out;
    int pieces_lost;                    /* the log has said so */
    uint8_t rx[STANDIN_FRAME_MAX];
    uint8_t answer[STANDIN_FRAME_MAX]; /* the MCU's last frame, once answered */
    int answered;
    uint8_t timer_status;
    uint16_t bits_per_word;
    uint32_t reg2, reg4;

    /* gpio: the pin the last seek chose */
    uint8_t byte0;
    off_t pin;

    /* i2creg */
    uint8_t regs[STANDIN_FRAME_MAX];
    unsigned nregs, reg, read_wait_us;
};

extern StandinRow standin_rows[STANDIN_MAX_ROWS];
extern int standin_nrows;
extern StandinDev *standin_devs[STANDIN_MAX_FD];
extern unsigned standin_blocks; /* the audio blocks the player has written */

void standin_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
void *standin_real(const char *sym);
const StandinRow *standin_row(const char *kind);
int standin_arg(const StandinRow *row, const char *key, char *buf, size_t len);
unsigned long standin_arg_ul(const StandinRow *row, const char *key, unsigned long dflt);

extern const StandinKind standin_framelink;
extern const StandinKind standin_gpio;
extern const StandinKind standin_i2creg;
extern const StandinKind standin_console;
extern const StandinKind standin_mem;
extern const StandinKind standin_fbdev;
extern const StandinKind standin_tsc;
extern const StandinKind standin_touch;
extern const StandinKind standin_joglcd;
extern const StandinKind standin_rtl8309n;
extern const StandinKind standin_mixpanel;
void standin_lamps_open(StandinLamps *l, const char *arg);
/* Takes what the port has, without waiting, and publishes the newest frame;
 * what read() returned. */
ssize_t standin_lamps_read(StandinLamps *l, int fd);

/* A mixer panel's controls frame (kinds/mixpanel.c): whether `unit` is its, and then the op applied. */
int standin_mixpanel_put(unsigned unit, unsigned at, long val, const char *op);
void standin_mixpanel_start(void);
/* A GPIO input key: held low while down (a bridge's g<pin> field), and all of them let go. */
void standin_gpio_key(unsigned pin, int down);
void standin_gpio_release_all(void);
/* The level the player last wrote to a GPIO output pin, 0 until it has. */
int standin_gpio_output(unsigned pin);
/* The tablet as a touch panel's counts, for a row with tsc.c's args; the
 * sample is { u8 pressed, pad, u16 x, u16 y }. */
#define STANDIN_TOUCH_SAMPLE 6
void standin_touch_start(const StandinRow *row);
void standin_touch_sample(uint8_t *out);
void standin_joglcd_tx(unsigned unit, const uint8_t *setup);

/* Byte `at` of the frame a sub-MCU unit's link now returns; -1 while no link of that unit is open. */
int standin_frame_byte(unsigned unit, unsigned at);

/* One line back on the panel port (the lamp relay and the audio meters both
 * publish state this way); dropped while the port is closed or not writable. */
void standin_panel_post(const char *line);

const char *standin_mailbox(const char *path, char *buf, size_t len, int *flags);
void standin_patch_all(void);
void standin_loading(void);

#endif
