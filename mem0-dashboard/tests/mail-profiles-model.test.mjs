// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the «Mail profiles» settings helpers (js/settings/mail-profiles-model.js). Fictional data only (example.org).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as MP from '../js/settings/mail-profiles-model.js';

const CAT = {
  presets: {
    repo_support: { label: 'Repository support', tools_max: ['repo_search', 'code_graph'], actions_max: ['answer_technical', 'create_task'],
      actions_on: ['answer_technical'], reply_mode: 'draft', limits: { per_day: 20, cooldown_h: 24 } },
    collaboration: { label: 'Collaboration', tools_max: [], actions_max: ['qualify'], actions_on: ['qualify'], reply_mode: 'draft', limits: { per_day: 10 } },
  },
  tools: {}, actions: {}, accounts: ['assistant'], limit_max: { per_day: 200 }, max_prompt: 2000,
};
const DOC = { profiles: { a: { id: 'a', preset: 'repo_support', project_id: 'p1', address: 'a@example.org', account: 'assistant' },
  b: { id: 'b', preset: 'collaboration' }, junk: null }, lists: { trusted: ['x@example.org'] }, catalog: CAT, legacy_mode: true };

test('normalize tolerates junk and keeps the catalog', () => {
  const d = MP.normalize(DOC);
  assert.deepEqual(d.profiles.map(p => p.id), ['a', 'b']);
  assert.equal(d.legacy, true);
  assert.deepEqual(d.lists, { trusted: ['x@example.org'], blocked: [], allowed: [] });
  assert.deepEqual(d.catalog.accounts, ['assistant']);
  const e = MP.normalize(null);
  assert.deepEqual([e.profiles, e.catalog.accounts, e.spam.max_links], [[], [], 5]);
});

test('a project page shows only that project\'s profiles', () => {
  const d = MP.normalize(DOC);
  assert.deepEqual(MP.visibleProfiles(d, 'p1').map(p => p.id), ['a']);
  assert.deepEqual(MP.visibleProfiles(d, 'other'), []);
  assert.equal(MP.visibleProfiles(d, '').length, 2);
});

test('a new profile takes the preset defaults, is off, and is bound to the project it was created from', () => {
  const p = MP.newProfile(CAT, 'x', 'repo_support', 'p9');
  assert.deepEqual([p.enabled, p.project_id, p.account, p.reply_mode], [false, 'p9', 'assistant', 'draft']);
  assert.deepEqual(p.tools, ['repo_search', 'code_graph']);
  assert.deepEqual(p.triage, { answer_technical: true, create_task: false });
  assert.equal(MP.newProfile(CAT, 'y', 'collaboration', null).project_id, null);
});

test('switching preset drops tools the new preset does not offer', () => {
  const p = MP.newProfile(CAT, 'x', 'repo_support', null);
  const q = MP.switchPreset(CAT, p, 'collaboration');
  assert.deepEqual([q.preset, q.tools, q.triage, q.limits], ['collaboration', [], { qualify: true }, { per_day: 20 }]);
});

test('the PUT body can never turn the signature off and only carries known fields', () => {
  const p = { ...MP.newProfile(CAT, 'x', 'repo_support', null), signature_required: false, junk: 1, address: ' A@example.org ' };
  const b = MP.putBody(p);
  assert.equal(b.signature_required, true);
  assert.equal('junk' in b, false);
  assert.equal(b.address, 'A@example.org');
});

test('lists parse one per line or comma, lower-cased and de-duplicated', () => {
  assert.deepEqual(MP.parseList('A@Example.org, b.example\n\nb.example;a@example.org'), ['a@example.org', 'b.example']);
  assert.equal(MP.listText(['a', 'b']), 'a\nb');
});

test('local problems are reported before the round trip', () => {
  const p = MP.newProfile(CAT, 'x', 'repo_support', null);
  assert.equal(MP.problem(p), '');
  p.enabled = true;
  assert.equal(MP.problem(p), 'err_address');
  p.address = 'nope';
  assert.equal(MP.problem(p), 'err_address_format');
  p.address = 'a@example.org';
  p.triage.create_task = true;
  assert.equal(MP.problem(p), 'err_ticket');
});

test('free ids never collide and always start with a letter', () => {
  const d = MP.normalize(DOC);
  assert.equal(MP.freeId(d, 'a'), 'a-2');
  assert.match(MP.freeId(d, '123'), /^[a-z]/);
});

test('every key the page uses exists in both catalogs', () => {
  const page = readFileSync(new URL('../js/settings/mail-profiles.js', import.meta.url), 'utf8')
    + readFileSync(new URL('../js/settings/mail-profiles-model.js', import.meta.url), 'utf8');
  const used = new Set([...page.matchAll(/tt\('([a-z_.]+)'/g)].map(m => m[1]).filter(k => !k.endsWith('.')));
  ['err_address', 'err_address_format', 'err_account', 'err_ticket'].forEach(k => used.add(k));
  ['preset.repo_support', 'preset.collaboration', 'preset.inbox_archive', 'preset.custom', 'mode.draft', 'mode.auto', 'mode.notify_only',
    'limit.per_day', 'limit.per_hour', 'limit.per_sender_day', 'limit.cooldown_h'].forEach(k => used.add(k));
  for (const lang of ['en', 'it']) {
    const cat = JSON.parse(readFileSync(new URL(`../locales/${lang}.json`, import.meta.url), 'utf8')).tab.sistema.mailprof;
    for (const k of used) assert.ok(k in cat, `${lang}: missing ${k}`);
  }
});

test('the trusted-contacts note says antivirus is never skipped, in both languages', () => {
  for (const lang of ['en', 'it']) {
    const n = JSON.parse(readFileSync(new URL(`../locales/${lang}.json`, import.meta.url), 'utf8')).tab.sistema.mailprof.trusted_note;
    assert.match(n, /antivirus/i);
  }
});
