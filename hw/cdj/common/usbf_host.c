/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "qemu/error-report.h"
#include "cdj_usbf.h"
#include "cdj_getenv.h"
#include "cdj_panelkeys.h"
#include "qemu/timer.h"
#include "qemu/main-loop.h"
#include "hw/usb/usb.h"
/*
 * A host on the rear USB port. It enumerates the deck the way a PC does and
 * then relays the MIDI and HID endpoints over UDP, so a program on the
 * desktop can be the application (scripts/net/usb_midi_port.py).
 *
 *   CDJ_USBF_HOST=<port>   plug the host in; packets go to 127.0.0.1:<port>
 *
 * One datagram per packet, both ways: byte 0 is the endpoint address, the
 * rest the payload. The host's replies come back to the sending socket. A
 * deck -> host datagram has the guest's virtual time in nanoseconds, 8 bytes
 * little-endian, between the endpoint byte and the payload, so the receiver can
 * replay the packets at the deck's own pace however unevenly the emulator ran.
 * Byte 0 = 0 is a line of text about the port itself, without the time:
 *
 *   configured vid=2b73 pid=0005 midi_in=85 midi_out=04 hid_in=83 hid_out=02
 *   detached
 *
 * "configured" is repeated every second, for a program started later. An
 * endpoint the deck does not have reads 00.
 *
 * Once configured, endpoint byte 0x80 runs a control transfer on the deck for
 * the program (scripts/net/usbip_server.py hands the deck to a USB/IP client
 * with it). Host -> deck: the 8 setup bytes, then the data of an OUT request.
 * Deck -> host: the time, one status byte (0 done, 1 stalled or no answer) and
 * the data of an IN request.
 */
#define CDJ_USBF_HOST_ENV "CDJ_USBF_HOST"
#define CONTROL_EP 0x80
/* A report descriptor is well under this; the NXS2's own is 52 bytes. */
#define HID_DESC_MAX 512

enum { HOST_DETACHED, HOST_SETTLE, HOST_ENUMERATE, HOST_CONFIGURED, HOST_FAILED };
enum { XFER_SETUP, XFER_DATA, XFER_STATUS };
/* The enumeration, one control transfer per step. */
enum {
    STEP_DEVICE_DESC, STEP_SET_ADDRESS, STEP_CONFIG_HEAD, STEP_CONFIG_DESC,
    STEP_SET_CONFIG, STEP_HID_DESC,
};

typedef struct {
    const CdjUsbfOps *ops;
    void *dev;
    QEMUTimer *timer;
    int fd;
    unsigned state, step;
    int64_t since_ms;               /* when the state or the transfer began */
    int64_t told_ms;

    uint8_t setup[8];
    unsigned stage;
    uint8_t data[1024];             /* the transfer's IN data stage */
    unsigned len;

    uint16_t vid, pid;
    uint8_t maxp0, config;
    uint8_t midi_in, midi_out, hid_in, hid_out, hid_if;
    uint8_t hid_desc[HID_DESC_MAX];
    unsigned hid_desc_len;

    uint8_t out[1 + 1024];          /* a host->deck datagram not yet taken */
    int out_len;
    bool relaying;                  /* out holds a control transfer, running */
    bool stalled;
} CdjUsbfHost;

static void cdj_usbf_host_request(CdjUsbfHost *h, uint8_t type, uint8_t request,
                                  uint16_t value, uint16_t length)
{
    h->setup[0] = type;
    h->setup[1] = request;
    stw_le_p(h->setup + 2, value);
    stw_le_p(h->setup + 4, 0);
    stw_le_p(h->setup + 6, length);
    h->stage = XFER_SETUP;
    h->since_ms = qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL);
}

/* Advance the control transfer by one token; true when it has completed.
 * A NAK is simply tried again on the next tick. The data of an OUT request
 * is in h->out after the datagram's endpoint byte and the setup bytes. */
static bool cdj_usbf_host_control(CdjUsbfHost *h)
{
    unsigned want = lduw_le_p(h->setup + 6);
    bool in = h->setup[0] & USB_DIR_IN;
    int n;

    switch (h->stage) {
    case XFER_SETUP:
        if (h->ops->setup(h->dev, h->setup) < 0) {
            return false;
        }
        h->len = 0;
        h->stage = want ? XFER_DATA : XFER_STATUS;
        return false;
    case XFER_DATA:
        if (!in) {
            unsigned chunk = MIN(want - h->len, h->maxp0 ? h->maxp0 : 8);

            n = h->ops->out(h->dev, 0, h->out + 9 + h->len, chunk);
            h->stalled = n == CDJ_USBF_STALL;
            if (n >= 0) {
                h->len += chunk;
                h->stage = h->len < want ? XFER_DATA : XFER_STATUS;
            }
            return false;
        }
        n = h->ops->in(h->dev, 0, h->data + h->len, want - h->len);
        h->stalled = n == CDJ_USBF_STALL;
        if (n < 0) {
            return false;
        }
        h->len += n;
        /* A short packet ends the data stage; before the device descriptor
         * has been read the packet size is unknown. */
        if (h->len < want && n && (!h->maxp0 || n == h->maxp0)) {
            return false;
        }
        h->stage = XFER_STATUS;
        return false;
    default:
        n = in && want ? h->ops->out(h->dev, 0, NULL, 0)
                       : h->ops->in(h->dev, 0, NULL, 0);
        h->stalled = n == CDJ_USBF_STALL;
        return n >= 0;
    }
}

/* The MIDI streaming interface's bulk endpoints and the HID interface's
 * interrupt endpoints, from the configuration descriptor. */
static void cdj_usbf_host_parse(CdjUsbfHost *h)
{
    unsigned off, class = 0, subclass = 0, iface = 0;

    for (off = 0; off + 2 <= h->len && h->data[off]; off += h->data[off]) {
        const uint8_t *d = h->data + off;
        uint8_t *ep = NULL;

        if (d[1] == USB_DT_INTERFACE && off + 9 <= h->len) {
            class = d[5];
            subclass = d[6];
            iface = d[2];
        } else if (d[1] == USB_DT_ENDPOINT && off + 4 <= h->len) {
            bool in = d[2] & USB_DIR_IN;

            if (class == USB_CLASS_AUDIO && subclass == 3) {
                ep = in ? &h->midi_in : &h->midi_out;
            } else if (class == USB_CLASS_HID) {
                ep = in ? &h->hid_in : &h->hid_out;
                h->hid_if = iface;
            }
            if (ep && !*ep) {
                *ep = d[2];
            }
        }
    }
}

static void cdj_usbf_host_tell(CdjUsbfHost *h)
{
    char msg[96];
    int n;

    msg[0] = 0;
    if (h->state == HOST_CONFIGURED) {
        n = snprintf(msg + 1, sizeof(msg) - 1, "configured vid=%04x pid=%04x "
                     "midi_in=%02x midi_out=%02x hid_in=%02x hid_out=%02x",
                     h->vid, h->pid, h->midi_in, h->midi_out, h->hid_in,
                     h->hid_out);
    } else {
        n = snprintf(msg + 1, sizeof(msg) - 1, "detached");
    }
    (void)send(h->fd, msg, n + 1, 0);
    if (h->state == HOST_CONFIGURED && h->hid_desc_len) {
        /* The descriptor is static: same line every time, so a bridge started
         * later still gets it. */
        char line[1 + 9 + 2 * HID_DESC_MAX], *p = line + 1 + 9;
        unsigned i;

        line[0] = 0;
        memcpy(line + 1, "hid_desc=", 9);
        for (i = 0; i < h->hid_desc_len; i++) {
            p += sprintf(p, "%02x", h->hid_desc[i]);
        }
        (void)send(h->fd, line, p - line, 0);
    }
    h->told_ms = qemu_clock_get_ms(QEMU_CLOCK_REALTIME);
}

static void cdj_usbf_host_next_step(CdjUsbfHost *h)
{
    switch (h->step++) {
    case STEP_DEVICE_DESC:
        h->maxp0 = h->data[7];
        h->vid = lduw_le_p(h->data + 8);
        h->pid = lduw_le_p(h->data + 10);
        cdj_usbf_host_request(h, 0x00, USB_REQ_SET_ADDRESS, 1, 0);
        break;
    case STEP_SET_ADDRESS:
        cdj_usbf_host_request(h, USB_DIR_IN, USB_REQ_GET_DESCRIPTOR,
                              USB_DT_CONFIG << 8, 9);
        break;
    case STEP_CONFIG_HEAD:
        cdj_usbf_host_request(h, USB_DIR_IN, USB_REQ_GET_DESCRIPTOR,
                              USB_DT_CONFIG << 8,
                              MIN(lduw_le_p(h->data + 2), sizeof(h->data)));
        break;
    case STEP_CONFIG_DESC:
        h->config = h->data[5];
        cdj_usbf_host_parse(h);
        cdj_usbf_host_request(h, 0x00, USB_REQ_SET_CONFIGURATION, h->config, 0);
        break;
    case STEP_SET_CONFIG:
        if (h->hid_in || h->hid_out) {
            /* GET_DESCRIPTOR(report) for the bridge's virtual device */
            cdj_usbf_host_request(h, USB_DIR_IN | USB_RECIP_INTERFACE,
                                  USB_REQ_GET_DESCRIPTOR,
                                  0x22 << 8, HID_DESC_MAX);
            stw_le_p(h->setup + 4, h->hid_if);   /* wIndex = the HID interface */
            break;
        }
        h->state = HOST_CONFIGURED;
        info_report("usb host: deck %04x:%04x configured, MIDI in 0x%02x "
                    "out 0x%02x, HID in 0x%02x out 0x%02x", h->vid, h->pid,
                    h->midi_in, h->midi_out, h->hid_in, h->hid_out);
        cdj_usbf_host_tell(h);
        break;
    case STEP_HID_DESC:
        memcpy(h->hid_desc, h->data, MIN(h->len, sizeof(h->hid_desc)));
        h->hid_desc_len = MIN(h->len, sizeof(h->hid_desc));
        h->state = HOST_CONFIGURED;
        info_report("usb host: deck %04x:%04x configured, MIDI in 0x%02x "
                    "out 0x%02x, HID in 0x%02x out 0x%02x, report "
                    "descriptor %u bytes", h->vid, h->pid, h->midi_in,
                    h->midi_out, h->hid_in, h->hid_out, h->hid_desc_len);
        cdj_usbf_host_tell(h);
        break;
    }
}

/* Run a control transfer a program asked for, and tell it how it went. */
static void cdj_usbf_host_relay_control(CdjUsbfHost *h)
{
    bool in = h->setup[0] & USB_DIR_IN;
    bool done = cdj_usbf_host_control(h);
    uint8_t pkt[1 + 8 + 1 + 1024];

    if (!done && !h->stalled
        && qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL) - h->since_ms <= 5000) {
        return;
    }
    pkt[0] = CONTROL_EP;
    stq_le_p(pkt + 1, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL));
    pkt[9] = !done;
    if (done && in) {
        memcpy(pkt + 10, h->data, h->len);
    }
    (void)send(h->fd, pkt, 10 + (done && in ? h->len : 0), 0);
    h->relaying = false;
    h->out_len = 0;
}

/* Poll the IN endpoints and deliver what the desktop sent. A full-speed
 * frame carries at most 19 64-byte bulk packets. */
static void cdj_usbf_host_relay(CdjUsbfHost *h)
{
    const uint8_t in[] = { h->midi_in, h->hid_in };
    uint8_t pkt[1 + 8 + 1024];
    unsigned i, k;
    int n;

    for (i = 0; i < ARRAY_SIZE(in); i++) {
        for (k = 0; in[i] && k < 19; k++) {
            n = h->ops->in(h->dev, in[i] & 0x0f, pkt + 9, sizeof(pkt) - 9);
            if (n < 0) {
                break;
            }
            if (n) {
                pkt[0] = in[i];
                stq_le_p(pkt + 1, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL));
                (void)send(h->fd, pkt, n + 9, 0);
            }
        }
    }

    if (h->relaying) {
        cdj_usbf_host_relay_control(h);
        return;
    }
    if (h->out_len <= 0) {
        h->out_len = recv(h->fd, h->out, sizeof(h->out), 0);
    }
    if (h->out_len >= 9 && h->out[0] == CONTROL_EP) {
        memcpy(h->setup, h->out + 1, 8);
        h->stage = XFER_SETUP;
        h->stalled = false;
        h->since_ms = qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL);
        h->relaying = true;
    } else if (h->out_len > 0) {
        if (!h->out[0] || (h->out[0] & USB_DIR_IN)
            || h->ops->out(h->dev, h->out[0] & 0x0f, h->out + 1,
                           h->out_len - 1) != CDJ_USBF_NAK) {
            h->out_len = 0;
        }
    }
}

static void cdj_usbf_host_tick(void *opaque)
{
    CdjUsbfHost *h = opaque;
    int64_t now = qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL);

    if (h->state != HOST_DETACHED && h->state != HOST_FAILED
        && !h->ops->attached(h->dev)) {
        h->state = HOST_DETACHED;
        cdj_usbf_host_tell(h);
    }

    switch (h->state) {
    case HOST_DETACHED:
        if (h->ops->attached(h->dev)) {
            h->state = HOST_SETTLE;
            h->since_ms = now;
        }
        break;
    case HOST_SETTLE:
        /* USB 2.0 7.1.7.3: 100 ms for the connection to settle. */
        if (now - h->since_ms >= 100) {
            h->ops->bus_reset(h->dev);
            h->maxp0 = h->midi_in = h->midi_out = h->hid_in = h->hid_out = 0;
            h->hid_desc_len = 0;
            h->step = STEP_DEVICE_DESC;
            h->state = HOST_ENUMERATE;
            cdj_usbf_host_request(h, USB_DIR_IN, USB_REQ_GET_DESCRIPTOR,
                                  USB_DT_DEVICE << 8, 18);
        }
        break;
    case HOST_ENUMERATE:
        if (cdj_usbf_host_control(h)) {
            cdj_usbf_host_next_step(h);
        } else if (now - h->since_ms > 5000) {
            warn_report("usb host: the deck did not answer request 0x%02x "
                        "(enumeration step %u)", h->setup[1], h->step);
            h->state = HOST_FAILED;
        }
        break;
    case HOST_CONFIGURED:
        cdj_usbf_host_relay(h);
        if (qemu_clock_get_ms(QEMU_CLOCK_REALTIME) - h->told_ms >= 1000) {
            cdj_usbf_host_tell(h);
        }
        break;
    }

    timer_mod(h->timer, now + 1);
}

void cdj_usbf_host_init_ops(const CdjUsbfOps *ops, void *opaque)
{
    const char *port = getenv(CDJ_USBF_HOST_ENV);
    CdjUsbfHost *h = g_new0(CdjUsbfHost, 1);

    h->ops = ops;
    h->dev = opaque;
    h->fd = cdj_panelsock_connect(port);
    if (h->fd < 0) {
        warn_report("usb host: no UDP socket for %s=%s", CDJ_USBF_HOST_ENV,
                    port);
    } else {
        info_report("usb host: plugged into the rear USB port, packets to "
                    "udp %u", cdj_panelsock_port(port));
    }
    h->ops->vbus(h->dev, true);
    h->timer = timer_new_ms(QEMU_CLOCK_VIRTUAL, cdj_usbf_host_tick, h);
    timer_mod(h->timer, qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL) + 1);
}
