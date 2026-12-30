# SPDX-License-Identifier: GPL-2.0-or-later
"""validate.py's checks of the MAIN and display images unpacked from an
update: that what changed is what a mod declared, that new code went into
free room, and that nothing the player needs to start or to update itself was
touched.
"""
import struct

import bootcrit
import dspfind
import modelfw
import patch_image
import sigfind
import sigpatch

MAX_SITE_BYTES = 32
KNOWN_GUI_SITES = ('wave3', 'wave3ov', 'phrase', 'x3000trainpos', 'gridtick', 'gridstrip', 'gridtag', 'gridnew',
                   'bpmtake')
# Sites of ours that run on the display's first screens too, and what they are.
# An update with one is reported as not shown safe, never as passed, and
# patch_update.py writes none.
OPEN_GUI_SITES = {
    'bpmdraw': 'which draws every picture of the display, those of its first screens too: a fault in it would show '
               'from power-on',
    # Counted on the emulated player: the painter runs on the start-up screens,
    # the closer was not seen to; its caller there leaves by the state, which is
    # all zeros then. On the update screen neither runs. Both routines leave
    # without a call until MAIN's words have come in, but the painter's hook
    # itself is in the way of the first screens.
    'recshow': "in the painter of the play screen's small windows, which can run before the main program has sent "
               'anything: a fault in it could show from power-on, though not on the update screen',
    'recclose': "in the function that closes the play screen's small windows, which can run before the main program "
                'has sent anything: a fault in it could show from power-on, though not on the update screen',
}
# Byte rewrites of display code that is equally off the boot path: the detail
# waveform message (0x37) handler runs only when MAIN sends a loaded track's
# waveform.
KNOWN_GUI_TABLES = ('x3000keepwave',)
VECTOR_COPY_DEST = 0xFFF84000
RECORD_BYTES = 12
SHOWN = 8


def changed_ranges(a, b, gap=3):
    """[(lo, hi)] where equal-length buffers differ, joined across gaps shorter
    than `gap` bytes."""
    out, block = [], 4096
    for base in range(0, len(a), block):
        if a[base:base + block] == b[base:base + block]:
            continue
        for i in range(base, min(base + block, len(a))):
            if a[i] != b[i]:
                if out and i - out[-1][1] < gap:
                    out[-1][1] = i + 1
                else:
                    out.append([i, i + 1])
    return [tuple(r) for r in out]


def stock_cave(image):
    """(start, end) file offsets of the profile's cave in the stock image, or
    None when it has none or the image does not hold it."""
    try:
        return sigfind.find_cave(image) if image.p.cave else None
    except sigfind.NotApplied:
        return None


def cave_or_unproven(image, lo, hi):
    """Why [lo, hi) of the stock image is not free space, or None. A profile's
    cave is proven by its strings and hash; anything else must pass
    sigfind.unproven."""
    if image.p.cave:
        try:
            start, end = sigfind.find_cave(image)
        except sigfind.NotApplied as e:
            return str(e)
        if start <= lo and hi <= end:
            return None
    return sigfind.unproven(image, lo, hi)


def overlaps(spans, ranges):
    """[(mod, kind, lo, hi, range)] for every span that overlaps a range."""
    return [(mod, kind, lo, hi, r) for mod, kind, lo, hi in spans for r in ranges if lo < r[1] and r[0] < hi]


def flat_spans(spans, changed, stock_img, table, cave, dsp=None):
    """[(mod, kind, lo, hi)] from what the patch engine says it wrote, or
    from the changed ranges alone when it did not say. A range inside the
    profile's cave is free space although the stock bytes there are code.
    A range inside the DSP program `dsp` (file offsets lo, hi) is an edit of
    it, or code placed in its erased space."""
    if spans is None:
        def kind(lo, hi):
            if table and table[0] <= lo and hi <= table[1]:
                return 'record'
            if dsp and dsp[0] <= lo and hi <= dsp[1]:
                return 'dspfree' if set(stock_img[lo:hi]) == {0xFF} else 'dsp'
            if cave and cave[0] <= lo and hi <= cave[1]:
                return 'free'
            return 'free' if set(stock_img[lo:hi]) == {0xFF} else 'site'
        return [('?', kind(lo, hi), lo, hi) for lo, hi in changed]
    return [(mod, kind, off, off + size) for mod, items in spans.items() for off, size, kind in items]


def check_writes(target, stock_img, out_img, profile, spans, rep, table=None, dsp=None):
    """Checks that hold for every image: what changed is what was declared,
    free space was erased, a site is small. Returns the span list."""
    changed = changed_ranges(stock_img, out_img)
    image = sigfind.Image(profile, stock_img)
    flat = flat_spans(spans, changed, stock_img, table, stock_cave(image), dsp)
    if spans is not None:
        declared = bootcrit.merge([(lo, hi) for _, _, lo, hi in flat])
        # Byte-exact: two declared writes a byte apart would otherwise join
        # into one range that neither of them covers.
        exact = changed_ranges(stock_img, out_img, gap=1)
        stray = [r for r in exact if not any(lo <= r[0] and r[1] <= hi for lo, hi in declared)]
        if stray:
            rep.fail('%s: %d changed ranges no mod declared, first at offset %#x' % (target, len(stray), stray[0][0]))
        else:
            rep.ok('%s: all %d changed ranges are writes a mod declared' % (target, len(exact)))
    for mod, kind, lo, hi in flat:
        if kind == 'free' and not profile.cave and set(stock_img[lo:hi]) != {0xFF}:
            rep.fail('%s: %s claims %#x-%#x as free space, but it is not erased' % (target, mod, lo, hi))
        if kind == 'site' and target == 'main' and hi - lo > MAX_SITE_BYTES:
            rep.fail('%s: %s rewrites %d bytes at %#x, more than a call site' % (target, mod, hi - lo, lo))
    runs = bootcrit.merge([(lo, hi) for _, kind, lo, hi in flat if kind == 'free'])
    proven = 0
    for lo, hi in runs:
        why = cave_or_unproven(image, lo, hi)
        owners = sorted({mod for mod, kind, a, b in flat if kind == 'free' and a < hi and lo < b})
        if why:
            # With no declaration, erased-looking bytes that something points at are data we cannot place
            (rep.unproven if spans is None else rep.fail)(
                '%s: free space %#x-%#x (%s) is not proven free: %s'
                % (target, profile.flash_base + lo, profile.flash_base + hi, ', '.join(owners), why))
        else:
            proven += hi - lo
    if proven:
        rep.ok('%s: %d bytes of free space in %d runs are erased (or cave), unreferenced and outside every declared '
               'segment' % (target, proven, len(runs)))
    return flat


def check_free_unreached(stock_img, flat, base, rep, cave=None, byteorder='<'):
    """No code reachable from any task of the table enters a span a mod claims
    as free space. The table holds every task, not only the boot-critical ones.
    A profile's named cave `cave` is proven by its hash instead."""
    free = [(mod, lo, hi) for mod, kind, lo, hi in flat
            if kind == 'free' and not (cave and cave[0] <= lo and hi <= cave[1])]
    if cave and not free:
        return
    reach = bootcrit.closure(stock_img, base, every_task=True, byteorder=byteorder)
    entered = [(mod, lo, hi) for mod, lo, hi in free if reach.hit(lo, hi)]
    for mod, lo, hi in entered[:SHOWN]:
        rep.fail('main: %s free space %#x-%#x is entered by code the tasks reach' % (mod, base + lo, base + hi))
    if not entered:
        rep.ok('main: no code reachable from the %d routines of every task enters the free space'
               % len(reach.entries))


def dsp_range(stock_img, dsp):
    """(lo, hi) file offsets of the DSP program in the stock MAIN image, or
    None when the player has none or this image does not carry it."""
    if dsp is None:
        return None
    try:
        start = dspfind.find_blob(stock_img, dsp)
    except sigfind.NotApplied:
        return None
    return start, start + dsp.length


def check_dsp_writes(stock_img, flat, dsp, start, rep, out_img=None):
    """The DSP program is data to MAIN, so nothing here is boot-critical code;
    what has to hold is that the code a mod placed in its erased run was
    erased, is away from the run's ends and is not pointed at by the program,
    or, in a boot table, that it is inside the cave, which still held its stock
    code, and that the program does not point into it."""
    placed = [(mod, lo, hi) for mod, kind, lo, hi in flat if kind in ('dspfree', 'dspcave')]
    blob = bytes(stock_img[start:start + dsp.length])
    out_blob = bytes((out_img if out_img is not None else stock_img)[start:start + dsp.length])
    failed = False
    for err in dsp.verify(out_blob):
        failed = True
        rep.fail('dsp: %s' % err)
    for mod, lo, hi in placed:
        a = dspfind.program_address(dsp, blob, lo - start)
        b = a + (hi - lo) // dsp.WORD * dsp.STEP
        why = dsp.room_problem(blob, stock_img[lo:hi], a, b)
        if not why:
            refs = dspfind.program_references(dsp, blob, a, b)
            why = 'the program points into it, at %#x' % refs[0] if refs else None
        if why:
            failed = True
            rep.fail('dsp: %s places code at %#x-%#x, but it is %s' % (mod, a, b, why))
    edits = sum(1 for _, kind, _, _ in flat if kind == 'dsp')
    if (edits or placed) and not failed:
        rep.ok('dsp: %d words of the DSP program edited, %d bytes of code placed in its %s, which '
               'nothing in the program points into' % (edits, sum(hi - lo for _, lo, hi in placed), dsp.ROOM))


def check_main_image(stock_img, out_img, profile, spans, rep, dsp=None):
    base = profile.flash_base
    span = dsp_range(stock_img, dsp)
    flat = check_writes('main', stock_img, out_img, profile, spans, rep, dsp=span)
    if span:
        check_dsp_writes(stock_img, flat, dsp, span[0], rep, out_img=out_img)
    cave = stock_cave(sigfind.Image(profile, stock_img))
    if spans is None:
        summarize_writes('main', flat, base, rep)
    closure = bootcrit.closure(stock_img, base, byteorder=profile.byteorder)
    if not any(t in closure.roots for t in bootcrit.UPDATE_TASKS):
        if spans is not None:
            rep.fail('main: the update task is not in the image, so the boot-critical set cannot be built')
            return
        if any(kind != 'free' for _, kind, _, _ in flat):
            rep.unproven('main: no update task found in this image, so a write to existing code cannot be placed '
                         'inside or outside the boot-critical set')
        check_free_unreached(stock_img, flat, base, rep, cave, byteorder=profile.byteorder)
        rep.not_checked.append('the boot-critical set: this image has no task of the names it is built from')
        return
    rep.ok('main: boot-critical set built from %s: %d routines, %d bytes, %d ranges'
           % (', '.join(sorted(closure.roots)) or 'no task', len(closure.entries),
              sum(hi - lo for lo, hi in closure.ranges), len(closure.ranges)))
    bad = overlaps(flat, closure.ranges)
    for mod, kind, lo, hi, (rlo, rhi) in bad[:SHOWN]:
        where = closure.routine_at(max(lo, rlo))
        func = ('routine %#x, reached from %s' % (base + where[0], where[1])) if where else 'the vector area or a task descriptor'
        rep.fail('main: %s %s at %#x-%#x overlaps boot-critical code (%s)' % (mod, kind, base + lo, base + hi, func))
    if len(bad) > SHOWN:
        rep.fail('main: %d more overlaps' % (len(bad) - SHOWN))
    if not bad:
        rep.ok('main: %d declared writes, none in boot-critical code' % len(flat))
    check_free_unreached(stock_img, flat, base, rep, cave, byteorder=profile.byteorder)
    rep.not_checked.append('%d indirect calls and jumps in the walked code are not followed, so the boot-critical set '
                           'is a lower bound' % closure.unresolved)
    missing = [n for n in bootcrit.task_roots(profile.byteorder) if n not in closure.roots]
    if closure.roots:
        rep.not_checked.append('no task of these names in this image, so no root from them: %s' % ', '.join(missing))


def summarize_writes(target, flat, base, rep):
    """What a change that came with no declaration did, in firmware addresses."""
    names = {'free': 'in erased space', 'site': 'over existing code', 'record': 'in the load table',
             'dsp': 'over words of the DSP program', 'dspfree': 'in the erased run of the DSP program',
             'dspcave': 'in the cave of the DSP program'}
    for kind in ('site', 'free', 'record', 'dsp', 'dspfree', 'dspcave'):
        runs = [(lo, hi) for _, k, lo, hi in flat if k == kind]
        if not runs:
            continue
        shown = ', '.join('%#x-%#x' % (base + lo, base + hi) for lo, hi in runs[:SHOWN])
        more = ' and %d more' % (len(runs) - SHOWN) if len(runs) > SHOWN else ''
        rep.note('%s: %d bytes in %d ranges %s: %s%s'
                 % (target, sum(hi - lo for lo, hi in runs), len(runs), names[kind], shown, more))


def load_records(img, profile):
    return [struct.unpack_from(profile.byteorder + 'III', img, profile.loadtab_off + RECORD_BYTES * k)
            for k in range(profile.loadtab_n)]


def known_gui_sites(stock_img, profile, names=KNOWN_GUI_SITES, tables=KNOWN_GUI_TABLES):
    """Byte ranges of the display image where a mod may rewrite code: the
    routine sites our mods have, found in the stock image by their
    instructions, and the bytes of the known rewrites.
    All but gridnew's are inside pixel renderers (the centre waveform's and the
    overview strip's), which the display task runs only when it draws a
    waveform, long after the load table, the vector copy and the update screen
    are up; gridnew's is in the code that takes a loaded track's beat grid and
    bpmtake's in the code that takes a deck state from a running MAIN. The
    image has no call graph, so any other site cannot be shown to stay off the
    boot path."""
    image = sigfind.Image(profile, stock_img)
    ours = patch_image.PATCH_SETS['gui'][modelfw.DEFAULT_MODEL]
    ranges = []
    for name in names:
        mod = ours.mods[name]
        for at in sigfind.sig_hits(image, mod.sig):
            ranges.append((at + 2 * mod.start, at + 2 * mod.end))
    shipped = [name for name in tables if name in ours.tables]
    spans = {}
    sigpatch.patch_tables(stock_img, ours.tables, shipped, 'validate', {}, spans)
    for name in shipped:
        ranges += [(lo, lo + size) for lo, size, _ in spans.get(name, [])]
    return ranges


def check_gui_image(stock_img, out_img, profile, spans, rep):
    table = (profile.loadtab_off, profile.loadtab_off + RECORD_BYTES * profile.loadtab_n)
    flat = check_writes('gui', stock_img, out_img, profile, spans, rep, table)
    before, after = load_records(stock_img, profile), load_records(out_img, profile)
    protected = [table]
    for dest, src, size in before:
        if dest == VECTOR_COPY_DEST and size:
            protected.append((src - profile.flash_base, src - profile.flash_base + size))
    known = known_gui_sites(stock_img, profile)
    boot = known_gui_sites(stock_img, profile, OPEN_GUI_SITES, tables=())

    def within(sites):
        return [(mod, lo, hi) for mod, kind, lo, hi in flat
                if kind == 'site' and any(a <= lo and hi <= b for a, b in sites)]

    opened = within(boot)
    unknown = [(mod, lo, hi) for mod, kind, lo, hi in flat
               if kind == 'site' and (mod, lo, hi) not in within(known) + opened]
    for mod, lo, hi in opened:
        rep.unproven('gui: %s rewrites %#x-%#x, %s' % (mod, lo, hi, OPEN_GUI_SITES.get(mod, 'not shown safe')))
    for mod, lo, hi in unknown[:SHOWN]:
        rep.fail('gui: %s rewrites %#x-%#x, which is not one of the known display sites, and the display image has '
                 'no call graph to show it stays off the boot path' % (mod, lo, hi))
    if flat and not unknown and not opened:
        rep.ok('gui: every site rewritten is one of the known pixel-renderer sites')
    filled = 0
    for k, (was, now) in enumerate(zip(before, after)):
        if was == now:
            continue
        dest, src, size = now
        if was[2] != 0:
            rep.fail('gui: load record %d was in use and changed' % k)
        elif not (profile.ram_base <= dest and dest + size <= profile.ram_end):
            rep.fail('gui: load record %d puts %d bytes at %#x, outside on-chip RAM' % (k, size, dest))
        elif not 0 <= src - profile.flash_base <= len(out_img) - size:
            rep.fail('gui: load record %d reads from outside the image' % k)
        elif any(d < dest + size and dest < d + z for j, (d, _, z) in enumerate(after) if j != k and z):
            rep.fail('gui: load record %d overlaps another record in RAM' % k)
        else:
            filled += 1
    if filled:
        rep.ok('gui: %d load records filled, each a free one inside on-chip RAM with no overlap' % filled)
    bad = overlaps([s for s in flat if s[1] != 'record'], protected)
    for mod, kind, lo, hi, _ in bad:
        rep.fail('gui: %s %s at offset %#x-%#x overlaps the load table or the vector copy' % (mod, kind, lo, hi))
    if not bad:
        rep.ok('gui: no write touches the load table or the vector copy')
    rep.not_checked.append('the display image has no call graph: only its load table, vector copy and undeclared '
                           'bytes are protected, not the routines it runs at boot')
