// SPDX-License-Identifier: AGPL-3.0-only
// Chat header actions (js/chat/head-actions.js): one list feeds the icon row
// and the «⋯» menu of narrow screens, so no action is lost on a phone.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { headActions } from '../js/chat/head-actions.js';

const here = dirname(fileURLToPath(import.meta.url));
const en = JSON.parse(readFileSync(join(here, '..', 'locales', 'en.json'), 'utf8'));
const it = JSON.parse(readFileSync(join(here, '..', 'locales', 'it.json'), 'utf8'));
const get = (obj, key) => key.split('.').reduce((o, k) => (o == null ? o : o[k]), obj);
const acts = l => l.map(x => x.act);

test('no conversation, no actions', () => {
  assert.deepEqual(headActions(null), []);
});

test('an ordinary conversation: every action, in the usual order', () => {
  const l = headActions({ id: 'c1' }, { folders: true, wm: { canManage: true, private: true } });
  assert.deepEqual(acts(l), ['pin', 'chat-files', 'link-folder', 'move', 'visibility', 'export', 'archive', 'delete']);
});

test('read-only and Code views drop the editing actions only', () => {
  for (const o of [{ c: { read_only: true }, opts: {} }, { c: {}, opts: { code: true } }]) {
    const l = acts(headActions(o.c, o.opts));
    assert.ok(!l.includes('link-folder') && !l.includes('move'));
    for (const a of ['pin', 'export', 'archive', 'delete']) assert.ok(l.includes(a), a);
  }
});

test('toggles report their state and swap their label', () => {
  const on = headActions({ pinned: true, archived: true });
  assert.equal(on.find(x => x.act === 'pin').pressed, true);
  assert.equal(on.find(x => x.act === 'pin').label, 'tab.chat.unpin');
  assert.equal(on.find(x => x.act === 'archive').label, 'tab.chat.unarchive');
  assert.equal(headActions({}, {}, k => `<${k}>`)[0].label, '<tab.chat.pin>');
  const off = headActions({});
  assert.equal(off.find(x => x.act === 'pin').pressed, false);
  assert.equal(off.find(x => x.act === 'export').pressed, undefined);
});

test('visibility only for a manageable space chat with a project', () => {
  assert.ok(!acts(headActions({}, { wm: { canManage: false } })).includes('visibility'));
  assert.ok(!acts(headActions({}, { wm: { canManage: true, needsProject: true } })).includes('visibility'));
});

test('every label, and the «⋯» button, is translated in both languages', () => {
  const all = [
    ...headActions({ pinned: true, archived: true }, { folders: true, wm: { canManage: true, private: true } }),
    ...headActions({}, { folders: true, wm: { canManage: true, private: false } }),
  ];
  const keys = new Set([...all.map(x => x.label), 'tab.chat.more_actions']);   // default t = identity
  for (const k of keys) {
    assert.equal(typeof get(en, k), 'string', `en ${k}`);
    assert.equal(typeof get(it, k), 'string', `it ${k}`);
  }
});

test('the phone stylesheet folds the icon row into «⋯»', () => {
  const css = readFileSync(join(here, '..', 'css', 'chat.css'), 'utf8');
  assert.match(css, /\.chat-head \{ flex-shrink: 0; \}/);
  assert.match(css, /\.chat-head-actions > \.chat-icon\[data-act\] \{ display: none; \}/);
});
