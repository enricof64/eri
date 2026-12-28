// SPDX-License-Identifier: MPL-2.0
// SPEC §998: Settings → Approvazioni di ERI Code. The model (tolerant of an empty answer, locks, the PUT bodies), the nginx entry
// and the strings in both languages. Invented data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import * as M from '../js/tabs/approvals-settings-model.js';

const flat = (o, p = '') => Object.entries(o).reduce((a, [k, v]) => (v && typeof v === 'object' ? Object.assign(a, flat(v, p + k + '.')) : (a[p + k] = v, a)), {});
const SERVER = {
  preset: 'quiet', modes: M.MODES, levels: M.LEVELS,
  categories: ['local', 'push_default', 'host_exec', 'host_own'],
  defaults: { classic: { local: 'ask', push_default: 'ask', host_exec: 'ask', host_own: 'allow' },
    semi_auto: { local: 'allow', push_default: 'ask', host_exec: 'ask', host_own: 'allow' },
    full_auto: { local: 'allow', push_default: 'ask', host_exec: 'allow', host_own: 'allow' } },
  effective: { classic: { local: 'ask', push_default: 'ask', host_exec: 'ask', host_own: 'allow' },
    semi_auto: { local: 'allow', push_default: 'ask', host_exec: 'ask', host_own: 'allow' },
    full_auto: { local: 'allow', push_default: 'ask', host_exec: 'ask', host_own: 'allow' } },
  overrides: { classic: { local: 'allow' } }, floor: { push_default: 'ask' }, floor_mode: {}, admin_only: ['host_exec'],
  never_ask_in_auto: ['host_own'], admin: false, full_auto_allowed: true,
  audit: [{ at: 1, by: 'web', changes: [{}, {}] }, { at: 2, by: 'robot', changes: [] }, null],
};

test('normalize: an empty or odd answer gives a usable empty view', () => {
  const v = M.normalize({});
  assert.equal(v.preset, 'quiet'); assert.deepEqual(v.categories, []); assert.equal(v.fullAutoAllowed, true); assert.deepEqual(v.audit, []);
  const w = M.normalize({ preset: 'wild', overrides: { classic: { local: 'yolo', x: 'deny' }, nomode: { a: 'allow' } }, audit: 'x' });
  assert.equal(w.preset, 'quiet'); assert.deepEqual(w.overrides, { classic: { x: 'deny' } });
});

test('normalize: the server view', () => {
  const v = M.normalize(SERVER);
  assert.deepEqual(v.categories, SERVER.categories);
  assert.deepEqual(v.audit.map(a => [a.at, a.by, a.n]), [[2, 'app', 0], [1, 'web', 2]]);        // newest first, an unknown client is «app»
  assert.equal(M.changedCount(v), 1);
});

test('cell: the floor, the administrator-only and the reads are locked, the rest is free', () => {
  const v = M.normalize(SERVER);
  const free = M.cell(v, 'classic', 'local');
  assert.equal(free.level, 'ask'); assert.equal(free.why, ''); assert.equal(free.locked, false); assert.ok(free.options.every(o => !o.disabled));
  const floor = M.cell(v, 'semi_auto', 'push_default');
  assert.equal(floor.why, 'floor'); assert.deepEqual(floor.options.map(o => o.disabled), [true, false, false]);   // cannot go below «ask»
  const admin = M.cell(v, 'semi_auto', 'host_exec');
  assert.equal(admin.why, 'admin'); assert.equal(admin.options[0].disabled, true);
  assert.equal(M.cell({ ...v, admin: true }, 'semi_auto', 'host_exec').why, '');
  const read = M.cell(v, 'semi_auto', 'host_own');
  assert.equal(read.why, 'never_ask'); assert.equal(read.locked, true);
  assert.equal(M.cell(v, 'classic', 'host_own').why, '');                                  // in Classic a read can still be set
});

test('bodies: one cell keeps the others; reset and preset', () => {
  const v = M.normalize(SERVER);
  assert.deepEqual(M.setCell(v, 'semi_auto', 'local', 'ask'), { overrides: { classic: { local: 'allow' }, semi_auto: { local: 'ask' } } });
  assert.deepEqual(v.overrides, { classic: { local: 'allow' } });                          // the view is not mutated
  assert.deepEqual(M.resetBody(), { overrides: {} });
  assert.deepEqual(M.presetBody('strict'), { preset: 'strict' }); assert.deepEqual(M.presetBody('x'), { preset: 'quiet' });
});

test('errors: which refusal is which', () => {
  assert.equal(M.notAllowed({ code: 'approvals.not_allowed' }), true); assert.equal(M.notAllowed({ code: 'approvals.floor' }), false);
  assert.equal(M.locked({ code: 'approvals.floor' }), true); assert.equal(M.locked({ code: 'approvals.admin_only' }), true); assert.equal(M.locked(null), false);
});

test('nginx: the route is in the allowlist; strings in both languages for every category the server ships', () => {
  assert.ok(readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8').includes('app/settings/approvals'));
  const shipped = JSON.parse(readFileSync(new URL('../../brain-assist/assist/approval_policy_shipped.json', import.meta.url), 'utf8'));
  for (const lang of ['en', 'it']) {
    const loc = flat(JSON.parse(readFileSync(new URL(`../locales/${lang}.json`, import.meta.url), 'utf8')));
    for (const c of shipped.categories) assert.ok(loc[`tab.sistema.approvals.cat.${c.replace(/_/g, '-')}`], `${lang}: ${c}`);
    for (const l of M.LEVELS) assert.ok(loc[`tab.sistema.approvals.level.${l}`]);
    for (const p of M.PRESETS) assert.ok(loc[`tab.sistema.approvals.preset.${p}`]);
    for (const m of M.MODES) assert.ok(loc[`tab.sistema.approvals.mode.${m}-note`]);
  }
});
