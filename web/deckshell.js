// SPDX-License-Identifier: GPL-2.0-or-later
// The debug shell in the firmware of a player, over its rear USB-B port: what
// modtools/deckshell.py is, for a browser. The same five lines and no other,
// the same limits on what may be read and written, the same reports.
//
// The shell is a HID device's: a command is one 64 byte report of text ending
// in CR and NUL, and the answers come back as text in the player's reports.
// A browser reaches it with WebHID (HidPort), which Chrome and Edge have on a
// computer. WebUSB cannot: it leaves the HID class to the system.

export const REPORT = 64;
export const UNCACHED = 0xA0000000;
export const HARMLESS = 'DJ';
const PHYSICAL = 0x1FFFFFFF;
const LINES = /^(?:\$CDJ|\?V|0,0DJ|[0-9a-f]{1,8},[0-9a-f]{1,8}L[RW])$/;

// The player did not answer, or not as expected; nothing more is sent.
export class ShellError extends Error {}

// An address outside the ranges this program may touch.
export class Refused extends ShellError {}

const hex = (n) => `0x${(n >>> 0).toString(16)}`;
const now = () => performance.now() / 1000;

// The physical address behind a cached (0x0.......) or uncached (0xA.......)
// one; every other segment holds registers or is translated.
export function physical(addr) {
  if (![0, UNCACHED >>> 29].includes(addr >>> 29) || addr & 3) throw new Refused(`${hex(addr)} is not a word of RAM`);
  return (addr & PHYSICAL) >>> 0;
}

export const answered = (text) => /(^|\n)R\r?\n/.test(text);

// A real player on a USB cable, through the browser's WebHID.
export class HidPort {
  patience = 3.0;

  constructor(device) {
    this.device = device;
    this.reports = [];
    this.waiting = null;
    this.take = ({ data }) => {
      this.reports.push(new Uint8Array(data.buffer, data.byteOffset, data.byteLength).slice());
      this.waiting?.();
    };
    device.addEventListener('inputreport', this.take);
  }

  static available() {
    return 'hid' in navigator;
  }

  // Ask the visitor for the player; the browser shows only devices with
  // these ids. Must be called from a click.
  static async open(vendor, product) {
    if (!HidPort.available()) throw new ShellError('this browser cannot reach a USB HID device: use Chrome or Edge on a computer');
    const [device] = await navigator.hid.requestDevice({ filters: [{ vendorId: vendor, productId: product }] });
    if (!device) {
      throw new ShellError('no player was chosen: connect its rear USB-B port to this computer and choose it in the list');
    }
    try {
      if (!device.opened) await device.open();
    } catch (err) {
      throw new ShellError(`the player is in use by another program (${err.message}): close rekordbox, Serato and the like`);
    }
    return new HidPort(device);
  }

  async read(timeout) {
    if (!this.reports.length) {
      await new Promise((resolve) => {
        const timer = setTimeout(resolve, Math.max(1, timeout * 1000));
        this.waiting = () => {
          clearTimeout(timer);
          resolve();
        };
      });
      this.waiting = null;
    }
    return this.reports.shift() ?? new Uint8Array(0);
  }

  async write(report) {
    try {
      // the player's reports have no number, which is 0
      await this.device.sendReport(0, report);
    } catch {
      throw new ShellError('the player does not take reports any more');
    }
  }

  async close() {
    this.device.removeEventListener('inputreport', this.take);
    await this.device.close().catch(() => {});
  }
}

// The shell on a port. `ram` is the range of the MAIN image in RAM and
// `readable` the RAM it may look at, both [low, high] physical.
export class Shell {
  constructor(port, ram, readable) {
    this.port = port;
    this.ram = ram;
    this.readable = readable;
    this.windows = [];
  }

  // Open lo..hi for writing: part of the MAIN image, or refused.
  allow(lo, hi) {
    [lo, hi] = [physical(lo), physical(hi)];
    if (!(this.ram[0] <= lo && lo < hi && hi <= this.ram[1])) {
      throw new Refused(`${hex(lo)}-${hex(hi)} is outside MAIN in RAM (${hex(this.ram[0])}-${hex(this.ram[1])})`);
    }
    this.windows.push([lo, hi]);
  }

  async open() {
    const text = await this.ask('$CDJ', (t) => t.includes('Welcome') || t.includes('E04'), false);
    // with E04 it was open already and took the greeting for a command
    return text.includes('E04') ? '' : text;
  }

  async version() {
    const text = await this.ask('?V', (t) => /\d\.\d\d\s/.test(t));
    return /\d+\.\d\d/.exec(text)[0];
  }

  // `count` words from `addr`.
  async read(addr, count) {
    const words = [];
    while (words.length < count) {
      const n = Math.min(count - words.length, 16);
      const at = (addr + 4 * words.length) >>> 0;
      const lo = physical(at);
      if (!(this.readable[0] <= lo && lo + 4 * n <= this.readable[1])) throw new Refused(`${hex(at)} is outside RAM`);
      const found = (t) => t.match(/\b[0-9a-f]{8}\b/g) ?? [];
      const text = await this.ask(`${at.toString(16)},${(n - 1).toString(16)}LR`, (t) => found(t).length >= n && t.endsWith('\n'));
      words.push(...found(text).slice(0, n).map((w) => parseInt(w, 16)));
    }
    return words;
  }

  // Store one word. The address must be in a range allow() opened.
  async write(addr, word) {
    const at = physical(addr);
    if (!this.windows.some(([lo, hi]) => lo <= at && at + 4 <= hi)) {
      throw new Refused(`${hex(addr)} is not a place this program was given to write`);
    }
    await this.ask(`${(addr >>> 0).toString(16)},${(word >>> 0).toString(16)}LW`, answered);
  }

  // The command that only answers, whose handler livemem.js borrows.
  async harmless() {
    await this.ask(`0,0${HARMLESS}`, answered);
  }

  // Send one line and return the text up to where done(text) holds.
  async ask(line, done, errors = true) {
    if (!LINES.test(line)) throw new Refused(`'${line}' is not a command this program sends`);
    while ((await this.port.read(0.001)).length);
    const report = new Uint8Array(REPORT);
    report.set(new TextEncoder().encode(`${line}\r`));
    await this.port.write(report);
    let text = '';
    const until = now() + this.port.patience;
    while (!done(text)) {
      const left = until - now();
      if (left <= 0) throw new ShellError(`no answer to ${line}${text ? ` (only ${JSON.stringify(text)})` : ''}`);
      const got = await this.port.read(left);
      text += String.fromCharCode(...got.filter((byte) => byte));
      const failed = /\bE\d\d\b/.exec(text);
      if (failed && errors) throw new ShellError(`the player answers ${failed[0]} to ${line}`);
    }
    return text;
  }

  close() {
    return this.port.close();
  }
}
