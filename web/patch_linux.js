// SPDX-License-Identifier: GPL-2.0-or-later
// A Linux player's update, patched in the browser the way
// modtools/patch_linux.py does it: the player's program is changed in place
// in the tar.gz that holds it, a mod's library is added beside it, and the
// tar.gz goes back into the encrypted ISO 9660 image. The flash of a mixer chip,
// a file of its own in that image, is patched like any other image of a player
// (mods.js). What a player needs of this is in its `linux` part of mods.json. The
// tar.gz is not byte for byte the desktop's, since the browser has a
// compressor of its own; every file in the update is.
//
// The key is the visitor's own file. It is used here and goes nowhere.

import { allFinds, patchImage, unpatchedImage } from './mods.js';
import { UpdateError, concat, equalBytes, sha256 } from './update.js';
import { Report, changedRanges, checkWrites } from './validate.js';

const SECTOR = 512;
const BLOCK = 2048;
const AES = 16;
const KEY_BYTES = 31;
const AT_ONCE = 512;

const text = (bytes) => String.fromCharCode(...bytes);
const viewOf = (bytes) => new DataView(bytes.buffer, bytes.byteOffset, bytes.length);
const roomOf = (size) => Math.ceil(size / BLOCK) * BLOCK;

const CRC = Uint32Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320 ^ (c >>> 1) : c >>> 1;
  return c;
});

export function crc32(bytes) {
  let c = 0xFFFFFFFF;
  for (let i = 0; i < bytes.length; i++) c = CRC[(c ^ bytes[i]) & 0xFF] ^ (c >>> 8);
  return (c ^ 0xFFFFFFFF) >>> 0;
}

// -- the encryption: AES-256-CBC, every sector on its own number as the IV -------------

async function importKey(file) {
  const end = file.indexOf(10);
  const raw = new Uint8Array(KEY_BYTES + 1);
  raw.set(file.subarray(0, Math.min(end < 0 ? file.length : end, KEY_BYTES)));
  return crypto.subtle.importKey('raw', raw, 'AES-CBC', false, ['encrypt', 'decrypt']);
}

function ivOf(sector) {
  const iv = new Uint8Array(AES);
  viewOf(iv).setUint32(0, sector, true);
  return iv;
}

// The browser only decrypts data that ends in padding, and starting it for
// every sector is slow. So the whole runs as one chain, with a block behind it
// that decrypts to padding, and the first block of each sector, which the
// chain mixed with the block before it instead of its IV, is put right after.
async function decrypt(key, data, first = 0) {
  const last = data.subarray(data.length - AES);
  const end = new Uint8Array(await crypto.subtle.encrypt({ name: 'AES-CBC', iv: last }, key, new Uint8Array(0)));
  const out = new Uint8Array(await crypto.subtle.decrypt({ name: 'AES-CBC', iv: ivOf(first) }, key, concat([data, end])));
  for (let off = SECTOR; off < out.length; off += SECTOR) {
    const iv = ivOf(first + off / SECTOR);
    for (let k = 0; k < AES; k++) out[off + k] ^= data[off - AES + k] ^ iv[k];
  }
  return out;
}

async function encryptSector(key, sector, data) {
  return new Uint8Array(await crypto.subtle.encrypt({ name: 'AES-CBC', iv: ivOf(sector) }, key, data)).subarray(0, SECTOR);
}

// -- the update: the encrypted image, then the player's name, the version and a CRC-32 --

const bodyOf = (update) => Math.floor(update.length / SECTOR) * SECTOR;

// [name, version] in the trailer of an update, or null when it has none.
export function trailerOf(update) {
  const trailer = update.subarray(bodyOf(update));
  if (trailer.length < 10 || trailer[trailer.length - 5] !== 0) return null;
  const words = text(trailer.subarray(0, trailer.length - 5));
  // the name fills seven bytes, a shorter one with zeros behind it
  const found = /^([\x20-\x7e]+?)\0*(\d\.\d\d)$/.exec(words);
  return found && [found[1], found[2]];
}

function versionOf(update) {
  const found = trailerOf(update);
  if (!found) throw new UpdateError('it has no trailer with a version');
  if (viewOf(update).getUint32(update.length - 4, true) !== crc32(update.subarray(0, bodyOf(update)))) {
    throw new UpdateError('its CRC-32 does not fit: the file is damaged or was changed');
  }
  return found[1];
}

// `update` with its image replaced; the sectors that did not change keep their bytes.
async function writeBack(update, before, image, key) {
  const body = bodyOf(update);
  const out = new Uint8Array(image.length + update.length - body);
  out.set(update.subarray(0, body));
  out.set(update.subarray(body), image.length);
  const changed = [];
  for (let off = 0; off < image.length; off += SECTOR) {
    if (off >= body || !equalBytes(image.subarray(off, off + SECTOR), before.subarray(off, off + SECTOR))) changed.push(off);
  }
  for (let at = 0; at < changed.length; at += AT_ONCE) {
    await Promise.all(changed.slice(at, at + AT_ONCE).map(async (off) => {
      out.set(await encryptSector(key, off / SECTOR, image.subarray(off, off + SECTOR)), off);
    }));
  }
  viewOf(out).setUint32(out.length - 4, crc32(out.subarray(0, image.length)), true);
  return out;
}

// -- the ISO 9660 image (linux/unpack/iso9660.py) --------------------------------------

const isDescriptor = (image, at) => text(image.subarray(at + 1, at + 6)) === 'CD001' && image[at] !== 255;

// [path, offset, size] of every file, by its Joliet name if the image has one.
function* isoFiles(image) {
  const view = viewOf(image);
  let root = null, joliet = false;
  for (let at = 16 * BLOCK; isDescriptor(image, at); at += BLOCK) {
    if (image[at] === 1 && root === null) root = at + 156;
    else if (image[at] === 2 && text(image.subarray(at + 88, at + 90)) === '%/' && '@CE'.includes(text([image[at + 90]]))) {
      root = at + 156;
      joliet = true;
    }
  }
  if (root === null) throw new UpdateError('no ISO 9660 volume descriptor');
  const names = new TextDecoder(joliet ? 'utf-16be' : 'latin1');
  function* walk(record, prefix) {
    const start = view.getUint32(record + 2, true) * BLOCK;
    const size = view.getUint32(record + 10, true);
    for (let pos = 0; pos < size;) {
      const at = start + pos;
      if (image[at] === 0) {
        pos = (Math.floor(pos / BLOCK) + 1) * BLOCK;
        continue;
      }
      pos += image[at];
      const raw = image.subarray(at + 33, at + 33 + image[at + 32]);
      if (raw.length === 1 && raw[0] <= 1) continue;
      const path = prefix + names.decode(raw).split(';')[0];
      if (image[at + 25] & 2) yield* walk(at, `${path}/`);
      else yield [path, view.getUint32(at + 2, true) * BLOCK, view.getUint32(at + 10, true)];
    }
  }
  yield* walk(root, '');
}

// A number as the image has its sizes and extents: little-endian, then big-endian.
function both(...numbers) {
  const out = new Uint8Array(8 * numbers.length);
  numbers.forEach((n, k) => {
    viewOf(out).setUint32(8 * k, n, true);
    viewOf(out).setUint32(8 * k + 4, n, false);
  });
  return out;
}

// Where a file is, with the places of its directory records, one in each tree.
function placeOf(image, path) {
  for (const [name, offset, size] of isoFiles(image)) {
    if (name === path) return { offset, size, records: [...allFinds(image, both(offset / BLOCK, size))] };
  }
  throw new UpdateError(`the image has no ${path}`);
}

function contentOfFile(image, path) {
  const { offset, size } = placeOf(image, path);
  return image.subarray(offset, offset + size);
}

function* volumeSizes(image) {
  for (let at = 16 * BLOCK; isDescriptor(image, at); at += BLOCK) if (image[at] <= 2) yield at + 80;
}

// The image with the file holding `data`: in the place it had when it fits
// there, else behind everything else.
export function replaceFile(image, path, data) {
  const { offset, size, records } = placeOf(image, path);
  if (image.subarray(offset + size, offset + roomOf(size)).some((byte) => byte)) {
    throw new UpdateError(`there is something behind ${path}: this image was changed by somebody else`);
  }
  const fits = data.length <= roomOf(size);
  const start = fits ? offset : roomOf(image.length);
  const out = new Uint8Array(fits ? image.length : start + roomOf(data.length));
  out.set(image);
  out.fill(0, offset, offset + roomOf(size));
  if (!fits) for (const at of volumeSizes(image)) out.set(both(out.length / BLOCK), at);
  out.set(data, start);
  for (const at of records) out.set(both(start / BLOCK, data.length), at);
  return out;
}

// What of the image does not depend on the file, whatever it holds and wherever it is.
function withoutFile(image, path) {
  const { offset, size, records } = placeOf(image, path);
  const out = image.slice();
  out.fill(0, offset, offset + size);
  for (const at of records) out.fill(0, at, at + 16);
  for (const at of volumeSizes(image)) out.fill(0, at, at + 8);
  let end = out.length;
  while (end && !out[end - 1]) end--;
  return out.subarray(0, end);
}

// -- the archive and the files in it --------------------------------------------------

async function through(bytes, stream) {
  return new Uint8Array(await new Response(new Blob([bytes]).stream().pipeThrough(stream)).arrayBuffer());
}

// [the gzip header, the content] of a file that is one gzip stream and nothing else.
async function gunzip(data) {
  if (data[0] !== 0x1F || data[1] !== 0x8B || data[2] !== 8 || data[3] & ~8) {
    throw new UpdateError('the archive with the player in it is not the kind of gzip file expected');
  }
  try {
    return [data.slice(0, data[3] & 8 ? data.indexOf(0, 10) + 1 : 10), await through(data, new DecompressionStream('gzip'))];
  } catch {
    throw new UpdateError('the archive with the player in it is damaged');
  }
}

async function gzip(header, content) {
  const end = new Uint8Array(8);
  viewOf(end).setUint32(0, crc32(content), true);
  viewOf(end).setUint32(4, content.length, true);
  return concat([header, await through(content, new CompressionStream('deflate-raw')), end]);
}

// Where the file `path` is in a tar: its header, its content and the next header; or null.
function tarMember(tar, path) {
  const field = (at, size) => {
    const raw = tar.subarray(at, at + size);
    const end = raw.indexOf(0);
    return text(end < 0 ? raw : raw.subarray(0, end));
  };
  const found = [];
  let long = null;
  for (let at = 0; at + SECTOR <= tar.length && tar[at];) {
    const size = parseInt(field(at + 124, 12).trim() || '0', 8);
    const kind = text([tar[at + 156] || 48]);
    const start = at + SECTOR;
    if (!Number.isInteger(size)) throw new UpdateError('the archive with the player in it is damaged');
    if (kind === 'L') long = field(start, size);
    else {
      const prefix = field(at + 257, 5) === 'ustar' && tar[at + 262] === 0 ? field(at + 345, 155) : '';
      const name = long ?? (prefix ? `${prefix}/` : '') + field(at, 100);
      if (kind === '0' && name.split('/').filter((part) => part && part !== '.').join('/') === path) found.push({ header: at, start, end: start + size, next: start + Math.ceil(size / SECTOR) * SECTOR });
      long = null;
    }
    at = start + Math.ceil(size / SECTOR) * SECTOR;
  }
  if (found.length > 1) throw new UpdateError(`the archive has ${path} twice`);
  return found[0] ?? null;
}

const contentOf = (tar, at) => tar.subarray(at.start, at.end);
const needed = (tar, path) => {
  const at = tarMember(tar, path);
  if (!at) throw new UpdateError(`the archive has no ${path}`);
  return at;
};
const latin1 = (words) => Uint8Array.from(words, (c) => c.charCodeAt(0));
const octal = (n, digits) => latin1(n.toString(8).padStart(digits, '0'));

// A file of a tar with the owner, the mode and the time of `header`.
function tarEntry(header, content, name) {
  const filled = (size) => {
    const head = header.slice();
    if (name) {
      head.fill(0, 0, 100);
      head.set(latin1(name));
    }
    head.set(concat([octal(size, 11), new Uint8Array(1)]), 124);
    head.fill(32, 148, 156);
    head.set(concat([octal(head.reduce((sum, byte) => sum + byte, 0), 6), new Uint8Array(1)]), 148);
    return head;
  };
  return concat([filled(content.length), content, new Uint8Array(-content.length & (SECTOR - 1))]);
}

function replaced(tar, at, content) {
  return concat([tar.subarray(0, at.header), tarEntry(tar.subarray(at.header, at.start), content), tar.subarray(at.next)]);
}

// The mods' libraries. One goes into the tar behind the program, with the
// script that guards them all, and the player's own start script then names
// that script instead of the program (patch_linux.py, with_libraries()).

const bytesOf = (base64) => Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
const librariesOf = (player) => Object.values(player.linux.patches).map((patch) => patch.library).filter(Boolean);

// The player's start script with the path `from` in it, once, made `to`.
function renamed(player, tar, from, to) {
  const at = needed(tar, player.linux.start.script);
  const script = contentOf(tar, at);
  const found = [...allFinds(script, latin1(from))];
  if (found.length !== 1) throw new UpdateError(`${player.linux.start.script} does not start ${from} the way expected`);
  return replaced(tar, at, concat([script.subarray(0, found[0]), latin1(to), script.subarray(found[0] + from.length)]));
}

function withLibraries(player, tar, libraries) {
  if (!libraries.length) return tar;
  const { program, start } = player.linux;
  const at = needed(tar, program);
  const head = tar.subarray(at.header, at.start);
  const folder = text(head.subarray(0, head.indexOf(0))).slice(0, -program.length);
  const added = [[start.name, start.guard], ...[...libraries].sort(([a], [b]) => (a < b ? -1 : 1))]
    .map(([name, content]) => tarEntry(head, bytesOf(content), folder + name));
  return renamed(player, concat([tar.subarray(0, at.next), ...added, tar.subarray(at.next)]), start.path, `${start.path}.start`);
}

// [the tar without the libraries of ours in it, those libraries]. What is not
// byte for byte ours stays.
function withoutLibraries(player, tar) {
  const { start } = player.linux;
  const has = ([name, content]) => {
    const at = tarMember(tar, name);
    return at && equalBytes(contentOf(tar, at), bytesOf(content));
  };
  const found = librariesOf(player).filter(has);
  if (!found.length || !has([start.name, start.guard])) return [tar, []];
  let out = tar;
  for (const [name] of [[start.name], ...found]) {
    const at = tarMember(out, name);
    out = concat([out.subarray(0, at.header), out.subarray(at.next)]);
  }
  return [renamed(player, out, `${start.path}.start`, start.path), found];
}

// The words of a row's signature and the bits of each that must match.
function signature(sig) {
  const words = [], masks = [];
  for (const word of sig.split(',')) {
    if (word.startsWith('*')) {
      for (let n = Number(word.slice(1)); n > 0; n--) {
        words.push(0);
        masks.push(0);
      }
      continue;
    }
    words.push(parseInt(word.replaceAll('?', '0'), 16));
    masks.push(parseInt(word.replace(/[^?]/g, 'f').replaceAll('?', '0'), 16));
  }
  return { words, masks };
}

// [offset, size] of each executable segment of a little-endian ELF file.
function codeSegments(elf) {
  const view = viewOf(elf);
  const wide = elf[4] === 2;
  const at = wide ? Number(view.getBigUint64(0x20, true)) : view.getUint32(0x1C, true);
  const size = view.getUint16(wide ? 0x36 : 0x2A, true);
  return Array.from({ length: view.getUint16(wide ? 0x38 : 0x2C, true) }, (_, k) => at + k * size)
    .filter((head) => view.getUint32(head, true) === 1 && view.getUint32(head + (wide ? 4 : 24), true) & 1)
    .map((head) => (wide ? [Number(view.getBigUint64(head + 8, true)), Number(view.getBigUint64(head + 32, true))]
      : [view.getUint32(head + 4, true), view.getUint32(head + 16, true)]));
}

function hits(elf, words, masks) {
  const view = viewOf(elf);
  const found = [];
  for (const [start, size] of codeSegments(elf)) {
    const end = Math.min(start + size, elf.length) - 4 * words.length;
    for (let off = start; off <= end; off += 4) {
      let k = 0;
      while (k < words.length && ((view.getUint32(off + 4 * k, true) ^ words[k]) & masks[k]) === 0) k++;
      if (k === words.length) found.push(off);
    }
  }
  return found;
}

// {present, writes: [[offset, words without it, words with it]]} of a row in
// the program, or null when its code is not there (linux/sites.py, edits()).
function editsOf(elf, row) {
  const { words, masks } = signature(row.sig);
  const at = Number(row.off) / 4;
  const made = row.new.split(',').map(Number);
  const old = words.slice(at, at + made.length);
  if (row.new.includes('@') || masks.slice(at, at + made.length).some((mask) => mask !== 0xFFFFFFFF)) return null;
  for (const [present, want] of [[false, words], [true, words.toSpliced(at, made.length, ...made)]]) {
    const found = hits(elf, want, masks);
    if (found.length === Number(row.count ?? 1)) return { present, writes: found.map((off) => [off + 4 * at, old, made]) };
  }
  return null;
}

function writeWords(elf, off, words) {
  words.forEach((word, k) => viewOf(elf).setUint32(off + 4 * k, word, true));
}

// The tar with the patches `names` in it. `writes` gets what changed in the
// program, as places in the tar without libraries.
function patchTar(player, tar, names, report, writes = []) {
  const [bare, libraries] = withoutLibraries(player, tar);
  const at = needed(bare, player.linux.program);
  let data = contentOf(bare, at);
  for (const name of names) {
    const { rows, library } = player.linux.patches[name];
    const found = rows.map((row) => editsOf(data, row));
    const missing = found.indexOf(null);
    if (missing >= 0) {
      const { count = '1' } = rows[missing];
      report[name] = ['skipped', `its code is not in the player, or not ${count} times`];
      continue;
    }
    const out = data.slice();
    for (const { writes: words } of found) {
      for (const [off, , made] of words) {
        writeWords(out, off, made);
        writes.push([at.start + off, at.start + off + 4 * made.length]);
      }
    }
    const present = equalBytes(out, data) && (!library || libraries.some(([file]) => file === library[0]));
    if (library && !present) libraries.push(library);
    report[name] = [present ? 'present' : 'applied', ''];
    data = out;
  }
  return withLibraries(player, concat([bare.subarray(0, at.start), data, bare.subarray(at.end)]), libraries);
}

// The tar with every mod of ours that is in it taken out.
function withoutMods(player, tar) {
  const out = withoutLibraries(player, tar)[0].slice();
  const program = contentOf(out, needed(out, player.linux.program));
  for (const { rows } of Object.values(player.linux.patches)) {
    for (const row of rows) {
      const found = editsOf(program, row);
      if (found?.present) for (const [off, old] of found.writes) writeWords(program, off, old);
    }
  }
  return out;
}

// -- the whole --------------------------------------------------------------------------

// The update taken apart; UpdateError when it is damaged, of a version the
// mods were not made for, not opened by the key, or not the maker's.
async function open(player, data, keyFile) {
  const { archive, sha256: official } = player.linux;
  const version = versionOf(data);
  if (version !== player.version) {
    throw new UpdateError(`it is version ${version}; the mods for the ${player.title} were made for ${player.version} only`);
  }
  if (!keyFile) throw new UpdateError(`the update of the ${player.title} is encrypted: give the key of your own player`);
  const key = await importKey(keyFile);
  const image = await decrypt(key, data.subarray(0, bodyOf(data)));
  if (!isDescriptor(image, 16 * BLOCK)) throw new UpdateError('this key does not open the update');
  const packed = contentOfFile(image, archive);
  const [header, tar] = await gunzip(packed);
  const mixer = player.mixer ? contentOfFile(image, player.linux.mixer) : null;
  const plain = mixer ? replaceFile(image, player.linux.mixer, await unpatchedImage(player, 'mixer', mixer)) : image;
  if (await sha256(concat([withoutFile(plain, archive), withoutMods(player, tar)])) !== official) {
    throw new UpdateError("it is not the maker's update, nor one made here from it: somebody else changed it");
  }
  return { key, image, packed, header, tar, mixer, version };
}

async function encode(player, data, opened, tar, mixer) {
  const { archive, room } = player.linux;
  let image = opened.image;
  if (!equalBytes(tar, opened.tar)) {
    const packed = await gzip(opened.header, tar);
    if (packed.length > room) {
      throw new UpdateError(`the changed player is larger than the ${room} bytes the ${player.title} reads`);
    }
    image = replaceFile(image, archive, packed);
  }
  if (mixer && !equalBytes(mixer, opened.mixer)) {
    if (mixer.length !== opened.mixer.length) throw new UpdateError('the image of the mixer has another size');
    image = replaceFile(image, player.linux.mixer, mixer);
  }
  return writeBack(data, opened.image, image, opened.key);
}

// The checks of modtools/validate.py, on the finished file read back from its bytes.
async function verify(player, data, stock, built, keyFile, writes, asked, spans) {
  const rep = new Report();
  const { archive, room, notChecked, program, start } = player.linux;
  const name = `section 1 (${player.title})`;
  rep.notChecked.push(...notChecked);
  if (equalBytes(data, built)) rep.note('the output is the stock file byte for byte');
  rep.ok('section table: 1 sections, 0 bytes of header');
  rep.ok('0 bytes after the last section identical');
  let out;
  try {
    out = await open(player, built, keyFile);
  } catch (err) {
    if (!(err instanceof UpdateError)) throw err;
    rep.fail(`${name}: ${err.message}`);
    return rep;
  }
  rep.ok(`${name}: opens with the key, its CRC-32 verifies, and without our mods it is the maker's update: every other `
    + `file has its bytes${out.mixer ? `, ${player.linux.mixer} but for our routines` : ''}`);
  if (out.packed.length > room) rep.fail(`${name}: ${archive} is ${out.packed.length} bytes, and the player reads ${room}`);
  else rep.ok(`${name}: ${archive} is ${out.packed.length} bytes, inside the ${room} the player reads`);
  if (!equalBytes(data.subarray(bodyOf(data), data.length - 4), built.subarray(bodyOf(built), built.length - 4))) {
    rep.fail(`${name}: the name or the version at the end changed`);
  }
  if (built.length !== data.length) {
    rep.ok(`${name}: the file is ${built.length - data.length} bytes larger than the maker's: ${archive} did not fit `
      + 'where it was and is at the end');
  }
  const [tar, added] = withoutLibraries(player, out.tar);
  const [before] = withoutLibraries(player, stock.tar);
  if (added.length) {
    rep.ok(`${name}: ${program} is started by ${start.name}, which guards ${added.map(([file]) => file).join(', ')}; all are `
      + `the files of this project, and ${start.script} changed in nothing else`);
  }
  if (equalBytes(data, built)) return rep;
  const pairs = [['player', before, tar], ['mixer', stock.mixer, out.mixer]].filter(([target]) => asked[target]);
  for (const [target, was, now] of pairs) {
    if (now.length !== was.length) rep.fail(`${target} image is ${now.length} bytes, the stock one ${was.length}`);
    else rep.ok(`${target} image decodes to the stock size, ${now.length} bytes`);
  }
  if (rep.failed) return rep;
  if (asked.player) checkTar(before, tar, writes, rep);
  if (asked.mixer) await checkWrites('mixer', stock.mixer, out.mixer, player.mixer.profile, spans, rep, player.check);
  return rep;
}

function checkTar(before, tar, writes, rep) {
  const changed = changedRanges(before, tar, 1);
  const stray = changed.filter(([lo, hi]) => !writes.some(([from, to]) => from <= lo && hi <= to));
  if (stray.length) rep.fail(`player: ${stray.length} changed ranges no mod declared, first at offset 0x${stray[0][0].toString(16)}`);
  else rep.ok(`player: all ${changed.length} changed ranges are writes a mod declared`);
}

// patchUpdate() of patch_update.js for a Linux player.
export async function patchLinux(player, data, ids, keyFile) {
  const asked = {};
  for (const id of ids) {
    const row = player.mods.find((r) => r.id === id);
    if (!row) throw new UpdateError(`unknown mod ${id}`);
    if (row.withheld) throw new UpdateError(`${row.name} does not go into an update. ${row.withheld}`);
    for (const [target, names] of Object.entries(row.patches)) {
      asked[target] = [...new Set([...(asked[target] ?? []), ...names])];
    }
  }
  const stock = await open(player, data, keyFile);
  const report = {};
  const writes = [];
  const spans = {};
  const tar = patchTar(player, stock.tar, asked.player ?? [], report, writes);
  let { mixer } = stock;
  if (asked.mixer) {
    const patched = await patchImage(player, 'mixer', mixer, asked.mixer, spans);
    mixer = patched.data;
    Object.assign(report, patched.report);
  }
  const states = Object.values(report);
  if (states.length && states.every(([state]) => state === 'skipped')) {
    throw new UpdateError(`nothing to patch: ${Object.entries(report).map(([name, [, why]]) => `${name}: ${why}`).join('; ')}`);
  }
  const same = equalBytes(tar, stock.tar) && (!mixer || equalBytes(mixer, stock.mixer));
  const built = same ? data : await encode(player, data, stock, tar, mixer);
  const checks = await verify(player, data, stock, built, keyFile, writes, asked, spans);
  return { output: checks.failed ? null : built, report, checks, unsafe: [] };
}

// inspect() of patch_update.js for a Linux player.
export async function inspectLinux(player, data, keyFile) {
  const { tar, mixer, version } = await open(player, data, keyFile);
  const report = {};
  patchTar(player, tar, Object.keys(player.linux.patches), report);
  if (mixer) Object.assign(report, (await patchImage(player, 'mixer', mixer, Object.keys(player.mixer.routines))).report);
  const rows = player.mods.filter((row) => !row.withheld).map((row) => {
    const states = Object.values(row.patches).flat().map((name) => report[name]);
    const left = states.filter(([state]) => state === 'skipped');
    const present = states.filter(([state]) => state === 'present').length;
    const fit = left.length ? 'unfit' : present === states.length ? 'present' : present ? 'partial' : 'fits';
    return { id: row.id, fit, why: [...new Set(left.map(([, why]) => why))].join('; ') };
  });
  return { official: (await sha256(data)) === player.update.sha256, versions: { player: version }, rows };
}
