// SPDX-License-Identifier: MPL-2.0
// GET /v1/capabilities in the shell (SPEC §950): ONE `needs` rule hides the tabs, cards and rows of absent modules;
// an install that has everything (or whose server does not answer) shows today's shell, item for item.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as SM from '../js/shell-model.js';
import * as C from '../js/capabilities-model.js';
import * as P from '../js/tabs/settings-pages-model.js';

const ids = g => g.flatMap(x => x.items.map(i => i.id));
const ALL = Object.fromEntries(['assist', 'finance', 'health', 'crm', 'map', 'news', 'wiki', 'mail', 'crews', 'work', 'tasks', 'needs_you'].map(k => [k, true]));
const GATED = { finanza: 'finance', salute: 'health', crm: 'crm', mappa: 'map', news: 'news', wiki: 'wiki' };

test('unknown capabilities (older server, failed request): the shell is exactly today\'s', () => {
  assert.equal(SM.navGroups(false, null), SM.NAV);
  assert.equal(SM.navGroups(false), SM.NAV);
  assert.deepEqual(SM.sheetItems(false, null).map(x => x.id), SM.sheetItems(false).map(x => x.id));
});

test('all present: every static tab is listed, in the same order, plus the three optional ones', () => {
  const staticIds = ids(SM.NAV);
  const withAll = ids(SM.navGroups(false, ALL));
  assert.deepEqual(withAll.filter(i => !['serve-a-te', 'crews', 'posta'].includes(i)), staticIds);
  assert.deepEqual(withAll.slice(0, 3), ['oggi', 'serve-a-te', 'chat']);
  // work group: all five sections listed with a project space and the work module on
  assert.deepEqual(ids(SM.navGroups(true, ALL)).slice(0, 5), ['progetti', 'ticket', 'lavagna-agente', 'lavoro', 'altro']);
  // a server that does not mention a module hides nothing (an API older than the module)
  assert.deepEqual(ids(SM.navGroups(false, { assist: true })).filter(i => staticIds.includes(i)), staticIds);
});

test('an absent module hides its tab in the menu and the sheet, and nothing else', () => {
  for (const [tab, mod] of Object.entries(GATED)) {
    const m = { ...ALL, [mod]: false };
    assert.ok(!ids(SM.navGroups(false, m)).includes(tab), `${tab} hidden without ${mod}`);
    assert.ok(!SM.sheetItems(false, m).some(x => x.id === tab), `${tab} out of the sheet without ${mod}`);
    const rest = ids(SM.navGroups(false, m));
    assert.deepEqual(ids(SM.navGroups(false, ALL)).filter(i => i !== tab), rest);
  }
  const noWork = ids(SM.navGroups(true, { ...ALL, work: false }));
  assert.ok(!noWork.includes('progetti') && !noWork.includes('ticket'));
});

test('a group that loses all its items disappears (vita without finance and health)', () => {
  const g = SM.navGroups(false, { ...ALL, finance: false, health: false });
  assert.ok(!g.some(x => x.group === 'vita'));
});

test('the optional tabs need the module to be explicitly on', () => {
  assert.ok(!ids(SM.navGroups(false, { ...ALL, crews: false })).includes('crews'));
  assert.ok(!ids(SM.navGroups(false, { assist: true })).includes('crews'));
  assert.ok(ids(SM.navGroups(false, { mail: true })).includes('posta'));
});

test('settings cards that need the assistant are hidden without it, the others stay', () => {
  const me = { is_admin: true };
  const withAssist = P.visiblePages(me, false, ALL).flatMap(p => p.cards.map(c => c.id));
  const without = P.visiblePages(me, false, { ...ALL, assist: false }).flatMap(p => p.cards.map(c => c.id));
  assert.ok(withAssist.includes('setup') && withAssist.includes('roles'));
  assert.ok(!without.includes('setup') && !without.includes('roles'));
  for (const keep of ['appearance', 'connections', 'access', 'health', 'people']) assert.ok(without.includes(keep), keep);
  assert.deepEqual(P.visiblePages(me, false, null).flatMap(p => p.cards.map(c => c.id)), withAssist);
  // an old link to a hidden card still lands on a page the person can see
  assert.ok(P.locate('setup', '', me, false, { ...ALL, assist: false }).page);
});

test('normalize: shape check, booleans only, categories default', () => {
  assert.equal(C.normalize(null), null);
  assert.equal(C.normalize({}), null);
  const n = C.normalize({ modules: { finance: false, junk: 'yes', work: true }, categories: [] });
  assert.deepEqual(n.modules, { finance: false, work: true });
  assert.deepEqual(n.categories, C.DEFAULT_CATEGORIES);
  assert.deepEqual(C.categoryList(C.normalize({ modules: {}, categories: ['a', 'b'] })), ['a', 'b']);
  assert.deepEqual(C.categoryList(null), C.DEFAULT_CATEGORIES);
});

test('the memory form takes the categories from the capabilities, not from a literal list', () => {
  const src = readFileSync(new URL('../js/tabs/memorie.js', import.meta.url), 'utf8');
  assert.ok(!/'personal',\s*'finance',\s*'health',\s*'homelab'/.test(src));
  assert.match(src, /Caps\.categories\(\)/);
});

test('app.js feeds the menus from one map and no longer carries the three ad-hoc helpers', () => {
  const src = readFileSync(new URL('../js/app.js', import.meta.url), 'utf8');
  assert.match(src, /SM\.navGroups\(hw, shellModules\(\)\)/);
  const sm = readFileSync(new URL('../js/shell-model.js', import.meta.url), 'utf8');
  assert.ok(!/export function (withNeedsYou|withCrews|withPosta)/.test(sm));
});
