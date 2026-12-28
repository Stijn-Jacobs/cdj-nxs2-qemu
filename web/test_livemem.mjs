// SPDX-License-Identifier: GPL-2.0-or-later
// Drive web/livemem.js from the Python tests, which compare what it plans and
// what it sends with modtools/livemem.py.
//
//   usage: node web/test_livemem.mjs <jobs.json>
//
// A job is {model, input, mods} for a plan from an update file, or {plan,
// helper, steps: [{op, talk}]} for a player that answers from a recording:
// `talk` is [{out, in}], each report the Python sent and what it read back, in
// hex. Prints one result per job as JSON: the plan, or per step {sent, said,
// result} or {sent, said, error}.
import { readFileSync } from 'node:fs';
import { ShellError } from './deckshell.js';
import { LiveError, Player, makePlan } from './livemem.js';
import { memoryPlan } from './patch_update.js';
import { ModError } from './mods.js';
import { UpdateError } from './update.js';

const mods = JSON.parse(readFileSync(new URL('mods.json', import.meta.url)));
const toHex = (bytes) => Buffer.from(bytes).toString('hex');
const expected = (err) => err instanceof LiveError || err instanceof ShellError || err instanceof ModError || err instanceof UpdateError;

// The other end of the cable, from a recording. A report that the recording
// does not have next gets no answer.
class Recorded {
  patience = 0.05;

  constructor(talk) {
    this.talk = [...talk];
    this.sent = [];
    this.waiting = [];
  }

  async write(report) {
    this.sent.push(toHex(report));
    const next = this.talk[0];
    this.waiting = next?.out === toHex(report) ? this.talk.shift().in.map((chunk) => Buffer.from(chunk, 'hex')) : [];
  }

  async read() {
    return this.waiting.shift() ?? new Uint8Array(0);
  }

  async close() {}
}

async function step(plan, helper, { op, talk }) {
  const port = new Recorded(talk), said = [];
  const player = new Player(port, plan, helper, (text) => said.push(text));
  try {
    let result = null;
    if (op === 'self-test') {
      await player.check();
      try {
        await player.selfTest();
      } finally {
        await player.finish();
      }
    } else {
      result = (await player[op]()) ?? null;
    }
    return { sent: port.sent, said, result };
  } catch (err) {
    if (!expected(err)) throw err;
    return { sent: port.sent, said, error: err.message };
  }
}

const results = [];
for (const job of JSON.parse(readFileSync(process.argv[2]))) {
  if (job.steps) {
    const done = [];
    for (const one of job.steps) done.push(await step(job.plan, job.helper, one));
    results.push(done);
    continue;
  }
  try {
    results.push(await memoryPlan(mods.players[job.model], new Uint8Array(readFileSync(job.input)), job.mods));
  } catch (err) {
    if (!expected(err)) throw err;
    results.push({ error: err.message });
  }
}
console.log(JSON.stringify(results));
