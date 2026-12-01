// SPDX-License-Identifier: AGPL-3.0-only
// ERI Board web renderer (SPEC §778): the menu equivalent of a drag, optimistic move, delta polling and the
// read-only board, with a fake host and a fake fetch (no browser). The pure rules are in kanban.test.mjs.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const calls = [];
let boardAnswer;
globalThis.document = { hidden: false, documentElement: {}, addEventListener() {}, createElement: () => ({}), getElementById: () => null };
globalThis.localStorage = { getItem: () => null, setItem() {} };
Object.defineProperty(globalThis, 'navigator', { value: { language: 'en' }, configurable: true });
globalThis.fetch = async (url, opts = {}) => {
  const u = String(url);
  if (u.includes('/locales/')) return { ok: true, status: 200, json: async () => JSON.parse(readFileSync(new URL('../locales/en.json', import.meta.url), 'utf8')), headers: new Headers() };
  calls.push({ url: u, method: opts.method || 'GET', body: opts.body ? JSON.parse(opts.body) : null });
  if (u.endsWith('/move')) return { ok: true, status: 200, json: async () => ({ rank: 'V', rewrites: {} }), headers: new Headers() };
  return { ok: true, status: 200, json: async () => boardAnswer, headers: new Headers() };
};

const { mountBoard } = await import('../js/kanban/ui.js');

const card = (id, column, extra = {}) => ({ id, ref: id.toUpperCase(), title: `Scheda ${id}`, body: '', column, rank: null, priority: 'none',
  labels: [], due: null, assignee: null, executor: null, blocked_by: [], children: { done: 0, total: 0 }, links: [], version: 1,
  updated: '2026-11-30T10:00:00+00:00', has_prompt: false, ...extra });
const board = (cards, can = {}) => ({ id: 'pr_1', scope: 'project', rev: '2026-11-30T10:00:00+00:00', delta: false, removed: [],
  project: { id: 'pr_1' }, progress: { done: 1, total: 4 },
  columns: [{ key: 'todo', label: 'To do', category: 'unstarted', archived: false }, { key: 'doing', label: 'In progress', category: 'started', archived: false },
    { key: 'cancelled', label: 'Cancelled', category: 'cancelled', archived: true }],
  can: { edit: true, move: true, create: true, close: true, assign: true, run: true, ...can }, cards });
const host = () => ({ innerHTML: '', isConnected: true, querySelector: () => null, querySelectorAll: () => [] });
const sel = (props) => ({ closest: s => (props.match && s.includes(props.match) ? props : null), matches: () => false, ...props });

test('renders columns, progress, blockers and the agent chip; moves nothing by itself', async () => {
  boardAnswer = board([card('a', 'todo', { blocked_by: [{ ref: 'B-1', open: true }], executor: { kind: 'eri', label: 'ERI', state: 'assigned' }, priority: 'high' }), card('b', 'doing')]);
  const h = host();
  assert.equal(await mountBoard(h, { sid: 'ws_1', pid: 'pr_1' }), true);
  assert.match(h.innerHTML, /Scheda a/); assert.match(h.innerHTML, /⛔ B-1/); assert.match(h.innerHTML, /kb-chip--eri/);
  assert.match(h.innerHTML, /1\/4/); assert.match(h.innerHTML, /Cancelled|Archived/);
  assert.equal(calls.filter(c => c.method === 'POST').length, 0, 'opening a board never writes');
});

test('«Move to…» is a move: status + version in one call, never an agent start', async () => {
  calls.length = 0;
  boardAnswer = board([card('a', 'todo', { version: 3 }), card('b', 'doing')]);
  const h = host();
  await mountBoard(h, { sid: 'ws_1', pid: 'pr_1' });
  await h.onchange({ target: sel({ match: 'data-kb-move', dataset: { kbMove: 'a' }, value: 'doing' }) });
  const mv = calls.find(c => c.url.endsWith('/tickets/a/move'));
  assert.deepEqual(mv.body, { status: 'doing', version: 3 });
  assert.ok(!calls.some(c => /\/eri/.test(c.url)), 'no agent route is ever called by a move');
});

test('a read-only board has no menu, no drag handle, no quick add', async () => {
  boardAnswer = board([card('a', 'todo')], { move: false, create: false, edit: false });
  const h = host();
  await mountBoard(h, { sid: 'ws_1', pid: 'pr_1' });
  assert.doesNotMatch(h.innerHTML, /kb-move/); assert.doesNotMatch(h.innerHTML, /draggable/); assert.doesNotMatch(h.innerHTML, /kb-add/);
});

test('a server without the board (503) lets the caller show its own view', async () => {
  const real = globalThis.fetch;
  globalThis.fetch = async (u, o) => (String(u).includes('/locales/') ? real(u, o)
    : { ok: false, status: 503, json: async () => ({ detail: 'x' }), headers: new Headers({ 'X-Error-Code': 'board.unavailable' }) });
  const h = host();
  assert.equal(await mountBoard(h, { sid: 'ws_1', pid: 'pr_1' }), false);
  globalThis.fetch = real;
});
