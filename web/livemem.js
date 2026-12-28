// SPDX-License-Identifier: GPL-2.0-or-later
// A mod in the memory of a running player instead of in its flash: what
// modtools/livemem.py is, for a browser. makePlan says what to write, Player
// writes and removes it over the player's debug shell (deckshell.js), in the
// order of the Python and with its checks:
//
//   1. The version the player reports is the one the image is of, every site
//      holds the bytes the image has, and the room is empty.
//   2. The helper routine goes to the end of the room, is read back and run
//      once with nothing to write.
//   3. The routines go in and are read back. Nothing calls them yet.
//   4. The helper writes all sites in one go, with interrupts off, when no
//      task is stopped inside one; the sites are read back.
//   5. The helper is erased again.
//
// Removing is the same with the words the other way round. Switching the
// player off does it too: nothing here reaches the flash.

import { HARMLESS, Shell, UNCACHED } from './deckshell.js';
import { Image, allFinds, anchorValue, fromBase64, largestErasedRun, patchImage } from './mods.js';

const ERASED = 0xFFFFFFFF;
const MARK = 0x4556494C;
const HELPER_ROOM = 0x1000;
const HELPER_FROM_END = 0x2000;   // clear of the words mods keep at the very end
const HEADER = 11;                // words of the helper's block before its lists
const [NOT_RUN, OK, BUSY, CHANGED, STACK] = [0, 1, 2, 3, 4];
const DORMANT = 0;                // byte 5 of a task control block: not started, or ended
const RETRIES = 100;

export class LiveError extends Error {}

const hex = (n) => `0x${(n >>> 0).toString(16)}`;
const uncached = (addr) => (addr | UNCACHED) >>> 0;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const same = (a, b) => a.length === b.length && a.every((word, k) => word === b[k]);

function words(bytes) {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  return Array.from({ length: bytes.length >> 2 }, (_, k) => view.getUint32(4 * k, true));
}

// [address of the handler word, handler] of a two-letter shell command that
// takes two hex arguments, found in the table that has the memory writes.
function shellEntry(img, command) {
  const record = (name) => [name.charCodeAt(1), name.charCodeAt(0), 2, 16];
  const holds = (off, name) => record(name).every((byte, k) => img.d[off + k] === byte);
  const tables = [...allFinds(img.d, record('BW'))].filter((m) => holds(m + 8, 'WW') && holds(m + 16, 'LW'));
  if (tables.length !== 1) throw new LiveError(`the shell's command table is in this firmware ${tables.length} times`);
  for (let off = tables[0]; off < tables[0] + 8 * 100; off += 8) {
    if (holds(off, command)) return [img.addrOf(off + 4), img.u32(off + 4)];
  }
  throw new LiveError(`the shell of this firmware has no ${command}`);
}

// What the patches `names` change in the MAIN `image` (version `version`) of
// a player's manifest entry: plain data, so that it can be made in a worker.
//   routines  [[address, word]] for the erased room, by address
//   sites     [[address, stock word, new word]], by address
//   spans     [[low, high]] where no task may be stopped when the sites change
export async function makePlan(player, image, names, version) {
  const live = player.live;
  if (!live) throw new LiveError(`no mod can go into the memory of the ${player.title}`);
  for (const name of names) {
    const wanted = (player.main.routines[name] ?? player.main.tables[name]).versions;
    if (!wanted.includes(version)) throw new LiveError(`${name} is made for MAIN ${wanted.join('/')}, not ${version}`);
  }
  const spans = {};
  const { data: patched, report } = await patchImage(player, 'main', image, names, spans);
  const leftOut = names.filter((n) => report[n]?.[0] !== 'applied')
    .map((n) => `${n}: ${(report[n] ?? ['', 'not applied'])[1] || 'already in this firmware'}`);
  if (leftOut.length) throw new LiveError(leftOut.join('; '));

  const img = new Image(player.main.profile, image);
  const run = largestErasedRun(img);
  const base = player.main.profile.flashBase;
  const helper = ((base + run.end - HELPER_FROM_END) & ~31) >>> 0;
  const routines = new Map(), sites = new Map(), busy = [];
  for (const name of names) {
    for (const [off, size, kind] of spans[name]) {
      const lo = off & ~3, hi = (off + size + 3) & ~3;
      const before = words(image.subarray(lo, hi)), after = words(patched.subarray(lo, hi));
      before.forEach((old, k) => {
        if (kind === 'free') routines.set(base + lo + 4 * k, after[k]);
        else if (old !== after[k]) sites.set(base + lo + 4 * k, [old, after[k]]);
      });
      // where a task may not be: at the start it runs the site from its first instruction
      if (kind !== 'free' && !(name in player.main.tables)) busy.push([base + off + 2, base + off + size]);
    }
  }
  if (routines.size && Math.max(...routines.keys()) >= helper) throw new LiveError('the routines leave no room for the helper');
  const [entry, handler] = shellEntry(img, HARMLESS);
  const byAddress = (a, b) => a[0] - b[0];
  return {
    model: player.model, version, names, helper, entry, handler,
    usb: live.usb, ram: live.ram, readable: live.readable, ntasks: live.ntasks,
    tasks: anchorValue(img, live.tasks),
    room: [base + run.start, base + run.end],
    routines: [...routines].sort(byAddress),
    sites: [...sites].map(([at, [old, now]]) => [at, old, now]).sort(byAddress),
    spans: busy,
  };
}

const planLines = (at, size) => [at & ~31, (at + size + 31) & ~31];

// The cache lines the routines are in.
function fresh(plan) {
  if (!plan.routines.length) return [0, 0];
  return [plan.routines[0][0] & ~31, (plan.routines[plan.routines.length - 1][0] + 4 + 31) & ~31];
}

// [[address, [words]]] of the consecutive runs in [[address, word]].
function stretches(placed) {
  const runs = [];
  for (const [at, word] of placed) {
    const last = runs[runs.length - 1];
    if (last && at === last[0] + 4 * last[1].length) last[1].push(word);
    else runs.push([at, [word]]);
  }
  return runs;
}

// A player on the other end of a deckshell port, and one plan for it.
// `helper` is the helper routine, main_livepatch.bin, as the manifest has it.
export class Player {
  constructor(port, plan, helper, say = () => {}) {
    this.plan = plan;
    this.say = say;
    this.code = words(typeof helper === 'string' ? fromBase64(helper) : helper);
    this.shell = new Shell(port, plan.ram, plan.readable);
    this.loaded = 0;
  }

  // Read-only: {version, sites ('stock', 'installed' or 'other'), room (true:
  // empty), tasks}. LiveError when this is not the player the plan is for.
  async check() {
    const { plan, shell } = this;
    await shell.open();
    const version = await shell.version();
    if (version !== plan.version) throw new LiveError(`the player runs MAIN ${version}, the firmware file is ${plan.version}`);
    if ((await shell.read(uncached(plan.entry), 1))[0] !== plan.handler) {
      throw new LiveError('the shell\'s command table is not the one in the firmware file');
    }
    const now = await this.look(plan.sites.map(([at]) => at));
    let sites = 'other';
    for (const [name, k] of [['stock', 1], ['installed', 2]]) {
      if (plan.sites.every((site) => now.get(site[0]) === site[k])) sites = name;
    }
    const room = await this.look(plan.routines.map(([at]) => at));
    const helper = await shell.read(uncached(plan.helper), this.block([], [], [0, 0], 0).length + 16);
    return {
      version, sites, tasks: await this.taskStacks(),
      room: [...room.values(), ...helper].every((word) => word === ERASED),
    };
  }

  // How many tasks are started; LiveError when a control block does not look
  // like the ones the helper reads.
  async taskStacks() {
    const table = await this.shell.read(this.plan.tasks, this.plan.ntasks);
    let started = 0;
    for (const [number, at] of table.entries()) {
      if (!at) continue;
      const [saved, state, , , , low, made] = await this.shell.read(at, 7);
      if ((state >>> 8 & 0xFF) === DORMANT) continue;
      const [size] = await this.shell.read(made + 16, 1);
      if (!(low <= saved && saved <= low + size)) {
        throw new LiveError(`task ${number} is not laid out as expected (block ${hex(at)}, state ${hex(state)}, `
          + `stack ${hex(low)}-${hex(low + size)}, at ${hex(saved)})`);
      }
      started++;
    }
    return started;
  }

  // Map {address: word} for the given ones, as the player's code sees them.
  async look(addresses) {
    const found = new Map(), todo = [...addresses].sort((a, b) => a - b);
    while (todo.length) {
      let n = 1;
      while (n < todo.length && n < 16 && todo[n] === todo[0] + 4 * n) n++;
      const got = await this.shell.read(todo[0], n);
      todo.splice(0, n).forEach((at, k) => found.set(at, got[k]));
    }
    return found;
  }

  // Words into the erased room, past the cache, and read back.
  async store(at, values) {
    for (const [k, word] of values.entries()) await this.shell.write(uncached(at + 4 * k), word);
    if (!same(await this.shell.read(uncached(at), values.length), values)) {
      throw new LiveError(`${hex(at)} does not read back what was written`);
    }
  }

  block(spans, writes, lines, handler) {
    const lowest = Math.min(...spans.map(([lo]) => lo), spans.length ? Infinity : 0);
    const highest = Math.max(...spans.map(([, hi]) => hi), 0);
    return [...this.code, MARK, NOT_RUN, handler, this.plan.tasks, this.plan.ntasks,
      lowest, highest - lowest, spans.length, writes.length, ...lines, ...spans.flat(), ...writes.flat()].map((w) => w >>> 0);
  }

  // Run the helper once with this work; its result.
  async run(spans, writes, lines = [0, 0]) {
    const { plan, shell } = this;
    const full = this.block(spans, writes, lines, plan.handler);
    const code = full.length - HEADER - 2 * spans.length - 3 * writes.length;
    if (4 * full.length > HELPER_ROOM) throw new LiveError('too many places to write at once');
    shell.allow(plan.helper, plan.helper + HELPER_ROOM);
    shell.allow(plan.entry, plan.entry + 4);
    const first = !this.loaded;
    this.loaded = Math.max(this.loaded, full.length);
    await this.store(plan.helper + (first ? 0 : 4 * code), first ? full : full.slice(code));
    // the first run is from the uncached address, and drops the helper's own lines from the caches
    await shell.write(uncached(plan.entry), first ? uncached(plan.helper) : plan.helper);
    try {
      await shell.harmless();
    } finally {
      await shell.write(uncached(plan.entry), plan.handler);
    }
    if ((await shell.read(uncached(plan.entry), 1))[0] !== plan.handler) {
      throw new LiveError('the shell\'s command table is not restored: switch the player off');
    }
    return (await shell.read(uncached(plan.helper) + 4 * (code + 1), 1))[0];
  }

  // Put the helper in and run it with nothing to write.
  async selfTest() {
    const result = await this.run([], [], planLines(this.plan.helper, HELPER_ROOM));
    if (result !== OK) throw new LiveError(`the helper did not run (result ${result})`);
  }

  async commit(spans, writes, lines) {
    let result = BUSY;
    for (let tries = 0; tries < RETRIES; tries++) {
      result = await this.run(spans, writes, lines);
      if (result !== BUSY) break;
      await sleep(50);
    }
    if (result !== OK) {
      throw new LiveError({
        [BUSY]: 'the player keeps being inside the code to change; pause it and try again',
        [CHANGED]: 'the code to change is not what it was; nothing was written',
        [STACK]: 'a task is not laid out as expected; nothing was written',
      }[result] ?? `the helper did not run (result ${result})`);
    }
    const now = await this.look(writes.map(([at]) => at));
    for (const [at, , word] of writes) {
      if (now.get(at) !== word || (await this.shell.read(uncached(at), 1))[0] !== word) {
        throw new LiveError('a site does not read back what was written: switch the player off');
      }
    }
  }

  erase(at, count) {
    return this.store(at, Array(count).fill(ERASED));
  }

  // Take the helper out of the room again.
  async finish() {
    if (this.loaded) {
      await this.erase(this.plan.helper, this.loaded);
      this.loaded = 0;
    }
  }

  async install() {
    const { plan } = this;
    const state = await this.check();
    if (state.sites === 'installed') {
      this.say('already in the player\'s memory');
      return;
    }
    if (state.sites !== 'stock') {
      throw new LiveError('the code to change is not the firmware file\'s: another mod is in the way, or the '
        + 'player runs a modified firmware (give that file)');
    }
    if (!state.room) throw new LiveError('the room for the mod is taken; switch the player off and on');
    try {
      await this.selfTest();
      for (const [start, values] of stretches(plan.routines)) {
        this.shell.allow(start, start + 4 * values.length);
        await this.store(start, values);
      }
      await this.commit(plan.spans, plan.sites, fresh(plan));
    } finally {
      await this.finish();
    }
    this.say('in the player\'s memory until it is switched off');
  }

  async remove() {
    const { plan } = this;
    const state = await this.check();
    if (state.sites === 'stock') {
      this.say('not in the player\'s memory');
      return;
    }
    if (state.sites !== 'installed') {
      throw new LiveError('the code is neither the firmware file\'s nor this mod\'s; switch the player off instead');
    }
    const placed = stretches(plan.routines).map(([start, values]) => [start, start + 4 * values.length]);
    try {
      await this.selfTest();
      await this.commit([...plan.spans, ...placed], plan.sites.map(([at, old, now]) => [at, now, old]), fresh(plan));
      for (const [start, end] of placed) {
        this.shell.allow(start, end);
        await this.erase(start, (end - start) / 4);
      }
    } finally {
      await this.finish();
    }
    this.say('taken out of the player\'s memory');
  }
}
