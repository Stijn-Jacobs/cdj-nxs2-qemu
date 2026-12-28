// SPDX-License-Identifier: GPL-2.0-or-later
// The patch page's work on an update file, apart from the page so that it can
// run in a worker and leave the page answering: say what a file is, what it
// holds, and patch it. The file is kept here once it has been opened.

import { ModError } from '../mods.js';
import { LiveError } from '../livemem.js';
import { MAX_UPDATE_BYTES, identify, inspect, memoryPlan, patchUpdate, wayBack } from '../patch_update.js';
import { UpdateError } from '../update.js';

let mods = null;
let file = null;
// The key of an encrypted update, by the player it was given for.
let keys = {};

const ZIP = [0x50, 0x4B, 0x03, 0x04];

// A problem with the visitor's file, in words for the visitor; `detail` is
// what the code found, in its own words.
export class FileProblem extends Error {
  constructor(message, detail = null) {
    super(message);
    this.detail = detail;
  }
}

const MAX_KEY_BYTES = 4096;
const mb = (bytes) => `${(bytes / 1048576).toFixed(1)} MB`;

function open({ bytes }) {
  file = null;
  const data = new Uint8Array(bytes);
  if (!data.length) throw new FileProblem('The file is empty.');
  if (data.length > MAX_UPDATE_BYTES) {
    throw new FileProblem(`The file is ${mb(data.length)}. No update this page can patch is that large.`);
  }
  if (ZIP.every((byte, k) => data[k] === byte)) {
    throw new FileProblem('This is a zip archive, as the download comes. Unpack it and give the update file inside.');
  }
  let found;
  try {
    found = identify(mods, data);
  } catch (err) {
    if (!(err instanceof UpdateError)) throw err;
    found = null;
  }
  if (!found) {
    throw new FileProblem('This is not a firmware update the page can read: it carries no player name and version '
      + 'where an update has them.');
  }
  if (!found.player) return { title: found.title, role: found.role, version: found.version, model: null };
  file = data;
  const { title, model, linux } = found.player;
  return { title, role: found.role, version: found.version, model, needsKey: Boolean(linux) && !keys[model] };
}

// The key file of the player's update. It stays in this worker's memory.
function key({ model, bytes }) {
  const data = new Uint8Array(bytes);
  if (!data.length || data.length > MAX_KEY_BYTES) {
    throw new FileProblem(`This is not a key file: it is ${data.length ? `${data.length} bytes` : 'empty'}.`);
  }
  keys[model] = data;
}

async function look({ model }) {
  try {
    return await inspect(mods.players[model], file, { key: keys[model] });
  } catch (err) {
    if (!(err instanceof UpdateError || err instanceof ModError || err instanceof RangeError)) throw err;
    if (mods.players[model].linux) {
      delete keys[model];
      throw new FileProblem('The page cannot use this file with this key: it does not open, or it is not the maker\'s update.', err.message);
    }
    throw new FileProblem('The file is damaged or cut short. Download the update again and unpack it.', err.message);
  }
}

async function patch({ model, ids, version }) {
  try {
    const { output, report, checks, unsafe } = await patchUpdate(mods.players[model], file, ids, { version, key: keys[model] });
    return { output: output && output.buffer, report, lines: checks.lines, notChecked: checks.notChecked, unsafe };
  } catch (err) {
    if (!(err instanceof UpdateError || err instanceof ModError)) throw err;
    throw new FileProblem('', err.message);
  }
}

// The maker's file, raised: the way back over a patched update.
async function back({ model }) {
  try {
    const { output, checks } = await wayBack(mods.players[model], file);
    return { output: output && output.buffer, lines: checks.lines };
  } catch (err) {
    if (!(err instanceof UpdateError)) throw err;
    throw new FileProblem('', err.message);
  }
}

// What the rows `ids` change in the memory of the running player.
async function plan({ model, ids }) {
  try {
    return await memoryPlan(mods.players[model], file, ids);
  } catch (err) {
    if (!(err instanceof UpdateError || err instanceof ModError || err instanceof LiveError)) throw err;
    throw new FileProblem('', err.message);
  }
}

const OPS = {
  init: (args) => {
    mods = args.mods;
  },
  open,
  key,
  look,
  patch,
  back,
  plan,
};

// Run one piece of work: resolves to its result, rejects with FileProblem
// for a file that cannot be used and with anything else for a fault here.
export async function run(op, args) {
  return OPS[op](args);
}
