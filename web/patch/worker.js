// SPDX-License-Identifier: GPL-2.0-or-later
// The patch page's work (work.js), in a worker.

import { FileProblem, run } from './work.js';

self.onmessage = async ({ data: { id, op, args } }) => {
  try {
    const result = await run(op, args);
    self.postMessage({ id, result }, result?.output ? [result.output] : []);
  } catch (err) {
    self.postMessage({ id, error: { message: err.message, detail: err.detail, expected: err instanceof FileProblem } });
  }
};
