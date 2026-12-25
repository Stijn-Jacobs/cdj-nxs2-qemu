/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * sh_cache: a QEMU TCG plugin that models the caches of an SH-4A next to the
 * emulator, which has none, and reports where the real chip would have given
 * the CPU other bytes than QEMU just did.
 *
 * By FruityLemonade, as cdj850_cache.c for the CDJ-850's SH7263 (SH-2A).
 * This version is for the SH-4A: it takes the caches' sizes and the
 * registers' addresses from a chip file, follows the SH-4A's cache
 * instructions, and needs no copy of the RAM.
 *
 * What the model rests on (SH7724 Hardware Manual REJ09B0560-0100, sections
 * 8.2.1, 8.3, 8.4 and 8.5; the chip file has the numbers):
 *
 *   - P0, P1 and P3 addresses go through the caches, P2 past them; the same
 *     physical address (bits 28-0) is one line in both.
 *   - The operand cache writes back (or through, CCR.WT for P0 and P3,
 *     CCR.CB for P1), the instruction cache fills from memory and never sees
 *     the operand cache. The least recently used way is replaced.
 *   - ocbi drops a line, ocbp writes it back and drops it, ocbwb writes it
 *     back and keeps it, icbi drops an instruction line. CCR.OCI and CCR.ICI
 *     drop everything, without write-back.
 *   - DMA and every other device see memory only.
 *
 * QEMU's memory always holds the newest bytes, whoever wrote them, and a
 * dirty line here keeps the bytes memory held before it. So the chip's memory
 * is QEMU's, except under the dirty lines and where a dirty line was dropped
 * (`lost`); a device's writes need no model of the device.
 *
 * Findings, one per kind and pc:
 *
 *   stale-read       a cached load hit a line that is older than memory: it
 *                    was written past the cache (uncached store, DMA)
 *   lost-store       a load or fetch of bytes whose dirty line was dropped
 *                    without write-back
 *   uncached-stale   an uncached load of bytes still in a dirty line
 *   clobber          a dirty line was written back over bytes that were
 *                    written past the cache since it filled
 *   stale-code       a fetch hit an instruction line older than the code
 *   code-not-in-mem  a fetch from memory of code still in a dirty line
 *   dma-stale        a DMA channel was started on a source still in a dirty
 *                    line
 *   no-write-back    a fetch of code that was stored through the cache and
 *                    never written back with ocbp or ocbwb: it is in memory
 *                    only because its line happened to be replaced
 *   no-icbi          a fetch of code that changed after the instruction
 *                    cache had its line, with no icbi since: it is right
 *                    only because that line happened to be replaced
 *
 * The last two are what makes a missing instruction show on every run: the
 * caches turn over within milliseconds, so the wrong bytes themselves are
 * fetched only when the timing is bad.
 *
 * After a finding the model takes QEMU's bytes, so one mistake is one finding.
 *
 * Not modelled: the secondary cache, the two-way modes, the memory-mapped
 * cache arrays, the store queues and address translation. The report has a
 * WARNING line when the program uses one of the first three. Reads by other
 * bus masters than the DMAC are not checked.
 *
 * Arguments: chip=<file> (required), out=<report> (default sh-cache.txt).
 * cache_run.sh and release_check --cache load it.
 */
#include <glib.h>
#include <inttypes.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include <qemu-plugin.h>

QEMU_PLUGIN_EXPORT int qemu_plugin_version = QEMU_PLUGIN_VERSION;

#define MAX_LINE    32          /* a line's bytes fit the masks */
#define MAX_CHANS   16
#define WRITERS     4096
#define PHYS        0x1FFFFFFFu
#define P2          0xA0000000u

/* ---- the chip ------------------------------------------------------------ */

typedef struct {
    uint32_t line;              /* physical address / line size */
    bool valid;
    bool data;                  /* RAM: the bytes are followed */
    uint64_t used;
    uint32_t dirty;             /* bytes newer than memory's */
    uint32_t known;             /* dirty bytes whose old value is in old[] */
    uint32_t lost;              /* bytes the chip filled with older ones */
    uint8_t bytes[MAX_LINE], old[MAX_LINE];
} Line;

typedef struct {
    unsigned sets, ways;
    Line *lines;
} Cache;

static struct {
    char *name;
    unsigned line;
    uint32_t ccr, ici, ice, oci, cb, wt, oce;
    uint32_t ramcr, ramcr_unmodelled;
    uint32_t ram, ram_size;
    unsigned nchans;
    uint32_t chans[MAX_CHANS];
    gsize nunits;
    gint *units;
} chip;

static Cache ic, oc;
static uint32_t ccr, ramcr;
static uint64_t clock_;
static bool big_endian;
static char *out_path;

/* ---- what the program did ------------------------------------------------ */

enum kind {
    STALE_READ, LOST_STORE, UNCACHED_STALE, CLOBBER, STALE_CODE,
    CODE_NOT_IN_MEM, DMA_STALE, NO_WRITE_BACK, NO_ICBI, KINDS
};

static const char *const kind_name[KINDS] = {
    "stale-read", "lost-store", "uncached-stale", "clobber", "stale-code",
    "code-not-in-mem", "dma-stale", "no-write-back", "no-icbi",
};

typedef struct {
    enum kind kind;
    uint32_t pc, addr, writer;
    uint64_t count;
    unsigned len;
    uint8_t chip[MAX_LINE], qemu[MAX_LINE];
} Finding;

/* Bytes of a dirty line that was dropped, while nobody writes them again. */
typedef struct {
    uint32_t mask, known;
    uint8_t old[MAX_LINE], now[MAX_LINE];
} Lost;

typedef struct {
    uint32_t sar, dar, tcr;
} Chan;

enum op { OP_NONE, OP_OCBI, OP_OCBP, OP_OCBWB, OP_ICBI, OP_PREF, OP_PREFI };

typedef struct {
    uint32_t pc;
    enum op op;
    unsigned reg;
    bool movca, tas;
} Insn;

typedef struct {
    uint32_t pc;
    unsigned len;
    uint8_t bytes[MAX_LINE];
} Fetch;

/* For each line of the RAM, what the program still owes the caches. */
typedef struct {
    uint32_t unsaved;           /* bytes stored through the cache, not yet
                                   written back by an instruction */
    uint32_t changed;           /* bytes stored since `fetched` */
    bool fetched;               /* went into the instruction cache, no icbi */
} Owed;

static GHashTable *findings, *lost, *upkeep;
static Owed *owed;
static uint64_t n_reports;
static struct { uint32_t line, pc; } writers[WRITERS];
static Chan chans[MAX_CHANS];
static struct qemu_plugin_register *regs[16];
static bool looked_for_regs, have_regs, arrays_written;
static uint64_t n_fetch, n_imiss, n_load, n_store, n_miss, n_back, n_dma;

static bool in_ram(uint32_t phys)
{
    return phys - chip.ram < chip.ram_size;
}

static uint32_t mask_of(unsigned off, unsigned len)
{
    return (len >= 32 ? ~0u : (1u << len) - 1) << off;
}

static Owed *owed_by(uint32_t line)
{
    return in_ram(line * chip.line) ? &owed[line - chip.ram / chip.line] : NULL;
}

/* QEMU's bytes, past any idea of a cache. */
static bool qemu_bytes(uint32_t phys, uint8_t *dst, unsigned len)
{
    static GByteArray *buf;

    if (!buf) {
        buf = g_byte_array_new();
    }
    if (!qemu_plugin_read_memory_vaddr(P2 | phys, buf, len) || buf->len < len) {
        return false;
    }
    memcpy(dst, buf->data, len);
    return true;
}

static uint32_t writer_of(uint32_t line)
{
    return writers[line % WRITERS].line == line ? writers[line % WRITERS].pc : 0;
}

static void hex(GString *s, const uint8_t *p, unsigned n)
{
    for (unsigned i = 0; i < n; i++) {
        g_string_append_printf(s, "%02x", p[i]);
    }
}

static void print_finding(FILE *f, const Finding *x)
{
    g_autoptr(GString) s = g_string_new(NULL);

    g_string_append_printf(s, "finding %s pc=0x%08x addr=0x%08x count=%" PRIu64
                           " chip=", kind_name[x->kind], x->pc, x->addr,
                           x->count);
    hex(s, x->chip, x->len);
    g_string_append(s, " qemu=");
    hex(s, x->qemu, x->len);
    if (x->writer) {
        g_string_append_printf(s, " written-by=0x%08x", x->writer);
    }
    fprintf(f, "%s\n", s->str);
}

static void report(enum kind kind, uint32_t pc, uint32_t phys,
                   const uint8_t *chip_has, const uint8_t *qemu_has, unsigned len)
{
    uint64_t key = (uint64_t)kind << 32 | pc;
    Finding *x = g_hash_table_lookup(findings, &key);

    n_reports++;
    if (x) {
        x->count++;
        return;
    }
    x = g_new0(Finding, 1);
    x->kind = kind;
    x->pc = pc;
    x->addr = phys;
    x->count = 1;
    x->len = len;
    memcpy(x->chip, chip_has, len);
    memcpy(x->qemu, qemu_has, len);
    x->writer = writer_of(phys / chip.line);
    g_hash_table_insert(findings, g_memdup2(&key, sizeof(key)), x);
    fputs("sh-cache: ", stderr);
    print_finding(stderr, x);
    fflush(stderr);
}

/* ---- the caches ---------------------------------------------------------- */

static Line *set_of(Cache *c, uint32_t line)
{
    return &c->lines[line % c->sets * c->ways];
}

static Line *lookup(Cache *c, uint32_t line)
{
    Line *set = set_of(c, line);

    for (unsigned w = 0; w < c->ways; w++) {
        if (set[w].valid && set[w].line == line) {
            return &set[w];
        }
    }
    return NULL;
}

/* The bytes of a dirty line that memory does not have yet. A store of the
 * value memory already holds leaves nothing behind. */
static uint32_t behind(const Line *l)
{
    uint32_t mask = 0;

    if (!l || !l->data || !l->dirty) {
        return 0;
    }
    for (unsigned i = 0; i < chip.line; i++) {
        if ((l->dirty >> i & 1) &&
            !((l->known >> i & 1) && l->old[i] == l->bytes[i])) {
            mask |= 1u << i;
        }
    }
    return mask;
}

/* What the chip's memory holds of a line, given QEMU's bytes in `b`: the old
 * bytes of a dirty line, in `mask`. */
static void memory_bytes(const Line *l, uint32_t mask, uint8_t *b)
{
    for (unsigned i = 0; i < chip.line; i++) {
        if (mask >> i & 1) {
            b[i] = l->known >> i & 1 ? l->old[i] : 0;
        }
    }
}

/* The bytes of `line` that a dropped dirty line had and memory never got,
 * QEMU's own bytes being `now`. Anyone writing the line since ends it. */
static uint32_t lost_bytes(uint32_t line, const uint8_t *now, uint8_t *chip_has)
{
    Lost *x = g_hash_table_lookup(lost, GUINT_TO_POINTER(line));

    if (!x) {
        return 0;
    }
    for (unsigned i = 0; i < chip.line; i++) {
        if ((x->mask >> i & 1) && x->now[i] != now[i]) {
            g_hash_table_remove(lost, GUINT_TO_POINTER(line));
            return 0;
        }
    }
    for (unsigned i = 0; i < chip.line && chip_has; i++) {
        if (x->mask >> i & 1) {
            chip_has[i] = x->known >> i & 1 ? x->old[i] : 0;
        }
    }
    return x->mask;
}

static void forget_lost(uint32_t line, uint32_t mask)
{
    Lost *x = g_hash_table_size(lost) ?
              g_hash_table_lookup(lost, GUINT_TO_POINTER(line)) : NULL;

    if (x && !(x->mask &= ~mask)) {
        g_hash_table_remove(lost, GUINT_TO_POINTER(line));
    }
}

static void clean(Line *l)
{
    l->dirty = l->known = 0;
}

static void write_back(Line *l, uint32_t pc)
{
    uint8_t now[MAX_LINE];
    uint32_t phys = l->line * chip.line;

    if (!l->dirty) {
        return;
    }
    n_back++;
    /* Every store of the CPU through the cache reached the line and QEMU's
     * memory, so a byte that differs was written past the cache. */
    if (l->data && qemu_bytes(phys, now, chip.line) &&
        memcmp(now, l->bytes, chip.line) != 0) {
        report(CLOBBER, pc, phys, l->bytes, now, chip.line);
        memcpy(l->bytes, now, chip.line);
    }
    clean(l);
}

static void drop(Line *l)
{
    uint32_t mask = behind(l);

    if (mask) {
        Lost *x = g_new0(Lost, 1);

        x->mask = mask;
        x->known = l->known;
        memcpy(x->old, l->old, chip.line);
        memcpy(x->now, l->bytes, chip.line);
        g_hash_table_insert(lost, GUINT_TO_POINTER(l->line), x);
    }
    clean(l);
    l->valid = false;
}

static Line *replace(Cache *c, uint32_t line, uint32_t pc)
{
    Line *set = set_of(c, line), *l = set;

    for (unsigned w = 1; w < c->ways; w++) {
        if (set[w].used < l->used) {
            l = &set[w];
        }
    }
    if (l->valid) {
        write_back(l, pc);
    }
    l->line = line;
    l->valid = true;
    l->lost = 0;
    clean(l);
    l->data = in_ram(line * chip.line) &&
              qemu_bytes(line * chip.line, l->bytes, chip.line);
    return l;
}

static void take_qemu(Line *l)
{
    qemu_bytes(l->line * chip.line, l->bytes, chip.line);
    l->lost = 0;
}

/* ---- data ---------------------------------------------------------------- */

static Line *operand_line(uint32_t line, uint32_t pc)
{
    Line *l = lookup(&oc, line);

    if (!l) {
        n_miss++;
        l = replace(&oc, line, pc);
        if (l->data && g_hash_table_size(lost)) {
            l->lost = lost_bytes(line, l->bytes, NULL);
        }
    }
    l->used = ++clock_;
    return l;
}

static void cached_load(uint32_t phys, const uint8_t *val, unsigned len,
                        uint32_t pc)
{
    Line *l = operand_line(phys / chip.line, pc);
    unsigned off = phys % chip.line;

    n_load++;
    if (!l->data) {
        return;
    }
    if (l->lost & mask_of(off, len)) {
        uint8_t has[MAX_LINE];

        memcpy(has, l->bytes, chip.line);
        if (lost_bytes(l->line, l->bytes, has) & mask_of(off, len)) {
            report(LOST_STORE, pc, phys, has + off, val, len);
        }
        forget_lost(l->line, ~0u);
        l->lost = 0;
    }
    if (memcmp(l->bytes + off, val, len) != 0) {
        report(STALE_READ, pc, phys, l->bytes + off, val, len);
        take_qemu(l);
    }
}

static void cached_store(uint32_t phys, const uint8_t *val, unsigned len,
                         bool through, uint32_t pc)
{
    unsigned off = phys % chip.line;
    uint32_t mask = mask_of(off, len);
    Line *l = lookup(&oc, phys / chip.line);
    bool hit = l != NULL;
    Owed *o = owed_by(phys / chip.line);

    n_store++;
    if (o && !(hit && l->data && memcmp(l->bytes + off, val, len) == 0)) {
        o->unsaved |= through ? 0 : mask;
        o->changed |= o->fetched ? mask : 0;
    }
    forget_lost(phys / chip.line, mask);
    if (through) {
        if (hit) {
            memcpy(l->bytes + off, val, len);
            l->used = ++clock_;
        }
        return;
    }
    l = operand_line(phys / chip.line, pc);
    l->lost &= ~mask;
    for (unsigned i = off; i < off + len; i++) {
        /* On a miss QEMU's memory has the store already: the byte before it
         * is not known. */
        if (hit && !(l->dirty >> i & 1)) {
            l->old[i] = l->bytes[i];
            l->known |= 1u << i;
        }
        l->bytes[i] = val[i - off];
    }
    l->dirty |= mask;
}

/* What the CPU gets from memory itself: an uncached load, or a fetch that
 * fills or bypasses the instruction cache. Reports the bytes that are not
 * there yet and returns their mask within the line. */
static uint32_t from_memory(enum kind kind, uint32_t phys, const uint8_t *val,
                            unsigned len, uint32_t pc)
{
    unsigned off = phys % chip.line;
    uint32_t line = phys / chip.line, want = mask_of(off, len), mask;
    uint8_t has[MAX_LINE];
    Line *l = lookup(&oc, line);

    mask = behind(l);
    if (mask & want) {
        memcpy(has, l->bytes, chip.line);
        memory_bytes(l, mask, has);
        report(kind, pc, phys, has + off, val, len);
        return mask;
    }
    if (g_hash_table_size(lost) && qemu_bytes(line * chip.line, has, chip.line)) {
        mask = lost_bytes(line, has, has);
        if (mask & want) {
            report(LOST_STORE, pc, phys, has + off, val, len);
            forget_lost(line, ~0u);
        }
    }
    return mask;
}

static void uncached_store(uint32_t phys, unsigned len, uint32_t pc)
{
    uint32_t line = phys / chip.line;

    Owed *o = owed_by(line);

    writers[line % WRITERS].line = line;
    writers[line % WRITERS].pc = pc;
    if (o) {
        o->unsaved &= ~mask_of(phys % chip.line, len);
        o->changed |= o->fetched ? mask_of(phys % chip.line, len) : 0;
    }
    forget_lost(line, mask_of(phys % chip.line, len));
}

/* The program itself had the line written back. */
static void saved(uint32_t line)
{
    Owed *o = owed_by(line);

    if (o) {
        o->unsaved = 0;
    }
}

static void purge(uint32_t line, uint32_t pc)
{
    Line *l = lookup(&oc, line);

    saved(line);
    if (l) {
        write_back(l, pc);
        l->valid = false;
    }
}

/* ---- DMA ----------------------------------------------------------------- */

static void dma_start(const Chan *ch, uint32_t chcr, uint32_t pc)
{
    unsigned ts = (chcr >> 20 & 3) << 2 | (chcr >> 3 & 3);
    unsigned unit = ts < chip.nunits ? chip.units[ts] : 0;
    uint64_t len = (uint64_t)ch->tcr * unit;
    uint32_t src = ch->sar & PHYS, dst = ch->dar & PHYS;

    if (!len || len > chip.ram_size) {
        return;
    }
    n_dma++;
    for (unsigned i = 0; i < oc.sets * oc.ways; i++) {
        Line *l = &oc.lines[i];
        uint32_t phys = l->line * chip.line, mask;

        /* the source counts up (CHCR.SM = 01) and overlaps this line */
        if (!l->valid || (chcr >> 12 & 3) != 1 ||
            phys + chip.line <= src || phys >= src + len) {
            continue;
        }
        mask = behind(l);
        if (phys < src) {
            mask &= ~0u << (src - phys);
        }
        if (src + len < phys + chip.line) {
            mask &= mask_of(0, src + len - phys);
        }
        if (mask) {
            uint8_t has[MAX_LINE];

            memcpy(has, l->bytes, chip.line);
            memory_bytes(l, mask, has);
            report(DMA_STALE, pc, phys, has, l->bytes, chip.line);
            clean(l);
        }
    }
    if ((chcr >> 14 & 3) == 1) {
        GHashTableIter it;
        gpointer line;

        /* what the transfer writes is no longer lost */
        g_hash_table_iter_init(&it, lost);
        while (g_hash_table_iter_next(&it, &line, NULL)) {
            uint32_t phys = GPOINTER_TO_UINT(line) * chip.line;

            if (phys + chip.line > dst && phys < dst + len) {
                g_hash_table_iter_remove(&it);
            }
        }
    }
}

static void dmac_store(uint32_t addr, uint32_t val, uint32_t pc)
{
    for (unsigned n = 0; n < chip.nchans; n++) {
        switch (addr - chip.chans[n]) {
        case 0x0: chans[n].sar = val; return;
        case 0x4: chans[n].dar = val; return;
        case 0x8: chans[n].tcr = val & 0xFFFFFF; return;
        case 0xC:
            if ((val & 3) == 1) {           /* DE without TE */
                dma_start(&chans[n], val, pc);
            }
            return;
        }
    }
}

/* ---- callbacks ----------------------------------------------------------- */

static void count_upkeep(uint32_t pc)
{
    gpointer key = GUINT_TO_POINTER(pc);
    gsize n = GPOINTER_TO_SIZE(g_hash_table_lookup(upkeep, key));

    g_hash_table_insert(upkeep, key, GSIZE_TO_POINTER(n + 1));
}

static void control_store(uint32_t addr, uint32_t val, uint32_t pc)
{
    if (addr == chip.ccr) {
        count_upkeep(pc);
        if (val & chip.oci) {
            for (unsigned i = 0; i < oc.sets * oc.ways; i++) {
                if (oc.lines[i].valid) {
                    drop(&oc.lines[i]);
                }
            }
        }
        if (val & chip.ici) {
            for (unsigned i = 0; i < ic.sets * ic.ways; i++) {
                ic.lines[i].valid = false;
            }
            for (uint32_t i = 0; i < chip.ram_size / chip.line; i++) {
                if (owed[i].fetched) {
                    owed[i].fetched = false;
                    owed[i].changed = 0;
                }
            }
        }
        ccr = val & ~(chip.oci | chip.ici);
    } else if (addr == chip.ramcr) {
        ramcr |= val;
    } else if (addr >= 0xF0000000u && addr < 0xFA000000u) {
        arrays_written = true;
    } else {
        dmac_store(addr, val, pc);
    }
}

/* A fetch that got the right bytes, but not by the program's doing. */
static void fetch_by_chance(const Fetch *f, bool cached)
{
    uint32_t phys = f->pc & PHYS;
    uint32_t want = mask_of(phys % chip.line, f->len);
    Owed *o = owed_by(phys / chip.line);

    if (o->unsaved & want) {
        report(NO_WRITE_BACK, f->pc, phys, f->bytes, f->bytes, f->len);
        o->unsaved = 0;
    }
    if (cached && (o->changed & want)) {
        report(NO_ICBI, f->pc, phys, f->bytes, f->bytes, f->len);
        o->changed = 0;
    }
}

static void fetch_bytes(const Fetch *f, uint32_t phys, bool cached)
{
    unsigned off = phys % chip.line;
    Line *l;

    if (!cached) {
        from_memory(CODE_NOT_IN_MEM, phys, f->bytes, f->len, f->pc);
        return;
    }
    l = lookup(&ic, phys / chip.line);
    if (!l) {
        n_imiss++;
        l = replace(&ic, phys / chip.line, f->pc);
        l->lost = from_memory(CODE_NOT_IN_MEM, phys, f->bytes, f->len, f->pc)
                  & ~mask_of(off, f->len);
    } else if (l->lost & mask_of(off, f->len)) {
        /* the line filled before this part of it was in memory */
        uint8_t none[MAX_LINE] = { 0 };

        report(CODE_NOT_IN_MEM, f->pc, phys, none, f->bytes, f->len);
        take_qemu(l);
    } else if (l->data && memcmp(l->bytes + off, f->bytes, f->len) != 0) {
        report(STALE_CODE, f->pc, phys, l->bytes + off, f->bytes, f->len);
        take_qemu(l);
    }
    l->used = ++clock_;
}

static void fetch(unsigned int vcpu, void *udata)
{
    const Fetch *f = udata;
    uint32_t phys = f->pc & PHYS;
    bool cached = (f->pc & 0xE0000000u) != P2 && (ccr & chip.ice);
    uint64_t before = n_reports;
    Owed *o;

    n_fetch++;
    if (f->pc >= 0xE0000000u || !in_ram(phys)) {
        return;
    }
    fetch_bytes(f, phys, cached);
    o = owed_by(phys / chip.line);
    if (n_reports != before) {
        o->unsaved = o->changed = 0;
    } else if (o->unsaved | o->changed) {
        fetch_by_chance(f, cached);
    }
    o->fetched |= cached;
}

static void access_one(uint32_t addr, const uint8_t *val, unsigned len,
                       bool store, const Insn *in)
{
    uint32_t phys = addr & PHYS;

    if ((addr & 0xE0000000u) == P2 || !(ccr & chip.oce) || in->tas) {
        if (!in_ram(phys)) {
            return;
        }
        if (store) {
            uncached_store(phys, len, in->pc);
        } else {
            from_memory(UNCACHED_STALE, phys, val, len, in->pc);
        }
    } else if (store) {
        bool p1 = (addr & 0xE0000000u) == 0x80000000u;

        cached_store(phys, val, len, p1 ? !(ccr & chip.cb) : !!(ccr & chip.wt),
                     in->pc);
    } else if (!in->movca) {
        cached_load(phys, val, len, in->pc);
    }
}

static void mem(unsigned int vcpu, qemu_plugin_meminfo_t info, uint64_t vaddr,
                void *udata)
{
    const Insn *in = udata;
    uint32_t addr = vaddr;
    unsigned len = 1u << qemu_plugin_mem_size_shift(info);
    bool store = qemu_plugin_mem_is_store(info);
    qemu_plugin_mem_value v = qemu_plugin_mem_get_value(info);
    uint64_t x;
    uint8_t val[8];

    switch (v.type) {
    case QEMU_PLUGIN_MEM_VALUE_U8:  x = v.data.u8; break;
    case QEMU_PLUGIN_MEM_VALUE_U16: x = v.data.u16; break;
    case QEMU_PLUGIN_MEM_VALUE_U32: x = v.data.u32; break;
    case QEMU_PLUGIN_MEM_VALUE_U64: x = v.data.u64; break;
    default: return;
    }
    if (addr >= 0xE0000000u) {
        if (store) {
            control_store(addr, x, in->pc);
        }
        return;
    }
    for (unsigned i = 0; i < len; i++) {
        val[i] = x >> 8 * (big_endian ? len - 1 - i : i);
    }
    /* tas.b takes the line out of the cache and works on memory */
    if (in->tas && !store && (addr & 0xE0000000u) != P2) {
        purge((addr & PHYS) / chip.line, in->pc);
    }
    access_one(addr, val, len, store, in);
}

static void find_registers(void)
{
    g_autoptr(GArray) list = qemu_plugin_get_registers();
    unsigned found = 0;

    looked_for_regs = true;
    for (guint i = 0; list && i < list->len; i++) {
        qemu_plugin_reg_descriptor *d =
            &g_array_index(list, qemu_plugin_reg_descriptor, i);

        for (unsigned n = 0; n < 16; n++) {
            char name[8];

            snprintf(name, sizeof(name), "r%u", n);
            if (!regs[n] && strcmp(d->name, name) == 0) {
                regs[n] = d->handle;
                found++;
            }
        }
    }
    have_regs = found == 16;
}

/* A cache instruction: before it runs, with its register. */
static void cache_op(unsigned int vcpu, void *udata)
{
    static GByteArray *buf;
    const Insn *in = udata;
    uint32_t addr, line;
    Line *l;

    if (!looked_for_regs) {
        find_registers();
    }
    if (!have_regs) {
        return;
    }
    if (!buf) {
        buf = g_byte_array_new();
    }
    g_byte_array_set_size(buf, 0);
    if (!qemu_plugin_read_register(regs[in->reg], buf) || buf->len < 4) {
        return;
    }
    addr = big_endian ? (uint32_t)buf->data[0] << 24 | buf->data[1] << 16 |
                        buf->data[2] << 8 | buf->data[3]
                      : (uint32_t)buf->data[3] << 24 | buf->data[2] << 16 |
                        buf->data[1] << 8 | buf->data[0];
    if (addr >= 0xE0000000u) {
        return;
    }
    line = (addr & PHYS) / chip.line;
    if (in->op != OP_PREF && in->op != OP_PREFI) {
        count_upkeep(in->pc);
    }
    switch (in->op) {
    case OP_OCBI:
        l = lookup(&oc, line);
        if (l) {
            drop(l);
        }
        break;
    case OP_OCBP:
        purge(line, in->pc);
        break;
    case OP_OCBWB:
        saved(line);
        l = lookup(&oc, line);
        if (l) {
            write_back(l, in->pc);
        }
        break;
    case OP_ICBI:
        l = lookup(&ic, line);
        if (l) {
            l->valid = false;
        }
        if (owed_by(line)) {
            owed_by(line)->fetched = false;
            owed_by(line)->changed = 0;
        }
        break;
    case OP_PREF:
        if ((ccr & chip.oce) && (addr & 0xE0000000u) != P2) {
            operand_line(line, in->pc);
        }
        break;
    default:            /* prefi: the fetch that follows fills the line */
        break;
    }
}

static Insn *decode(uint32_t pc, unsigned op)
{
    static const struct { unsigned code; enum op op; } ops[] = {
        { 0x0093, OP_OCBI }, { 0x00A3, OP_OCBP }, { 0x00B3, OP_OCBWB },
        { 0x00E3, OP_ICBI }, { 0x0083, OP_PREF }, { 0x00D3, OP_PREFI },
    };
    Insn *in = g_new0(Insn, 1);     /* QEMU may keep it as long as it runs */

    in->pc = pc;
    in->reg = op >> 8 & 15;
    in->movca = (op & 0xF0FF) == 0x00C3;
    in->tas = (op & 0xF0FF) == 0x401B;
    for (unsigned i = 0; i < G_N_ELEMENTS(ops); i++) {
        if ((op & 0xF0FF) == ops[i].code) {
            in->op = ops[i].op;
        }
    }
    return in;
}

static void translated(struct qemu_plugin_tb *tb, void *udata)
{
    size_t n = qemu_plugin_tb_n_insns(tb);
    Fetch *f = NULL;

    for (size_t i = 0; i < n; i++) {
        struct qemu_plugin_insn *qi = qemu_plugin_tb_get_insn(tb, i);
        uint32_t pc = qemu_plugin_insn_vaddr(qi);
        uint8_t b[2] = { 0 };
        Insn *in;

        qemu_plugin_insn_data(qi, b, sizeof(b));
        /* one fetch for each line's part of the block */
        if (!f || pc / chip.line != f->pc / chip.line ||
            pc != f->pc + f->len) {
            f = g_new0(Fetch, 1);
            f->pc = pc;
            qemu_plugin_register_vcpu_insn_exec_cb(qi, fetch,
                                                   QEMU_PLUGIN_CB_NO_REGS, f);
        }
        memcpy(f->bytes + f->len, b, sizeof(b));
        f->len += sizeof(b);

        in = decode(pc, big_endian ? b[0] << 8 | b[1] : b[1] << 8 | b[0]);
        if (in->op != OP_NONE) {
            qemu_plugin_register_vcpu_insn_exec_cb(qi, cache_op,
                                                   QEMU_PLUGIN_CB_R_REGS, in);
        }
        qemu_plugin_register_vcpu_mem_cb(qi, mem, QEMU_PLUGIN_CB_NO_REGS,
                                         QEMU_PLUGIN_MEM_RW, in);
    }
}

/* ---- the report ---------------------------------------------------------- */

static gint by_key(gconstpointer a, gconstpointer b)
{
    guint x = GPOINTER_TO_UINT(a), y = GPOINTER_TO_UINT(b);

    return x < y ? -1 : x > y;
}

static gint by_kind(gconstpointer a, gconstpointer b)
{
    const Finding *x = a, *y = b;

    return x->kind != y->kind ? (int)x->kind - (int)y->kind
                              : by_key(GUINT_TO_POINTER(x->pc),
                                       GUINT_TO_POINTER(y->pc));
}

static void at_exit(void *udata)
{
    FILE *f = fopen(out_path, "w");
    GList *list;

    if (!f) {
        fprintf(stderr, "sh-cache: cannot write %s\n", out_path);
        return;
    }
    fprintf(f, "chip %s\n", chip.name);
    fprintf(f, "ccr 0x%08x (instruction cache %s, operand cache %s)\n", ccr,
            ccr & chip.ice ? "on" : "off", ccr & chip.oce ? "on" : "off");
    fprintf(f, "fetches %" PRIu64 " (%" PRIu64 " misses), loads %" PRIu64
            ", stores %" PRIu64 " (%" PRIu64 " misses), write-backs %" PRIu64
            ", dma %" PRIu64 "\n", n_fetch, n_imiss, n_load, n_store, n_miss,
            n_back, n_dma);
    if (!have_regs) {
        fprintf(f, "WARNING: %s\n", looked_for_regs ?
                "this QEMU does not show plugins the CPU registers: no cache "
                "instruction was followed" :
                "the program ran no cache instruction");
    }
    if (ramcr & chip.ramcr_unmodelled) {
        fprintf(f, "WARNING: RAMCR was set to 0x%x: the secondary cache and "
                "the two-way modes are not modelled\n", ramcr);
    }
    if (arrays_written) {
        fprintf(f, "WARNING: the program wrote the memory-mapped cache "
                "arrays, which are not modelled\n");
    }
    list = g_list_sort(g_hash_table_get_keys(upkeep), by_key);
    for (GList *k = list; k; k = k->next) {
        fprintf(f, "upkeep pc=0x%08x count=%zu\n", GPOINTER_TO_UINT(k->data),
                GPOINTER_TO_SIZE(g_hash_table_lookup(upkeep, k->data)));
    }
    g_list_free(list);
    list = g_list_sort(g_hash_table_get_values(findings), by_kind);
    for (GList *k = list; k; k = k->next) {
        print_finding(f, k->data);
    }
    fprintf(f, "findings %u\n", g_list_length(list));
    g_list_free(list);
    fclose(f);
}

/* ---- start --------------------------------------------------------------- */

static uint32_t number(GKeyFile *k, const char *group, const char *key,
                       GError **err)
{
    g_autofree char *s = *err ? NULL : g_key_file_get_string(k, group, key, err);

    return s ? g_ascii_strtoull(s, NULL, 0) : 0;
}

static bool cache_from(GKeyFile *k, const char *group, Cache *c, GError **err)
{
    uint32_t bytes = number(k, group, "bytes", err);
    uint32_t ways = number(k, group, "ways", err);
    uint32_t line = number(k, group, "line", err);

    if (*err) {
        return false;
    }
    if (!ways || !line || line > MAX_LINE || (chip.line && chip.line != line) ||
        bytes % (ways * line)) {
        g_set_error(err, g_quark_from_static_string("sh-cache"), 0,
                    "[%s] has a size this model cannot take", group);
        return false;
    }
    chip.line = line;
    c->ways = ways;
    c->sets = bytes / ways / line;
    c->lines = g_new0(Line, c->sets * ways);
    return true;
}

static bool chip_from(const char *path, GError **err)
{
    g_autoptr(GKeyFile) k = g_key_file_new();
    g_auto(GStrv) list = NULL;
    gsize n = 0;

    if (!g_key_file_load_from_file(k, path, G_KEY_FILE_NONE, err)) {
        return false;
    }
    chip.name = g_key_file_get_string(k, "chip", "name", err);
    if (*err || !cache_from(k, "instruction cache", &ic, err) ||
        !cache_from(k, "operand cache", &oc, err)) {
        return false;
    }
    chip.ccr = number(k, "registers", "ccr", err);
    chip.ici = number(k, "registers", "ici", err);
    chip.ice = number(k, "registers", "ice", err);
    chip.oci = number(k, "registers", "oci", err);
    chip.cb = number(k, "registers", "cb", err);
    chip.wt = number(k, "registers", "wt", err);
    chip.oce = number(k, "registers", "oce", err);
    chip.ramcr = number(k, "registers", "ramcr", err);
    chip.ramcr_unmodelled = number(k, "registers", "ramcr_unmodelled", err);
    chip.ram = number(k, "memory", "ram", err);
    chip.ram_size = number(k, "memory", "ram_size", err);
    if (*err) {
        return false;
    }
    list = g_key_file_get_string_list(k, "dma", "channels", &n, err);
    if (*err) {
        return false;
    }
    chip.nchans = MIN(n, MAX_CHANS);
    for (unsigned i = 0; i < chip.nchans; i++) {
        chip.chans[i] = g_ascii_strtoull(list[i], NULL, 0);
    }
    chip.units = g_key_file_get_integer_list(k, "dma", "units", &chip.nunits,
                                             err);
    return !*err;
}

QEMU_PLUGIN_EXPORT int qemu_plugin_install(qemu_plugin_id_t id,
                                           const qemu_info_t *info,
                                           int argc, char **argv)
{
    const char *chip_path = NULL;
    GError *err = NULL;

    for (int i = 0; i < argc; i++) {
        if (g_str_has_prefix(argv[i], "chip=")) {
            chip_path = argv[i] + 5;
        } else if (g_str_has_prefix(argv[i], "out=")) {
            out_path = g_strdup(argv[i] + 4);
        } else {
            fprintf(stderr, "sh-cache: unknown argument %s\n", argv[i]);
            return -1;
        }
    }
    if (!g_str_has_prefix(info->target_name, "sh4") || !chip_path) {
        fprintf(stderr, "sh-cache: needs an sh4 QEMU and chip=<file>\n");
        return -1;
    }
    if (!chip_from(chip_path, &err)) {
        fprintf(stderr, "sh-cache: %s: %s\n", chip_path, err->message);
        return -1;
    }
    if (!out_path) {
        out_path = g_strdup("sh-cache.txt");
    }
    big_endian = strcmp(info->target_name, "sh4eb") == 0;
    findings = g_hash_table_new_full(g_int64_hash, g_int64_equal, g_free, g_free);
    lost = g_hash_table_new_full(NULL, NULL, NULL, g_free);
    upkeep = g_hash_table_new(NULL, NULL);
    owed = g_new0(Owed, chip.ram_size / chip.line);
    qemu_plugin_register_vcpu_tb_trans_cb(id, translated, NULL);
    qemu_plugin_register_atexit_cb(id, at_exit, NULL);
    return 0;
}
