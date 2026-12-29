// SPDX-License-Identifier: GPL-2.0-or-later
// Check a patched firmware update against the file it was made from, the way
// modtools/validate.py does before patch_update.py writes anything
// (check_update.py, check_image.py, bootcrit.py): everything no mod targets is
// the input's bytes, every section and packed image holds together, and no
// byte a mod wrote lies in code the player needs to start or to update itself.
//
// The boot loader checks one thing before it runs MAIN: a 16-bit sum of the
// packed image. A patched update with a right sum and wrong code is not caught
// by anything below the application, and the only way out of it is the
// player's own update mode, which is MAIN code.

import {
  NotApplied, allFinds, dspProgram, findDspBlob, openImage, patchTables, sigHits, unproven,
} from './mods.js';
import {
  LABEL_SIZE, SrecSection, Upd, containerOf, crc16, decodeGui, equalBytes, label, labelVersion, packedFields, raiseLabel, sectionKind, sha256,
  unpackImage,
} from './update.js';

const EMERGENCY_OFF = 0x10000;
const VECTOR_COPY_DEST = 0xFFF84000;
const RECORD_BYTES = 12;
const SHOWN = 8;

const hex = (n) => `0x${n.toString(16)}`;
const hex4 = (n) => `0x${n.toString(16).padStart(4, '0')}`;

export class Report {
  constructor() {
    this.lines = [];
    this.notChecked = [];
  }

  ok(text) {
    this.lines.push(['PASS', text]);
  }

  fail(text) {
    this.lines.push(['FAIL', text]);
  }

  note(text) {
    this.lines.push(['NOTE', text]);
  }

  unproven(text) {
    this.lines.push(['OPEN', text]);
  }

  get failed() {
    return this.lines.some(([state]) => state === 'FAIL');
  }

  get open() {
    return this.lines.some(([state]) => state === 'OPEN');
  }
}

// -- the code a MAIN image still needs when it boots, shows its panel, talks to
// its display and runs its update mode ---------------------------------------------

const VECTORS = [0x100, 0x400, 0x600, 0x800];
const VECTOR_AREA = 0x800;
const DESCRIPTOR_BYTES = 0x14;
// A routine this small is taken whole, gaps and jump tables included.
const HULL_MAX = 0x4000;
// Per routine; stops a walk that wandered into data.
const MAX_INSNS = 50000;
const TASK_NAME = /^[A-Za-z_][A-Za-z0-9_]{2,31}\0/;

const sext = (value, bits) => (value & (1 << (bits - 1)) ? value - (1 << bits) : value);

export function merge(ranges) {
  const out = [];
  for (const [lo, hi] of [...ranges].sort((a, b) => a[0] - b[0] || a[1] - b[1])) {
    const last = out[out.length - 1];
    if (last && lo <= last[1]) last[1] = Math.max(last[1], hi);
    else out.push([lo, hi]);
  }
  return out;
}

class Closure {
  constructor(ranges, entries, unresolved, roots) {
    this.ranges = ranges;
    this.entries = entries;
    this.unresolved = unresolved;
    this.roots = roots;
  }

  // Whether a walked or fixed range overlaps [lo, hi).
  hit(lo, hi) {
    return this.ranges.some(([a, b]) => a < hi && lo < b);
  }

  // [entry offset, the task it was reached from] of the walked routine
  // holding `off`, or null if only a fixed range does.
  routineAt(off) {
    let best = null;
    for (const entry of this.entries.keys()) if (entry <= off && (best === null || entry > best)) best = entry;
    return best === null ? null : [best, this.entries.get(best)];
  }
}

function reader(img, little) {
  const view = new DataView(img.buffer, img.byteOffset, img.length);
  return { u16: (off) => view.getUint16(off, little), u32: (off) => view.getUint32(off, little) };
}

function plausibleDescriptor(read, size, base, desc) {
  if (desc + 12 > size) return false;
  const prio = read.u32(desc + 4);
  if (!(prio > 0 && prio <= 0x100)) return false;
  const entry = read.u32(desc), stack = read.u32(desc + 8);
  return base <= entry && entry < base + size && entry % 2 === 0 && stack % 4 === 0 && stack >= 0x80 && stack <= 0x100000;
}

const packWord = (value, little) => {
  const out = new Uint8Array(4);
  new DataView(out.buffer).setUint32(0, value, little);
  return out;
};

// {task name: descriptor offset} for the tasks of `names` this image has: a
// descriptor is entry, priority, stack size, stack and a pointer to the name.
function findRoots(img, base, little, names) {
  const read = reader(img, little);
  const roots = new Map();
  for (const name of names) {
    const text = Uint8Array.from(`${name}\0`, (c) => c.charCodeAt(0));
    for (const pos of allFinds(img, text)) {
      const phys = base + pos;
      for (const alias of [(0xA0000000 | (phys & 0x1FFFFFFF)) >>> 0, phys]) {
        for (const ref of allFinds(img, packWord(alias, little))) {
          const desc = ref - 0x10;
          if (desc >= 0 && ref % 4 === 0 && plausibleDescriptor(read, img.length, base, desc) && !roots.has(name)) {
            roots.set(name, desc);
          }
        }
      }
    }
  }
  return roots;
}

// {task name@descriptor: descriptor offset} for every entry of the task table.
function findAllRoots(img, base, little) {
  const read = reader(img, little);
  const roots = new Map();
  for (let desc = 0; desc < img.length - DESCRIPTOR_BYTES; desc += 4) {
    if (!plausibleDescriptor(read, img.length, base, desc)) continue;
    const string = (read.u32(desc + 0x10) & 0x1FFFFFFF) - (base & 0x1FFFFFFF);
    if (string < 0 || string >= img.length) continue;
    const named = TASK_NAME.exec(String.fromCharCode(...img.subarray(string, string + 33)));
    if (named) roots.set(`${named[0].slice(0, -1)}@${hex(base + desc)}`, desc);
  }
  return roots;
}

// The Closure of `img`, a MAIN image that starts at address `base`: from the
// tasks `taskRoots` names (every task of the table with everyTask) and from
// the vector area, through every direct call and branch, and through every
// code address a walked routine loads from its literal pool. A big-endian
// image is an SH-2A's, whose rts/n and jsr/n have no delay slot.
export function closure(img, base, { everyTask = false, little = true, taskRoots = [] } = {}) {
  const sh2a = !little;
  const size = img.length;
  const read = reader(img, little);
  const covered = new Uint8Array(size);
  const entries = new Map();
  const calls = [];
  let unresolved = 0;
  let current = '';
  let span = [size, 0];

  const codeTarget = (value) => {
    const off = (((value & 0x1FFFFFFF) | (base & ~0x1FFFFFFF)) >>> 0) - base;
    return off >= 0 && off < size - 1 && off % 2 === 0 ? off : null;
  };

  // A pool word is a code pointer only if it points at a routine prologue, or
  // at what follows a return or jump and its delay slot; the rest are tables
  // and strings, and walking them as code would swallow the image.
  const entryLike = (off) => {
    const op = read.u16(off);
    if (op === 0x4F22 || (op & 0xFF0F) === 0x2F06 || op >> 8 === 0x7F) return true;
    const end = off >= 4 ? read.u16(off - 4) : 0;
    const prev = off >= 2 ? read.u16(off - 2) : 0;
    return (sh2a && prev === 0x006B) || end === 0x000B || (end & 0xF0FF) === 0x402B || end >> 12 === 0xA;
  };

  const mark = (off, n) => {
    if (n <= 0) return;
    covered.fill(1, off, off + n);
    span[0] = Math.min(span[0], off);
    span[1] = Math.max(span[1], off + n);
  };

  const pool = (a, op, loaded) => {
    const hi = op >> 12;
    if (hi === 0xD) {
      const lit = ((a + 4) & ~3) + (op & 0xFF) * 4;
      if (lit + 4 > size) return;
      mark(lit, 4);
      loaded.set((op >> 8) & 0xF, 0);
      const target = codeTarget(read.u32(lit));
      if (target !== null && entryLike(target)) calls.push([target, current]);
    } else if (hi === 0x9) {
      const lit = a + 4 + (op & 0xFF) * 2;
      if (lit + 2 <= size) mark(lit, 2);
    }
  };

  const slot = (a, loaded) => {
    if (a + 2 > size) return;
    mark(a, 2);
    pool(a, read.u16(a), loaded);
  };

  const walk = (entry, name) => {
    current = name;
    span = [size, 0];
    const todo = [entry];
    const seen = new Set();
    const loaded = new Map();      // register -> instructions since it was loaded from the pool
    while (todo.length && seen.size < MAX_INSNS) {
      let a = todo.pop();
      loaded.clear();
      while (a >= 0 && a < size - 1 && !seen.has(a) && seen.size < MAX_INSNS) {
        seen.add(a);
        mark(a, 2);
        const op = read.u16(a);
        for (const [reg, age] of loaded) loaded.set(reg, age + 1);
        pool(a, op, loaded);
        const hi = op >> 12, lo8 = op & 0xFF, sub = (op >> 8) & 0xF;
        if (hi === 0xA || hi === 0xB) {                             // bra, bsr
          slot(a + 2, loaded);
          const target = a + 4 + sext(op & 0xFFF, 12) * 2;
          if (hi === 0xA) {
            todo.push(target);
            break;
          }
          calls.push([target, name]);
        } else if (hi === 0x8 && (sub === 0x9 || sub === 0xB || sub === 0xD || sub === 0xF)) {   // bt, bf, bt/s, bf/s
          if (sub === 0xD || sub === 0xF) slot(a + 2, loaded);
          todo.push(a + 4 + sext(lo8, 8) * 2);
        } else if (op === 0x000B || op === 0x002B || (sh2a && op === 0x006B)) {   // rts, rte, rts/n
          if (op !== 0x006B) slot(a + 2, loaded);
          break;
        } else if (hi === 0x4 && (lo8 === 0x0B || lo8 === 0x2B || (sh2a && lo8 === 0x4B))) {   // jsr, jmp, jsr/n
          if (lo8 !== 0x4B) slot(a + 2, loaded);
          if ((loaded.get(sub) ?? 99) > 8) unresolved++;
          if (lo8 === 0x2B) break;
        } else if (hi === 0x0 && (lo8 === 0x03 || lo8 === 0x23)) {   // bsrf, braf
          slot(a + 2, loaded);
          unresolved++;
          if (lo8 === 0x23) break;
        }
        a += 2;
      }
    }
    if (span[1] - span[0] <= HULL_MAX) mark(span[0], span[1] - span[0]);
  };

  const roots = everyTask ? findAllRoots(img, base, little) : findRoots(img, base, little, taskRoots);
  const fixed = [[0, Math.min(VECTOR_AREA, size)]];
  const seeds = VECTORS.map((off) => [off, `vector ${hex(base + off)}`]);
  for (const [name, desc] of roots) {
    seeds.push([read.u32(desc) - base, name]);
    fixed.push([desc, desc + DESCRIPTOR_BYTES]);
    const string = (read.u32(desc + 0x10) & 0x1FFFFFFF) - (base & 0x1FFFFFFF);
    if (string >= 0 && string < size) fixed.push([string, string + name.split('@')[0].length + 1]);
  }

  calls.push(...seeds);
  while (calls.length) {
    const [entry, name] = calls.pop();
    if (entries.has(entry) || !(entry >= 0 && entry < size)) continue;
    entries.set(entry, name);
    walk(entry, name);
  }

  const ranges = [];
  for (let i = 0; i < size;) {
    if (!covered[i]) {
      i++;
      continue;
    }
    let j = i;
    while (j < size && covered[j]) j++;
    ranges.push([i, j]);
    i = j;
  }
  return new Closure(merge([...ranges, ...fixed]), entries, unresolved, roots);
}

// -- the update file itself -----------------------------------------------------------

async function shortSha(data) {
  return (await sha256(data)).slice(0, 16);
}

function sectionLabel(section, container) {
  return container ? container.label(section) : label(section);
}

// Everything outside the packed application, section by section.
async function checkUntouched(stock, out, player, targets, rep) {
  if (stock.sections.length !== out.sections.length) {
    rep.fail(`section count ${stock.sections.length} -> ${out.sections.length}`);
    return;
  }
  rep.ok(`section table: ${out.sections.length} sections, ${out.header} bytes of header`);
  const sections = player.update.sections;
  const allowed = new Set(Object.keys(sections).filter((t) => targets === null || targets.has(t)).map((t) => sections[t] - 1));
  const container = containerOf(player);
  const [lo, hi] = container ? container.LABEL : [0, LABEL_SIZE];
  for (const [i, a] of stock.sections.entries()) {
    const b = out.sections[i];
    const name = sectionLabel(a, container);
    if (!equalBytes(a.subarray(lo, hi), b.subarray(lo, hi))) {
      const rule = player.update.raise;
      if (rule && allowed.has(i) && equalBytes(raiseLabel(a, rule).subarray(lo, hi), b.subarray(lo, hi))) {
        rep.ok(`section ${i + 1} (${name}): label raised to ${label(b)}, no other byte of it changed`);
      } else {
        rep.fail(`section ${i + 1} (${name}): label changed`);
      }
    }
    if (allowed.has(i)) continue;
    if (equalBytes(a, b)) rep.ok(`section ${i + 1} (${name}): identical, sha256 ${await shortSha(a)}`);
    else rep.fail(`section ${i + 1} (${name}): changed, but no mod targets it`);
  }
  if (equalBytes(stock.trailer, out.trailer)) rep.ok(`${out.trailer.length} bytes after the last section identical`);
  else rep.fail(`bytes after the last section differ (${stock.trailer.length} -> ${out.trailer.length})`);
}

const sameLines = (a, b) => a.length === b.length && a.every((line, k) => equalBytes(line, b[k]));

// The S-record MAIN section: [output image, stock image], or null when the
// section does not hold together.
function checkSrecSection(i, stockSec, outSec, player, rep) {
  const name = `section ${i + 1} (${label(outSec)})`;
  const s = new SrecSection(stockSec), o = new SrecSection(outSec);
  const off = player.update.mainOff;
  if (s.errors.length) {
    rep.fail(`${name}: the stock section does not parse (${s.errors[0]})`);
    return null;
  }
  if (o.errors.length) {
    rep.fail(`${name}: ${o.errors[0]}`);
    return null;
  }
  if (!s.crcOk) rep.fail(`${name}: the stock CRC-16 trailer does not verify, so the input is damaged or edited by hand`);
  if (o.crcOk) rep.ok(`${name}: CRC-16 trailer and ${o.lines.length} S-record checksums verify`);
  else rep.fail(`${name}: CRC-16 trailer does not verify`);
  if (outSec[LABEL_SIZE - 1] !== 0x30) {
    rep.fail(`${name}: label byte 31 is not 0, so the updater would write the boot loader too`);
  }

  if (sameLines(s.inFront(off), o.inFront(off))) {
    rep.ok(`${name}: header, boot loader, emergency updater and terminator records identical (${o.inFront(off).length} lines)`);
  } else {
    rep.fail(`${name}: records in front of the packed application differ from the stock file`);
  }
  if (equalBytes(s.prefix(off), o.prefix(off))) {
    rep.ok(`${name}: bytes 0-${hex(off)} (boot loader at 0, emergency updater at ${hex(EMERGENCY_OFF)}) identical`);
  } else {
    rep.fail(`${name}: bytes below ${hex(off)} differ`);
  }

  const emergency = packedFields(o.prefix(off), EMERGENCY_OFF);
  if (emergency) {
    const [length, stored, computed] = emergency;
    if (stored === computed) rep.ok(`${name}: emergency image sum ${hex4(stored)} over ${length} bytes verifies`);
    else rep.fail(`${name}: emergency image stored sum ${hex4(stored)}, computed ${hex4(computed)}`);
  }

  const [sRun] = s.run(off);
  const [oRun, oErr] = o.run(off);
  if (oErr.length || !oRun.length) {
    rep.fail(`${name}: ${oErr.length ? oErr[0] : `no packed application at ${hex(off)}`}`);
    return null;
  }
  if (o.data.reduce((low, [addr]) => (addr >= off && addr < low ? addr : low), Infinity) !== off) {
    rep.fail(`${name}: packed application does not start at ${hex(off)}`);
  }
  const got = packedFields(oRun);
  if (got === null) {
    rep.fail(`${name}: the packed length word runs past the records`);
    return null;
  }
  const [length, stored, computed] = got;
  if (stored !== computed) rep.fail(`${name}: packed MAIN stored sum ${hex4(stored)}, computed ${hex4(computed)}`);
  else rep.ok(`${name}: packed MAIN sum ${hex4(stored)} over ${length} bytes verifies`);
  const tail = oRun.length - (6 + length);
  if (!(tail >= 0 && tail < 32) || oRun.subarray(6 + length).some((b) => b !== 0xFF)) {
    rep.fail(`${name}: ${tail} bytes after the stored sum are not record padding`);
  }
  const end = off + oRun.length;
  let windowEnd = player.update.windowEnd;
  let what = 'the update window';
  if (windowEnd === null) {
    windowEnd = off + sRun.length;
    what = 'the stock packed application, since no update window is known for this player';
  }
  if (end > windowEnd) rep.fail(`${name}: packed application ends at ${hex(end)}, past ${what} (${hex(windowEnd)})`);
  else rep.ok(`${name}: packed application ends at ${hex(end)}, inside ${what} (${hex(windowEnd)})`);
  return [unpackImage(oRun), unpackImage(sRun)];
}

const blobCrcOk = (section) => crc16(section.subarray(0, section.length - 2))
  === ((section[section.length - 2] << 8) | section[section.length - 1]);

function checkBlobSection(i, stockSec, outSec, rep) {
  const name = `section ${i + 1} (${label(outSec)})`;
  if (sectionKind(outSec) !== 'blob') {
    rep.fail(`${name}: length word does not match the section size`);
    return null;
  }
  if (blobCrcOk(outSec)) rep.ok(`${name}: CRC-16 trailer verifies`);
  else rep.fail(`${name}: CRC-16 trailer does not verify`);
  if (sectionKind(stockSec) !== 'blob') {
    rep.fail(`${name}: the stock section is not a length + stream + CRC blob`);
    return null;
  }
  if (!blobCrcOk(stockSec)) {
    rep.fail(`${name}: the stock CRC-16 trailer does not verify, so the input is damaged or edited by hand`);
    return null;
  }
  return [decodeGui(outSec), decodeGui(stockSec)];
}

// The one section of an update that is the flash image itself.
async function checkFlatSection(container, i, stockSec, outSec, windowEnd, rep) {
  const name = `section ${i + 1} (${container.label(outSec)})`;
  const { VERSION_OFF, MAIN_END } = container.FLAT;
  const problems = await container.check(outSec);
  if (problems.length) {
    for (const problem of problems) rep.fail(`${name}: ${problem}`);
    return null;
  }
  rep.ok(`${name}: boot SHA-256, packed length and sum16 verify`);
  if (equalBytes(stockSec.subarray(0, VERSION_OFF), outSec.subarray(0, VERSION_OFF))) {
    rep.ok(`${name}: bytes 0-${hex(VERSION_OFF)} (boot, recovery, label) identical`);
  } else {
    rep.fail(`${name}: bytes below ${hex(VERSION_OFF)} differ`);
  }
  if (container.version(stockSec) !== container.version(outSec)) {
    rep.note(`${name}: version ${container.version(stockSec)} -> ${container.version(outSec)}`);
  }
  const end = container.packedEnd(outSec);
  const limit = windowEnd || MAIN_END;
  if (end > limit) rep.fail(`${name}: packed MAIN ends at ${hex(end)}, past ${hex(limit)}`);
  else rep.ok(`${name}: packed MAIN ends at ${hex(end)}, inside ${hex(limit)}`);
  return [container.decode(outSec), container.decode(stockSec)];
}

// {target: [stock image, output image]} for every changed target section,
// after the structure checks on it.
async function decodePair(stock, out, player, targets, rep) {
  const images = {};
  const container = containerOf(player);
  for (const [target, number] of Object.entries(player.update.sections)) {
    const i = number - 1;
    if ((targets !== null && !targets.has(target)) || i >= out.sections.length) continue;
    const a = stock.sections[i], b = out.sections[i];
    let pair;
    if (container) {
      pair = await checkFlatSection(container, i, a, b, player.update.windowEnd, rep);
    } else if (sectionKind(b) === 'srec') {
      pair = checkSrecSection(i, a, b, player, rep);
    } else if (sectionKind(b) === 'blob') {
      pair = checkBlobSection(i, a, b, rep);
    } else {
      if (!equalBytes(a, b)) rep.fail(`section ${number} changed but is neither S-records nor a length + stream blob`);
      continue;
    }
    if (pair === null || equalBytes(a, b)) continue;
    const [outImg, stockImg] = pair;
    if (outImg.length !== stockImg.length) {
      rep.fail(`${target} image is ${outImg.length} bytes, the stock one ${stockImg.length}`);
    } else {
      rep.ok(`${target} image decodes to the stock size, ${outImg.length} bytes`);
      images[target] = [stockImg, outImg];
    }
  }
  return images;
}

// -- the images unpacked from it --------------------------------------------------------

// [[lo, hi]] where equal-length buffers differ, joined across gaps shorter
// than `gap` bytes.
export function changedRanges(a, b, gap = 3) {
  const out = [];
  for (let i = 0; i < a.length; i++) {
    if (a[i] === b[i]) continue;
    const last = out[out.length - 1];
    if (last && i - last[1] < gap) last[1] = i + 1;
    else out.push([i, i + 1]);
  }
  return out;
}

const erased = (bytes) => bytes.length > 0 && bytes.every((b) => b === 0xFF);
const stockCave = (image) => (Array.isArray(image.cave) ? image.cave : null);

// Why [lo, hi) of the stock image is not free space, or null. A profile's cave
// is proven by its strings and hash; anything else must pass unproven().
function caveOrUnproven(image, lo, hi) {
  if (image.p.cave) {
    if (image.cave instanceof Error) return image.cave.message;
    if (image.cave[0] <= lo && hi <= image.cave[1]) return null;
  }
  return unproven(image, lo, hi);
}

// [[mod, kind, lo, hi]] from what the patch engine says it wrote, or from the
// changed ranges alone when it did not say.
function flatSpans(spans, changed, stockImg, table, cave, dsp) {
  if (spans !== null) {
    return Object.entries(spans).flatMap(([mod, items]) => items.map(([off, size, kind]) => [mod, kind, off, off + size]));
  }
  const kindOf = (lo, hi) => {
    if (table && table[0] <= lo && hi <= table[1]) return 'record';
    if (dsp && dsp[0] <= lo && hi <= dsp[1]) return erased(stockImg.subarray(lo, hi)) ? 'dspfree' : 'dsp';
    if (cave && cave[0] <= lo && hi <= cave[1]) return 'free';
    return erased(stockImg.subarray(lo, hi)) ? 'free' : 'site';
  };
  return changed.map(([lo, hi]) => ['?', kindOf(lo, hi), lo, hi]);
}

// Checks that hold for every image: what changed is what was declared, free
// space was erased, a site is small. Returns [the span list, the stock image].
async function checkWrites(target, stockImg, outImg, profile, spans, rep, check, table = null, dsp = null) {
  const changed = changedRanges(stockImg, outImg);
  const image = await openImage(profile, stockImg);
  const flat = flatSpans(spans, changed, stockImg, table, stockCave(image), dsp);
  if (spans !== null) {
    const declared = merge(flat.map(([, , lo, hi]) => [lo, hi]));
    // Byte-exact: two declared writes a byte apart would otherwise join into
    // one range that neither of them covers.
    const exact = changedRanges(stockImg, outImg, 1);
    const stray = exact.filter((r) => !declared.some(([lo, hi]) => lo <= r[0] && r[1] <= hi));
    if (stray.length) rep.fail(`${target}: ${stray.length} changed ranges no mod declared, first at offset ${hex(stray[0][0])}`);
    else rep.ok(`${target}: all ${exact.length} changed ranges are writes a mod declared`);
  }
  for (const [mod, kind, lo, hi] of flat) {
    if (kind === 'free' && !profile.cave && !erased(stockImg.subarray(lo, hi))) {
      rep.fail(`${target}: ${mod} claims ${hex(lo)}-${hex(hi)} as free space, but it is not erased`);
    }
    if (kind === 'site' && target === 'main' && hi - lo > check.maxSiteBytes) {
      rep.fail(`${target}: ${mod} rewrites ${hi - lo} bytes at ${hex(lo)}, more than a call site`);
    }
  }
  const free = flat.filter(([, kind]) => kind === 'free');
  const runs = merge(free.map(([, , lo, hi]) => [lo, hi]));
  let proven = 0;
  for (const [lo, hi] of runs) {
    const why = caveOrUnproven(image, lo, hi);
    if (!why) {
      proven += hi - lo;
      continue;
    }
    const owners = [...new Set(free.filter(([, , a, b]) => a < hi && lo < b).map(([mod]) => mod))].sort();
    const text = `${target}: free space ${hex(profile.flashBase + lo)}-${hex(profile.flashBase + hi)} `
      + `(${owners.join(', ')}) is not proven free: ${why}`;
    // With no declaration, erased-looking bytes that something points at are data we cannot place.
    if (spans === null) rep.unproven(text);
    else rep.fail(text);
  }
  if (proven) {
    rep.ok(`${target}: ${proven} bytes of free space in ${runs.length} runs are erased (or cave), unreferenced and `
      + 'outside every declared segment');
  }
  return [flat, image];
}

// No code reachable from any task of the table enters a span a mod claims as
// free space. A profile's named cave is proven by its hash instead.
function checkFreeUnreached(stockImg, flat, base, rep, cave, little) {
  const free = flat.filter(([, kind, lo, hi]) => kind === 'free' && !(cave && cave[0] <= lo && hi <= cave[1]));
  if (cave && !free.length) return;
  const reach = closure(stockImg, base, { everyTask: true, little });
  const entered = free.filter(([, , lo, hi]) => reach.hit(lo, hi));
  for (const [mod, , lo, hi] of entered.slice(0, SHOWN)) {
    rep.fail(`main: ${mod} free space ${hex(base + lo)}-${hex(base + hi)} is entered by code the tasks reach`);
  }
  if (!entered.length) {
    rep.ok(`main: no code reachable from the ${reach.entries.size} routines of every task enters the free space`);
  }
}

// The DSP program is data to MAIN, so nothing here is boot-critical code; what
// has to hold is that code a mod placed went into the program's own room,
// which was free in the input and which the program does not point into.
async function checkDspWrites(stockImg, outImg, flat, dsp, start, rep) {
  const placed = flat.filter(([, kind]) => kind === 'dspfree' || kind === 'dspcave');
  const blob = stockImg.slice(start, start + dsp.length);
  const program = await dspProgram(dsp, blob);
  let failed = false;
  for (const err of program.verify(outImg.subarray(start, start + dsp.length))) {
    failed = true;
    rep.fail(`dsp: ${err}`);
  }
  for (const [mod, , lo, hi] of placed) {
    let a = 0, b = 0, why;
    try {
      a = program.address(lo - start);
      b = a + Math.floor((hi - lo) / program.WORD) * program.STEP;
      why = program.roomProblem(stockImg.subarray(lo, hi), a, b);
      if (!why) {
        const refs = program.references(a, b);
        why = refs.length ? `the program points into it, at ${hex(refs[0])}` : null;
      }
    } catch (err) {
      if (!(err instanceof NotApplied)) throw err;
      why = err.message;
    }
    if (why) {
      failed = true;
      rep.fail(`dsp: ${mod} places code at ${hex(a)}-${hex(b)}, but it is ${why}`);
    }
  }
  const edits = flat.filter(([, kind]) => kind === 'dsp').length;
  if ((edits || placed.length) && !failed) {
    rep.ok(`dsp: ${edits} words of the DSP program edited, ${placed.reduce((n, [, , lo, hi]) => n + hi - lo, 0)} bytes of `
      + `code placed in its ${program.roomName}, which nothing in the program points into`);
  }
}

// What a change that came with no declaration did, in firmware addresses.
function summarizeWrites(target, flat, base, rep) {
  const names = {
    site: 'over existing code', free: 'in erased space', record: 'in the load table',
    dsp: 'over words of the DSP program', dspfree: 'in the erased run of the DSP program',
    dspcave: 'in the cave of the DSP program',
  };
  for (const [kind, where] of Object.entries(names)) {
    const runs = flat.filter(([, k]) => k === kind);
    if (!runs.length) continue;
    const shown = runs.slice(0, SHOWN).map(([, , lo, hi]) => `${hex(base + lo)}-${hex(base + hi)}`).join(', ');
    const more = runs.length > SHOWN ? ` and ${runs.length - SHOWN} more` : '';
    rep.note(`${target}: ${runs.reduce((n, [, , lo, hi]) => n + hi - lo, 0)} bytes in ${runs.length} ranges ${where}: ${shown}${more}`);
  }
}

async function checkMainImage(stockImg, outImg, profile, spans, rep, player) {
  const base = profile.flashBase;
  const { check, dsp } = player;
  let range = null;
  if (dsp) {
    try {
      const start = findDspBlob(dsp, stockImg);
      range = [start, start + dsp.length];
    } catch (err) {
      if (!(err instanceof NotApplied)) throw err;
    }
  }
  const [flat, image] = await checkWrites('main', stockImg, outImg, profile, spans, rep, check, null, range);
  if (range) await checkDspWrites(stockImg, outImg, flat, dsp, range[0], rep);
  const cave = stockCave(image);
  if (spans === null) summarizeWrites('main', flat, base, rep);
  const critical = closure(stockImg, base, { little: profile.little, taskRoots: check.taskRoots });
  if (!check.updateTasks.some((task) => critical.roots.has(task))) {
    if (spans !== null) {
      rep.fail('main: the update task is not in the image, so the boot-critical set cannot be built');
      return;
    }
    if (flat.some(([, kind]) => kind !== 'free')) {
      rep.unproven('main: no update task found in this image, so a write to existing code cannot be placed inside or '
        + 'outside the boot-critical set');
    }
    checkFreeUnreached(stockImg, flat, base, rep, cave, profile.little);
    rep.notChecked.push('the boot-critical set: this image has no task of the names it is built from');
    return;
  }
  const bytes = critical.ranges.reduce((n, [lo, hi]) => n + hi - lo, 0);
  rep.ok(`main: boot-critical set built from ${[...critical.roots.keys()].sort().join(', ') || 'no task'}: ${critical.entries.size} `
    + `routines, ${bytes} bytes, ${critical.ranges.length} ranges`);
  const bad = flat.flatMap(([mod, kind, lo, hi]) => critical.ranges.filter(([a, b]) => lo < b && a < hi)
    .map((r) => [mod, kind, lo, hi, r]));
  for (const [mod, kind, lo, hi, [rlo]] of bad.slice(0, SHOWN)) {
    const where = critical.routineAt(Math.max(lo, rlo));
    const func = where ? `routine ${hex(base + where[0])}, reached from ${where[1]}` : 'the vector area or a task descriptor';
    rep.fail(`main: ${mod} ${kind} at ${hex(base + lo)}-${hex(base + hi)} overlaps boot-critical code (${func})`);
  }
  if (bad.length > SHOWN) rep.fail(`main: ${bad.length - SHOWN} more overlaps`);
  if (!bad.length) rep.ok(`main: ${flat.length} declared writes, none in boot-critical code`);
  checkFreeUnreached(stockImg, flat, base, rep, cave, profile.little);
  rep.notChecked.push(`${critical.unresolved} indirect calls and jumps in the walked code are not followed, so the `
    + 'boot-critical set is a lower bound');
  const missing = check.taskRoots.filter((name) => !critical.roots.has(name));
  if (critical.roots.size) {
    rep.notChecked.push(`no task of these names in this image, so no root from them: ${missing.join(', ')}`);
  }
}

function loadRecords(img, profile) {
  const view = new DataView(img.buffer, img.byteOffset, img.length);
  return Array.from({ length: profile.loadtabN }, (_, k) => [0, 4, 8].map((at) => (
    view.getUint32(profile.loadtabOff + RECORD_BYTES * k + at, profile.little))));
}

// Byte ranges of the display image where a mod may rewrite code: the sites of
// the routines `names`, found in the stock image by their instructions, and
// with `tables` the bytes of the known rewrites. The image has no call graph,
// so any other site cannot be shown to stay off the boot path.
async function knownGuiSites(stockImg, gui, names, tables) {
  const image = await openImage(gui.profile, stockImg);
  const ranges = [];
  for (const mod of names.map((name) => gui.routines[name]).filter(Boolean)) {
    for (const at of sigHits(image, mod.sig)) ranges.push([at + 2 * mod.start, at + 2 * mod.end]);
  }
  const shipped = tables.filter((name) => name in gui.tables);
  const spans = {};
  patchTables(gui, stockImg, shipped, spans);
  for (const name of shipped) ranges.push(...(spans[name] ?? []).map(([lo, size]) => [lo, lo + size]));
  return ranges;
}

async function checkGuiImage(stockImg, outImg, profile, spans, rep, player) {
  const { check, gui } = player;
  const table = [profile.loadtabOff, profile.loadtabOff + RECORD_BYTES * profile.loadtabN];
  const [flat] = await checkWrites('gui', stockImg, outImg, profile, spans, rep, check, table);
  const before = loadRecords(stockImg, profile), after = loadRecords(outImg, profile);
  const guarded = [table];
  for (const [dest, src, size] of before) {
    if (dest === VECTOR_COPY_DEST && size) guarded.push([src - profile.flashBase, src - profile.flashBase + size]);
  }
  const known = await knownGuiSites(stockImg, gui, check.knownGuiSites, check.knownGuiTables);
  const boot = await knownGuiSites(stockImg, gui, check.openGuiSites, []);
  const sites = flat.filter(([, kind]) => kind === 'site');
  const within = (ranges) => sites.filter(([, , lo, hi]) => ranges.some(([a, b]) => a <= lo && hi <= b));
  const opened = within(boot);
  const fine = new Set([...within(known), ...opened]);
  const unknown = sites.filter((site) => !fine.has(site));
  for (const [mod, , lo, hi] of opened) {
    rep.unproven(`gui: ${mod} rewrites ${hex(lo)}-${hex(hi)}, which draws every picture of the display, those of its `
      + 'first screens too: a fault in it would show from power-on');
  }
  for (const [mod, , lo, hi] of unknown.slice(0, SHOWN)) {
    rep.fail(`gui: ${mod} rewrites ${hex(lo)}-${hex(hi)}, which is not one of the known display sites, and the display `
      + 'image has no call graph to show it stays off the boot path');
  }
  if (flat.length && !unknown.length && !opened.length) rep.ok('gui: every site rewritten is one of the known pixel-renderer sites');
  let filled = 0;
  after.forEach((now, k) => {
    const was = before[k];
    if (was.every((v, n) => v === now[n])) return;
    const [dest, src, size] = now;
    if (was[2] !== 0) {
      rep.fail(`gui: load record ${k} was in use and changed`);
    } else if (!(profile.ramBase <= dest && dest + size <= profile.ramEnd)) {
      rep.fail(`gui: load record ${k} puts ${size} bytes at ${hex(dest)}, outside on-chip RAM`);
    } else if (!(src - profile.flashBase >= 0 && src - profile.flashBase <= outImg.length - size)) {
      rep.fail(`gui: load record ${k} reads from outside the image`);
    } else if (after.some(([d, , z], j) => j !== k && z && d < dest + size && dest < d + z)) {
      rep.fail(`gui: load record ${k} overlaps another record in RAM`);
    } else {
      filled++;
    }
  });
  if (filled) rep.ok(`gui: ${filled} load records filled, each a free one inside on-chip RAM with no overlap`);
  const bad = flat.filter(([, kind, lo, hi]) => kind !== 'record' && guarded.some(([a, b]) => lo < b && a < hi));
  for (const [mod, kind, lo, hi] of bad) {
    rep.fail(`gui: ${mod} ${kind} at offset ${hex(lo)}-${hex(hi)} overlaps the load table or the vector copy`);
  }
  if (!bad.length) rep.ok('gui: no write touches the load table or the vector copy');
  rep.notChecked.push('the display image has no call graph: only its load table, vector copy and undeclared bytes are '
    + 'protected, not the routines it runs at boot');
}

// A line when a player on the maker's version would skip the file whose MAIN
// section this is (modtools/validate.py, version_note).
function versionNote(player, section) {
  const container = containerOf(player);
  const version = container ? container.version(section) : labelVersion(label(section));
  if (!version || !player.update.skips) return null;
  if (player.update.skips === 'not_newer' && version <= player.version) {
    return `version ${version} is not newer than the maker's ${player.version}: a player that runs that version skips `
      + 'the file, and the mod is not put in';
  }
  if (player.update.skips === 'same' && version === player.version) {
    return `version ${version} is the maker's own: a player that runs it skips the file, and the mod is not put in`;
  }
  return null;
}

const RESIDUAL = [
  'the patched code has not been run: nothing here boots the modified image through the real boot path, and no mod '
    + 'has been flashed to a deck',
  'that the boot loader and emergency updater in a unit equal the ones in the file (only a flash read-out proves it)',
  'what the updater does with the file on the stick: its code was read, it has never run',
];

// Report for a patched update of `player` (its entry of mods.json), against
// the file it was made from. `targets` is the Set of images a mod was asked
// for ('main', 'gui'), `spans` is {target: {patch: [[offset, size, kind]]}}
// from the patch engine, `profiles` is {target: image profile}.
export async function verify(inData, outData, player, targets, spans, profiles) {
  const rep = new Report();
  const bare = player.update.bare;
  const stock = new Upd(inData, bare), out = new Upd(outData, bare);
  if (!stock.complete || !out.complete) {
    rep.fail('the section table is longer than the file');
    return rep;
  }
  if (equalBytes(inData, outData)) rep.note('the output is the stock file byte for byte');
  await checkUntouched(stock, out, player, targets, rep);
  if (!Object.keys(spans).length) {
    stock.sections.forEach((a, i) => {
      const b = out.sections[i];
      if (b && !equalBytes(a, b)) {
        rep.note(`section ${i + 1} (${label(a)}): changed, ${a.length} -> ${b.length} bytes (${b.length < a.length ? '' : '+'}${b.length - a.length})`);
      }
    });
  }
  const images = await decodePair(stock, out, player, targets, rep);
  for (const [target, [stockImg, outImg]] of Object.entries(images)) {
    const declared = spans[target] ?? null;
    if (target === 'main') {
      const plain = { ...player.main.profile, cave: null, ramBase: null, ramEnd: null };
      await checkMainImage(stockImg, outImg, profiles[target] ?? plain, declared, rep, player);
    } else if (!profiles[target]) {
      rep.unproven(`gui changed, and there is no image profile of the display for ${player.title}: its load table and `
        + 'known renderer sites are not known, and the image has no call graph');
    } else {
      await checkGuiImage(stockImg, outImg, profiles[target], declared, rep, player);
    }
  }
  if (!equalBytes(inData, outData) && 'main' in player.update.sections) {
    const note = versionNote(player, out.sections[player.update.sections.main - 1]);
    if (note) rep.note(note);
  }
  rep.notChecked.push(...RESIDUAL);
  if ('gui' in player.update.sections) {
    rep.notChecked.push('recovery after a bad display image: the task that writes the display flash is part of '
      + 'that image, and the loader below it is in no update, so a display that does not '
      + 'start may not take the maker\'s file either');
  }
  return rep;
}
