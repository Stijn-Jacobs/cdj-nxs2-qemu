// SPDX-License-Identifier: GPL-2.0-or-later
// The patch page: pick a player and its official update file, choose mods,
// and either download the patched update once every check has passed or put
// the mods into the memory of the running player over USB. The work
// on the file is done in a worker (work.js); nothing is sent anywhere.

import { HidPort, ShellError } from '../deckshell.js';
import { LiveError, Player } from '../livemem.js';
import { loadMods } from '../mods.js';

const $ = (sel, root = document) => root.querySelector(sel);
const el = (tag, props = {}, ...children) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
};
const mb = (bytes) => `${(bytes / 1048576).toFixed(1)} MB`;
const list = (words) => (words.length < 2 ? words.join('') : `${words.slice(0, -1).join(', ')} and ${words[words.length - 1]}`);

// The checks the visitor is shown, each with the validator's lines it stands
// for; a line belongs to the first group that claims it, the rest to the last.
const CHECKS = [
  ['writes', 'No mod writes where the player starts up or updates itself', /^(main|gui|dsp): /],
  ['boot', 'Boot loader and updater are untouched', /boot loader|boot, recovery|packed (application|MAIN) ends|in front of|bytes below/],
  ['sums', 'Lengths and checksums are right', /CRC-16|sum |SHA-256|checksum/],
  ['file', 'The patched file reads back as an update', /./],
];

// The same for an update that is encrypted as a whole.
const SEALED_CHECKS = [
  ['writes', 'Only the code the mods name was changed', /^(player|mixer): /],
  ['boot', 'Boot loader, kernel and every other file are untouched', /every other file/],
  ['sums', 'The changed part fits what the player reads', /the player reads|larger than the maker's/],
  ['file', 'The patched file reads back as an update', /./],
];
const checksOf = () => (player.linux ? SEALED_CHECKS : CHECKS);

let mods = null;
let player = null;
// A file that was read and still needs its key, or the look into it: {file, found, moved}.
let waiting = null;
// The file as given: {name, size, version, official, versions, rows: {id: {fit, why}}}.
let opened = null;
let chosen = new Set();
// 'update': into an update file; 'memory': into the running player over USB.
let way = 'update';
let outcome = null;
let busy = false;
let reading = false;
let turn = 0;

// -- the work, in a worker where the browser has module workers ------------------------

const work = (() => {
  const waiting = new Map();
  let sent = 0;
  let worker = null;
  let inline = null;

  const direct = async (op, args) => {
    inline ??= import('./work.js');
    const { FileProblem, run } = await inline;
    try {
      return await run(op, args);
    } catch (err) {
      throw Object.assign(new Error(err.message), { expected: err instanceof FileProblem, detail: err.detail });
    }
  };

  // Without a worker the same code runs here, and the page waits for it.
  const fallBack = () => {
    worker = null;
    const pending = [...waiting.values()];
    waiting.clear();
    pending.reduce((before, { op, args, resolve, reject }) => before.then(() => direct(op, args).then(resolve, reject)),
      Promise.resolve());
  };

  try {
    worker = new Worker(new URL('./worker.js', import.meta.url), { type: 'module' });
    worker.onmessage = ({ data: { id, result, error } }) => {
      const call = waiting.get(id);
      waiting.delete(id);
      if (error) call.reject(Object.assign(new Error(error.message), { expected: error.expected, detail: error.detail }));
      else call.resolve(result);
    };
    worker.onerror = fallBack;
  } catch {
    worker = null;
  }

  return (op, args = {}) => {
    if (!worker) return direct(op, args);
    return new Promise((resolve, reject) => {
      waiting.set(++sent, { op, args, resolve, reject });
      worker.postMessage({ id: sent, op, args });
    });
  };
})();

// -- small parts ---------------------------------------------------------------------------

const icon = (name) => {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', 'state');
  svg.setAttribute('aria-hidden', 'true');
  svg.append(document.createElementNS('http://www.w3.org/2000/svg', 'use'));
  svg.firstChild.setAttribute('href', `#${name}`);
  return svg;
};

// What a step came to, beside its heading: 'done', 'failed' or neither.
function result(step, text = '', state = '') {
  const node = $(`#${step} h2 .result`);
  node.textContent = text;
  node.dataset.state = state;
}

// What the code found, in its own words, for who wants to know.
const detailed = (text) => el('details', { className: 'more' }, el('summary', { textContent: 'Details' }), el('p', { textContent: text }));

// A problem in plain words, with what the code found under Details.
function showError(node, message, detail = null) {
  node.replaceChildren(message ?? '', ...(detail ? [detailed(detail)] : []));
  node.hidden = !message;
}

// What to do about a mod or a set of mods that this file does not take.
const wayOut = () => (opened?.official ? 'Leave it out, or try the mods one at a time.'
  : 'This file has been changed before. Start from the official update file.');

// -- the player and the way ------------------------------------------------------------------

// The players a visitor can put a mod into.
const patchable = () => Object.values(mods.players).filter((p) => p.mods.some(offeredRow));

// The site's build puts the players into the page itself, so that they are there
// with the first paint; a page without them makes them here.
function renderPlayers() {
  const inputs = () => [...document.querySelectorAll('input[name="player"]')];
  if (inputs().map((input) => input.value).join() !== patchable().map((p) => p.model).join()) {
    $('.player-list').replaceChildren(...patchable().map((p) => el('label', { className: 'player' },
      el('input', { type: 'radio', name: 'player', value: p.model }),
      ...(p.face ? [el('img', { src: `faces/${p.model}.webp`, alt: '', draggable: false })] : []),
      el('span', { className: 'player-name', textContent: p.title }),
      el('span', { className: 'player-fw', textContent: `firmware ${p.version}` }))));
  }
  for (const input of inputs()) input.addEventListener('change', () => choosePlayer(input.value));
  $('#elsewhere').textContent = ['No other player has mods yet.',
    ...mods.elsewhere.map(({ why, titles }) => why.replace('%s', list(titles)))].join(' ');
}

// The rows that can go into the memory of the running player.
const memoryRows = () => (player.live ? offered().filter((row) => row.memory) : []);

function choosePlayer(model, { keepFile = false } = {}) {
  player = mods.players[model];
  for (const input of document.querySelectorAll('input[name="player"]')) input.checked = input.value === model;
  if (!keepFile) forgetFile();
  forgetOutcome();
  chosen = new Set();
  shown = offered()[0]?.id ?? null;
  // what an option changes is read before it goes in
  openRows = new Set(offered().filter((row) => drawsScreen(row) || row.partOf).map((row) => row.id));
  if (!memoryRows().length) way = 'update';
  $('#file-name').textContent = player.update.file;
  render();
}

function chooseWay(to) {
  way = to;
  shown = listed()[0]?.id ?? null;
  forgetOutcome();
  keepChoosable();
  render();
}

function renderWay() {
  const can = memoryRows();
  const card = $('#way-memory');
  card.dataset.open = can.length ? 'yes' : 'no';
  $('input', card).disabled = !can.length || busy;
  $('#way-update input').disabled = busy;
  for (const input of document.querySelectorAll('input[name="way"]')) input.checked = input.value === way;
  $('.way-note', card).textContent = !can.length
    ? `Not on the ${player.title}: none of its mods can go in while it runs.`
    : `${list(can.map((row) => row.name))}, on firmware ${player.version}.`
      + (HidPort.available() ? ' From Chrome or Edge on a computer.' : ' Not from this browser.');
}

function forgetFile() {
  // what is being read is not wanted any more
  if (reading) turn += 1;
  reading = false;
  opened = null;
  waiting = null;
  $('#upd').value = '';
  $('#key-file').value = '';
  $('#accept-back').checked = false;
  showError($('#key-error'), null);
  showError($('#file-error'), null);
  showError($('#back-error'), null);
}

// -- the file -------------------------------------------------------------------------------

const bytesOf = (file) => file.arrayBuffer().catch(() => {
  throw Object.assign(new Error('The browser could not read the file. Choose it again.'), { expected: true });
});

// Runs `step` as the page's one piece of reading; what goes wrong is shown at `where`.
async function read(where, step) {
  const mine = ++turn;
  forgetOutcome();
  reading = true;
  render();
  try {
    await step(() => mine === turn);
  } catch (err) {
    if (mine !== turn) return;
    if (err.expected) showError($(where), err.message, err.detail);
    else showError($(where), 'The page could not read this file, through a fault of its own.', err.message);
  }
  if (mine !== turn) return;
  reading = false;
  render();
}

async function lookInto(current) {
  const { file, found, moved } = waiting;
  const seen = await work('look', { model: found.model }).catch((err) => {
    // a key that failed was dropped, so another can be given
    found.needsKey = Boolean(mods.players[found.model].linux);
    throw err;
  });
  if (!current()) return;
  opened = {
    name: file.name, size: file.size, version: found.version, moved, ...seen,
    rows: Object.fromEntries(seen.rows.map((row) => [row.id, row])),
  };
  waiting = null;
  keepChoosable();
}

async function takeKey(file) {
  if (!file || busy || !waiting) return;
  showError($('#key-error'), null);
  await read('#key-error', async (current) => {
    const bytes = await bytesOf(file);
    if (!current()) return;
    await work('key', { model: waiting.found.model, bytes });
    if (current()) await lookInto(current);
  });
  $('#key-file').value = '';
}

async function takeFile(file) {
  if (!file || busy) return;
  forgetFile();
  await read('#file-error', async (current) => {
    const bytes = await bytesOf(file);
    const found = await work('open', { bytes });
    if (!current()) return;
    if (!patchable().some((p) => p.model === found.model)) {
      throw Object.assign(new Error(`This is the ${found.title} ${found.role} update, version ${found.version}. `
        + `There are no mods for that player here; the page has them for the ${list(patchable().map((p) => p.title))}.`),
      { expected: true });
    }
    const moved = player && player.model !== found.model;
    if (!player || moved) choosePlayer(found.model, { keepFile: true });
    waiting = { file, found, moved };
    if (!found.needsKey) await lookInto(current);
  });
}

// What the parts of an update are called here.
const PARTS = { main: 'main', gui: 'display', player: 'firmware' };
const fitOf = (id) => opened?.rows[id]?.fit ?? 'fits';
// Only what a visitor can put into a player: no row the checks cannot show
// safe, and none that says why it does not go into an update yet: those are
// listed last, with that reason. The mods that change the screen come
// first, then those with a picture.
const offeredRow = (row) => !row.open.length && !row.withheld;
const notYet = () => player.mods.filter((row) => row.withheld && row.listed);
const rank = (row) => (row.patches.gui ? 0 : row.picture ? 1 : 2);
const offered = () => player.mods.filter(offeredRow).sort((a, b) => rank(a) - rank(b));
// As listed: what this way can take first.
// An option of a mod is behind it.
const listed = () => {
  const rows = offered().sort((a, b) => byThisWay(b.id) - byThisWay(a.id));
  const options = rows.filter((row) => rows.some((whole) => whole.id === row.partOf));
  return rows.filter((row) => !options.includes(row)).flatMap((row) => [row, ...options.filter((part) => part.partOf === row.id)]);
};
const byThisWay = (id) => way === 'update' || memoryRows().some((row) => row.id === id);
// In memory a mod goes in whole or not at all, so one that is partly in the file does not.
const canChoose = (id) => offered().some((row) => row.id === id) && byThisWay(id) && !lacks(id)
  && (way === 'update' ? ['fits', 'partial'] : ['fits']).includes(fitOf(id));
// The mod this one is of no use without or an option of, while that is neither chosen nor in the file.
function lacks(id) {
  const row = player.mods.find((mod) => mod.id === id);
  const needs = row?.needs ?? row?.partOf;
  if (!needs || chosen.has(needs) || fitOf(needs) === 'present') return null;
  return player.mods.find((row) => row.id === needs)?.name ?? needs;
}
// Leaving a mod out leaves out what needs it.
const keepChoosable = () => {
  chosen = new Set([...chosen].filter(canChoose));
  chosen = new Set([...chosen].filter(canChoose));
};
const rightVersion = () => opened && player.version === opened.version;

function renderFile() {
  const facts = $('#file-facts');
  const note = $('#file-note');
  const page = player.update.page;
  facts.hidden = !opened;
  note.hidden = true;
  $('.drop').classList.toggle('given', Boolean(opened || waiting));
  $('#key').hidden = !waiting?.found.needsKey;
  $('#key-how').textContent = `The update of the ${player.title} is encrypted, so the page needs the key of your own player, `
    + 'the file setup takes too. It is read in this tab and goes nowhere. There is no key on this site.';
  $('#file-how').replaceChildren(
    way === 'update' ? `The official ${player.title} update, version ${player.version}, unpacked from the zip on `
      : `The update the player runs now, version ${player.version}, unpacked from the zip on `,
    page ? el('a', { href: page, target: '_blank', rel: 'noopener noreferrer', textContent: "the maker's download page" })
      : "the maker's support site",
    way === 'update' ? '. Keep a copy of it: the way back is made from it.' : '. The page reads from it what to change in the memory.',
  );
  if (!opened) {
    result('file', reading ? 'Reading' : waiting ? 'needs the key' : '');
    return;
  }
  const versions = Object.entries(opened.versions).map(([target, version]) => `${PARTS[target]} ${version}`);
  facts.replaceChildren(el('b', { textContent: opened.name }),
    el('span', { textContent: `, ${mb(opened.size)}. ${player.title}, ${versions.join(', ')}. ` }),
    opened.official ? "The maker's own file, byte for byte."
      : 'Not the file the maker published: it was changed, or is a version this page does not know. What is in it is kept.');
  const notes = [];
  if (opened.moved) notes.push(`This is a ${player.title} update, so the player above was changed to it.`);
  if (!rightVersion()) {
    notes.push(`The mods are made for version ${player.version} and this file is version ${opened.version}: none of them `
      + `fits. Update the player to ${player.version} first, then come back with that update.`);
  } else if (!opened.official && way === 'update') {
    notes.push('The checks compare the patched file with this one, so they cannot vouch for what was changed in it before.');
  }
  note.textContent = notes.join(' ');
  note.hidden = !notes.length;
  note.classList.toggle('bad', !rightVersion());
  result('file', `version ${opened.version}`, rightVersion() ? 'done' : 'failed');
}

// -- the mods -----------------------------------------------------------------------------

// A mod that changes what the display draws is its picture.
const drawsScreen = (row) => Boolean(row.patches.gui);

// The picture of the mod's own page.
function shot(row) {
  if (!row.picture) return null;
  const { light, dark, alt, width, height } = row.picture;
  return el('picture', {},
    el('source', { media: '(prefers-color-scheme: dark)', srcset: pictures.get(dark) ?? `img/${dark}` }),
    el('img', { className: 'shot', src: pictures.get(light) ?? `img/${light}`, alt, ...(width && { width, height }) }));
}

// What a mod looks like and does: beside the list on a wide screen, under
// its row on a narrow one.
function about(row) {
  if (row.withheld) {
    return el('div', { className: 'about' }, el('h3', { textContent: row.name }), el('p', { textContent: row.guide }),
      el('p', { textContent: `Not in an update yet. ${row.withheld}` }));
  }
  const unseen = drawsScreen(row) ? 'There is no picture of this mod for this player.' : 'Nothing of this mod shows on the screen.';
  const parts = [shot(row) ?? el('p', { className: 'unseen', textContent: unseen }),
    el('h3', { textContent: row.name }), el('p', { textContent: row.guide })];
  if (fitOf(row.id) === 'unfit') parts.push(el('p', { textContent: `Why it does not fit this file: ${opened.rows[row.id].why}.` }));
  return el('div', { className: 'about' }, ...parts);
}

function show(id) {
  if (shown === id) return;
  shown = id;
  for (const item of document.querySelectorAll('.mod-row')) item.classList.toggle('shown', item.dataset.id === id);
  renderPane();
}

function renderPane() {
  const row = [...offered(), ...notYet()].find((r) => r.id === shown);
  $('#pane').replaceChildren(...(row ? [about(row)] : []));
}

function modRow(row) {
  const fit = fitOf(row.id);
  const input = el('input', {
    type: 'checkbox', value: row.id, checked: chosen.has(row.id) || (fit === 'present' && way === 'update'),
    disabled: !canChoose(row.id) || busy,
  });
  input.addEventListener('change', () => {
    if (input.checked) {
      chosen.add(row.id);
      // its options with it, as setup and patch_update.py have them
      for (const part of offered()) if (part.partOf === row.id && part.default && canChoose(part.id)) chosen.add(part.id);
    }
    else {
      chosen.delete(row.id);
      keepChoosable();
    }
    shown = row.id;
    forgetOutcome();
    render();
  });
  const state = row.withheld ? 'not yet' : byThisWay(row.id) && { present: 'in the file', unfit: 'does not fit' }[fit];
  const name = el('span', { className: 'mod-name', textContent: row.name });
  if (state) name.append(el('span', { className: 'mod-state', textContent: state }));
  const item = el('li', { className: 'mod-row' },
    el('label', { className: 'mod' }, input, name, el('span', { className: 'mod-what', textContent: row.blurb })));
  item.dataset.id = row.id;
  item.dataset.fit = row.withheld ? 'unfit' : byThisWay(row.id) ? fit : 'fits';
  item.classList.toggle('shown', row.id === shown);
  item.classList.toggle('open', openRows.has(row.id));
  const why = row.withheld || byThisWay(row.id) && {
    present: way === 'update' ? 'Already in this file. It is not written a second time.'
      : 'This file already has it, so the player that runs it has too.',
    partial: way === 'update' ? 'Part of it is in this file already; the rest is added.' : null,
    unfit: `This mod cannot be added to this file. ${wayOut()}`,
  }[fit] || lacks(row.id) && `Works only together with ${lacks(row.id)}: choose that one first.`;
  if (why) item.append(el('p', { className: 'mod-why', textContent: why }));
  const more = el('button', { type: 'button', className: 'mod-toggle', textContent: openRows.has(row.id) ? 'Less' : 'More' });
  more.setAttribute('aria-expanded', openRows.has(row.id));
  more.addEventListener('click', () => {
    if (!openRows.delete(row.id)) openRows.add(row.id);
    renderMods();
  });
  item.append(more, el('div', { className: 'mod-more' }, about(row)));
  item.addEventListener('mouseenter', () => show(row.id));
  item.addEventListener('focusin', () => show(row.id));
  return item;
}

let shown = null;
let openRows = new Set();
// The mods' pictures, held by the page once fetched so that they still show
// when the connection has gone.
const pictures = new Map();

async function keepPictures() {
  const names = new Set(Object.values(mods.players).flatMap((p) => p.mods.filter((row) => offeredRow(row) && row.picture)
    .flatMap((row) => [row.picture.light, row.picture.dark])));
  for (const name of names) {
    const res = await fetch(`img/${name}`).catch(() => null);
    if (res?.ok) pictures.set(name, URL.createObjectURL(await res.blob()));
  }
}

function renderMods() {
  const held = document.activeElement?.closest?.('.mod-row')?.dataset.id;
  const wasToggle = document.activeElement?.classList.contains('mod-toggle');
  const rows = listed();
  const others = rows.findIndex((row) => !byThisWay(row.id));
  const items = rows.map(modRow);
  items.push(...notYet().map(modRow));
  if (others >= 0) items.splice(others, 0, el('li', { className: 'mod-group', textContent: 'Only with an update file' }));
  $('#mod-list').replaceChildren(...items);
  if (held) $(`.mod-row[data-id="${held}"] ${wasToggle ? '.mod-toggle' : 'input'}`)?.focus();
  renderPane();
  result('mods', chosen.size ? `${chosen.size} chosen` : '');
}

// The version on the patched file, for a player whose updater skips a file
// with the version it runs already.
const newLabel = () => (player.update.container ? (Number(player.version) + 0.01).toFixed(2) : null);
const chosenIds = () => offered().map((row) => row.id).filter((id) => chosen.has(id));

// -- patch, check, download ---------------------------------------------------------------

function forgetOutcome() {
  if (outcome?.url) URL.revokeObjectURL(outcome.url);
  outcome = null;
  log = [];
  $('#accept').checked = false;
}

async function patch() {
  if (busy || !opened || !chosen.size) return;
  const mine = ++turn;
  const ids = chosenIds();
  forgetOutcome();
  busy = true;
  render();
  try {
    const made = await work('patch', { model: player.model, ids, version: newLabel() });
    if (mine !== turn) return;
    outcome = { ...made, ids };
    // A write that could not be proven harmless is no pass here, though nothing failed.
    const safe = !made.lines.some(([state]) => state === 'OPEN');
    if (made.output && safe && !leftOut(outcome).length) {
      outcome.url = URL.createObjectURL(new Blob([made.output], { type: 'application/octet-stream' }));
      outcome.size = made.output.byteLength;
    }
    outcome.output = null;
  } catch (err) {
    if (mine !== turn) return;
    outcome = { error: err.expected ? `These mods cannot be put into this file together, so nothing was made. ${wayOut()}`
      : 'Nothing was made. The page stopped on a fault of its own.', detail: err.detail ?? err.message };
  }
  busy = false;
  render();
  $(outcome.error ? '#patch-error' : '#outcome').focus();
}

// [row, state, reasons] for every chosen row: 'written', 'present' or 'left'.
function rowStates(made) {
  return player.mods.filter((row) => made.ids.includes(row.id)).map((row) => {
    const states = Object.values(row.patches).flat().map((name) => made.report[name] ?? ['skipped', 'not reached']);
    const left = states.filter(([state]) => state === 'skipped');
    const state = left.length ? 'left' : states.every(([how]) => how === 'present') ? 'present' : 'written';
    return [row, state, left.map(([, why]) => why)];
  });
}

const leftOut = (made) => rowStates(made).filter(([, state]) => state === 'left');

function checkGroups(lines) {
  const checks = checksOf();
  const groups = checks.map(([id, text]) => ({ id, text, states: [] }));
  for (const [state, text] of lines) {
    groups[checks.findIndex(([, , claims]) => claims.test(text))].states.push(state);
  }
  return groups.map(({ id, text, states }) => ({
    id, text,
    state: states.includes('FAIL') ? 'fail' : states.includes('OPEN') ? 'open' : states.includes('PASS') ? 'pass' : 'none',
  }));
}

const CHECK_WORDS = { pass: 'Passed', fail: 'Failed', open: 'Not shown', none: 'Nothing to check' };
const WRITTEN_WORDS = { written: 'in the patched update', present: 'was in the file already', left: 'left out' };

function renderUpdateWay() {
  const ready = Boolean(chosen.size);
  $('#patch').disabled = !ready || busy;
  $('#patch').hidden = Boolean(outcome && !outcome.error);
  $('#working').hidden = !busy;
  $('#working').textContent = busy ? 'Patching, packing and checking the update in this tab. A large update takes a little while.' : '';
  $('#idle').hidden = busy || Boolean(outcome);
  $('#idle').textContent = !chosen.size ? 'Choose at least one mod. A download is offered only when every check has passed.'
    : 'A download is offered only when every check has passed.';
  showError($('#patch-error'), outcome?.error, outcome?.detail);
  $('#outcome').hidden = !outcome || Boolean(outcome.error);
  $('#recovery').hidden = !player.linux;
  $('#recovery').textContent = player.linux?.recovery ?? '';
  $('#handover').hidden = true;
  if (!outcome || outcome.error) return;

  const groups = checkGroups(outcome.lines);
  const failed = groups.some((group) => group.state === 'fail' || group.state === 'open') || outcome.unsafe.length > 0;
  const problems = outcome.lines.filter(([state]) => state === 'FAIL' || state === 'OPEN').map(([, text]) => text);
  const left = leftOut(outcome);
  const same = outcome.lines.some(([, text]) => text === 'the output is the stock file byte for byte');
  const pass = !failed && !left.length;
  $('#verdict span').textContent = failed ? 'The patched file did not pass every safety check, so there is no download. '
    + 'Your own file is fine. Try other mods, or fewer.'
    : left.length ? `${list(left.map(([row]) => row.name))} cannot be added to this file, so there is no download. ${wayOut()}`
      : same ? 'Every mod you chose is in this file already. There is nothing to add.'
        : 'Every check passed.';
  $('#verdict').dataset.state = pass ? 'pass' : 'fail';
  $('#verdict use').setAttribute('href', pass ? '#i-done' : '#i-stop');
  const why = [...problems, ...left.flatMap(([row, , reasons]) => reasons.map((reason) => `${row.name}: ${reason}`))];
  $('#problems').replaceChildren(...(why.length ? [detailed(why.join('. '))] : []));
  $('#problems').hidden = !why.length;
  $('#written').hidden = failed;
  $('#written').replaceChildren(...rowStates(outcome).map(([row, state]) => {
    const item = el('li', {}, el('b', { textContent: row.name }), el('span', { textContent: WRITTEN_WORDS[state] }));
    item.dataset.state = state;
    return item;
  }));
  $('#checks').replaceChildren(...groups.map((group) => {
    const item = el('li', {}, el('span', { textContent: group.text }),
      el('span', { className: 'check-word', textContent: CHECK_WORDS[group.state] }));
    item.dataset.state = group.state;
    return item;
  }));
  $('#report-lines').replaceChildren(...outcome.lines.map(([state, text]) => {
    const item = el('li', {}, el('b', { textContent: state }), el('span', { textContent: text }));
    item.dataset.state = state;
    return item;
  }));
  // The recovery text stands under the risks already.
  $('#report-open').replaceChildren(...outcome.notChecked.filter((text) => text !== player.linux?.recovery)
    .map((text) => el('li', { textContent: text })));

  $('#handover').hidden = !outcome.url || same;
  $('#save').hidden = false;
  $('#save-how').hidden = false;
  $('#memory-keys').hidden = true;
  $('#accept-text').textContent = 'I understand that this can leave my player unusable.';
  $('#save-name').textContent = player.update.file;
  $('#save-size').textContent = mb(outcome.size ?? 0);
  $('#save').disabled = !$('#accept').checked;
  $('#save-how').textContent = `It is saved under the name the player looks for, ${player.update.file}. Keep the official `
    + 'file somewhere else, so the two are not mixed up.'
    + (outcome.size > opened.size ? ` It is ${mb(outcome.size - opened.size)} larger than the maker's: the changed part did not `
      + 'fit where it was, and is at the end.' : '')
    + (newLabel() ? ` It says version ${newLabel()}, because the player skips a file with the version it runs already. That it `
      + 'takes this one has not been tried on a player.' : '');
}

// Saves under the name the player looks for.
function download(url, once = false) {
  const link = el('a', { href: url, download: player.update.file });
  document.body.append(link);
  link.click();
  link.remove();
  if (once) setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

function save() {
  if (outcome?.url && $('#accept').checked) download(outcome.url);
}

// -- the way back ------------------------------------------------------------------------

// The maker's own file with a newer label: what a player that runs a patched
// update takes. It is made from the maker's file as given, and no other.
function renderBack() {
  const shown = way === 'update' && Boolean(player.update.raise && opened && rightVersion());
  $('#back').hidden = !shown;
  if (!shown) return;
  $('#back-what').textContent = `A ${player.title} on ${player.version} skips the maker's own file over a patched one. `
    + (opened.official
      ? `This makes that file with a newer label and no other byte changed. Install it like any update; it is saved as `
        + `${player.update.file}, so keep it apart from the patched one.`
      : "To make the file that goes back over it, give the maker's own update above.");
  $('#accept-back').disabled = busy || !opened.official;
  $('#make-back').disabled = busy || !opened.official || !$('#accept-back').checked;
}

async function goBack() {
  if (busy || !opened?.official || !$('#accept-back').checked) return;
  const mine = turn;
  busy = true;
  showError($('#back-error'), null);
  render();
  try {
    const { output } = await work('back', { model: player.model });
    if (mine !== turn) return;
    if (output) download(URL.createObjectURL(new Blob([output], { type: 'application/octet-stream' })), true);
    else showError($('#back-error'), 'The file did not pass its checks, so there is nothing to download.');
  } catch (err) {
    if (mine !== turn) return;
    showError($('#back-error'), 'Nothing was made.', err.detail ?? err.message);
  }
  busy = false;
  render();
}

// -- into the memory of the running player ---------------------------------------------------

// What was done and said, a line each: [text, 'ok' | 'bad', what the code found].
let log = [];

const LOOKED = {
  stock: 'The code to change is as in the firmware file: the mod is not in.',
  installed: 'The mod is in the memory.',
  other: 'The code to change is neither the firmware file\'s nor this mod\'s. Nothing can be put in.',
};
const SAID = {
  'already in the player\'s memory': 'It was in the memory already. Nothing was written.',
  'in the player\'s memory until it is switched off': 'In the memory, until the player is switched off.',
  'not in the player\'s memory': 'It was not in the memory. Nothing was written.',
  'taken out of the player\'s memory': 'Taken out of the memory.',
};

// Why a run stopped, in plain words, by what the code says.
const STOPPED = [
  [/^no answer/, 'The player does not answer. Check that it is on, that the cable is in its rear USB-B port and that no DJ program is open.'],
  [/^no player was chosen/, 'No player was chosen. Connect its rear USB-B port to this computer and choose it in the list.'],
  [/in use by another program/, 'Another program holds the player. Close rekordbox, Serato and the like.'],
  [/^the player runs MAIN/, 'The player runs another firmware version than this file. Give the update the player runs.'],
  [/room for the mod is taken|code to change is not|neither the firmware/, 'Something else is in the player\'s memory where this mod goes. '
    + 'Switch the player off and on, then try again.'],
  [/keeps being inside/, 'The player was busy in the code to change, every time. Pause the deck and try again.'],
  [/can only go in by update|is made for MAIN|already in this firmware/, 'These mods cannot go into the memory with this file. Start from the official update file.'],
];

// One run on the player: 'check' only reads, 'install' and 'remove' write.
async function onPlayer(op) {
  if (busy || !chosen.size || !$('#accept').checked) return;
  busy = true;
  log = [];
  render();
  let port = null;
  try {
    // the browser asks which device only straight after the click
    port = await HidPort.open(...player.live.usb);
    const plan = await work('plan', { model: player.model, ids: chosenIds() });
    const one = new Player(port, plan, player.live.helper, (text) => log.push([SAID[text] ?? text, 'ok']));
    const state = await one[op]();
    if (op === 'check') {
      log.push([`The player runs firmware ${state.version}, as the file.`, 'ok'], [LOOKED[state.sites], state.sites === 'other' ? 'bad' : 'ok'],
        [state.room ? 'The room for the mod is empty.' : 'The room for the mod is in use.', 'ok'],
        [`${state.tasks} tasks run, all laid out as expected.`, 'ok']);
    }
  } catch (err) {
    const found = err.detail ?? err.message;
    const known = err instanceof LiveError || err instanceof ShellError || err.expected;
    const plain = known ? STOPPED.find(([pattern]) => pattern.test(found))?.[1] ?? 'It was stopped, and nothing more is sent.'
      : 'The page stopped on a fault of its own.';
    log.push([`${plain}${op === 'check' ? '' : ' If the player does not behave as before, switch it off and on.'}`, 'bad', found]);
  }
  await port?.close();
  busy = false;
  render();
  $('#log').focus();
}

function renderMemoryWay() {
  const can = HidPort.available();
  $('#no-hid').hidden = can;
  $('#command').textContent = `python modtools/install_mod.py --install memory --model ${player.model} `
    + `--firmware ${player.update.file} `
    + `${chosenIds().join(' ') || '<mod>'}`;
  $('#idle').hidden = Boolean(chosen.size) || busy;
  $('#idle').textContent = 'Choose at least one mod.';
  $('#log').hidden = !log.length && !busy;
  $('#log').replaceChildren(...(busy && !log.length ? [el('li', {}, 'Talking to the player. Leave the cable in.')]
    : log.map(([text, state, detail]) => {
      const item = el('li', {}, icon(state === 'bad' ? 'i-stop' : 'i-done'), el('span', {}, text, ...(detail ? [detailed(detail)] : [])));
      item.dataset.state = state;
      return item;
    })));
  $('#handover').hidden = !can || !chosen.size;
  $('#save').hidden = true;
  $('#save-how').hidden = true;
  $('#memory-keys').hidden = false;
  $('#accept-text').textContent = 'I understand that this has not been tried on a real player.';
  for (const key of ['#look', '#put', '#take']) $(key).disabled = busy || !$('#accept').checked;
}

// The task that writes the display's flash is part of the display program it replaces.
const DISPLAY_RISK = 'You chose a mod that changes the display\u2019s own program, which is a bigger risk than the others. '
  + 'That program also writes its own updates: if the update is cut off, or the changed program does not start, the '
  + 'display may stay dark and the maker\u2019s file may not bring it back. This was read in the firmware and not tried.';

// How the file goes in and what the player's own updater does with it, from the player's entry of mods.json.
function renderUpdaterNotes() {
  const risk = $('#risk-update');
  risk.querySelectorAll('[data-display]').forEach((item) => item.remove());
  if (offered().some((row) => chosen.has(row.id) && drawsScreen(row))) {
    const item = el('li', { textContent: DISPLAY_RISK });
    item.dataset.display = '';
    risk.lastElementChild.before(item);
  }
  $('#install').hidden = way !== 'update';
  $('#install-steps').replaceChildren(...player.update.install.map((text) => el('li', { textContent: text })));
  $('#updater-notes').replaceChildren(...player.update.notes.map((text) => el('li', { textContent: text })));
}

function renderOutcome() {
  const section = $('#download');
  section.hidden = !rightVersion();
  if (section.hidden) return;
  $('#download-h').textContent = way === 'update' ? 'Check and download' : 'Into the player';
  $('#update-way').hidden = way !== 'update';
  $('#memory-way').hidden = way !== 'memory';
  renderUpdaterNotes();
  $('#risk-update').hidden = way !== 'update';
  $('#risk-memory').hidden = way !== 'memory';
  if (player.live) $('#usb-vendor').textContent = player.live.usb[0].toString(16).padStart(4, '0');
  if (way === 'update') renderUpdateWay();
  else renderMemoryWay();
}

function render() {
  $('.bench').hidden = !player;
  $('#begin').hidden = Boolean(player);
  if (!player) return;
  renderWay();
  renderFile();
  renderMods();
  renderOutcome();
  renderBack();
  $('.drop').classList.toggle('busy', busy);
  $('#upd').disabled = busy;
  $('#key-file').disabled = busy;
}

// -- wiring ---------------------------------------------------------------------------------

// A file input in its drop zone.
function dropZone(input, take) {
  const drop = $(input).closest('.drop');
  $(input).addEventListener('change', (event) => take(event.target.files[0]));
  for (const type of ['dragenter', 'dragover']) {
    drop.addEventListener(type, (event) => {
      event.preventDefault();
      drop.classList.add('over');
    });
  }
  drop.addEventListener('dragleave', () => drop.classList.remove('over'));
  drop.addEventListener('drop', (event) => {
    event.preventDefault();
    drop.classList.remove('over');
    take(event.dataTransfer.files[0]);
  });
}

function wire() {
  dropZone('#upd', takeFile);
  dropZone('#key-file', takeKey);
  // A file dropped beside the zone must not replace the page.
  for (const type of ['dragover', 'drop']) window.addEventListener(type, (event) => event.preventDefault());
  for (const input of document.querySelectorAll('input[name="way"]')) input.addEventListener('change', () => chooseWay(input.value));
  $('#patch').addEventListener('click', patch);
  $('#accept').addEventListener('change', renderOutcome);
  $('#save').addEventListener('click', save);
  $('#accept-back').addEventListener('change', renderBack);
  $('#make-back').addEventListener('click', goBack);
  $('#look').addEventListener('click', () => onPlayer('check'));
  $('#put').addEventListener('click', () => onPlayer('install'));
  $('#take').addEventListener('click', () => onPlayer('remove'));
}

async function start() {
  try {
    mods = await loadMods('../mods.json');
    if (!mods) throw new Error('the list of mods did not load');
    renderPlayers();
    wire();
    // one that was chosen before the page had started
    const early = document.querySelector('input[name="player"]:checked');
    if (early) choosePlayer(early.value);
    else render();
    await work('init', { mods });
  } catch (err) {
    showError($('#broken'), 'The page did not start. Reload it; if that does not help, this browser is too old for it.', err.message);
    return;
  }
  keepPictures();
}

start();
