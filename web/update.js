// SPDX-License-Identifier: GPL-2.0-or-later
// The SH players' firmware update files, read and written in the browser the
// way the desktop tools do it (firmware/formats/, scripts/firmware/main_*.py and
// gui_*.py, firmware/flat_update.py): the same sections, the same packed
// streams, the same checksums, byte for byte.

export const LABEL_SIZE = 32;

// The file is not an update this code can take apart.
export class UpdateError extends Error {}

export async function sha256(bytes) {
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
  return Array.from(digest, (b) => b.toString(16).padStart(2, '0')).join('');
}

const latin1 = (bytes) => Array.from(bytes, (b) => String.fromCharCode(b)).join('');
const ascii = (text) => Uint8Array.from(text, (c) => c.charCodeAt(0));

export function equalBytes(a, b) {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
  return true;
}

export function concat(parts) {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const part of parts) {
    out.set(part, at);
    at += part.length;
  }
  return out;
}

const be32 = (b, at) => ((b[at] << 24) | (b[at + 1] << 16) | (b[at + 2] << 8) | b[at + 3]) >>> 0;
const le32 = (b, at) => (b[at] | (b[at + 1] << 8) | (b[at + 2] << 16) | (b[at + 3] << 24)) >>> 0;
const word32 = (b, at, little) => (little ? le32(b, at) : be32(b, at));
const word16 = (b, at, little) => (little ? b[at] | (b[at + 1] << 8) : (b[at] << 8) | b[at + 1]);

function pack32(value, little) {
  const out = new Uint8Array(4);
  new DataView(out.buffer).setUint32(0, value, little);
  return out;
}

function pack16(value, little) {
  const out = new Uint8Array(2);
  new DataView(out.buffer).setUint16(0, value, little);
  return out;
}

// -- the container: a manifest of CRLF-terminated decimal lengths, then the
// sections in order ------------------------------------------------------------

// [section sizes, header length] of an update file.
export function manifest(data) {
  const sizes = [];
  let pos = 0;
  for (;;) {
    let end = pos;
    while (end < data.length && end - pos < 30 && data[end] >= 0x30 && data[end] <= 0x39) end++;
    if (end === pos || data[end] !== 0x0D || data[end + 1] !== 0x0A) break;
    sizes.push(Number(latin1(data.subarray(pos, end))));
    pos = end + 2;
  }
  return [sizes, pos];
}

// An update file taken apart. `bare` is a file that is one section with no
// manifest in front of it.
export class Upd {
  constructor(data, bare = false) {
    this.data = data;
    this.bare = bare;
    [this.sizes, this.header] = bare ? [[data.length], 0] : manifest(data);
    this.sections = [];
    let pos = this.header;
    for (const size of this.sizes) {
      this.sections.push(data.subarray(Math.min(pos, data.length), Math.min(pos + size, data.length)));
      pos += size;
    }
    this.trailer = data.subarray(Math.min(pos, data.length));
    this.complete = pos <= data.length;
  }

  // The file with its sections as they are now.
  build() {
    const lengths = this.bare ? [] : this.sections.map((s) => ascii(`${s.length}\r\n`));
    return concat([...lengths, ...this.sections, this.trailer]);
  }
}

export function label(section) {
  return latin1(section.subarray(0, LABEL_SIZE)).replace(/[\0 ]+$/, '');
}

// The version a section label names, or null.
export function labelVersion(text) {
  return /Ver(\d+\.\d+)/.exec(text)?.[1] ?? null;
}

// A raised label (firmware/formats/upd.py, raise_label): the mark, a fourth
// digit, in the byte of the label a player's profile names. `rule` is [offset,
// mark], or null for a player that needs none.
const NO_MARK = ' \x000';

const marked = (section, [at, mark]) => String.fromCharCode(section[at]) === mark;

// Whether the label holds a fourth digit that neither the maker nor a raise by
// this rule puts there: another tool changed the update.
export function foreignMark(section, rule) {
  return !marked(section, rule) && !NO_MARK.includes(String.fromCharCode(section[rule[0]]));
}

// The section with its label raised and its CRC-16 trailer written anew; a
// raised section comes back as it is.
export function raiseLabel(section, rule) {
  if (marked(section, rule)) return section;
  const [at, mark] = rule;
  if (!NO_MARK.includes(String.fromCharCode(section[at]))) {
    throw new UpdateError(`the label '${label(section)}' already carries a fourth digit of its own`);
  }
  const out = section.slice();
  out[at] = mark.charCodeAt(0);
  out.set(pack16(crc16(out.subarray(0, -2)), sectionKind(section) !== 'blob'), out.length - 2);
  return out;
}

// The version of a section: what its label names, without the raise.
export function sectionVersion(section, rule) {
  if (!rule || !marked(section, rule)) return labelVersion(label(section));
  const bare = section.slice(0, LABEL_SIZE);
  bare[rule[0]] = 0x20;
  return labelVersion(label(bare));
}

// 'srec' (S-records with a CRC-16 trailer), 'blob' (big-endian length, LZSS
// stream, CRC-16) or 'opaque'.
export function sectionKind(section) {
  const body = section.subarray(LABEL_SIZE);
  if (body[0] === 0x53 && body[1] >= 0x30 && body[1] <= 0x39) return 'srec';
  if (body.length >= 6 && be32(body, 0) + 6 === body.length) return 'blob';
  return 'opaque';
}

// -- checksums -----------------------------------------------------------------

const CRC_TABLE = Uint16Array.from({ length: 256 }, (_, byte) => {
  let crc = byte << 8;
  for (let k = 0; k < 8; k++) crc = crc & 0x8000 ? ((crc << 1) ^ 0x1021) & 0xFFFF : (crc << 1) & 0xFFFF;
  return crc;
});

export function crc16(data) {
  let crc = 0;
  for (let i = 0; i < data.length; i++) crc = ((crc << 8) & 0xFFFF) ^ CRC_TABLE[(crc >> 8) ^ data[i]];
  return crc;
}

export function sum16(data, from = 0, to = data.length) {
  let sum = 0;
  for (let i = from; i < to; i++) sum = (sum + data[i]) & 0xFFFF;
  return sum;
}

// -- Pioneer's LZSS --------------------------------------------------------------
// A 4 KiB ring filled with spaces, writing from 4078; one flag byte (LSB first,
// 1 = literal) per eight items; a match is an absolute ring position (12 bits)
// and a length of 3..18.

const RING = 4096;
const MASK = RING - 1;
const FILL = 0x20;
const START = RING - 18;
const MIN_MATCH = 3;
const MAX_MATCH = 18;
const CHAIN_DEPTH = 48;

export function unlzss(src, start, end = src.length, limit = Infinity) {
  const ring = new Uint8Array(RING).fill(FILL);
  let r = START;
  let out = new Uint8Array(Math.min(Math.max((end - start) * 2, RING), limit + MAX_MATCH));
  let n = 0;
  let i = start;
  let f = 0;
  while (i < end) {
    if (out.length - n < MAX_MATCH) {
      const grown = new Uint8Array(out.length * 2);
      grown.set(out);
      out = grown;
    }
    f >>= 1;
    if (!(f & 0x100)) f = src[i++] | 0xFF00;
    if (f & 1) {
      if (i >= end) break;
      const b = src[i++];
      out[n++] = b;
      ring[r] = b;
      r = (r + 1) & MASK;
    } else {
      if (i + 1 >= end) break;
      const b1 = src[i], b2 = src[i + 1];
      i += 2;
      const off = b1 | ((b2 & 0xF0) << 4);
      const len = (b2 & 0x0F) + MIN_MATCH;
      for (let k = 0; k < len; k++) {
        const b = ring[(off + k) & MASK];
        out[n++] = b;
        ring[r] = b;
        r = (r + 1) & MASK;
      }
    }
    if (n >= limit) break;
  }
  return out.slice(0, Math.min(n, limit));
}

// The items of a stream as they are made: flag byte first, flushed every eight.
class Items {
  constructor(room) {
    this.out = new Uint8Array(room);
    this.n = 0;
    this.flagAt = 0;
    this.mask = 1;
    this.used = 1;
  }

  literal(byte) {
    this.out[this.flagAt] |= this.mask;
    this.out[this.flagAt + this.used++] = byte;
    this.next();
  }

  match(pos, length) {
    this.out[this.flagAt + this.used++] = pos & 0xFF;
    this.out[this.flagAt + this.used++] = ((pos >> 4) & 0xF0) | (length - MIN_MATCH);
    this.next();
  }

  next() {
    this.mask = (this.mask << 1) & 0xFF;
    if (this.mask === 0) {
      this.flagAt += this.used;
      this.used = 1;
      this.mask = 1;
    }
  }

  bytes() {
    return this.out.slice(0, this.flagAt + (this.used > 1 ? this.used : 0));
  }
}

// The encoder of firmware/formats/lzss.py pack(): at each position the longest
// of the 48 most recent earlier places that start with the same three bytes,
// the most recent of equal ones.
export function lzssPack(data) {
  const n = data.length;
  const total = START + n;
  const cb = new Uint8Array(total + 2);
  cb.fill(FILL, 0, START);
  cb.set(data, START);
  // Places by a hash of their three bytes, newest first; a place further back
  // than the ring ends the walk, so the links need only the ring's length.
  const head = new Int32Array(1 << 16).fill(-1);
  const prev = new Int32Array(RING);
  const hash = (p) => ((cb[p] << 8) ^ (cb[p + 1] << 3) ^ cb[p + 2]) & 0xFFFF;
  const insert = (p) => {
    if (p + 3 > total) return;
    const h = hash(p);
    prev[p & MASK] = head[h];
    head[h] = p;
  };
  for (let p = 0; p < START; p++) insert(p);

  const items = new Items(n + (n >> 3) + 2);
  for (let k = 0; k < n;) {
    const a = START + k;
    const limit = Math.min(MAX_MATCH, total - a);
    let bestLen = 0, bestPos = 0;
    if (limit >= MIN_MATCH) {
      const c0 = cb[a], c1 = cb[a + 1], c2 = cb[a + 2];
      const lo = a - RING;
      let checked = 0;
      for (let p = head[hash(a)]; p >= lo && p >= 0; p = prev[p & MASK]) {
        if (cb[p] !== c0 || cb[p + 1] !== c1 || cb[p + 2] !== c2) continue;
        let length = MIN_MATCH;
        while (length < limit && cb[p + length] === cb[a + length]) length++;
        if (length > bestLen) {
          bestLen = length;
          bestPos = p;
          if (bestLen >= limit) break;
        }
        if (++checked >= CHAIN_DEPTH) break;
      }
    }
    let step = 1;
    if (bestLen >= MIN_MATCH) {
      step = bestLen;
      items.match(bestPos & MASK, step);
    } else {
      items.literal(cb[a]);
    }
    for (let t = 0; t < step; t++) insert(a + t);
    k += step;
  }
  return items.bytes();
}

// The same stream with the match search of Okumura's 1989 lzss.c, step for
// step (firmware/formats/lzss.py pack_tree()): the encoder that reproduces the
// shipped stream of the players whose update is the flash image.
export function lzssPackTree(data) {
  const N = RING, F = MAX_MATCH, THRESHOLD = MIN_MATCH - 1, NIL = N;
  const text = new Uint8Array(N + F - 1).fill(FILL);
  const lson = new Int32Array(N + 1).fill(NIL);
  const rson = new Int32Array(N + 257).fill(NIL);
  const dad = new Int32Array(N + 1).fill(NIL);
  let matchPosition = 0, matchLength = 0;

  const insert = (r) => {
    let cmp = 1;
    let p = N + 1 + text[r];
    rson[r] = lson[r] = NIL;
    matchLength = 0;
    for (;;) {
      if (cmp >= 0) {
        if (rson[p] !== NIL) {
          p = rson[p];
        } else {
          rson[p] = r;
          dad[r] = p;
          return;
        }
      } else if (lson[p] !== NIL) {
        p = lson[p];
      } else {
        lson[p] = r;
        dad[r] = p;
        return;
      }
      let i = 1;
      for (; i < F; i++) {
        cmp = text[r + i] - text[p + i];
        if (cmp) break;
      }
      if (i > matchLength) {
        matchPosition = p;
        matchLength = i;
        if (i >= F) break;
      }
    }
    dad[r] = dad[p];
    lson[r] = lson[p];
    rson[r] = rson[p];
    dad[lson[p]] = r;
    dad[rson[p]] = r;
    if (rson[dad[p]] === p) rson[dad[p]] = r;
    else lson[dad[p]] = r;
    dad[p] = NIL;
  };

  const remove = (p) => {
    if (dad[p] === NIL) return;
    let q;
    if (rson[p] === NIL) {
      q = lson[p];
    } else if (lson[p] === NIL) {
      q = rson[p];
    } else {
      q = lson[p];
      if (rson[q] !== NIL) {
        while (rson[q] !== NIL) q = rson[q];
        rson[dad[q]] = lson[q];
        dad[lson[q]] = dad[q];
        lson[q] = lson[p];
        dad[lson[p]] = q;
      }
      rson[q] = rson[p];
      dad[rson[p]] = q;
    }
    dad[q] = dad[p];
    if (rson[dad[p]] === p) rson[dad[p]] = q;
    else lson[dad[p]] = q;
    dad[p] = NIL;
  };

  const n = data.length;
  const items = new Items(n + (n >> 3) + 2);
  let s = 0, r = N - F, src = 0, length = 0;
  while (length < F && src < n) text[r + length++] = data[src++];
  if (length === 0) return new Uint8Array(0);
  for (let i = 1; i <= F; i++) insert(r - i);
  insert(r);
  while (length > 0) {
    if (matchLength > length) matchLength = length;
    if (matchLength <= THRESHOLD) {
      matchLength = 1;
      items.literal(text[r]);
    } else {
      items.match(matchPosition, matchLength);
    }
    const last = matchLength;
    let i = 0;
    for (; i < last && src < n; i++) {
      const c = data[src++];
      remove(s);
      text[s] = c;
      if (s < F - 1) text[s + N] = c;
      s = (s + 1) & MASK;
      r = (r + 1) & MASK;
      insert(r);
    }
    while (i++ < last) {
      remove(s);
      s = (s + 1) & MASK;
      r = (r + 1) & MASK;
      if (--length) insert(r);
    }
  }
  return items.bytes();
}

// -- the packed image: stream length (4 bytes), the stream, and the 16-bit sum
// of every byte from the length on, in the MAIN CPU's byte order ----------------

// [stream length, stored sum, computed sum] of the image packed at `off`, or
// null when it runs off the end.
export function packedFields(flat, off = 0, little = true) {
  if (off + 4 > flat.length) return null;
  const length = word32(flat, off, little);
  const end = off + 4 + length;
  if (end + 2 > flat.length) return null;
  return [length, word16(flat, end, little), sum16(flat, off, end)];
}

export function unpackImage(flat, off = 0, little = true) {
  const length = word32(flat, off, little);
  return unlzss(flat, off + 4, Math.min(flat.length, off + 4 + length));
}

export function packImage(image, little = true, encoder = lzssPack) {
  const stream = encoder(image);
  const out = concat([pack32(stream.length, little), stream]);
  return concat([out, pack16(sum16(out), little)]);
}

// -- S-records -------------------------------------------------------------------

const HEX = new Int16Array(256).fill(-1);
for (let i = 0; i < 16; i++) {
  HEX['0123456789abcdef'.charCodeAt(i)] = i;
  HEX['0123456789ABCDEF'.charCodeAt(i)] = i;
}
const HEX_UPPER = ascii('0123456789ABCDEF');
const CRLF = Uint8Array.of(0x0D, 0x0A);

// Address bytes of each record type the sections carry; S1-S3 hold data.
const ADDRESS_BYTES = { 0: 2, 1: 2, 2: 3, 3: 4, 7: 4, 8: 3, 9: 2 };
const isData = (line) => line[0] === 0x53 && line[1] >= 0x31 && line[1] <= 0x33;

// The bytes a record line holds after its two-character type, or null when
// they are not hex.
function recordBytes(line) {
  if (line.length < 2) return new Uint8Array(0);
  if ((line.length - 2) % 2) return null;
  const rec = new Uint8Array((line.length - 2) >> 1);
  for (let i = 0, p = 2; i < rec.length; i++, p += 2) {
    const hi = HEX[line[p]], lo = HEX[line[p + 1]];
    if (hi < 0 || lo < 0) return null;
    rec[i] = (hi << 4) | lo;
  }
  return rec;
}

function address(rec, bytes) {
  let addr = 0;
  for (let i = 1; i <= bytes; i++) addr = addr * 256 + rec[i];
  return addr;
}

const byteSum = (rec) => rec.reduce((sum, b) => (sum + b) & 0xFF, 0);
const shown = (line, n) => latin1(line.subarray(0, n));

export function splitLines(body) {
  const lines = [];
  let from = 0;
  for (let i = 0; i + 1 < body.length; i++) {
    if (body[i] === 0x0D && body[i + 1] === 0x0A) {
      lines.push(body.subarray(from, i));
      from = i + 2;
      i++;
    }
  }
  lines.push(body.subarray(from));
  return lines;
}

function strip(line) {
  const blank = (b) => b === 0x20 || (b >= 0x09 && b <= 0x0D);
  let lo = 0, hi = line.length;
  while (lo < hi && blank(line[lo])) lo++;
  while (hi > lo && blank(line[hi - 1])) hi--;
  return line.subarray(lo, hi);
}

// [address, data, line] of every S1/S2/S3 line of a section's body. A line
// that is not hex is an error, and with `verify` so is a wrong checksum.
export function dataRecords(body, verify) {
  const found = [];
  for (const given of splitLines(body)) {
    const line = strip(given);
    if (!isData(line)) continue;
    const rec = recordBytes(line);
    if (!rec) throw new UpdateError(`an S-record is not hex: ${shown(line, 24)}`);
    if (verify && byteSum(rec) !== 0xFF) throw new UpdateError(`bad S-record checksum: ${shown(line, 24)}`);
    const n = ADDRESS_BYTES[line[1] - 0x30];
    found.push([address(rec, n), rec.subarray(1 + n, rec.length - 1), given]);
  }
  return found;
}

// A section of S-record lines, parsed from its bytes: the label, the lines and
// the CRC-16 trailer over both.
export class SrecSection {
  constructor(section) {
    this.errors = [];
    const end = section.length - 2;
    this.crcOk = crc16(section.subarray(0, end)) === (section[end] | (section[end + 1] << 8));
    const body = section.subarray(LABEL_SIZE, end);
    if (body.length < 2 || body[body.length - 2] !== 0x0D || body[body.length - 1] !== 0x0A) {
      this.errors.push('body does not end with a line break');
    }
    this.lines = splitLines(body).slice(0, -1);
    this.data = [];
    this.addrs = [];
    for (const line of this.lines) {
      const before = this.data.length;
      this.record(line);
      this.addrs.push(this.data.length > before ? this.data[this.data.length - 1][0] : null);
    }
  }

  record(line) {
    const rec = recordBytes(line);
    const type = line[1] - 0x30;
    if (!rec) this.errors.push(`not hex: ${shown(line, 20)}`);
    else if (line[0] !== 0x53 || !(type in ADDRESS_BYTES)) this.errors.push(`unknown record ${shown(line, 6)}`);
    else if (!rec.length || rec[0] !== rec.length - 1) this.errors.push(`length byte wrong: ${shown(line, 20)}`);
    else if (byteSum(rec) !== 0xFF) this.errors.push(`checksum wrong: ${shown(line, 20)}`);
    else if (type >= 1 && type <= 3) {
      const n = ADDRESS_BYTES[type];
      this.data.push([address(rec, n), rec.subarray(1 + n, rec.length - 1), line]);
    }
  }

  // Every line that is not part of the packed application at `off`.
  inFront(off) {
    return this.lines.filter((_, k) => this.addrs[k] === null || this.addrs[k] < off);
  }

  // [bytes of the packed application, errors]: the records from `off` up,
  // which must follow each other without a gap.
  run(off) {
    const parts = [];
    let pos = off;
    for (const [addr, data] of this.data) {
      if (addr < off) continue;
      if (addr !== pos) return [concat(parts), [`packed run has a gap or overlap at 0x${addr.toString(16)}`]];
      parts.push(data);
      pos += data.length;
    }
    return [concat(parts), []];
  }

  // The bytes of everything below `off`, 0xFF where nothing is written.
  prefix(off) {
    const flat = new Uint8Array(off).fill(0xFF);
    for (const [addr, data] of this.data) {
      if (addr < off) flat.set(data.subarray(0, Math.max(0, off - addr)), addr);
    }
    return flat;
  }
}

// -- the MAIN section: boot loader and emergency updater records, then the
// packed application at `off`, each record's address a flash offset ---------------

export function decodeMain(section, off) {
  const chunks = dataRecords(section.subarray(LABEL_SIZE), false);
  if (!chunks.some(([addr]) => addr === off)) {
    throw new UpdateError(`no S-record at 0x${off.toString(16)}, where the packed application starts`);
  }
  let hi = 0;
  for (const [addr, data] of chunks) if (addr >= off) hi = Math.max(hi, addr + data.length);
  const flat = new Uint8Array(hi - off).fill(0xFF);
  for (const [addr, data] of chunks) if (addr >= off) flat.set(data, addr - off);
  return unpackImage(flat);
}

const RECORD_LEN = 32;

// The section with `image` packed in place of its application: the label, the
// S0 header, every record below `off` and the S7 terminator are the ones it had.
export function encodeMain(section, image, off) {
  const body = section.subarray(LABEL_SIZE);
  const lines = splitLines(body);
  const prefix = dataRecords(body, true).filter(([addr]) => addr < off).map(([, , line]) => line);
  const term = lines.find((line) => line[0] === 0x53 && line[1] === 0x37);
  if (!term) throw new UpdateError('no S7 termination record in the MAIN section');
  const header = lines.filter((line) => line[0] === 0x53 && line[1] === 0x30);

  const data = packImage(image);
  const count = Math.ceil(data.length / RECORD_LEN);
  const lineLen = 2 + 2 * (RECORD_LEN + 5) + 2;
  const packed = new Uint8Array(count * lineLen);
  for (let k = 0; k < count; k++) {
    const rec = new Uint8Array(RECORD_LEN + 4).fill(0xFF);
    const addr = off + k * RECORD_LEN;
    rec.set([RECORD_LEN + 4, (addr >> 16) & 0xFF, (addr >> 8) & 0xFF, addr & 0xFF]);
    rec.set(data.subarray(k * RECORD_LEN, (k + 1) * RECORD_LEN), 4);
    let at = k * lineLen;
    packed[at++] = 0x53;
    packed[at++] = 0x32;
    for (const b of [...rec, ~byteSum(rec) & 0xFF]) {
      packed[at++] = HEX_UPPER[b >> 4];
      packed[at++] = HEX_UPPER[b & 15];
    }
    packed.set(CRLF, at);
  }
  const out = concat([section.subarray(0, LABEL_SIZE), ...[...header, ...prefix].flatMap((line) => [line, CRLF]),
    packed, term, CRLF]);
  return concat([out, pack16(crc16(out), true)]);
}

// -- the display section: label, big-endian stream length, the stream, CRC-16 --------

const GUI_STREAM_OFF = 0x24;

export function decodeGui(section) {
  const declared = be32(section, LABEL_SIZE);
  return unlzss(section, GUI_STREAM_OFF, Math.min(section.length, GUI_STREAM_OFF + declared));
}

export function encodeGui(section, image) {
  const stream = lzssPack(image);
  const body = concat([section.subarray(0, LABEL_SIZE), pack32(stream.length, false), stream]);
  return concat([body, pack16(crc16(body), false)]);
}

// -- the update that is the flash image itself (firmware/flat_update.py): boot
// loader, recovery image, a label and the packed MAIN, big-endian ----------------

const FLAT = {
  LABEL_OFF: 0x60000, VERSION_OFF: 0x60010, PACKED_OFF: 0x60020, BOOT_LEN: 0x40000, RECOVERY_OFF: 0x20000,
  PAD_LEN: 0x10000, MAIN_END: 0x200000, MAX_FILE: 0x400000,
};

const field = (bytes) => latin1(bytes).split('\0');

// The container of a player whose update is one flat image. `player` is its
// entry of mods.json: the title its label carries and the sha256 of its boot
// region.
export function flatContainer(player) {
  const name = (section) => field(section.subarray(FLAT.LABEL_OFF, FLAT.VERSION_OFF))[0];
  const known = (section) => name(section) === `${player.title} MAIN`;
  const bootIsStock = async (section) => (await sha256(section.subarray(0, FLAT.BOOT_LEN))) === player.update.bootSha256;
  const version = (section) => latin1(section.subarray(FLAT.VERSION_OFF, FLAT.PACKED_OFF)).replace(/\0+$/, '');
  const text = (section) => field(section.subarray(FLAT.LABEL_OFF, FLAT.PACKED_OFF)).filter(Boolean).join(' ');
  const decode = (section) => unpackImage(section, FLAT.PACKED_OFF, false);
  const packedEnd = (section) => FLAT.PACKED_OFF + 4 + be32(section, FLAT.PACKED_OFF) + 2;

  const packedProblem = (section, off) => {
    const got = packedFields(section, off, false);
    if (got === null) return `the stream at 0x${off.toString(16)} runs past the file`;
    const [, stored, computed] = got;
    const hex4 = (v) => `0x${v.toString(16).padStart(4, '0')}`;
    return stored === computed ? null : `checksum ${hex4(stored)} stored, ${hex4(computed)} computed`;
  };

  // Everything the boot loader and updater would object to, as a list.
  const check = async (section, image = null) => {
    const problems = [];
    if (section.length > FLAT.MAX_FILE) problems.push(`file is ${section.length} bytes, over the updater's 4 MB buffer`);
    if (!known(section)) problems.push(`no known player label at 0x${FLAT.LABEL_OFF.toString(16)}`);
    else if (!(await bootIsStock(section))) problems.push('boot region differs from the shipped one');
    const main = packedProblem(section, FLAT.PACKED_OFF);
    const recovery = packedProblem(section, FLAT.RECOVERY_OFF);
    if (main) problems.push(`MAIN: ${main}`);
    if (recovery) problems.push(`recovery: ${recovery}`);
    if (main === null) {
      if (packedEnd(section) > FLAT.MAIN_END) {
        problems.push(`packed MAIN ends at 0x${packedEnd(section).toString(16)}, past 0x${FLAT.MAIN_END.toString(16)}`);
      }
      if (image !== null && !equalBytes(decode(section), image)) problems.push('MAIN does not decode back to the image');
    }
    return problems;
  };

  return {
    LABEL: [FLAT.LABEL_OFF, FLAT.VERSION_OFF],
    FLAT,
    label: text,
    version,
    decode,
    check,
    packedEnd,
    identify: (data) => (data.length >= FLAT.PACKED_OFF && known(data) ? ['MAIN', version(data)] : null),

    // A new file from `section`: its bytes below the packed MAIN (boot,
    // recovery, label), then the packed `image` and the 64 KB zero pad.
    async encode(section, image) {
      if (!known(section)) throw new UpdateError('the file has no known player label');
      if (!(await bootIsStock(section))) {
        throw new UpdateError(`the boot region is not the shipped ${player.title} v${player.version} one, `
          + 'and the updater reflashes it');
      }
      const main = packImage(image, false, lzssPackTree);
      if (FLAT.PACKED_OFF + main.length > FLAT.MAIN_END) {
        throw new UpdateError('the packed MAIN no longer fits its region of the flash');
      }
      const out = concat([section.subarray(0, FLAT.PACKED_OFF), main, new Uint8Array(FLAT.PAD_LEN)]);
      const problems = await check(out, image);
      if (problems.length) throw new UpdateError(`self-check failed: ${problems.join('; ')}`);
      return out;
    },

    // `section` with the label's version replaced. The player skips an update
    // whose version is the running one, so the shipped D.DD shape is kept.
    setVersion(section, wanted) {
      if (!/^[0-9]\.[0-9]{2}$/.test(wanted)) throw new UpdateError(`version ${wanted} is not D.DD (like 1.13)`);
      const out = Uint8Array.from(section);
      out.fill(0, FLAT.VERSION_OFF, FLAT.PACKED_OFF);
      out.set(ascii(wanted), FLAT.VERSION_OFF);
      return out;
    },
  };
}

// The container the update of `player` has, or null for S-record and LZSS sections.
export function containerOf(player) {
  return player.update.container === 'flat_update' ? flatContainer(player) : null;
}
