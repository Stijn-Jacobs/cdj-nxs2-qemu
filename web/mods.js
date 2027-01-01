// SPDX-License-Identifier: GPL-2.0-or-later
// Patch a player's firmware images with mods, the way modtools/patch_image.py
// patches the desktop's: the same sites found by signature, the same routines
// in the same places, the same bytes. The patches and their routines come from
// mods.json, which scripts/web/export_mods.py writes from that tool's own
// registries, with the words the pages show each mod with.
//
// An image is taken as it comes. A patch that cannot go in is left out and
// reported, and the others still go in; one this code or the desktop tools put
// in earlier is recognised and left alone.

import { sha256 } from './update.js';

const ERASED = 0xFF;
// The on-chip data copy of the display image, which is not code.
const ONCHIP_DATA = 0xFFF80000;
// DSP fetch packets are eight words; the program's branches count from their start.
const FETCH_PACKET = 32;
const DSP_EDGE = 512;
const PAIR_WINDOW = 16;

// A patch the image cannot take: reported, and the others still go in.
export class NotApplied extends Error {}
// The image or the manifest is not what the patcher expects: nothing is patched.
export class ModError extends Error {}

export async function loadMods(url = 'mods.json') {
  const res = await fetch(url);
  return res.ok ? res.json() : null;
}

export const fromBase64 = (text) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0));
const alignUp = (n, to) => Math.ceil(n / to) * to;
const alignDown = (n, to) => Math.floor(n / to) * to;
const hex = (n) => `0x${n.toString(16)}`;

export function find(hay, needle, from = 0, to = hay.length) {
  const last = to - needle.length;
  for (let i = hay.indexOf(needle[0], from); i >= 0 && i <= last; i = hay.indexOf(needle[0], i + 1)) {
    let k = 1;
    while (k < needle.length && hay[i + k] === needle[k]) k++;
    if (k === needle.length) return i;
  }
  return -1;
}

export function* allFinds(hay, needle) {
  for (let at = find(hay, needle); at >= 0; at = find(hay, needle, at + 1)) yield at;
}

// Non-overlapping, as bytes.find steps by the probe's length.
function occurrences(window, probe) {
  const found = [];
  for (let at = find(window, probe); at >= 0; at = find(window, probe, at + probe.length)) found.push(at);
  return found;
}

function replaceAll(window, old, now) {
  const out = window.slice();
  for (const at of occurrences(window, old)) out.set(now, at);
  return out;
}

const equal = (a, b) => a.length === b.length && a.every((v, i) => v === b[i]);

function packWords(values, size, little) {
  const out = new Uint8Array(values.length * size);
  const view = new DataView(out.buffer);
  values.forEach((v, i) => (size === 2 ? view.setUint16(i * 2, v, little) : view.setUint32(i * 4, v, little)));
  return out;
}

const pack16 = (ops, little) => packWords(ops, 2, little);
const pack32 = (words, little) => packWords(words, 4, little);

const isPcrelLoad = (op) => (op & 0xF000) === 0xD000;

export class Image {
  constructor(profile, data) {
    this.p = profile;
    this.d = Uint8Array.from(data);
    this.view = new DataView(this.d.buffer);
    this.recs = [];
    for (let i = 0; i < profile.loadtabN; i++) {
      const at = profile.loadtabOff + 12 * i;
      this.recs.push([0, 4, 8].map((k) => this.view.getUint32(at + k, profile.little)));
    }
  }

  // [record index, dest, file offset, size] of every copy record; an image
  // with no load table runs in place, identity-mapped.
  copies() {
    const p = this.p;
    if (!p.loadtabN) return [[-1, p.flashBase, 0, this.d.length]];
    const found = [];
    this.recs.forEach(([dest, src, size], i) => {
      if (i % 4 !== 3 && size && src >= p.flashBase && src - p.flashBase + size <= this.d.length) {
        found.push([i, dest, src - p.flashBase, size]);
      }
    });
    return found;
  }

  addrOf(off, required = true) {
    for (const [, dest, src, size] of this.copies()) {
      if (src <= off && off < src + size) return dest + off - src;
    }
    if (required) throw new ModError(`file offset ${hex(off)} is not in any copied segment`);
    return null;
  }

  offOf(addr, required = true) {
    for (const [, dest, src, size] of this.copies()) {
      if (dest <= addr && addr < dest + size) return src + addr - dest;
    }
    if (required) throw new ModError(`address ${hex(addr)} is not in any copied segment`);
    return null;
  }

  u16(off) {
    return this.view.getUint16(off, this.p.little);
  }

  u32(off) {
    return this.view.getUint32(off, this.p.little);
  }
}

function wordMatches(img, off, want) {
  const op = img.u16(off);
  return op === want || (isPcrelLoad(want) && (op & 0xFF00) === (want & 0xFF00));
}

// File offsets of every place `sig` occurs behind file offset `after`. A
// mov.l @(disp,pc) matches on opcode and register only; the image is searched
// for the longest run of exact halfwords and each find is checked whole.
export function sigHits(img, sig, after = 0) {
  let runs = [], start = null;
  [...sig, null].forEach((want, k) => {
    if (want !== null && !isPcrelLoad(want)) {
      start ??= k;
    } else if (start !== null) {
      runs.push([k - start, start]);
      start = null;
    }
  });
  if (!runs.length) throw new ModError('a signature of nothing but literal loads cannot be searched for');
  const [length, first] = runs.reduce((best, run) => (run[0] > best[0] || (run[0] === best[0] && run[1] > best[1]) ? run : best));
  const probe = pack16(sig.slice(first, first + length), img.p.little);
  const hits = [];
  for (const [, dest, src, size] of img.copies()) {
    if (dest >= ONCHIP_DATA) continue;
    const end = src + size - 2 * sig.length;
    const from = Math.max(src, after);
    for (let at = find(img.d, probe, from + 2 * first); at - 2 * first >= 0 && at - 2 * first <= end; at = find(img.d, probe, at + 1)) {
      const off = at - 2 * first;
      if ((off - src) % 2 === 0 && off >= from && sig.every((want, k) => wordMatches(img, off + 2 * k, want))) hits.push(off);
    }
  }
  return hits;
}

function literalOffset(img, off) {
  const op = img.u16(off);
  if (!isPcrelLoad(op)) throw new NotApplied('import site does not load a literal');
  return img.offOf(alignDown(img.addrOf(off), 4) + 4 + (op & 0xFF) * 4);
}

function anchorOffset(img, anchor) {
  const after = anchor.after ? anchorOffset(img, anchor.after) : 0;
  let hits = sigHits(img, anchor.sig, after);
  if (anchor.after) hits = hits.slice(0, 1);
  if (hits.length !== 1) throw new NotApplied('import site found ' + hits.length + ' times');
  return hits[0] + 2 * anchor.index;
}

export function anchorValue(img, anchor) {
  const off = anchorOffset(img, anchor);
  if (!anchor.literal) return img.addrOf(off) + anchor.delta;
  return img.u32(literalOffset(img, off)) + anchor.delta;
}

export function largestErasedRun(img) {
  if (img.erased) return img.erased;
  let best = { start: 0, end: 0 };
  for (let i = 0; i < img.d.length;) {
    if (img.d[i] !== ERASED) {
      i++;
      continue;
    }
    let j = i;
    while (j < img.d.length && img.d[j] === ERASED) j++;
    if (j - i > best.end - best.start) best = { start: i, end: j };
    i = j;
  }
  img.erased = best;
  return best;
}

// File offset of the shell handler whose name string is `name`. The shell's
// table names the string, on a word boundary, by its cached or its uncached
// address, and the handler in the word after it.
function handlerOffset(img, name) {
  const text = Uint8Array.from(`${name}\0`, (c) => c.charCodeAt(0));
  const at = find(img.d, text);
  if (at < 0 || find(img.d, text, at + 1) >= 0) {
    throw new NotApplied(`the shell string '${name}' is not in the image exactly once`);
  }
  const here = img.p.flashBase + at;
  const hits = [here, (here | 0xA0000000) >>> 0].flatMap((word) => (
    [...allFinds(img.d, pack32([word], img.p.little))].filter((hit) => hit % 4 === 0)));
  if (hits.length !== 1 || hits[0] + 8 > img.d.length) {
    throw new NotApplied(`the shell table does not name '${name}' exactly once`);
  }
  return img.offOf(img.u32(hits[0] + 4));
}

// [start, end] file offsets of the profile's cave: code the firmware never
// runs, from the lowest shell handler the profile names to the one that ends
// it, which must still hold the bytes of the stock image.
async function findCave(img) {
  const cave = img.p.cave;
  const start = Math.min(...cave.handlers.map((name) => handlerOffset(img, name)));
  const end = handlerOffset(img, cave.end);
  if (end <= start) throw new NotApplied('the shell handlers are not in the order the cave expects');
  if ((await sha256(img.d.subarray(start, end))) !== cave.sha256) {
    throw new NotApplied('the cave holds other bytes than the stock firmware');
  }
  return [start, end];
}

// An image of `profile` with its cave looked up: img.cave is null without one,
// [start, end], or the NotApplied that says why it is not there.
export async function openImage(profile, data) {
  const img = new Image(profile, data);
  img.cave = null;
  if (profile.cave) {
    try {
      img.cave = await findCave(img);
    } catch (err) {
      if (!(err instanceof NotApplied)) throw err;
      img.cave = err;
    }
  }
  return img;
}

function caveRange(img) {
  if (img.cave instanceof Error) throw img.cave;
  return img.cave;
}

// [instruction file offset, literal file offset, width] of every mov.l/mov.w
// @(disp,pc) load in the copied segments.
function literalPoolReads(img) {
  if (img.reads) return img.reads;
  const reads = [];
  for (const [, dest, src, size] of img.copies()) {
    if (dest >= ONCHIP_DATA) continue;
    for (let k = 0; k < size >> 1; k++) {
      const op = img.u16(src + 2 * k);
      const pc = dest + 2 * k;
      let lit, width;
      if ((op & 0xF000) === 0xD000) [lit, width] = [alignDown(pc, 4) + 4 + (op & 0xFF) * 4, 4];
      else if ((op & 0xF000) === 0x9000) [lit, width] = [pc + 4 + (op & 0xFF) * 2, 2];
      else continue;
      const off = img.offOf(lit, false);
      if (off !== null) reads.push([src + 2 * k, off, width]);
    }
  }
  img.reads = reads;
  return reads;
}

// File offsets of the words that point into [lo, hi) in either cache alias and
// sit where a pointer would: in a literal pool some load reads, or in a table
// of three or more image addresses in a row.
function referenced(img, lo, hi) {
  const mask = 0x1FFFFFFF;
  const base = img.p.flashBase & mask;
  const cached = img.p.flashBase >>> 24;
  const n = img.d.length >> 2;
  const words = new Uint32Array(n);
  for (let k = 0; k < n; k++) words[k] = img.u32(4 * k);
  // A word whose two halves start with the same byte is a pair of 16-bit table entries.
  const points = new Uint8Array(n);
  words.forEach((w, k) => {
    const top = w >>> 24;
    const off = (w & mask) - base;
    points[k] = (top === cached || top === (cached | 0xA0)) && top !== ((w >>> 8) & 0xFF) && off >= 0 && off < img.d.length;
  });
  const reads = literalPoolReads(img);
  const pooled = new Set(reads.filter(([, , width]) => width === 4).map(([, lit]) => lit >> 2));
  const hits = [];
  for (let i = 0; i < n;) {
    if (!points[i]) {
      i++;
      continue;
    }
    let j = i;
    while (j < n && points[j]) j++;
    const table = j - i >= 3;
    for (let k = i; k < j; k++) {
      const off = (words[k] & mask) - base;
      if ((table || pooled.has(k)) && lo <= off && off < hi) hits.push(4 * k);
    }
    i = j;
  }
  for (const [, lit] of reads) if (lo <= lit && lit < hi) hits.push(lit);
  return hits;
}

// Why [lo, hi) cannot be taken as free space, or null when it can.
export function unproven(img, lo, hi) {
  if (hi <= lo || img.d.subarray(lo, hi).some((b) => b !== ERASED)) return 'not erased';
  if (img.p.loadtabN) {
    for (const [, , src, size] of img.copies()) {
      if (src < hi && lo < src + size) return `inside the segment the load table copies from ${hex(src)}`;
    }
  }
  const hits = referenced(img, lo, hi);
  if (hits.length) return `the word at ${hex(Math.min(...hits))} points into it`;
  return null;
}

// Address where the range the routines are placed in ends.
function freeEnd(img) {
  const p = img.p;
  if (p.cave) return p.flashBase + caveRange(img)[1];
  if (p.ramBase !== null) return p.ramEnd;
  return p.flashBase + largestErasedRun(img).end;
}

function importValue(img, imp) {
  if ('freeEnd' in imp) {
    if (img.p.loadtabN) throw new NotApplied('a scatter-loaded image has no free range to hand words over in');
    return freeEnd(img) + imp.freeEnd;
  }
  return anchorValue(img, imp.anchor);
}

// [offset in the routine, import] for every word that holds an import's stock value.
function importOffsets(mod, blob, little) {
  const found = [];
  for (const imp of mod.imports) {
    const packed = pack32([imp.stock], little);
    const offs = [];
    for (let o = 0; o < blob.length - 3; o += 4) if (equal(blob.subarray(o, o + 4), packed)) offs.push(o);
    if (!offs.length) throw new ModError(`the routine of '${mod.what}' holds no word ${hex(imp.stock)} to import`);
    found.push(...offs.map((o) => [o, imp]));
  }
  return found;
}

// Offsets of the words of a routine that differ per image.
function imageWords(mod, blob, little) {
  return [...importOffsets(mod, blob, little).map(([o]) => o), ...(mod.literal ? [blob.length - 4] : [])];
}

function replacedLiteral(img, mod, sigOff) {
  const values = new Set();
  for (let k = mod.start; k < mod.end; k++) {
    if (!isPcrelLoad(img.u16(sigOff + 2 * k))) continue;
    values.add(img.u32(literalOffset(img, sigOff + 2 * k)));
  }
  if (values.size !== 1) throw new NotApplied(`replaced code loads ${values.size} different literals`);
  return [...values][0];
}

// The routine as this image gets it: the replaced literal and the imported
// addresses filled in.
function routineBytes(img, mod, blob, sigOff) {
  const little = img.p.little;
  const routine = Uint8Array.from(blob);
  if (mod.literal) routine.set(pack32([replacedLiteral(img, mod, sigOff)], little), routine.length - 4);
  for (const [off, imp] of importOffsets(mod, blob, little)) routine.set(pack32([importValue(img, imp)], little), off);
  return routine;
}

// [null, dest, file offset] for room inside an image that runs in place: the
// profile's cave, its named range, or the largest erased run. The routines are
// written straight there, so there is no copy record.
// Why the words the routines of `mods` keep at the end of the free range may
// not be theirs, or null: sigpatch.py's shared_words_problem.
function sharedWordsProblem(img, mods, used) {
  const deltas = mods.flatMap((mod) => (mod.imports ?? []).filter((imp) => 'freeEnd' in imp).map((imp) => imp.freeEnd));
  if (!deltas.length || img.p.cave) return null;
  const end = freeEnd(img);
  const lo = end + Math.min(...deltas);
  if (lo < used) return `the routines reach the words they share at ${hex(lo)}`;
  const why = unproven(img, lo - img.p.flashBase, end - img.p.flashBase);
  return why && `the words the routines share at ${hex(lo)} are not proven free: ${why}`;
}

function placeInplace(img, size) {
  const p = img.p;
  if (p.cave) {
    let start, end;
    try {
      [start, end] = caveRange(img);
    } catch (err) {
      throw new ModError(err.message);
    }
    start = alignUp(start, 4);
    if (end - start >= size) return [null, p.flashBase + start, start];
  } else if (p.ramBase === null) {
    const run = largestErasedRun(img);
    const start = alignUp(run.start, 16);
    if (run.end - start >= size) {
      const why = unproven(img, run.start, start + size);
      if (why) throw new ModError(`the largest erased run, ${hex(p.flashBase + start)}, is not proven free: ${why}`);
      return [null, p.flashBase + start, start];
    }
  } else {
    const lo = p.ramBase - p.flashBase, hi = Math.min(p.ramEnd - p.flashBase, img.d.length);
    for (let off = lo, run = 0; off < hi; off++) {
      run = img.d[off] === ERASED ? run + 1 : 0;
      if (run < size) continue;
      const start = off + 1 - run;
      const why = unproven(img, start, start + size);
      if (why) throw new ModError(`the erased span at ${hex(p.flashBase + start)} is not proven free: ${why}`);
      return [null, p.flashBase + start, start];
    }
  }
  const where = p.ramBase === null ? 'the image' : `${hex(p.ramBase)}-${hex(p.ramEnd)}`;
  throw new ModError(`no erased span of ${size} bytes in ${where}`);
}

// Where the last memory pool ends that starts in the zero-filled area
// start-end, or end: sigpatch.py's pools_end.
function poolsEnd(img, start, end) {
  const view = new DataView(img.d.buffer, img.d.byteOffset, img.d.byteLength);
  const { little } = img.p;
  let past = end;
  for (let at = 12; at + 4 <= img.d.length; at += 4) {
    const pool = view.getUint32(at, little);
    if (pool < start || pool >= end) continue;
    const blocks = view.getUint32(at - 8, little);
    const bytes = view.getUint32(at - 4, little);
    const before = view.getUint32(at - 12, little);
    if (before >= img.p.ramBase && before < img.p.ramEnd) continue;     // a thread's entry, priority, stack
    if (blocks < 2 || blocks > 0x1000 || bytes < 4 || bytes > 0x10000) continue;
    const to = pool + blocks * bytes;
    if (to <= img.p.ramEnd) past = Math.max(past, to);
  }
  return past;
}

// [the last on-chip RAM segment, where the zero-filled area behind it ends,
// where RAM is free from]: sigpatch.py's ram_room.
function ramRoom(img) {
  const p = img.p;
  const ram = img.copies().filter((c) => p.ramBase <= c[1] && c[1] < p.ramEnd);
  if (!ram.length) throw new ModError('no on-chip RAM segment in the load table');
  const closed = ram.filter((c) => img.recs[c[0] | 3][0] === c[1] + c[3] && img.recs[c[0] | 3][1]);
  if (!closed.length) {
    throw new ModError('on-chip RAM group does not end in its zero-fill record -- unfamiliar load table');
  }
  const last = closed.reduce((best, c) => (c[1] + c[3] > best[1] + best[3] ? c : best));
  const [start, size] = img.recs[last[0] | 3];
  return [last, start + size, poolsEnd(img, start, start + size)];
}

// The addresses in [lo, hi), in any cache alias, that the copied segments
// name: a literal their code loads, or a word of a table of three or more
// addresses of that RAM. sigfind.py's named_addresses.
function namedAddresses(img, lo, hi) {
  const plain = (v) => v % 0x20000000;
  const alias = (v) => [0, 1, 4, 5].includes(v >>> 29);
  const [base, end] = [plain(img.p.ramBase), plain(img.p.ramEnd)];
  const points = (at) => alias(img.u32(at)) && plain(img.u32(at)) >= base && plain(img.u32(at)) < end;
  const found = new Set(literalPoolReads(img)
    .filter(([, lit, width]) => width === 4 && lit % 4 === 0 && lit + 4 <= img.d.length).map(([, lit]) => lit));
  for (const [, , src, size] of img.copies()) {
    let run = [];
    const stop = alignDown(src + size, 4);
    for (let at = alignUp(src, 4); at <= stop; at += 4) {
      if (at < stop && points(at)) {
        run.push(at);
        continue;
      }
      if (run.length >= 3) run.forEach((k) => found.add(k));
      run = [];
    }
  }
  return [...found].map((at) => img.u32(at))
    .filter((v) => alias(v) && plain(v) >= plain(lo) && plain(v) < plain(hi));
}

// Why the firmware may write in the on-chip RAM lo-hi, or null: sigpatch.py's in_use.
function inUse(img, lo, hi) {
  const [, zeros, free] = ramRoom(img);
  if (lo < free) return `a memory pool of the firmware runs to ${hex(free)}`;
  const named = namedAddresses(img, zeros, hi);
  return named.length ? `the firmware names ${hex(Math.min(...named))}, behind its zero-filled area` : null;
}

// [record index, dest, file offset] for the routines' segment.
function placeSegment(img, size) {
  const p = img.p;
  if (!p.loadtabN) return placeInplace(img, size);
  const ram = img.copies().filter((c) => p.ramBase <= c[1] && c[1] < p.ramEnd);
  const [last, , room] = ramRoom(img);
  if (ram.some((c) => c[1] + c[3] > last[1] + last[3])) {
    throw new ModError('on-chip RAM is loaded behind the zero-filled area -- unfamiliar load table');
  }
  const dest = alignUp(room, 0x1000);
  const used = inUse(img, dest, dest + size);
  if (used) throw new ModError(`the RAM at ${hex(dest)} is not proven free: ${used}`);

  const behind = (copies) => alignUp(Math.max(...copies.map((c) => c[2] + c[3])), 16);
  const erased = (at) => img.d.subarray(at, at + size).every((b) => b === ERASED);
  let src = behind(ram);
  if (!erased(src)) src = behind(img.copies());       // another segment's source follows: behind the last of all
  if (src + size > img.d.length || !erased(src)) throw new ModError('no erased flash after the on-chip RAM segments');
  const why = unproven(img, src, src + size);
  if (why) throw new ModError(`the flash after the on-chip RAM segments is not proven free: ${why}`);
  for (const [, cdest, , csize] of img.copies()) {
    if (cdest < dest + size && dest < cdest + csize) throw new ModError(`${hex(dest)} is already loaded`);
  }
  const free = img.recs.findIndex((r, i) => i % 4 !== 3 && r[2] === 0);
  if (free < 0) throw new ModError('no free load-table record');
  return [free, dest, src];
}

// args; mov.l target,r1; jsr @r1; nop; bra resume; nop; the literal; nops up
// to resume. With jump, mov.l target,r1; jmp @r1; nop instead: the target (a
// hook trampoline) comes back to resume itself.
function callSite(mod, site, resume, target, little, jump) {
  const ops = [...mod.args];
  const loadAt = ops.length;
  ops.push(...(jump ? [null, 0x412B, 0x0009] : [null, 0x410B, 0x0009, null, 0x0009]));
  const lit = (site + 2 * ops.length + 3) & ~3;
  const loadPc = site + 2 * loadAt;
  ops[loadAt] = 0xD100 | Math.floor((lit - (alignDown(loadPc, 4) + 4)) / 4);
  if (!jump) {
    const braPc = site + 2 * (loadAt + 3);
    ops[loadAt + 3] = 0xA000 | (Math.floor((resume - (braPc + 4)) / 2) & 0xFFF);
  }
  const code = [...pack16(ops, little)];
  const nops = (n) => (n > 0 ? [...pack16(new Array(n / 2).fill(0x0009), little)] : []);
  code.push(...nops(lit - site - code.length), ...pack32([target], little));
  code.push(...nops(resume - site - code.length));
  if (code.length !== resume - site) throw new NotApplied('call does not fit the replaced code');
  return Uint8Array.from(code);
}

// The code shared by every selected hook mod on one span, placed at `at`
// (4-aligned) and entered by callSite(jump): the span moved here, the
// registers r0-r7 pushed, each hook called with r4 pointing at them and r5 at
// the stack as the span left it, the registers popped and a return through pr.
function trampoline(span, spanLiterals, hooks, resume, at, little) {
  const n = span.length;
  span.forEach((op, i) => {
    if ((op & 0xF000) === 0x9000 || (op & 0xF000) === 0xB000 || (op & 0xFF00) === 0xC700 || (op & 0xF0DF) === 0x0003) {
      throw new ModError(`span op ${hex(op)} at +${2 * i} cannot be moved`);
    }
    let disp;
    if ((op & 0xF900) === 0x8900) disp = (op & 0xFF) - (op & 0x80 ? 0x100 : 0);
    else if ((op & 0xF000) === 0xA000) disp = (op & 0xFFF) - (op & 0x800 ? 0x1000 : 0);
    else return;
    if (!(i + 2 + disp >= 0 && i + 2 + disp <= n)) throw new ModError(`span branch at +${2 * i} leaves the span`);
  });
  const lastOp = span[n - 1];
  if ((lastOp & 0xFD00) === 0x8D00 || (lastOp & 0xF000) === 0xA000 || (lastOp & 0xF0DF) === 0x400B) {
    throw new ModError('span ends in a delayed branch without its slot');
  }

  const codeLen = 2 * (n + 20 + 5 * hooks.length);
  const pool = at + ((codeLen + 3) & ~3);
  const lits = [resume, ...hooks, ...spanLiterals];
  const disp = (pc, k) => Math.floor((pool + 4 * k - (alignDown(pc, 4) + 4)) / 4);

  const ops = [];
  let k = 1 + hooks.length;
  span.forEach((op, i) => {
    if (isPcrelLoad(op)) op = (op & 0xFF00) | disp(at + 2 * i, k++);
    ops.push(op);
  });
  for (let r = 7; r >= 0; r--) ops.push(0x2F06 | (r << 4));
  hooks.forEach((_, j) => {
    const pc = at + 2 * (ops.length + 2);
    ops.push(0x65F3, 0x7520, 0xD100 | disp(pc, 1 + j), 0x410B, 0x64F3);
  });
  for (let r = 1; r < 8; r++) ops.push(0x50F0 | (r << 8) | r);
  ops.push(0xC700 | disp(at + 2 * ops.length, 0), 0x4026, 0x60F2, 0x000B, 0x7F20);
  const code = [...pack16(ops, little)];
  while (code.length < pool - at) code.push(...pack16([0x0009], little));
  return Uint8Array.from([...code, ...pack32(lits, little)]);
}

function trampolineSize(span, hooks, little) {
  return trampoline(span, new Array(span.filter(isPcrelLoad).length).fill(0), new Array(hooks).fill(0), 0, 0, little).length;
}

// Hooks on one span in the order the trampoline calls them: alphabetical,
// each moved behind the ones it names in `after`.
function callOrder(names, mods) {
  const ordered = [];
  const waiting = [...names];
  while (waiting.length) {
    const ready = waiting.find((n) => !mods[n].after.some((a) => waiting.includes(a)));
    if (ready === undefined) throw new ModError(`hooks ${waiting.join(', ')} each wait for another to run first`);
    ordered.push(ready);
    waiting.splice(waiting.indexOf(ready), 1);
  }
  return ordered;
}

// [offset, bytes] of the longest stretch of a routine that is the same in
// every image: between the words a value of the image is written into.
function fixedPart(mod, blob, little) {
  const masked = imageWords(mod, blob, little).flatMap((o) => [o, o + 4]).sort((a, b) => a - b);
  const edges = [0, ...masked, blob.length];
  let best = [edges[0], edges[1]];
  for (let k = 2; k + 1 < edges.length; k += 2) {
    if (edges[k + 1] - edges[k] > best[1] - best[0]) best = [edges[k], edges[k + 1]];
  }
  return [best[0], blob.subarray(best[0], best[1])];
}

// The address an earlier patch put its shared segment at, from where the
// routines it applied now sit; null when there is none.
function earlierSegment(img, mods, blobs) {
  const bases = new Set();
  for (const [name, mod] of Object.entries(mods)) {
    const [skip, probe] = fixedPart(mod, blobs[name], img.p.little);
    if (probe.length < 8) continue;
    const hit = find(img.d, probe);
    if (hit < 0 || find(img.d, probe, hit + 1) >= 0) continue;
    const addr = img.addrOf(hit, false);
    if (addr !== null) bases.add(addr - skip - mod.offset);
  }
  if (bases.size > 1) throw new NotApplied('the image carries routines from more than one earlier patch');
  return bases.size ? [...bases][0] : null;
}

// Whether the image holds this mod's routine at file offset `off`, apart from
// the words that differ per image.
function matchesRoutine(img, mod, blob, off) {
  if (off + blob.length > img.d.length) return false;
  const skipped = imageWords(mod, blob, img.p.little);
  return blob.every((b, k) => img.d[off + k] === b || skipped.some((s) => s <= k && k < s + 4));
}

// File offsets of the start of the replaced span wherever the image holds the
// call this engine writes for `mod` to `target`, between the halfwords the
// signature has around the span. The call is found by its literal.
function findApplied(img, mod, target) {
  const little = img.p.little;
  const pool = pack32([target], little);
  const span = 2 * (mod.end - mod.start);
  const found = new Set();
  for (const lit of allFinds(img.d, pool)) {
    for (let site = Math.max(lit - 2 * (mod.args.length + 7), 2 * mod.start); site <= lit; site += 2) {
      const addr = img.addrOf(site, false);
      if (addr === null || site + span > img.d.length) continue;
      let want;
      try {
        want = callSite(mod, addr, addr + span, target, little, mod.hook);
      } catch (err) {
        if (!(err instanceof NotApplied)) throw err;
        continue;
      }
      const around = [
        ...mod.sig.slice(0, mod.start).map((w, k) => [site - 2 * (mod.start - k), w]),
        ...mod.sig.slice(mod.end).map((w, k) => [site + span + 2 * k, w]),
      ];
      if (equal(img.d.subarray(site, site + want.length), want)
          && around.every(([off, w]) => off + 2 <= img.d.length && wordMatches(img, off, w))) found.add(site);
    }
  }
  return [...found].sort((a, b) => a - b);
}

// Apply the routines `names` of `image` ({profile, total, sites, routines}) to
// `data`. A patch that cannot go in is left out and the others still go in; one
// that an earlier patch put in is 'present' and left as it is, and a missing
// one is added into the same segment. `spans` is filled with
// {name: [[offset, size, kind]]} for every range written: 'free' for routines
// and trampolines, 'site' for a call site, 'record' for a load-table entry.
async function patchRoutines(image, data, names, spans) {
  const mods = image.routines;
  const sites = image.sites;
  const img = await openImage(image.profile, data);
  const little = image.profile.little;
  const selected = Object.keys(mods).filter((n) => names.includes(n)).sort();
  const blobs = Object.fromEntries(Object.entries(mods).map(([n, mod]) => [n, fromBase64(mod.routine)]));
  const report = {};
  const done = () => ({ data: img.d, report });
  const skip = (name, why) => {
    report[name] = ['skipped', why];
  };
  const wrote = (name, off, size, kind) => {
    (spans[name] ??= []).push([off, size, kind]);
  };

  let dest;
  try {
    dest = earlierSegment(img, mods, blobs);
  } catch (err) {
    if (!(err instanceof NotApplied)) throw err;
    for (const name of selected) skip(name, err.message);
    return done();
  }

  // Whether an earlier patch put `name` in: its routine sits in the segment at
  // `dest` and the call site is the exact call to it that is written here.
  const isApplied = (name) => {
    const mod = mods[name];
    const off = img.offOf(dest + mod.offset, false);
    if (off === null || !matchesRoutine(img, mod, blobs[name], off)) return false;
    let target = dest + mod.offset;
    if (mod.hook) {
      target = dest + sites[mod.site].offset;
      const tramp = img.offOf(target, false);
      if (tramp === null) return false;
      const pool = pack32([dest + mod.offset], little);
      if (find(img.d, pool, tramp, Math.min(tramp + sites[mod.site].size, img.d.length)) < 0) return false;
    }
    return findApplied(img, mod, target).length === 1;
  };
  const hooksAt = (site) => Object.keys(mods).filter((n) => mods[n].hook && mods[n].site === site);

  const sigOff = {};
  let pending = [];
  for (const name of selected) {
    const hits = sigHits(img, mods[name].sig);
    if (hits.length === 1) {
      sigOff[name] = hits[0];
      pending.push(name);
    } else if (!hits.length && dest !== null && isApplied(name)) {
      report[name] = ['present', ''];
    } else if (!hits.length && dest !== null && mods[name].hook
        && hooksAt(mods[name].site).some((n) => n !== name && isApplied(n))) {
      skip(name, 'its site already carries hooks of an earlier patch');
    } else {
      skip(name, `call site found ${hits.length} times`);
    }
  }

  const sameSite = (a, b) => mods[a].hook && mods[b].hook && mods[a].site === mods[b].site;
  for (const a of [...pending]) {
    if (!pending.includes(a)) continue;
    for (const b of pending.slice(pending.indexOf(a) + 1)) {
      if (!pending.includes(b) || sameSite(a, b)) continue;
      const wa = [sigOff[a], sigOff[a] + 2 * mods[a].sig.length];
      const wb = [sigOff[b], sigOff[b] + 2 * mods[b].sig.length];
      if (wa[0] < wb[1] && wb[0] < wa[1]) {
        pending = pending.filter((n) => n !== b);
        skip(b, `overlaps ${mods[a].what} -- cannot combine`);
      }
    }
  }

  const reads = literalPoolReads(img);
  for (const name of [...pending]) {
    const lo = sigOff[name] + 2 * mods[name].start, hi = sigOff[name] + 2 * mods[name].end;
    const clash = reads.find(([instr, lit, width]) => !(lo <= instr && instr < hi) && lit < hi && lo < lit + width);
    if (clash) {
      pending = pending.filter((n) => n !== name);
      skip(name, `would overwrite a literal pool at ${hex(clash[1])} still read from ${hex(clash[0])} -- narrow start/end to exclude it`);
    }
  }

  const routines = {};
  for (const name of [...pending]) {
    try {
      routines[name] = routineBytes(img, mods[name], blobs[name], sigOff[name]);
    } catch (err) {
      if (!(err instanceof NotApplied)) throw err;
      pending = pending.filter((n) => n !== name);
      skip(name, err.message);
    }
  }
  if (!pending.length) return done();

  const hookGroups = new Map();
  for (const name of pending.filter((n) => mods[n].hook)) {
    const site = mods[name].site;
    hookGroups.set(site, [...(hookGroups.get(site) ?? []), name]);
  }
  for (const [site, group] of hookGroups) hookGroups.set(site, callOrder(group, mods));

  let rec = null, src, segment;
  try {
    if (dest === null) {
      [rec, dest, src] = placeSegment(img, image.total);
    } else if (image.profile.loadtabN && dest < ramRoom(img)[2]) {
      throw new ModError(`an earlier patch put it at ${hex(dest)}, where the firmware writes: patch from the stock image`);
    } else if (image.profile.cave) {
      throw new ModError('the cave already holds an earlier patch; patch from the stock image');
    } else {
      src = img.offOf(dest);
      if (img.offOf(dest + image.total - 1, false) !== src + image.total - 1) throw new ModError('the earlier segment is cut short');
    }
    const why = sharedWordsProblem(img, pending.map((n) => mods[n]), dest + image.total);
    if (why) throw new ModError(why);
    segment = img.d.slice(src, src + image.total);
    const slots = pending.map((n) => [mods[n].offset, routines[n].length]);
    for (const [site, group] of hookGroups) {
      const { sig, start, end, offset } = sites[site];
      slots.push([offset, trampolineSize(sig.slice(start, end), group.length, little)]);
    }
    for (const [start, size] of slots) {
      if (!image.profile.cave && segment.subarray(start, start + size).some((b) => b !== ERASED)) {
        throw new ModError(`the space at ${hex(dest + start)} is taken`);
      }
    }
  } catch (err) {
    if (!(err instanceof ModError)) throw err;
    for (const name of pending) skip(name, err.message);
    return done();
  }

  for (const name of pending) {
    segment.set(routines[name], mods[name].offset);
    wrote(name, src + mods[name].offset, routines[name].length, 'free');
  }
  for (const [site, group] of hookGroups) {
    const { start, end, offset } = sites[site];
    const spanOff = sigOff[group[0]] + 2 * start;
    const span = Array.from({ length: end - start }, (_, k) => img.u16(spanOff + 2 * k));
    const spanLiterals = span.flatMap((op, k) => (isPcrelLoad(op) ? [img.u32(literalOffset(img, spanOff + 2 * k))] : []));
    const code = trampoline(span, spanLiterals, group.map((n) => dest + mods[n].offset),
      img.addrOf(spanOff + 2 * span.length), dest + offset, little);
    segment.set(code, offset);
    for (const name of group) wrote(name, src + offset, code.length, 'free');
  }
  img.d.set(segment, src);
  if (rec !== null) {
    const at = image.profile.loadtabOff + 12 * rec;
    [dest, src + image.profile.flashBase, image.total].forEach((v, k) => img.view.setUint32(at + 4 * k, v, little));
    for (const name of pending) wrote(name, at, 12, 'record');
  }

  for (const name of pending) {
    const mod = mods[name];
    const siteOff = sigOff[name] + 2 * mod.start;
    const target = dest + (mod.hook ? sites[mod.site].offset : mod.offset);
    const code = callSite(mod, img.addrOf(siteOff), img.addrOf(sigOff[name] + 2 * mod.end), target, little, mod.hook);
    img.d.set(code, siteOff);
    wrote(name, siteOff, code.length, 'site');
    report[name] = ['applied', ''];
  }
  return done();
}

// [offset, size] of the stretches where two equal-length byte strings differ,
// joined across gaps shorter than three bytes.
function editRuns(old, now) {
  const runs = [];
  old.forEach((b, i) => {
    if (b === now[i]) return;
    const last = runs[runs.length - 1];
    if (last && i - (last[0] + last[1]) < 3) last[1] = i + 1 - last[0];
    else runs.push([i, 1]);
  });
  return runs;
}

// Rewrite the bytes the firmware reads as data. A patch whose table is not
// found exactly once, or whose window holds neither all of the stock bytes
// nor all of the new ones, is left out and reported; one whose window already
// holds the new bytes is 'present'.
export function patchTables(image, data, names, spans) {
  const img = Uint8Array.from(data);
  const report = {};
  for (const name of names.filter((n) => n in image.tables)) {
    const table = image.tables[name];
    const hits = occurrences(img, fromBase64(table.table));
    if (hits.length !== 1) {
      report[name] = ['skipped', `table found ${hits.length} times`];
      continue;
    }
    const lo = hits[0] - table.before;
    const window = img.slice(lo, lo + table.reach);
    const edits = table.edits.map((e) => ({ old: fromBase64(e.old), now: fromBase64(e.new), count: e.count }));
    if (edits.every((e) => occurrences(window, e.now).length === e.count)) {
      report[name] = ['present', ''];
    } else if (!edits.every((e) => occurrences(window, e.old).length === e.count)) {
      report[name] = ['skipped', 'the bytes to change are not what this firmware has'];
    } else {
      const patched = edits.reduce((w, e) => replaceAll(w, e.old, e.now), window);
      img.set(patched, lo);
      (spans[name] ??= []).push(...editRuns(window, patched).map(([off, size]) => [lo + off, size, table.kind]));
      report[name] = ['applied', ''];
    }
  }
  return { data: img, report };
}

// -- the DSP program MAIN carries as data ------------------------------------------

const le32 = (bytes, at) => (bytes[at] | (bytes[at + 1] << 8) | (bytes[at + 2] << 16) | (bytes[at + 3] << 24)) >>> 0;
const be24 = (bytes, at) => (bytes[at] << 16) | (bytes[at + 1] << 8) | bytes[at + 2];
const wordsOf = (bytes) => Array.from({ length: bytes.length >> 2 }, (_, i) => le32(bytes, 4 * i));
const signExtend = (value, bits) => (value >= 2 ** (bits - 1) ? value - 2 ** bits : value);
const packetOf = (pc) => alignDown(pc, FETCH_PACKET);

// [load address, offset in the table, bytes] of each section of a TI boot table.
function sections(blob) {
  const found = [];
  for (let at = 4; ;) {
    const size = le32(blob, at);
    if (!size) return found;
    found.push([le32(blob, at + 4), at + 8, size]);
    at += 8 + ((size + 3) & ~3);
  }
}

// Addresses of the words of C6x code loaded at `load` that point into
// [lo, hi): a word holding such an address, a branch or call whose target is
// in it, and an mvk / mvkh pair that builds such an address.
function c6xReferences(words, load, lo, hi) {
  const hits = new Set();
  words.forEach((w, i) => {
    if (lo <= w && w < hi) hits.add(load + 4 * i);
  });
  const recent = new Map();
  let n = 0;
  for (let packet = 0; packet + 8 <= words.length; packet += 8) {
    const header = words[packet + 7];
    const headed = header >>> 28 === 0xE;
    for (let i = 0; i < 8; i++) {
      if (headed && (i === 7 || (header >>> (21 + i)) & 1)) continue;
      const pc = load + 4 * (packet + i);
      const w = words[packet + i];
      const base = packetOf(pc);
      let target;
      if ((w & 0x7C) === 0x10) {
        target = base + 4 * signExtend((w >>> 7) & 0x1FFFFF, 21);
      } else if ((w & 0x1FFC) === 0x120) {
        target = base + 4 * signExtend((w >>> 16) & 0xFFF, 12);
      } else if ((w & 0x1FFC) === 0x160) {
        target = base + 4 * ((w >>> 16) & 0x7F);
      } else if ((w & 0x7C) === 0x28 || (w & 0x7C) === 0x68) {
        const kind = w & 0x7C, reg = `${(w >>> 1) & 1}:${(w >>> 23) & 0x1F}`;
        const constant = (w >>> 7) & 0xFFFF;
        recent.set(`${kind}:${reg}`, [n, constant]);
        const other = recent.get(`${kind === 0x68 ? 0x28 : 0x68}:${reg}`);
        n++;
        if (!other || n - 1 - other[0] > PAIR_WINDOW) continue;
        const [low, high] = kind === 0x28 ? [constant, other[1]] : [other[1], constant];
        target = high * 65536 + low;
        if (lo <= target && target < hi) hits.add(pc);
        continue;
      } else {
        n++;
        continue;
      }
      n++;
      if (lo <= target && target < hi) hits.add(pc);
    }
  }
  return [...hits].sort((a, b) => a - b);
}

// [index, word count, load address, data offset, end offset] of each segment
// of a DSP56300 boot sequence.
function shiSegments(blob, count) {
  const segs = [];
  let pos = 0;
  for (let idx = 0; idx < count; idx++) {
    if (pos + 6 > blob.length) throw new NotApplied(`DSP SHI segment ${idx + 1} header is truncated`);
    const words = be24(blob, pos);
    const end = pos + 6 + 3 * words;
    if (words === 0 || end > blob.length) throw new NotApplied(`DSP SHI segment ${idx + 1} (count ${words}) overflows container`);
    segs.push([idx, words, be24(blob, pos + 3), pos + 6, end]);
    pos = end;
  }
  if (pos !== blob.length) throw new NotApplied(`DSP SHI sequence ended at ${hex(pos)}, expected ${hex(blob.length)}`);
  return segs;
}

const shiWords = (blob, at, count) => Array.from({ length: count }, (_, i) => be24(blob, at + 3 * i));

const c6x = {
  WORD: 4,
  STEP: 4,
  get: le32,
  put: (buf, at, value) => new DataView(buf.buffer, buf.byteOffset).setUint32(at, value, true),
  verify: () => [],
};

// The program of the manifest entry `dsp`, as found in MAIN in the bytes
// `blob`: where each of its addresses is, what room it has for code and what
// points into a range of it. Three kinds are carried: one block copied to a
// load address ('block'), a TI boot table of sections ('table'), and a
// DSP56300 boot sequence of segments of 24-bit words ('shi').
export async function dspProgram(dsp, blob) {
  const offsetOr = (addr, size) => {
    const off = program.offset(addr, size);
    if (off === null) throw new NotApplied(`${hex(addr)} is outside the DSP program`);
    return off;
  };
  let program;
  if (dsp.kind === 'block') {
    const [lo, hi] = dsp.free;
    program = {
      ...c6x,
      room: [lo + DSP_EDGE, hi - DSP_EDGE],
      roomName: 'free run',
      roomKind: 'dspfree',
      roomFree: (words) => words.every((w) => w === 0xFFFFFFFF),
      roomProblem(stock, a, b) {
        if (stock.some((byte) => byte !== ERASED)) return 'not erased';
        if (!(lo + DSP_EDGE <= a && b <= hi - DSP_EDGE)) {
          return `not inside the erased run ${hex(lo)}-${hex(hi)}, ${DSP_EDGE} bytes from its ends`;
        }
        return null;
      },
      offset: (addr, size) => (dsp.load <= addr && addr + size <= dsp.load + dsp.length ? addr - dsp.load : null),
      address: (offset) => dsp.load + offset,
      spans: () => [[0, blob.length, dsp.load]],
      references: (a, b) => c6xReferences(wordsOf(blob), dsp.load, a, b),
    };
  } else if (dsp.kind === 'table') {
    const [lo, hi, digest] = dsp.cave;
    const parts = sections(blob);
    // Whether the cave still holds the stock code, or why that cannot be told.
    let stock;
    const caveIsStock = () => {
      if (stock instanceof Error) throw stock;
      return stock;
    };
    program = {
      ...c6x,
      room: [lo, hi],
      roomName: 'cave',
      roomKind: 'dspcave',
      roomFree: caveIsStock,
      roomProblem(_, a, b) {
        if (!(lo <= a && b <= hi)) return `not inside the cave ${hex(lo)}-${hex(hi)}`;
        return caveIsStock() ? null : 'in a cave that does not hold the code of the firmware it was found in';
      },
      offset(addr, size) {
        const hit = parts.find(([load, , length]) => load <= addr && addr + size <= load + length);
        return hit ? hit[1] + addr - hit[0] : null;
      },
      address(offset) {
        const hit = parts.find(([, at, size]) => at <= offset && offset < at + size);
        if (!hit) throw new NotApplied(`offset ${hex(offset)} of the boot table is no section byte`);
        return hit[0] + offset - hit[1];
      },
      spans: () => parts.map(([load, at, size]) => [at, size, load]),
      references: (a, b) => [...new Set(parts.flatMap(([load, at, size]) => (
        c6xReferences(wordsOf(blob.subarray(at, at + (size & ~3))), load, a, b))))].sort((x, y) => x - y),
    };
    try {
      const at = offsetOr(lo, hi - lo);
      stock = (await sha256(blob.subarray(at, at + hi - lo))) === digest;
    } catch (err) {
      if (!(err instanceof NotApplied)) throw err;
      stock = err;
    }
  } else {
    const last = () => shiSegments(blob, dsp.segCount)[dsp.segCount - 1];
    program = {
      WORD: 3,
      STEP: 1,
      get: be24,
      put: (buf, at, value) => buf.set([(value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF], at),
      room: dsp.free,
      roomName: 'zeroed vector space',
      roomKind: 'dspfree',
      roomFree: (words) => words.every((w) => w === 0),
      roomProblem(stock, a, b) {
        if (!dsp.free || !(dsp.free[0] <= a && b <= dsp.free[1])) {
          return `not inside the free range ${hex(dsp.free?.[0] ?? 0)}-${hex(dsp.free?.[1] ?? 0)}`;
        }
        return stock.some((byte) => byte !== 0) ? 'not zero-erased in stock' : null;
      },
      offset(addr, size) {
        const [, count, load, at] = last();
        return load <= addr && addr * 3 + size <= (load + count) * 3 ? at + (addr - load) * 3 : null;
      },
      address(offset) {
        const hit = shiSegments(blob, dsp.segCount).find(([, , , at, end]) => at <= offset && offset < end);
        if (!hit) throw new NotApplied(`offset ${hex(offset)} is outside any DSP SHI segment`);
        return hit[2] + Math.floor((offset - hit[3]) / 3);
      },
      references(a, b) {
        const [, count, , at] = last();
        const words = shiWords(blob, at, count);
        const hits = new Set();
        words.forEach((w, i) => {
          if (((w & 0xFFF000) === 0x0C0000 || (w & 0xFFF000) === 0x0D0000) && a <= (w & 0xFFF) && (w & 0xFFF) < b) hits.add(i);
          if (i > 0 && (words[i - 1] === 0x0AF080 || words[i - 1] === 0x0BF080) && a <= w && w < b) hits.add(i - 1);
        });
        return [...hits].sort((x, y) => x - y);
      },
      // What would stop the DSP booting the sequence `now`: every stage loader
      // must still jump back into the bootstrap ROM, and the application must
      // keep its reset vector.
      verify(now) {
        let segs;
        try {
          segs = shiSegments(now, dsp.segCount);
        } catch (err) {
          if (!(err instanceof NotApplied)) throw err;
          return [err.message];
        }
        const errors = [];
        for (const [idx, count, , at] of segs) {
          const words = shiWords(now, at, count);
          if (idx < dsp.segCount - 1) {
            if (count < 2 || words[count - 2] !== 0x0AF080 || words[count - 1] !== 0xFF0000) {
              errors.push(`segment ${idx + 1} does not end with JMP $FF0000 to re-enter bootstrap ROM`);
            }
          } else if (count < 0x102) {
            errors.push(`segment ${idx + 1} app is unexpectedly short (${count} words)`);
          } else if (words[0] === 0) {
            errors.push(`segment ${idx + 1} reset vector P:0000 is zeroed`);
          }
        }
        return errors;
      },
    };
  }
  program.offsetOf = offsetOr;
  return program;
}

// File offset of the DSP program in MAIN.
export function findDspBlob(dsp, data) {
  const probe = dsp.kind === 'shi'
    ? Uint8Array.from(dsp.head.flatMap((w) => [(w >> 16) & 0xFF, (w >> 8) & 0xFF, w & 0xFF]))
    : pack32(dsp.head, true);
  const hits = [...allFinds(data, probe)];
  if (hits.length !== 1) throw new NotApplied(`the DSP program was found ${hits.length} times`);
  if (hits[0] + dsp.length > data.length) throw new NotApplied('the DSP program runs past the end of MAIN');
  return hits[0];
}

// The DSP address of the one place in the program that holds the 32-bit words
// of `sig` (a ? digit may be anything, *n is n words that may).
function codeAddress(program, blob, sig, what) {
  const pattern = sig.split(',').flatMap((w) => (w.startsWith('*')
    ? Array(Number(w.slice(1))).fill([0, 0])
    : [[parseInt(w.replaceAll('?', '0'), 16), parseInt([...w].map((c) => (c === '?' ? '0' : 'f')).join(''), 16)]]));
  const hits = [];
  for (const [at, size, load] of program.spans()) {
    for (let off = at; off + 4 * pattern.length <= at + size; off += 4) {
      if (pattern.every(([want, mask], k) => ((le32(blob, off + 4 * k) ^ want) & mask) === 0)) hits.push(load + off - at);
    }
  }
  if (hits.length !== 1) throw new NotApplied(`${what} was found ${hits.length} times`);
  return hits[0];
}

// [address, stock word, new word] of each edit of a mod, an edit that names no
// address found by the program's words around it; a branch's displacement
// counts words from its fetch packet.
function editWords(program, blob, mod) {
  return mod.edits.map((edit) => {
    if (Array.isArray(edit)) return edit;
    const addr = codeAddress(program, blob, edit.sig, 'the place of an edit') + edit.off;
    const branch = edit.new;
    const now = typeof branch === 'number'
      ? branch
      : (branch.base | ((((branch.target - packetOf(addr)) >> 2) & 0x1FFFFF) << 7)) >>> 0;
    return [addr, edit.old, now];
  });
}

// The address in the program that a symbol of a mod's code names: the word of
// one of its edits, what the stock words of its edits branch to, or what an
// mvkl / mvkh pair found by the code around it builds.
function symbolAddress(program, blob, found, place) {
  if (place.site) return found[place.site[0]][0] + place.site[1];
  if (place.callTarget) {
    const targets = new Set();
    for (const n of place.callTarget) {
      const [pc, old] = found[n];
      if ((old & 0x7C) !== 0x10) throw new NotApplied(`the stock word at ${hex(pc)} is no branch or call`);
      targets.add(packetOf(pc) + 4 * signExtend((old >>> 7) & 0x1FFFFF, 21));
    }
    if (targets.size !== 1) {
      throw new NotApplied(`the edits at ${place.callTarget.map((n) => hex(found[n][0])).join(', ')} do not aim at one address`);
    }
    return [...targets][0];
  }
  const { sig, lo, hi, delta } = place.built;
  const at = codeAddress(program, blob, sig, 'the code that builds a DSP address');
  const low = le32(blob, program.offsetOf(at + lo, 4)), high = le32(blob, program.offsetOf(at + hi, 4));
  const register = (w) => `${(w >>> 23) & 0x1F}:${(w >>> 1) & 1}`;
  if ((low & 0x7C) !== 0x28 || (high & 0x7C) !== 0x68 || register(low) !== register(high)) {
    throw new NotApplied(`${hex(at)} holds no mvkl / mvkh pair`);
  }
  return ((high >>> 7) & 0xFFFF) * 65536 + ((low >>> 7) & 0xFFFF) + delta;
}

// `words` with the mvkl / mvkh pair (within PAIR_WINDOW words, one register)
// that builds each old value of `values` ([old, new]) changed to build the new.
function relocated(words, values, name) {
  const out = [...words];
  const wanted = new Map(values);
  const uses = new Map(values.map(([old]) => [old, 0]));
  const recent = new Map();
  out.forEach((w, n) => {
    const kind = w & 0x7C;
    if (kind !== 0x28 && kind !== 0x68) return;
    const reg = `${(w >>> 1) & 1}:${(w >>> 23) & 0x1F}`;
    const constant = (w >>> 7) & 0xFFFF;
    const otherKey = `${kind === 0x68 ? 0x28 : 0x68}:${reg}`;
    const other = recent.get(otherKey);
    recent.delete(otherKey);
    if (!other || n - other[0] > PAIR_WINDOW) {
      recent.set(`${kind}:${reg}`, [n, constant]);
      return;
    }
    const [low, high] = kind === 0x28 ? [constant, other[1]] : [other[1], constant];
    const value = high * 65536 + low;
    if (!wanted.has(value)) return;
    const now = wanted.get(value);
    const halves = kind === 0x28 ? [now & 0xFFFF, now >>> 16] : [now >>> 16, now & 0xFFFF];
    [n, other[0]].forEach((at, k) => {
      out[at] = ((out[at] & ~(0xFFFF << 7)) | (halves[k] << 7)) >>> 0;
    });
    uses.set(value, uses.get(value) + 1);
  });
  for (const [value, count] of uses) if (!count) throw new NotApplied(`${name} builds no ${hex(value)}`);
  return out;
}

// The mods of the DSP program: word edits, and code placed in the room the
// program has for it, which nothing in the program may point into. `spans`
// gets 'dsp' for a word edit and 'dspfree' or 'dspcave' for placed code.
async function patchDsp(dsp, data, names, spans) {
  const out = Uint8Array.from(data);
  const report = {};
  let start;
  try {
    start = findDspBlob(dsp, data);
  } catch (err) {
    if (!(err instanceof NotApplied)) throw err;
    for (const name of names) report[name] = ['skipped', err.message];
    return { data: out, report };
  }
  const blob = data.slice(start, start + dsp.length);
  const program = await dspProgram(dsp, blob);
  const offset = (addr) => start + program.offsetOf(addr, program.WORD);
  const word = (addr) => program.get(out, offset(addr));
  const taken = [];

  const plan = (name, mod) => {
    const writes = [], pieces = [];
    let here = 0;
    const found = editWords(program, blob, mod);
    for (const [addr, old, now] of found) {
      if (word(addr) === now) here++;
      else if (word(addr) === old) writes.push([addr, now]);
      else throw new NotApplied(`the word at ${hex(addr)} is ${hex(word(addr))}, neither the stock ${hex(old)} nor ${hex(now)}`);
    }
    for (const [addr, given] of mod.code) {
      const code = Array.isArray(given) ? given : relocated(given.words,
        given.symbols.map(([value, place]) => [value, symbolAddress(program, blob, found, place)]), name);
      const end = addr + program.STEP * code.length;
      const room = program.room;
      if (!room || !(room[0] <= addr && end <= room[1])) {
        throw new NotApplied(`code at ${hex(addr)} is not inside the ${program.roomName} ${hex(room?.[0] ?? 0)}-${hex(room?.[1] ?? 0)}`);
      }
      const now = code.map((_, k) => word(addr + program.STEP * k));
      if (now.every((w, k) => w === code[k])) {
        here++;
      } else if (program.roomFree(now)) {
        if (program.references(addr, end).length) throw new NotApplied(`the DSP program points into ${hex(addr)}-${hex(end)}`);
        pieces.push([addr, code]);
      } else {
        throw new NotApplied(`the space at ${hex(addr)} is taken`);
      }
    }
    if (here && (writes.length || pieces.length)) throw new NotApplied('it is half applied');
    return [writes, pieces, here > 0];
  };

  for (const name of [...names].sort()) {
    try {
      const [writes, pieces, present] = plan(name, dsp.mods[name]);
      const ranges = [...writes.map(([a]) => [a, a + program.STEP]), ...pieces.map(([a, c]) => [a, a + program.STEP * c.length])];
      const clash = ranges.find((r) => taken.some((t) => r[0] < t[1] && t[0] < r[1]));
      if (clash) throw new NotApplied(`it overlaps an earlier mod at ${hex(clash[0])}`);
      if (present) {
        report[name] = ['present', ''];
        continue;
      }
      const wrote = (addr, size, kind) => (spans[name] ??= []).push([offset(addr), size, kind]);
      for (const [addr, now] of writes) {
        program.put(out, offset(addr), now);
        wrote(addr, program.WORD, 'dsp');
      }
      for (const [addr, code] of pieces) {
        code.forEach((w, k) => program.put(out, offset(addr + program.STEP * k), w));
        wrote(addr, program.WORD * code.length, program.roomKind);
      }
      taken.push(...ranges);
      report[name] = ['applied', ''];
    } catch (err) {
      if (!(err instanceof NotApplied)) throw err;
      report[name] = ['skipped', err.message];
    }
  }
  const errors = program.verify(out.subarray(start, start + dsp.length));
  if (errors.length) throw new ModError(`the edited DSP program would not boot: ${errors.join('; ')}`);
  return { data: out, report };
}

// Patch one image of a player's manifest entry ('main' or 'gui') with the
// patches `names`, in the order the desktop tools do: the routines, then the
// byte rewrites, then, for MAIN, the DSP program. Resolves to the new bytes,
// {patch: [applied | present | skipped, reason]} and, in `spans`, every range
// written for each patch.
export async function patchImage(mods, target, bytes, names, spans = {}) {
  const image = mods[target];
  const dsp = target === 'main' && mods.dsp ? names.filter((n) => n in mods.dsp.mods) : [];
  let data = bytes, report = {};
  const routines = names.filter((n) => n in image.routines);
  if (routines.length) {
    const patched = await patchRoutines(image, data, routines, spans);
    ({ data } = patched);
    Object.assign(report, patched.report);
  }
  const tables = names.filter((n) => n in image.tables);
  if (tables.length) {
    const patched = patchTables(image, data, tables, spans);
    ({ data } = patched);
    Object.assign(report, patched.report);
  }
  if (dsp.length) {
    const patched = await patchDsp(mods.dsp, data, dsp, spans);
    ({ data } = patched);
    Object.assign(report, patched.report);
  }
  return { data, report };
}

// What the image `data` can have been before patchRoutines() put `applied` in
// it: their call sites as the signatures have them, and one segment of the
// load table less, each in turn (sigpatch.py, without_segment()).
function* withoutSegment(image, data, applied) {
  const { profile } = image;
  const img = new Image(profile, data);
  const out = Uint8Array.from(data);
  for (const mod of applied) {
    const words = (from, to) => Uint8Array.from(pack16(mod.sig.slice(from, to), profile.little));
    const before = words(0, mod.start), after = words(mod.end), size = 2 * (mod.end - mod.start);
    if (!before.length) return;
    const sites = [...allFinds(img.d, before)].map((at) => at + before.length)
      .filter((at) => equal(img.d.subarray(at + size, at + size + after.length), after));
    if (sites.length !== 1) return;
    out.set(words(mod.start, mod.end), sites[0]);
  }
  for (const [index, , src, size] of applied.length ? img.copies() : []) {
    const candidate = Uint8Array.from(out);
    const record = profile.loadtabOff + 12 * index;
    candidate.fill(ERASED, src, src + size);
    candidate.fill(0, record, record + 12);
    yield candidate;
  }
}

// `data` without the routines of ours that are in it, for an image with a
// load table. Proven by patching the result again: `data` comes back as it is
// when that does not give the very same bytes.
export async function unpatchedImage(mods, target, data) {
  const { routines, profile } = mods[target];
  if (!profile.loadtabN) return data;
  const { report } = await patchImage(mods, target, data, Object.keys(routines));
  const names = Object.keys(report).filter((name) => report[name][0] === 'present');
  for (const candidate of withoutSegment(mods[target], data, names.map((name) => routines[name]))) {
    if (equal((await patchImage(mods, target, candidate, names)).data, data)) return candidate;
  }
  return data;
}

export const IMAGE_FILES = { main: 'main_unpacked.bin', gui: 'gui_unpacked.bin' };

// The prepared images with the mods `ids` (rows of a player's manifest entry)
// patched in: a new map, the others shared. The report names every patch that
// was left out.
export async function applyMods(mods, images, ids) {
  const rows = mods.mods.filter((row) => ids.includes(row.id));
  const patched = { ...images };
  const report = {};
  for (const [target, file] of Object.entries(IMAGE_FILES)) {
    const names = rows.flatMap((row) => row.patches[target] ?? []);
    if (!names.length) continue;
    const result = await patchImage(mods, target, images[file], names);
    patched[file] = result.data;
    Object.assign(report, result.report);
  }
  const skipped = Object.entries(report).filter(([, [state]]) => state === 'skipped').map(([name, [, why]]) => ({ name, why }));
  return { images: patched, skipped };
}
