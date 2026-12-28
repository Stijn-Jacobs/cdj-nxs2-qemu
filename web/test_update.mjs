// SPDX-License-Identifier: GPL-2.0-or-later
// Drive web/patch_update.js from the Python tests, which compare the update
// files it writes with the ones modtools/patch_update.py writes.
//
//   usage: node web/test_update.mjs <jobs.json> [<mods.json>]
//
// Reads [{model, input, output, mods, version, key, wayBack}], writes every output that
// passed its checks and prints one result per job as JSON: {written, report,
// unsafe, checks, notChecked, inspect, identified}, or {error} for a file that cannot be patched.
import { readFileSync, writeFileSync } from 'node:fs';
import { identify, inspect, patchUpdate, wayBack } from './patch_update.js';
import { UpdateError } from './update.js';
import { ModError } from './mods.js';

const mods = JSON.parse(readFileSync(process.argv[3] ?? new URL('mods.json', import.meta.url)));
const results = [];
for (const job of JSON.parse(readFileSync(process.argv[2]))) {
  const data = new Uint8Array(readFileSync(job.input));
  const player = mods.players[job.model];
  const key = job.key ? new Uint8Array(readFileSync(job.key)) : null;
  try {
    if (job.wayBack) {
      const { output, checks } = await wayBack(player, data);
      if (output) writeFileSync(job.output, output);
      results.push({ written: output !== null, checks: checks.lines });
      continue;
    }
    const named = identify(mods, data);
    const found = job.inspect ? await inspect(player, data, { key }) : null;
    const { output, report, checks, unsafe } = await patchUpdate(player, data, job.mods, { version: job.version ?? null, key });
    if (output) writeFileSync(job.output, output);
    results.push({
      written: output !== null, report, unsafe, checks: checks.lines, notChecked: checks.notChecked, inspect: found,
      identified: named && { model: named.player?.model ?? null, role: named.role, version: named.version },
    });
  } catch (err) {
    if (!(err instanceof UpdateError || err instanceof ModError)) throw err;
    results.push({ error: err.message });
  }
}
console.log(JSON.stringify(results));
