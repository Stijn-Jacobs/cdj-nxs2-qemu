/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Pioneer CDJ-400 audio DSP (IC105 DSPC56371AF180) SHI peer backed by the
 * shared DSP56300 interpreter core.
 */
#include "dsp_shi.h"
#include "dsp56300.h"
#include "mcf5249.h"
#include "qemu/error-report.h"

typedef struct CDJ400DspShiState {
    DeviceState *soc;
    bool rst_released;
    bool cs_active;
    bool dreq_pin;
    unsigned seg_count;
    uint32_t frame_bytes;
    uint8_t frame_hdr[6];
    uint64_t boot_bytes;
    uint64_t runtime_xfers;
    uint64_t runtime_bytes;
    bool log_changes;           /* CDJ400_SHI_LOG: print the boot segments and each new command */
    uint8_t last_cmd[6];
} CDJ400DspShiState;

static CDJ400DspShiState dsp_shi;

static void cdj400_dsp_set_dreq(void *opaque, bool level)
{
    CDJ400DspShiState *d = opaque;

    d->dreq_pin = level;
    if (d->soc) {
        mcf5249_soc_set_dsp_dreq(d->soc, level);
    }
}

static bool cdj400_dsp_get_dreq(void *opaque)
{
    CDJ400DspShiState *d = opaque;
    return d->dreq_pin;
}

static bool cdj400_dsp_is_play_held(void *opaque)
{
    CDJ400DspShiState *d = opaque;
    return d->soc && mcf5249_soc_get_dsp_play(d->soc);
}

static const Dsp56300BoardOps cdj400_dsp_ops = {
    .label = "cdj400-dsp",
    .voice = "cdj400-dsp-esai0",
    .default_idle_pc = 0x0c0d,
    .slot_budget = 384,
    .esai1_rx0_valid = true,
    .set_dspdreq = cdj400_dsp_set_dreq,
    .get_dspdreq = cdj400_dsp_get_dreq,
    .is_play_held = cdj400_dsp_is_play_held,
    .opaque = &dsp_shi,
};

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
        d->dreq_pin = false;
        mcf5249_soc_set_dsp_dreq(d->soc, false);
        dsp56300_hw_reset();
    } else {
        d->dreq_pin = false;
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
    dsp56300_shi_cs(active);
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
        if (d->log_changes) {
            info_report("cdj400.dsp_shi: boot seg %u/4 bytes=%u (hdr cnt=0x%06x addr=0x%06x)",
                        d->seg_count, d->frame_bytes, cnt, addr);
        }
    } else {
        d->runtime_xfers++;
        d->runtime_bytes += d->frame_bytes;
        if (d->log_changes && d->runtime_xfers <= 8) {
            info_report("cdj400.dsp_shi: runtime xfer #%" PRIu64 " bytes=%u hdr=%02x %02x %02x",
                        d->runtime_xfers, d->frame_bytes,
                        d->frame_hdr[0], d->frame_hdr[1], d->frame_hdr[2]);
        }
        if (d->log_changes && d->frame_bytes == sizeof(d->frame_hdr) &&
            memcmp(d->last_cmd, d->frame_hdr, sizeof(d->last_cmd))) {
            memcpy(d->last_cmd, d->frame_hdr, sizeof(d->last_cmd));
            info_report("cdj400.dsp_shi: cmd %02x%02x%02x %02x%02x%02x",
                        d->frame_hdr[0], d->frame_hdr[1], d->frame_hdr[2],
                        d->frame_hdr[3], d->frame_hdr[4], d->frame_hdr[5]);
        }
    }
}

static uint8_t dsp_shi_xfer(void *opaque, uint8_t tx)
{
    CDJ400DspShiState *d = opaque;
    uint8_t rx;

    if (!d->rst_released || !d->cs_active) {
        return 0xff;
    }
    if (d->frame_bytes < sizeof(d->frame_hdr)) {
        d->frame_hdr[d->frame_bytes] = tx;
    }
    d->frame_bytes++;
    rx = dsp56300_shi_rx();
    dsp56300_shi_tx(tx);
    return rx;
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
    dsp_shi.log_changes = getenv("CDJ400_SHI_LOG") != NULL;
    dsp56300_init_ops(&cdj400_dsp_ops);
    mcf5249_soc_set_qspi_peer(soc, &peer);
}

void cdj400_dsp_shi_exit_report(void)
{
    info_report("cdj400.dsp_shi: segs=%u boot_bytes=%" PRIu64
                " runtime_xfers=%" PRIu64 " runtime_bytes=%" PRIu64,
                dsp_shi.seg_count, dsp_shi.boot_bytes,
                dsp_shi.runtime_xfers, dsp_shi.runtime_bytes);
}
