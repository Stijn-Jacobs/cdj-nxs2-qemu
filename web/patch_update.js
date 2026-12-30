// SPDX-License-Identifier: GPL-2.0-or-later
// Patch a player's firmware update file with mods, in the browser, the way
// modtools/patch_update.py does it on the desktop and with the same bytes as
// its result: the update is split into its sections, the images the mods
// target are unpacked, patched (mods.js), packed again with their lengths and
// checksums (update.js), and the file that comes out is checked against the
// one that went in (validate.js). A file that fails a check is never handed
// out.

import { LiveError, makePlan } from './livemem.js';
import { patchImage } from './mods.js';
import { inspectLinux, patchLinux, trailerOf } from './patch_linux.js';
import {
  Upd, UpdateError, containerOf, decodeGui, decodeMain, encodeGui, encodeMain, equalBytes, foreignMark, label, labelVersion,
  manifest, raiseLabel, sectionVersion, sha256,
} from './update.js';
import { verify } from './validate.js';

// No update of these players comes near this size; a larger file is not read.
export const MAX_UPDATE_BYTES = 128 * 1024 * 1024;

const TARGETS = {
  gui: { decode: (section) => decodeGui(section), encode: (section, image) => encodeGui(section, image) },
  main: {
    decode: (section, player) => decodeMain(section, player.update.mainOff),
    encode: (section, image, player) => encodeMain(section, image, player.update.mainOff),
  },
};

// The product, role and version a section label names.
const LABEL = /^(.+?)\s*(MAIN|GUI|DRIV|PANL)\s*Ver\d/;

// What a file is, from its own labels: {player, role, version} for an update
// of a player of the manifest, {title, role, version} for one of another
// player, or null when no section label is found.
export function identify(mods, data) {
  for (const player of Object.values(mods.players)) {
    const found = containerOf(player)?.identify(data);
    if (found) return { player, role: found[0], version: found[1] };
  }
  const trailer = trailerOf(data);
  const sealed = trailer && Object.values(mods.players).find((p) => p.linux && p.title === trailer[0]);
  if (sealed) return { player: sealed, role: 'firmware', version: trailer[1] };
  const sections = new Upd(data).sections;
  const labels = (sections.length ? sections : [data]).map((s) => [LABEL.exec(label(s)), s]).filter(([m]) => m);
  labels.sort(([a], [b]) => (a[2] !== 'MAIN') - (b[2] !== 'MAIN'));
  if (!labels.length) return null;
  const [[, title, role], section] = labels[0];
  const player = Object.values(mods.players).find((p) => p.title === title);
  const version = sectionVersion(section, player?.update.raise);
  return player ? { player, role, version } : { title, role, version };
}

// Every patch of an image of `player` by name: routines, byte rewrites and,
// for MAIN, the mods of the DSP program it carries.
function patchesOf(player, target) {
  const image = player[target];
  return { ...image.routines, ...image.tables, ...(target === 'main' && player.dsp ? player.dsp.mods : {}) };
}

// {target: [patch names]} of the rows `ids`, in the order given.
function byTarget(player, ids) {
  const found = {};
  for (const id of ids) {
    const row = player.mods.find((r) => r.id === id);
    if (!row) throw new UpdateError(`unknown mod ${id}`);
    for (const [target, names] of Object.entries(row.patches)) {
      found[target] ??= [];
      found[target].push(...names.filter((n) => !found[target].includes(n)));
    }
  }
  return found;
}

function sectionOf(player, update, target) {
  if (!(target in player.update.sections)) throw new UpdateError(`the ${player.title} has no ${target} section`);
  const idx = player.update.sections[target] - 1;
  if (idx >= update.sections.length) {
    throw new UpdateError(`${target} is section ${idx + 1}, but this update only has ${update.sections.length}`);
  }
  return idx;
}

// [image, version] of a target section.
function unpackSection(player, section, target) {
  if (player.update.raise && foreignMark(section, player.update.raise)) {
    throw new UpdateError(`this update was already changed by another tool (its version is ${labelVersion(label(section))}); `
      + "start from the maker's own file");
  }
  const container = containerOf(player);
  if (container) return [container.decode(section), container.version(section)];
  const version = sectionVersion(section, player.update.raise);
  if (version === null) throw new UpdateError(`no version in the section label '${label(section)}'`);
  return [TARGETS[target].decode(section, player), version];
}

function open(player, data) {
  if (player.update.bare && manifest(data)[0].length) {
    throw new UpdateError(`the ${player.title} keeps each section in a file of its own: give the MAIN one, not a container`);
  }
  const update = new Upd(data, player.update.bare);
  if (!update.complete || !update.sections.length) {
    throw new UpdateError('the file is cut short: its section table names more bytes than it holds');
  }
  return update;
}

// What the mod rows `ids` change in the memory of a running `player` whose
// firmware is the update `data` (livemem.js); rejects with LiveError when a
// row cannot go in that way.
export async function memoryPlan(player, data, ids) {
  const byUpdate = ids.filter((id) => !player.mods.find((row) => row.id === id)?.memory);
  if (byUpdate.length) throw new LiveError(`${byUpdate.join(', ')} can only go in by update on the ${player.title}`);
  const update = open(player, data);
  const [image, version] = unpackSection(player, update.sections[sectionOf(player, update, 'main')], 'main');
  return makePlan(player, image, byTarget(player, ids).main ?? [], version);
}

// The update `data` of `player` with the mod rows `ids` patched in.
// `version` rewrites the version in the label of an update that is the flash
// image itself, whose updater skips a file of the running version.
//
// Resolves to {output, report, checks, unsafe}: `report` is {patch: [applied |
// present | skipped, reason]}, `checks` the validator's Report and `unsafe` the
// patches written that the checks cannot show safe. `output` is null when a
// check failed or `unsafe` names a patch; nothing is then to be flashed. A file that cannot be patched at all rejects with UpdateError.
// `key` is the key file of a player whose update is encrypted.
export async function patchUpdate(player, data, ids, { version = null, key = null, keepLabel = false } = {}) {
  if (player.linux) return patchLinux(player, data, ids, key);
  const names = byTarget(player, ids);
  const container = containerOf(player);
  if (version && !container) {
    throw new UpdateError(`a version can only be set in an update that is the flash image itself; the ${player.title}'s has sections`);
  }
  const update = open(player, data);
  const sections = update.sections;

  const report = {}, spans = {}, profiles = {};
  const applied = [];    // the sections a mod is in
  for (const [target, wanted] of Object.entries(names)) {
    const idx = sectionOf(player, update, target);
    const section = sections[idx];
    const [image, carried] = unpackSection(player, section, target);
    const patches = patchesOf(player, target);
    const usable = [];
    for (const name of wanted) {
      const made = patches[name].versions;
      if (made.includes(carried)) usable.push(name);
      else report[name] = ['skipped', `verified only for ${target} Ver${made.join('/')}; this update carries Ver${carried}`];
    }
    if (!usable.length) continue;
    spans[target] = {};
    const patched = await patchImage(player, target, image, usable, spans[target]);
    Object.assign(report, patched.report);
    if (usable.some((name) => report[name]?.[0] !== 'skipped')) applied.push(idx);
    if (equalBytes(patched.data, image)) continue;
    profiles[target] = player[target].profile;
    sections[idx] = container ? await container.encode(section, patched.data)
      : TARGETS[target].encode(section, patched.data, player);
  }

  const states = Object.values(report);
  if (states.length && states.every(([state]) => state === 'skipped')) {
    const why = Object.entries(report).map(([name, [, reason]]) => `${name}: ${reason}`).join('; ');
    throw new UpdateError(`nothing to patch: ${why}`);
  }

  if (player.update.raise && !keepLabel) {
    for (const idx of applied) sections[idx] = raiseLabel(sections[idx], player.update.raise);
  }

  const targets = new Set(Object.keys(names));
  if (version) {
    const idx = player.update.sections.main - 1;
    sections[idx] = container.setVersion(sections[idx], version);
    targets.add('main');
  }

  const built = update.build();
  const checks = await verify(data, built, player, targets, spans, profiles);
  // Not shown safe because of a mod of ours is no pass either.
  const written = new Set(Object.values(spans).flatMap((mods) => Object.keys(mods)));
  const unsafe = Object.keys(player.check.openGuiSites).filter((name) => written.has(name)).sort();
  return { output: checks.failed || unsafe.length ? null : built, report, checks, unsafe };
}

// What an update of `player` holds before anything is patched: its version,
// whether it is the official file, and for every mod row whether it fits,
// is in the file already ('present'), is there in part, or does not fit, with
// the reason. Nothing is written.
// The maker's file with the labels of every section a mod can change raised,
// and no other byte: the way back over a patched one.
export async function wayBack(player, data) {
  if (!player.update.raise) throw new UpdateError(`the ${player.title} needs no raised file`);
  if ((await sha256(data)) !== player.update.sha256) {
    throw new UpdateError(`this is not the maker's ${player.title} v${player.version} update, so it cannot be the way `
      + 'back to it');
  }
  const update = open(player, data);
  const targets = new Set(['main', 'gui'].filter((target) => target in player.update.sections));
  for (const target of targets) {
    const idx = sectionOf(player, update, target);
    update.sections[idx] = raiseLabel(update.sections[idx], player.update.raise);
  }
  const built = update.build();
  const checks = await verify(data, built, player, targets, {}, {});
  return { output: checks.failed ? null : built, checks };
}

export async function inspect(player, data, { key = null } = {}) {
  if (player.linux) return inspectLinux(player, data, key);
  const update = open(player, data);
  const official = (await sha256(data)) === player.update.sha256;
  const versions = {}, state = {};
  for (const target of Object.keys(player.update.sections)) {
    if (!player[target]) continue;
    const section = update.sections[sectionOf(player, update, target)];
    const [image, carried] = unpackSection(player, section, target);
    versions[target] = carried;
    const patches = patchesOf(player, target);
    const usable = Object.keys(patches).filter((name) => patches[name].versions.includes(carried));
    for (const name of Object.keys(patches)) {
      if (!usable.includes(name)) state[name] = ['skipped', `made for version ${patches[name].versions.join('/')}`];
    }
    Object.assign(state, (await patchImage(player, target, image, usable)).report);
  }
  const rows = player.mods.filter((row) => Object.keys(row.patches).length).map((row) => {
    const found = Object.values(row.patches).flat().map((name) => [name, ...state[name]]);
    const left = found.filter(([, how]) => how === 'skipped');
    const present = found.filter(([, how]) => how === 'present').length;
    let fit = 'fits';
    if (left.length) fit = 'unfit';
    else if (present === found.length) fit = 'present';
    else if (present) fit = 'partial';
    return { id: row.id, fit, why: [...new Set(left.map(([, , reason]) => reason))].join('; ') };
  });
  return { official, versions, rows };
}
