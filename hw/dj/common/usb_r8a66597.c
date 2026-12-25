/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "cdj_common.h"
#include "cdj_getenv.h"
#include "usb_r8a66597.h"
#include "qemu/timer.h"
#include "hw/usb/usb.h"
/*
 * Renesas R8A66597-family USB host controller, in the SH7724 (0xA4D80000) and
 * the SH7763 (0xFE400000). QEMU has no model for it, so
 * this is a small single-port HCD that connects the firmware to a QEMU USB
 * device (normally usb-storage for the media stick).
 *
 *   CDJ_USB_DEBUG=1      log every register access and transfer
 *   CDJ_USB_TRACE=1      log which blocks of the stick the player reads and writes
 *                        (a path: into that file), for scripts/dev/debug/usb_trace.py
 *   CDJ_USB_ATTACH=1     report the port occupied even with no device
 *   CDJ_USB_ATTACH_MS=n  delay before the attach interrupt (default 500, or
 *                        0 for the first arm on a usb_attach_at_boot board)
 */
/* INTENB1/INTSTS1 bit 14: bus change -- the device-attached notification. */
#define CDJ_USB_BCHG     0x4000
/* INTSTS1 bit 4: the setup transaction was ACKed by the device. */
#define CDJ_USB_SACK     0x0010
/* DCPCTR bit 14 SUREQ: send the setup packet; bit 11 SUREQCLR cancels it. */
#define CDJ_USB_SUREQ    0x4000
#define CDJ_USB_SUREQCLR 0x0800

/* DVSTCTR0 bit 6: drive the USB reset condition onto the port. */
#define CDJ_USB_USBRST   0x0040

#define TYPE_CDJ_USB "cdj.usb"
OBJECT_DECLARE_SIMPLE_TYPE(CdjUsbState, CDJ_USB)

struct CdjUsbState {
    SysBusDevice parent_obj;

    MemoryRegion iomem;
    qemu_irq irq;
    USBBus bus;
    USBPort port;
    USBPacket packet;
    QEMUTimer *attach_timer;
    bool attached;                 /* the guest has been told about the device */
    bool in_port_reset;            /* driving USBRST, not losing the device */

    /* Each pipe owns a slice of buffer RAM (partitioned by PIPEBUF); a FIFO
     * window only chooses which slice it looks at. The driver runs a transfer
     * on pipe 1 while CFIFOSEL still names pipe 0, then switches to drain it. */
    struct {
        uint8_t data[1024];
        unsigned len;              /* bytes in the buffer */
        unsigned pos;              /* bytes the guest has read back */
        /* A receiving transfer can outgrow the buffer (multi-sector READ(10)),
         * so it is refilled as the driver drains it: cdj_usb_pipe_fill(). */
        unsigned trn_left;         /* IN transactions still armed, 0 = untracked */
        bool more;                 /* the transfer has not reached its end */
    } buf[CDJ_USB_NR_PIPES];
    /* Which pipe each FIFO window is currently wired to. */
    unsigned port_pipe[CDJ_USB_NR_FIFO_PORTS];
    bool armed_before;             /* the driver armed BCHG once since power-on */

    /* PIPESEL is a window: PIPECFG/PIPEBUF/PIPEMAXP/PIPEPERI refer to the pipe
     * it names, so they are stored per pipe. */
    Notifier exit;
    uint16_t pipecfg[CDJ_USB_NR_PIPES];
    uint16_t pipebuf[CDJ_USB_NR_PIPES];
    uint16_t pipemaxp[CDJ_USB_NR_PIPES];
    uint16_t pipeperi[CDJ_USB_NR_PIPES];

    /* Control IN data stage: bytes still to fetch, and whether the driver
     * takes it one packet at a time (cdj_usb_dcp_fetch()). */
    unsigned dcp_left;
    bool dcp_per_packet;
    /* Property "pipe-ep0", default off: a pipe with a transfer type set may
     * address endpoint 0. An SH7263 firmware's host driver sends the
     * control-read status stage, a zero-length OUT to EP0, through a pipe
     * configured EPNUM = 0, DIR = transmit. Off, EPNUM = 0 means the pipe
     * was never configured (the SH7724/SH7763 boards' behaviour). */
    bool pipe_ep0;

    uint16_t reg[CDJ_USB_SIZE / 2];
};

/*
 * INTENB0/INTSTS0 and INTENB1/INTSTS1 use matching bit positions. INTSTS0's
 * low byte holds state fields, but the matching INTENB0 bits are reserved-zero.
 *
 * INTSTS0's BRDY, NRDY and BEMP are derived: each is the OR of its per-pipe
 * status ANDed with its per-pipe enable (manual 31.4.11-31.4.13). The driver
 * relies on this: it masks pipe 1's BRDYENB during a DMA sector read, and the
 * event is delivered only when it re-enables the pipe.
 */
static uint16_t cdj_usb_intsts0(CdjUsbState *s)
{
    uint16_t v = s->reg[CDJ_USB_INTSTS0 / 2] & ~(uint16_t)0x0700;

    if (s->reg[CDJ_USB_BRDYSTS / 2] & s->reg[CDJ_USB_BRDYENB / 2]) {
        v |= CDJ_USB_BRDY;
    }
    if (s->reg[CDJ_USB_NRDYSTS / 2] & s->reg[CDJ_USB_NRDYENB / 2]) {
        v |= CDJ_USB_NRDY;
    }
    if (s->reg[CDJ_USB_BEMPSTS / 2] & s->reg[CDJ_USB_BEMPENB / 2]) {
        v |= CDJ_USB_BEMP;
    }
    return v;
}

static void cdj_usb_update_irq(CdjUsbState *s)
{
    unsigned pending =
        (cdj_usb_intsts0(s) & s->reg[CDJ_USB_INTENB0 / 2]) |
        (s->reg[CDJ_USB_INTSTS1 / 2] & s->reg[CDJ_USB_INTENB1 / 2]);

    qemu_set_irq(s->irq, pending != 0);
}

/* Read once: both are asked on every register access, and getenv is slow
 * enough on Windows to dominate a FIFO read. */
static bool cdj_usb_debug(void)
{
    static int on = -1;

    if (on < 0) {
        on = getenv("CDJ_USB_DEBUG") != NULL;
    }
    return on;
}

/* A device on the port, or CDJ_USB_ATTACH forcing the port to read as
 * occupied with nothing behind it. */
static bool cdj_usb_present(CdjUsbState *s)
{
    static int forced = -1;

    if (forced < 0) {
        forced = getenv("CDJ_USB_ATTACH") != NULL;
    }
    return s->port.dev != NULL || forced;
}

static void cdj_usb_attach_fire(void *opaque)
{
    CdjUsbState *s = opaque;

    /* usb_claim_port() inserts a hub when the last free port is taken, and
     * this controller has one root port, so a plain "-device usb-storage"
     * puts a hub on the wire and the firmware never finds storage. port=1
     * avoids it. */
    if (s->port.dev &&
        object_dynamic_cast(OBJECT(s->port.dev), "usb-hub")) {
        warn_report("usb: a hub was auto-inserted on the root port -- add "
                    "port=1 to the -device option to attach the device "
                    "directly");
    }

    s->attached = true;
    s->reg[CDJ_USB_INTSTS1 / 2] |= CDJ_USB_BCHG;
    if (cdj_usb_debug()) {
        info_report("usb: attach -- port occupied, INTSTS1 BCHG raised");
    }
    cdj_usb_update_irq(s);
}

/* Raise BRDY for the DCP: data has arrived in the buffer and can be read. */
static void cdj_usb_raise_brdy(CdjUsbState *s)
{
    s->reg[CDJ_USB_BRDYSTS / 2] |= 1;      /* bit 0 == pipe 0 == the DCP */
}

/* Raise BEMP for the DCP: the buffer has been emptied onto the bus. */
static void cdj_usb_raise_bemp(CdjUsbState *s)
{
    s->reg[CDJ_USB_BEMPSTS / 2] |= 1;
}

/*
 * CDJ_USB_STATS=1: log the bytes moved IN and OUT per emulated second, for
 * measuring stick throughput (e.g. against what playback needs).
 */
static void cdj_usb_stats(int pid, size_t len)
{
    static int on = -1;
    static uint64_t in_bytes, out_bytes, packets;
    static int64_t window_ns;
    int64_t now;

    if (on < 0) {
        const char *e = getenv("CDJ_USB_STATS");

        on = e && *e && *e != '0';
    }
    if (!on) {
        return;
    }
    now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    if (!window_ns) {
        window_ns = now;
    }
    if (pid == USB_TOKEN_IN) {
        in_bytes += len;
    } else {
        out_bytes += len;
    }
    packets++;
    if (now - window_ns >= 1000000000LL) {
        info_report("usb-stats: %" PRIu64 " ms: in %" PRIu64 " B/s, out %"
                    PRIu64 " B/s, %" PRIu64 " packets/s",
                    (uint64_t)now / 1000000,
                    in_bytes * 1000000000ULL / (uint64_t)(now - window_ns),
                    out_bytes * 1000000000ULL / (uint64_t)(now - window_ns),
                    packets * 1000000000ULL / (uint64_t)(now - window_ns));
        in_bytes = out_bytes = packets = 0;
        window_ns = now;
    }
}

/*
 * CDJ_USB_TRACE: one line per READ(10) or WRITE(10) the player sends a storage
 * device, taken from the command block wrapper that carries it. A file is
 * capped at CDJ_USB_TRACE_LIMIT lines (default 200000).
 */
static void cdj_usb_trace(const uint8_t *buf, unsigned len)
{
    static bool ready;
    static FILE *out;
    static unsigned long left = 200000;
    const uint8_t *cdb = buf + 15;

    if (!ready) {
        const char *e = getenv("CDJ_USB_TRACE"), *limit = getenv("CDJ_USB_TRACE_LIMIT");

        ready = true;
        if (limit && *limit) {
            left = strtoul(limit, NULL, 10);
        }
        if (e && *e && strcmp(e, "0")) {
            out = strcmp(e, "1") ? fopen(e, "w") : stderr;
            if (!out) {
                error_report("CDJ_USB_TRACE: cannot write %s", e);
            }
        }
    }
    if (!out || !left || len != 31 || memcmp(buf, "USBC", 4) || (cdb[0] != 0x28 && cdb[0] != 0x2a)) {
        return;
    }
    left--;
    fprintf(out, "cdj-usb %s lba=%u bytes=%u\n", cdb[0] == 0x28 ? "read" : "write", ldl_be_p(cdb + 2), ldl_le_p(buf + 8));
    fflush(out);
}

/* Run one transaction and return the byte count, or < 0 on a device error.
 * buf may be NULL for a zero-length status-stage packet. */
static int cdj_usb_xfer(CdjUsbState *s, int pid, unsigned epnum, uint8_t addr,
                        uint8_t *buf, unsigned len)
{
    USBEndpoint *ep;
    USBDevice *dev;

    if (!s->port.dev) {
        if (cdj_usb_debug()) {
            info_report("usb: pid %d ep%u -- no device in the port", pid, epnum);
        }
        return -1;
    }
    dev = usb_find_device(&s->port, addr);
    if (!dev) {
        if (cdj_usb_debug()) {
            info_report("usb: pid %d ep%u -- no device at address %u "
                        "(port dev addr %u, state %u)", pid, epnum, addr,
                        s->port.dev->addr, s->port.dev->state);
        }
        return -1;
    }
    ep = usb_ep_get(dev, pid, epnum);
    usb_packet_setup(&s->packet, pid, ep, 0, 0, false, true);
    if (len) {
        usb_packet_addbuf(&s->packet, buf, len);
    }
    usb_handle_packet(dev, &s->packet);

    /* usb-storage completes through the block layer, so a CSW can come back
     * USB_RET_ASYNC. The driver polls for completion on its very next access
     * and treats any deferral as a timeout, so drain the block layer here. */
    if (s->packet.status == USB_RET_ASYNC) {
        blk_drain_all();
    }
    if (s->packet.status == USB_RET_ASYNC) {
        warn_report("usb: pid %d ep%u stayed async past a block drain", pid,
                    epnum);
        usb_cancel_packet(&s->packet);
        return -1;
    }
    if (s->packet.status != USB_RET_SUCCESS) {
        if (cdj_usb_debug()) {
            info_report("usb: pid %d ep%u %u bytes -> status %d", pid, epnum,
                        len, s->packet.status);
        }
        return s->packet.status == USB_RET_NAK ? 0 : -1;
    }
    cdj_usb_stats(pid, s->packet.actual_length);
    if (pid == USB_TOKEN_OUT) {
        cdj_usb_trace(buf, len);
    }
    return (int)s->packet.actual_length;
}

/* DCPMAXP[15:12] / PIPEMAXP[15:12] DEVSEL is the target device address (manual
 * 31.4.28); the firmware sets DEVSEL = 1 after SET_ADDRESS(1). */
static int cdj_usb_ep0(CdjUsbState *s, int pid, uint8_t *buf, unsigned len)
{
    uint8_t addr = (s->reg[CDJ_USB_DCPMAXP / 2] >> 12) & 0x0f;

    return cdj_usb_xfer(s, pid, 0, addr, buf, len);
}

/* SUREQ: send the setup packet built in USBREQ/USBVAL/USBINDX/USBLENG.
 * The driver polls SUREQ on its very next access and cancels with SUREQCLR if
 * it is still set, so the transaction completes synchronously (manual 31.4.29).
 */
static void cdj_usb_setup(CdjUsbState *s)
{
    uint8_t setup[8];
    uint16_t req = s->reg[CDJ_USB_USBREQ / 2];

    /* USBREQ packs bRequest in [15:8] and bmRequestType in [7:0]. */
    setup[0] = req & 0xff;
    setup[1] = req >> 8;
    stw_le_p(&setup[2], s->reg[CDJ_USB_USBVAL / 2]);
    stw_le_p(&setup[4], s->reg[CDJ_USB_USBINDX / 2]);
    stw_le_p(&setup[6], s->reg[CDJ_USB_USBLENG / 2]);

    if (cdj_usb_debug()) {
        info_report("usb: SETUP bmRequestType 0x%02x bRequest 0x%02x "
                    "wValue 0x%04x wIndex 0x%04x wLength %u",
                    setup[0], setup[1], s->reg[CDJ_USB_USBVAL / 2],
                    s->reg[CDJ_USB_USBINDX / 2], s->reg[CDJ_USB_USBLENG / 2]);
    }

    s->reg[CDJ_USB_DCPCTR / 2] &= ~CDJ_USB_SUREQ;
    s->buf[0].len = s->buf[0].pos = 0;
    s->dcp_left = 0;

    if (cdj_usb_ep0(s, USB_TOKEN_SETUP, setup, sizeof(setup)) < 0) {
        /* SIGN: the setup transaction was not acknowledged (no device). */
        s->reg[CDJ_USB_INTSTS1 / 2] |= 0x0020;     /* SIGN */
    } else {
        s->reg[CDJ_USB_INTSTS1 / 2] |= CDJ_USB_SACK;
    }
}

/* The control IN data stage into the DCP buffer, with BRDY: the whole request
 * at once, or with dcp_per_packet one packet, the next arriving when the driver
 * has drained it. A short packet or the requested length ends the stage, so a
 * multiple of the packet size shorter than the request ends on a zero-length
 * packet. */
static void cdj_usb_dcp_fetch(CdjUsbState *s)
{
    unsigned maxp = s->reg[CDJ_USB_DCPMAXP / 2] & 0x7f;
    unsigned want, got = 0;
    bool ended = false;

    if (!maxp || maxp > sizeof(s->buf[0].data)) {
        maxp = 64;
    }
    want = MIN(s->dcp_left, s->dcp_per_packet ? maxp : sizeof(s->buf[0].data));
    /* Always send at least one token: a control transfer without a data stage
     * (SET_ADDRESS, SET_CONFIGURATION) ends with a zero-length IN, and that is
     * what makes the device act on it. */
    do {
        unsigned chunk = MIN(maxp, want - got);
        int n = cdj_usb_ep0(s, USB_TOKEN_IN, s->buf[0].data + got, chunk);

        if (n < 0) {
            s->dcp_left = 0;
            s->reg[CDJ_USB_NRDYSTS / 2] |= 1;
            return;
        }
        got += n;
        ended = (unsigned)n < chunk;
    } while (!ended && got < want);

    s->buf[0].len = got;
    s->buf[0].pos = 0;
    s->dcp_left = ended || !s->dcp_per_packet ? 0 : s->dcp_left - got;
    if (cdj_usb_debug()) {
        info_report("usb: control IN %u of %u bytes", got, want);
    }
    cdj_usb_raise_brdy(s);
}

/* PID = BUF on the DCP: run the data or status stage of the control transfer.
 * DCPCFG DIR gives the data stage direction; CCPL marks the status stage, a
 * zero-length packet in the opposite direction (see below). */
static void cdj_usb_dcp_run(CdjUsbState *s)
{
    bool out = (s->reg[CDJ_USB_DCPCFG / 2] & CDJ_USB_DIR) != 0;
    int n;

    if (s->reg[CDJ_USB_DCPCTR / 2] & CDJ_USB_CCPL) {
        /* Status stage: a zero-length packet opposite to the data stage, IN
         * when there was none. Taken from the SETUP packet (USBREQ, USBLENG
         * still hold it), not DCPCFG DIR: drivers differ in what they leave
         * there. Some leave the data stage's direction; Linux's r8a66597-hcd,
         * and FreeDJ, set the status packet's own. */
        bool data_in = (s->reg[CDJ_USB_USBREQ / 2] & 0x80) != 0;
        bool status_in = !data_in || s->reg[CDJ_USB_USBLENG / 2] == 0;

        n = cdj_usb_ep0(s, status_in ? USB_TOKEN_IN : USB_TOKEN_OUT, NULL, 0);
        if (cdj_usb_debug()) {
            info_report("usb: control status stage -> %d", n);
        }
        s->reg[CDJ_USB_DCPCTR / 2] &= ~(CDJ_USB_PID_MASK | CDJ_USB_CCPL);
        cdj_usb_raise_bemp(s);
        return;
    }

    if (out) {
        n = cdj_usb_ep0(s, USB_TOKEN_OUT, s->buf[0].data, s->buf[0].len);
        if (cdj_usb_debug()) {
            info_report("usb: control OUT %u bytes -> %d", s->buf[0].len, n);
        }
        s->buf[0].len = s->buf[0].pos = 0;
        cdj_usb_raise_bemp(s);
        return;
    }

    s->dcp_left = s->reg[CDJ_USB_USBLENG / 2];
    cdj_usb_dcp_fetch(s);
}

/* Pull IN packets into a receiving pipe's buffer until it is full or the
 * transfer ends; return whether it ended. PIPECFG CNTMD is set on the bulk
 * pipes, so the controller keeps issuing IN tokens. The transaction counter
 * (PIPEnTRE TRENB + PIPEnTRN) stops it at the end of a reply, e.g. 1 before
 * each 13-byte CSW, so the data phase and CSW are not merged. */
static bool cdj_usb_pipe_fill(CdjUsbState *s, unsigned pipe, unsigned epnum,
                              uint8_t addr, unsigned maxp)
{
    bool ended = false;

    s->buf[pipe].len = 0;
    s->buf[pipe].pos = 0;
    while (s->buf[pipe].len + maxp <= sizeof(s->buf[pipe].data)) {
        int n = cdj_usb_xfer(s, USB_TOKEN_IN, epnum, addr,
                             s->buf[pipe].data + s->buf[pipe].len, maxp);

        if (n < 0) {
            s->reg[CDJ_USB_NRDYSTS / 2] |= 1u << pipe;
            s->buf[pipe].more = false;
            return false;
        }
        s->buf[pipe].len += (unsigned)n;
        if ((unsigned)n < maxp) {
            ended = true;            /* short packet ends the transfer */
            break;
        }
        if (s->buf[pipe].trn_left && --s->buf[pipe].trn_left == 0) {
            ended = true;            /* the armed transaction count is used up */
            break;
        }
    }
    if (ended) {
        s->buf[pipe].more = false;
    }
    if (cdj_usb_debug()) {
        info_report("usb: pipe %u IN ep%u addr %u, %u bytes%s", pipe, epnum,
                    addr, s->buf[pipe].len, s->buf[pipe].more ? " (partial)" : "");
    }
    s->reg[CDJ_USB_BRDYSTS / 2] |= 1u << pipe;
    return ended;
}

/* Is one of the DMAC-wired FIFO windows (D0FIFOSEL/D1FIFOSEL bit 12 DREQE)
 * currently pointed at this pipe? */
static bool cdj_usb_pipe_has_dreq(CdjUsbState *s, unsigned pipe)
{
    return ((s->reg[CDJ_USB_D0FIFOSEL / 2] & 0x1000) &&
            s->port_pipe[1] == pipe) ||
           ((s->reg[CDJ_USB_D1FIFOSEL / 2] & 0x1000) &&
            s->port_pipe[2] == pipe);
}

/* End of a receiving transfer (short packet or transaction count reached):
 * PIPEnTRN reads back 0 (31.4.37), and with PIPECFG SHTNAK the PID moves to
 * NAK. */
static void cdj_usb_pipe_in_end(CdjUsbState *s, unsigned pipe, bool ended)
{
    if (ended && pipe <= 5) {
        s->reg[CDJ_USB_PIPETRN(pipe) / 2] = 0;
        if (s->pipecfg[pipe] & CDJ_USB_SHTNAK) {
            s->reg[CDJ_USB_PIPECTR(pipe) / 2] &= ~(uint16_t)CDJ_USB_PID_MASK;
        }
    }
}

/* PID = BUF on PIPEnCTR: run the bulk transfer the pipe is configured for.
 * PIPECFG gives the endpoint and direction, PIPEMAXP the device address
 * (DEVSEL) and max packet size. */
static void cdj_usb_pipe_run(CdjUsbState *s, unsigned pipe)
{
    uint16_t cfg = s->pipecfg[pipe];
    uint16_t maxpreg = s->pipemaxp[pipe];
    unsigned epnum = cfg & 0x000f;
    bool out = (cfg & CDJ_USB_DIR) != 0;
    uint8_t addr = (maxpreg >> 12) & 0x0f;
    unsigned maxp = maxpreg & 0x07ff;
    unsigned trn = 0;
    bool ended = false;              /* the transfer reached a defined end */
    int n;

    if (!epnum && !(s->pipe_ep0 && (cfg & 0xC000))) {
        return;                      /* pipe never configured */
    }
    if (!maxp || maxp > sizeof(s->buf[0].data)) {
        maxp = 64;
    }

    if (out && !epnum && !s->buf[pipe].len) {
        /* pipe-ep0: a zero-length OUT to endpoint 0 (control status stage)
         * goes to the device, which ends the control transfer on it. */
        n = cdj_usb_xfer(s, USB_TOKEN_OUT, 0, addr, NULL, 0);
        if (cdj_usb_debug()) {
            info_report("usb: pipe %u OUT ep0 addr %u, zero-length -> %d",
                        pipe, addr, n);
        }
        s->reg[(n < 0 ? CDJ_USB_NRDYSTS : CDJ_USB_BEMPSTS) / 2] |= 1u << pipe;
        return;
    }

    if (out) {
        /* A transmitting pipe whose FIFO window is DMAC-wired (DREQE) raises a
         * DMA request for its data once armed. */
        if (!s->buf[pipe].len && cdj_usb_pipe_has_dreq(s, pipe)) {
            cdj_dmac_dreq();
        }
        if (!s->buf[pipe].len) {
            /* An empty buffer here is the zero-length packet that follows a
             * completed data phase. usb-storage would STALL it; the module
             * just reports the buffer empty (BEMP). */
            if (cdj_usb_debug()) {
                info_report("usb: pipe %u OUT ep%u addr %u, zero-length -- "
                            "completed locally", pipe, epnum, addr);
            }
            s->reg[CDJ_USB_BEMPSTS / 2] |= 1u << pipe;
            return;
        }
        n = cdj_usb_xfer(s, USB_TOKEN_OUT, epnum, addr,
                         s->buf[pipe].data, s->buf[pipe].len);
        if (cdj_usb_debug()) {
            info_report("usb: pipe %u OUT ep%u addr %u, %u bytes -> %d",
                        pipe, epnum, addr, s->buf[pipe].len, n);
        }
        s->buf[pipe].len = s->buf[pipe].pos = 0;
        if (n < 0) {
            s->reg[CDJ_USB_NRDYSTS / 2] |= 1u << pipe;
            return;
        }
        s->reg[CDJ_USB_BEMPSTS / 2] |= 1u << pipe;
        return;
    }

    if (pipe <= 5 && (s->reg[CDJ_USB_PIPETRE(pipe) / 2] & 0x0200)) {
        trn = s->reg[CDJ_USB_PIPETRN(pipe) / 2];
    }
    s->buf[pipe].trn_left = trn;
    s->buf[pipe].more = true;

    ended = cdj_usb_pipe_fill(s, pipe, epnum, addr, maxp);
    if (!ended && !s->buf[pipe].more) {
        return;                      /* the transaction was refused */
    }
    cdj_usb_pipe_in_end(s, pipe, ended);

    /* DREQE: the window is wired to the DMAC, which carries sector data.
     * Only the first instalment kicks the DMAC; a continuation runs from
     * inside the DMAC's own FIFO read and must not re-enter it. */
    if (cdj_usb_pipe_has_dreq(s, pipe)) {
        if (cdj_usb_debug()) {
            info_report("usb: pipe %u DREQ -- handing %u bytes to the DMAC",
                        pipe, s->buf[pipe].len);
        }
        cdj_dmac_dreq();
    }
}

/* Send a full transmitting buffer and free it for the rest of the transfer.
 * A write data phase is often larger than the buffer (the DMAC is handed 8160
 * bytes at once), and the hardware transmits as the buffer fills. */
static void cdj_usb_pipe_flush_out(CdjUsbState *s, unsigned pipe)
{
    uint16_t cfg = s->pipecfg[pipe];
    unsigned epnum = cfg & 0x000f;
    int n;

    if (!epnum || !(cfg & CDJ_USB_DIR) || !s->buf[pipe].len) {
        return;
    }
    n = cdj_usb_xfer(s, USB_TOKEN_OUT, epnum, (s->pipemaxp[pipe] >> 12) & 0x0f,
                     s->buf[pipe].data, s->buf[pipe].len);
    if (cdj_usb_debug()) {
        info_report("usb: pipe %u OUT ep%u %u bytes -> %d (buffer full)",
                    pipe, epnum, s->buf[pipe].len, n);
    }
    s->buf[pipe].len = s->buf[pipe].pos = 0;
    if (n < 0) {
        s->reg[CDJ_USB_NRDYSTS / 2] |= 1u << pipe;
        return;
    }
    s->reg[CDJ_USB_BEMPSTS / 2] |= 1u << pipe;
}

/* Next instalment of a receiving transfer that outgrew the pipe's buffer. */
static void cdj_usb_pipe_continue(CdjUsbState *s, unsigned pipe)
{
    uint16_t cfg = s->pipecfg[pipe];
    uint16_t maxpreg = s->pipemaxp[pipe];
    unsigned epnum = cfg & 0x000f;
    unsigned maxp = maxpreg & 0x07ff;
    bool ended;

    if (!epnum || (cfg & CDJ_USB_DIR)) {
        s->buf[pipe].more = false;
        return;
    }
    if (!maxp || maxp > sizeof(s->buf[0].data)) {
        maxp = 64;
    }

    ended = cdj_usb_pipe_fill(s, pipe, epnum, (maxpreg >> 12) & 0x0f, maxp);
    if (ended || s->buf[pipe].more) {
        cdj_usb_pipe_in_end(s, pipe, ended);
    }
}

static uint64_t cdj_usb_read(void *opaque, hwaddr off, unsigned size)
{
    CdjUsbState *s = opaque;
    unsigned sel;
    int port;
    uint64_t v;

    port = cdj_usb_data_port(off);
    if (port >= 0) {
        /* Each read consumes the next bytes of the selected pipe's buffer,
         * little end first. */
        unsigned pipe = s->port_pipe[port];
        unsigned i;

        /* Refill a multi-instalment transfer when the buffer runs empty, as
         * the hardware issues further IN tokens while the FIFO drains. */
        if (s->buf[pipe].pos >= s->buf[pipe].len && s->buf[pipe].more) {
            cdj_usb_pipe_continue(s, pipe);
        }

        v = 0;
        for (i = 0; i < size; i++) {
            uint8_t b = 0;

            if (s->buf[pipe].pos < s->buf[pipe].len) {
                b = s->buf[pipe].data[s->buf[pipe].pos++];
            }
            v |= (uint64_t)b << (8 * i);
        }
        if (!pipe && s->dcp_left && s->buf[0].pos >= s->buf[0].len) {
            cdj_usb_dcp_fetch(s);
        }
        if (cdj_usb_debug()) {
            info_report("usb: fifo%d pipe %u read %u bytes = 0x%08x "
                        "(%u/%u consumed)", port, pipe, size, (unsigned)v,
                        s->buf[pipe].pos, s->buf[pipe].len);
        }
        return v;
    }

    v = s->reg[off / 2];
    sel = s->reg[CDJ_USB_PIPESEL / 2] & 0x000f;

    port = cdj_usb_ctr_port(off);
    if (port >= 0) {
        /* FRDY, and DTLN = bytes left in the selected pipe's buffer. */
        unsigned pipe = s->port_pipe[port];

        v &= ~(uint64_t)(CDJ_USB_FRDY | CDJ_USB_DTLN);
        v |= CDJ_USB_FRDY;           /* empty is still writable */
        if (s->buf[pipe].pos < s->buf[pipe].len) {
            v |= (s->buf[pipe].len - s->buf[pipe].pos) & CDJ_USB_DTLN;
        }
        if (cdj_usb_debug()) {
            info_report("usb: read  +0x%03x = 0x%04x (size %u)",
                        (unsigned)off, (unsigned)v, size);
        }
        return v;
    }

    switch (off) {
    case CDJ_USB_PIPECFG:
        v = s->pipecfg[sel];
        break;
    case CDJ_USB_PIPEBUF:
        v = s->pipebuf[sel];
        break;
    case CDJ_USB_PIPEMAXP:
        v = s->pipemaxp[sel];
        break;
    case CDJ_USB_PIPEPERI:
        v = s->pipeperi[sel];
        break;

    case CDJ_USB_INTSTS0:
        v = cdj_usb_intsts0(s);      /* BRDY/NRDY/BEMP are gated per pipe */
        break;

    case CDJ_USB_SYSSTS0:
        if (s->attached) {
            v |= 0x0001;             /* LNST = FS-J: something is plugged in */
        }
        break;
    case CDJ_USB_DVSTCTR0:
        if (s->attached) {
            v = (v & ~0x0007ULL) | 0x0002;      /* RHST = full speed */
        }
        break;
    case CDJ_USB_DCPCTR:
        if (s->buf[0].pos < s->buf[0].len) {
            v |= CDJ_USB_BSTS;       /* buffer access enabled */
        }
        break;

    default:
        if (off >= CDJ_USB_PIPECTR(1) && off <= CDJ_USB_PIPECTR(9) &&
            !(off & 1)) {
            unsigned pipe = (off - CDJ_USB_PIPECTR(1)) / 2 + 1;

            if (s->buf[pipe].pos < s->buf[pipe].len) {
                v |= CDJ_USB_BSTS;
            }
        }
        break;
    }

    if (cdj_usb_debug()) {
        info_report("usb: read  +0x%03x = 0x%04x (size %u)",
                    (unsigned)off, (unsigned)v, size);
    }
    return v;
}

static void cdj_usb_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    CdjUsbState *s = opaque;
    unsigned sel;
    int port;

    if (cdj_usb_debug()) {
        info_report("usb: write +0x%03x = 0x%04x (size %u)",
                    (unsigned)off, (unsigned)val, size);
    }

    port = cdj_usb_data_port(off);
    if (port >= 0) {
        unsigned pipe = s->port_pipe[port];
        unsigned i;

        for (i = 0; i < size; i++) {
            if (s->buf[pipe].len == sizeof(s->buf[0].data)) {
                cdj_usb_pipe_flush_out(s, pipe);
                if (s->buf[pipe].len) {
                    break;           /* not a transmitting pipe -- drop the rest */
                }
            }
            s->buf[pipe].data[s->buf[pipe].len++] = (val >> (8 * i)) & 0xff;
        }
        return;
    }

    if (off == CDJ_USB_INTSTS0 || off == CDJ_USB_INTSTS1 ||
        off == CDJ_USB_BRDYSTS || off == CDJ_USB_NRDYSTS ||
        off == CDJ_USB_BEMPSTS) {
        /* Status bits are cleared by writing 0; the driver writes ~BIT. */
        s->reg[off / 2] &= (uint16_t)val;
    } else {
        s->reg[off / 2] = (uint16_t)val;
    }

    sel = s->reg[CDJ_USB_PIPESEL / 2] & 0x000f;

    port = cdj_usb_sel_port(off);
    if (port >= 0) {
        /* Switching a window must not clear the pipe buffer: the driver drains
         * data that arrived while the window named another pipe. */
        s->port_pipe[port] = (val & 0x000f) < CDJ_USB_NR_PIPES
                             ? (val & 0x000f) : 0;
        cdj_usb_update_irq(s);
        return;
    }

    port = cdj_usb_ctr_port(off);
    if (port >= 0) {
        if (val & CDJ_USB_BCLR) {
            unsigned pipe = s->port_pipe[port];

            s->buf[pipe].len = s->buf[pipe].pos = 0;
        }
        cdj_usb_update_irq(s);
        return;
    }

    switch (off) {
    case CDJ_USB_PIPECFG:
        s->pipecfg[sel] = (uint16_t)val;
        break;
    case CDJ_USB_PIPEBUF:
        s->pipebuf[sel] = (uint16_t)val;
        break;
    case CDJ_USB_PIPEMAXP:
        s->pipemaxp[sel] = (uint16_t)val;
        break;
    case CDJ_USB_PIPEPERI:
        s->pipeperi[sel] = (uint16_t)val;
        break;

    case CDJ_USB_DVSTCTR0:
        /* USBRST moves the device from powered to default state, where
         * address 0 answers. */
        if ((val & CDJ_USB_USBRST) && s->port.dev) {
            /* usb_port_reset() detaches and re-attaches internally; the flag
             * stops the detach callback reporting it as a removal (DTCH). */
            s->in_port_reset = true;
            usb_port_reset(&s->port);
            s->in_port_reset = false;
            if (cdj_usb_debug()) {
                info_report("usb: bus reset driven onto the port");
            }
        }
        break;

    case CDJ_USB_DCPCTR:
        if (val & CDJ_USB_SUREQCLR) {
            s->reg[CDJ_USB_DCPCTR / 2] &= ~CDJ_USB_SUREQ;
        } else if (val & CDJ_USB_SUREQ) {
            cdj_usb_setup(s);
        } else if ((val & CDJ_USB_PID_MASK) == CDJ_USB_PID_BUF) {
            cdj_usb_dcp_run(s);
        }
        break;

    case CDJ_USB_INTENB1:
        /* A device already in the port produces no edge, so fire BCHG shortly
         * after the driver arms it, like plugging the stick in. On a
         * usb_attach_at_boot board the controller saw a stick present at
         * power-on before the first arm, so that change is pending at once.
         * CDJ_USB_ATTACH_MS overrides both. */
        if ((val & CDJ_USB_BCHG) && s->attach_timer && !s->attached &&
            cdj_usb_present(s) && !timer_pending(s->attach_timer)) {
            const char *ms = getenv("CDJ_USB_ATTACH_MS");
            int64_t delay = ms ? strtoll(ms, NULL, 0)
                : cdj_board->usb_attach_at_boot && !s->armed_before ? 0 : 500;

            s->armed_before = true;
            timer_mod(s->attach_timer,
                      qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL) + delay);
        }
        break;

    default:
        if (off >= CDJ_USB_PIPECTR(1) && off <= CDJ_USB_PIPECTR(9) &&
            !(off & 1) && (val & CDJ_USB_PID_MASK) == CDJ_USB_PID_BUF) {
            cdj_usb_pipe_run(s, (off - CDJ_USB_PIPECTR(1)) / 2 + 1);
        }
        break;
    }

    cdj_usb_update_irq(s);
}

static const MemoryRegionOps cdj_usb_ops = {
    .read = cdj_usb_read,
    .write = cdj_usb_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

static void cdj_usb_port_attach(USBPort *port)
{
    CdjUsbState *s = port->opaque;

    /* usb-storage attaching during machine init is reported by the attach
     * timer when the driver arms BCHGE. A hot-plug: a device plugged in
     * (device_add) after the driver has armed BCHGE pulls the line to J
     * and latches BCHG at once, as on the real controller. */
    if (s->attach_timer && !s->attached &&
        (s->reg[CDJ_USB_INTENB1 / 2] & CDJ_USB_BCHG) &&
        !timer_pending(s->attach_timer)) {
        timer_mod(s->attach_timer, qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL) + 1);
    }
}

static void cdj_usb_port_detach(USBPort *port)
{
    CdjUsbState *s = port->opaque;

    if (s->in_port_reset) {
        return;
    }
    s->attached = false;
    s->reg[CDJ_USB_INTSTS1 / 2] |= 0x1000;         /* DTCH */
    cdj_usb_update_irq(s);
}

static void cdj_usb_port_child_detach(USBPort *port, USBDevice *child)
{
}

static void cdj_usb_port_complete(USBPort *port, USBPacket *packet)
{
}

static USBPortOps cdj_usb_port_ops = {
    .attach       = cdj_usb_port_attach,
    .detach       = cdj_usb_port_detach,
    .child_detach = cdj_usb_port_child_detach,
    .complete     = cdj_usb_port_complete,
};

static USBBusOps cdj_usb_bus_ops = { };

static void cdj_usb_realize(DeviceState *dev, Error **errp)
{
    CdjUsbState *s = CDJ_USB(dev);

    memory_region_init_io(&s->iomem, OBJECT(dev), &cdj_usb_ops, s,
                          "cdj.usb", CDJ_USB_SIZE);
    /* A DREQ-driven DMA reads the FIFO port from inside this region's own
     * write handler. The recursion is bounded (it only touches the pipe
     * buffer), but the default reentrancy guard would return zeros. See
     * cdj_dmac_dreq(). */
    s->iomem.disable_reentrancy_guard = true;
    sysbus_init_mmio(SYS_BUS_DEVICE(dev), &s->iomem);
    sysbus_init_irq(SYS_BUS_DEVICE(dev), &s->irq);

    s->attach_timer = timer_new_ms(QEMU_CLOCK_VIRTUAL, cdj_usb_attach_fire, s);
    /* usb_packet_setup() resets the packet; its iovec is allocated once. */
    usb_packet_init(&s->packet);

    usb_bus_new(&s->bus, sizeof(s->bus), &cdj_usb_bus_ops, dev);
    /* The firmware programs full speed (DEVADD0 USBSPD = 10) and an 8-byte
     * default control pipe. */
    usb_register_port(&s->bus, &s->port, s, 0, &cdj_usb_port_ops,
                      USB_SPEED_MASK_FULL);
}

void cdj_usb_reset_host(void *opaque)
{
    CdjUsbState *s = CDJ_USB(opaque);

    /* The stick stays plugged in. Arm a fresh attach event when MAIN boots. */
    timer_del(s->attach_timer);
    s->attached = false;
    s->in_port_reset = false;
    s->armed_before = false;
    s->dcp_left = 0;
    memset(s->buf, 0, sizeof(s->buf));
    memset(s->port_pipe, 0, sizeof(s->port_pipe));
    memset(s->pipecfg, 0, sizeof(s->pipecfg));
    memset(s->pipebuf, 0, sizeof(s->pipebuf));
    memset(s->pipemaxp, 0, sizeof(s->pipemaxp));
    memset(s->pipeperi, 0, sizeof(s->pipeperi));
    memset(s->reg, 0, sizeof(s->reg));
    cdj_usb_update_irq(s);
}

static const VMStateDescription vmstate_cdj_usb = {
    .name = "cdj-usb",
    .version_id = 2,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_TIMER_PTR(attach_timer, CdjUsbState),
        CDJ_VMSTATE_SPAN(CdjUsbState, attached, port_pipe),
        CDJ_VMSTATE_SPAN(CdjUsbState, pipecfg, reg),
        VMSTATE_BOOL_V(armed_before, CdjUsbState, 2),
        VMSTATE_END_OF_LIST()
    }
};

static const Property cdj_usb_props[] = {
    DEFINE_PROP_BOOL("pipe-ep0", CdjUsbState, pipe_ep0, false),
    /* Same field cdj_usb_init() sets; a property for a board that creates
     * the device itself. */
    DEFINE_PROP_BOOL("dcp-per-packet", CdjUsbState, dcp_per_packet, false),
};

static void cdj_usb_class_init(ObjectClass *klass, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(klass);

    device_class_set_props(dc, cdj_usb_props);
    dc->realize = cdj_usb_realize;
    dc->vmsd = &vmstate_cdj_usb;
    dc->desc = "USB host module (R8A66597)";
}

static const TypeInfo cdj_usb_info = {
    .name          = TYPE_CDJ_USB,
    .parent        = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(CdjUsbState),
    .class_init    = cdj_usb_class_init,
};

static void cdj_usb_register_types(void)
{
    type_register_static(&cdj_usb_info);
}
type_init(cdj_usb_register_types)

/* Controller state at exit; status and enable pairs side by side show which
 * event is pending but masked. */
static void cdj_usb_dump(Notifier *n, void *unused)
{
    CdjUsbState *s = container_of(n, CdjUsbState, exit);
    unsigned pipe;

    info_report("usb: INTSTS0=0x%04x (gated 0x%04x) INTENB0=0x%04x "
                "INTSTS1=0x%04x INTENB1=0x%04x",
                s->reg[CDJ_USB_INTSTS0 / 2], cdj_usb_intsts0(s),
                s->reg[CDJ_USB_INTENB0 / 2], s->reg[CDJ_USB_INTSTS1 / 2],
                s->reg[CDJ_USB_INTENB1 / 2]);
    info_report("usb: BRDY sts=0x%04x enb=0x%04x | NRDY sts=0x%04x enb=0x%04x "
                "| BEMP sts=0x%04x enb=0x%04x",
                s->reg[CDJ_USB_BRDYSTS / 2], s->reg[CDJ_USB_BRDYENB / 2],
                s->reg[CDJ_USB_NRDYSTS / 2], s->reg[CDJ_USB_NRDYENB / 2],
                s->reg[CDJ_USB_BEMPSTS / 2], s->reg[CDJ_USB_BEMPENB / 2]);
    info_report("usb: CFIFOSEL=0x%04x D0FIFOSEL=0x%04x D1FIFOSEL=0x%04x "
                "(windows on pipes %u/%u/%u)",
                s->reg[CDJ_USB_CFIFOSEL / 2], s->reg[CDJ_USB_D0FIFOSEL / 2],
                s->reg[CDJ_USB_D1FIFOSEL / 2], s->port_pipe[0],
                s->port_pipe[1], s->port_pipe[2]);
    for (pipe = 1; pipe < CDJ_USB_NR_PIPES; pipe++) {
        if (!s->pipecfg[pipe] && !s->buf[pipe].len) {
            continue;
        }
        info_report("usb: pipe %u cfg=0x%04x ctr=0x%04x tre=0x%04x trn=%u "
                    "buffer %u/%u consumed", pipe, s->pipecfg[pipe],
                    s->reg[CDJ_USB_PIPECTR(pipe) / 2],
                    pipe <= 5 ? s->reg[CDJ_USB_PIPETRE(pipe) / 2] : 0,
                    pipe <= 5 ? s->reg[CDJ_USB_PIPETRN(pipe) / 2] : 0,
                    s->buf[pipe].pos, s->buf[pipe].len);
    }
}

/* irq is the board INTC's line for the host controller. */
void cdj_usb_init(MemoryRegion *sysmem, hwaddr base, qemu_irq irq,
                  bool dcp_per_packet)
{
    DeviceState *dev = qdev_new(TYPE_CDJ_USB);
    SysBusDevice *sbd = SYS_BUS_DEVICE(dev);
    CdjUsbState *s = CDJ_USB(dev);

    sysbus_realize_and_unref(sbd, &error_fatal);
    s->exit.notify = cdj_usb_dump;
    cdj_add_exit_report(&s->exit);
    s->dcp_per_packet = dcp_per_packet;
    sysbus_connect_irq(sbd, 0, irq);
    memory_region_add_subregion_overlap(sysmem, base,
                                        sysbus_mmio_get_region(sbd, 0), 1);
    /* The DMAC addresses the FIFO through the A7 alias of a P4 base. */
    if (A7ADDR(base) != base) {
        MemoryRegion *alias = g_new(MemoryRegion, 1);

        memory_region_init_alias(alias, OBJECT(dev), "cdj.usb-a7",
                                 sysbus_mmio_get_region(sbd, 0), 0,
                                 CDJ_USB_SIZE);
        memory_region_add_subregion(sysmem, A7ADDR(base), alias);
    }
}

