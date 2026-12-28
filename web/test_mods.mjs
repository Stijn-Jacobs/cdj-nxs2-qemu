// SPDX-License-Identifier: GPL-2.0-or-later
// Drive web/mods.js from the Python tests, which compare what it writes with
// what modtools/patch_main.py and modtools/patch_gui.py write.
//
//   usage: node web/test_mods.mjs unpack <C2KNXS2.UPD> <dir>
//          node web/test_mods.mjs patch <jobs.json>
//
// unpack writes main_unpacked.bin and gui_unpacked.bin into <dir>. patch reads
// [{model, target, input, output, names}], writes every output and prints the
// reports, one per job, as JSON.
import { readFileSync, writeFileSync } from 'node:fs';
import { IMAGE_FILES, patchImage } from './mods.js';

const [mode, ...args] = process.argv.slice(2);

if (mode === 'unpack') {
  // the emulator page's own module, which not every tree has
  const { unpack } = await import('./firmware.js');
  const images = unpack(new Uint8Array(readFileSync(args[0])));
  for (const file of Object.values(IMAGE_FILES)) writeFileSync(`${args[1]}/${file}`, images[file]);
} else {
  const mods = JSON.parse(readFileSync(new URL('mods.json', import.meta.url)));
  const reports = [];
  for (const { model, target, input, output, names } of JSON.parse(readFileSync(args[0]))) {
    const { data, report } = await patchImage(mods.players[model], target, new Uint8Array(readFileSync(input)), names);
    writeFileSync(output, data);
    reports.push(report);
  }
  console.log(JSON.stringify(reports));
}
