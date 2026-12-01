/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Pioneer CDJ-400 audio DSP (IC105 DSPC56371AF180) SHI bootstrap peer.
 */
#include "dsp_shi.h"
#include "mcf5249.h"

typedef struct CDJ400DspShiState {
    DeviceState *soc;
    bool rst_released;
    bool cs_active;
    unsigned seg_count;
    uint32_t frame_bytes;
    uint8_t frame_hdr[6];
    uint64_t boot_bytes;
    uint64_t runtime_xfers;
    uint64_t runtime_bytes;
} CDJ400DspShiState;

static CDJ400DspShiState dsp_shi;

static void dsp_shi_rst(void *opaque, bool released)
{
    CDJ400DspShiState *d = opaque;

    if (released == d->rst_released) {
        return;
    }
    d->rst_released = released;
    if (!released) {
        d->seg_count = 0;
        d->frame_bytes = 0;
        mcf5249_soc_set_dsp_dreq(d->soc, false);
    } else {
        /* Ready for segment 1 after reset release. */
        mcf5249_soc_set_dsp_dreq(d->soc, false);
    }
}

static void dsp_shi_cs(void *opaque, bool active)
{
    CDJ400DspShiState *d = opaque;

    if (active == d->cs_active) {
        return;
    }
    d->cs_active = active;
    if (active) {
        d->frame_bytes = 0;
        memset(d->frame_hdr, 0, sizeof(d->frame_hdr));
        return;
    }

    if (!d->rst_released || d->frame_bytes == 0) {
        return;
    }

    if (d->seg_count < 4) {
        d->seg_count++;
        d->boot_bytes += d->frame_bytes;
        uint32_t cnt = ((uint32_t)d->frame_hdr[0] << 16) |
                       ((uint32_t)d->frame_hdr[1] << 8) |
                       d->frame_hdr[2];
        uint32_t addr = ((uint32_t)d->frame_hdr[3] << 16) |
                        ((uint32_t)d->frame_hdr[4] << 8) |
                        d->frame_hdr[5];
        fprintf(stderr,
                "cdj400.dsp_shi: boot seg %u/4 bytes=%u (hdr cnt=0x%06x addr=0x%06x)\n",
                d->seg_count, d->frame_bytes, cnt, addr);
        /* Firmware polarity checks on DSPDREQ (0x800000B3 bit 7):
         *   after seg 2 (0x3108BEC4): expects 1
         *   after seg 3 (0x3108BF78): expects 0
         *   after seg 4 (0x3108C03E): expects 1
         */
        bool dreq = (d->seg_count == 1 || d->seg_count == 2 || d->seg_count >= 4);
        mcf5249_soc_set_dsp_dreq(d->soc, dreq);
    } else {
        d->runtime_xfers++;
        d->runtime_bytes += d->frame_bytes;
        if (d->runtime_xfers <= 8) {
            fprintf(stderr,
                    "cdj400.dsp_shi: runtime xfer #%" PRIu64 " bytes=%u hdr=%02x %02x %02x\n",
                    d->runtime_xfers, d->frame_bytes,
                    d->frame_hdr[0], d->frame_hdr[1], d->frame_hdr[2]);
        }
        mcf5249_soc_set_dsp_dreq(d->soc, true);
    }
}

static uint8_t dsp_shi_xfer(void *opaque, uint8_t tx)
{
    CDJ400DspShiState *d = opaque;

    if (!d->cs_active) {
        return 0xff;
    }
    if (d->frame_bytes < sizeof(d->frame_hdr)) {
        d->frame_hdr[d->frame_bytes] = tx;
    }
    d->frame_bytes++;
    return 0x00;
}

void cdj400_dsp_shi_init(DeviceState *soc)
{
    MCF5249QspiPeer peer = {
        .opaque = &dsp_shi,
        .xfer = dsp_shi_xfer,
        .cs = dsp_shi_cs,
        .rst = dsp_shi_rst,
    };

    memset(&dsp_shi, 0, sizeof(dsp_shi));
    dsp_shi.soc = soc;
    mcf5249_soc_set_qspi_peer(soc, &peer);
}

void cdj400_dsp_shi_exit_report(void)
{
    fprintf(stderr,
            "cdj400.dsp_shi: segs=%u boot_bytes=%" PRIu64
            " runtime_xfers=%" PRIu64 " runtime_bytes=%" PRIu64 "\n",
            dsp_shi.seg_count, dsp_shi.boot_bytes,
            dsp_shi.runtime_xfers, dsp_shi.runtime_bytes);
}
