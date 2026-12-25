// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import * as O from '../js/files/organisation-model.js';
import * as M from '../js/files/model.js';

const policy = () => ({
  schema: 1, version: 3, space_label: 'Houses', roles: { inbox: { name: 'To sort' }, archive: { name: 'Archive' } },
  taxonomy: [{ name: 'Elm Street', uid: 'u1', role: 'per_key', key: 'house:elm', about: 'the flat', children: [{ name: 'Bills', role: 'bucket' }, { name: 'Works', uid: 'u3', sensitive: 'legal' }] }, { name: 'Lyon flat' }],
  rules: [{ id: 'r1', when: { sender_domain: ['energy.example.org'] }, then: { folder: 'u1/Bills' }, origin: 'person' }, { id: 'r2', when: { doc_type: ['invoice'] }, then: { role: 'bucket' }, origin: 'person' }],
});

test('the taxonomy is listed flat, with a position id and the planned folders marked', () => {
  const f = O.flatten(policy());
  assert.deepEqual(f.map(x => x.id), ['0', '0.0', '0.1', '1']);
  assert.deepEqual(f[1].path, ['Elm Street', 'Bills']);
  assert.equal(f[1].depth, 2);
  assert.equal(f[1].planned, true);          // no uid yet: created only when the person approves
  assert.equal(f[2].planned, false);
  assert.equal(f[2].sensitive, 'legal');
  assert.deepEqual(O.flatten(null), []);
});

test('editing what goes into a folder changes a copy, never the input', () => {
  const p = policy();
  const q = O.setAbout(p, '0.1', '  electricity,\n gas  ');
  assert.equal(q.taxonomy[0].children[0].about, undefined);
  assert.equal(q.taxonomy[0].children[1].about, 'electricity, gas');
  assert.equal(p.taxonomy[0].children[1].about, undefined);
  assert.equal(O.setAbout(p, '0', '').taxonomy[0].about, undefined);   // empty removes the line
  assert.equal(O.setAbout(p, '9.9', 'x'), null);
  assert.equal(O.setAbout(p, '0', 'x'.repeat(O.ABOUT_MAX + 1)), null);
  assert.equal(O.setAbout(p, '0', 'x'.repeat(O.ABOUT_MAX)).taxonomy[0].about.length, O.ABOUT_MAX);
});

test('a rule is removed by id, an unknown id changes nothing', () => {
  const p = policy();
  assert.deepEqual(O.removeRule(p, 'r1').rules.map(r => r.id), ['r2']);
  assert.equal(p.rules.length, 2);
  assert.equal(O.removeRule(p, 'nope'), null);
});

test('a mode is per space and source; ask is stored as no choice', () => {
  const s = { modes: { default: 'ask', by_space_source: { 'houses:inbox': 'auto' } } };
  assert.equal(O.modeOf(s, 'houses', 'inbox'), 'auto');
  assert.equal(O.modeOf(s, 'houses', 'mail_attachment'), 'ask');
  assert.deepEqual(O.withMode(s, 'houses', 'inbox', 'ask'), { default: 'ask', by_space_source: {} });
  assert.deepEqual(O.withMode(s, 'cars', 'inbox', 'silent').by_space_source, { 'houses:inbox': 'auto', 'cars:inbox': 'silent' });
  assert.deepEqual(s.modes.by_space_source, { 'houses:inbox': 'auto' });
  assert.equal(O.modeLocked('auto', false), true);
  assert.equal(O.modeLocked('ask', false), false);
  assert.equal(O.modeLocked('silent', true), false);
  assert.deepEqual(O.withAllow({ spaces: { a: { allow: true } } }, 'b', 1), { a: { allow: true }, b: { allow: true } });
});

test('a failure is said with our words from the code, never the server text', () => {
  assert.equal(O.errorKey(409, 'filing.policy_conflict'), 'tab.files.org_conflict');
  assert.equal(O.errorKey(403, 'filing.owner_only'), 'tab.files.org_owner_only');
  assert.equal(O.errorKey(409, 'filing.gate_not_passed'), 'tab.files.org_gate_closed');
  assert.equal(O.errorKey(0, ''), 'tab.files.org_offline');
  assert.equal(O.errorKey(503, 'filing.unavailable'), 'tab.files.org_unavailable');
  assert.equal(O.errorKey(422, 'policy.too_deep'), 'tab.files.org_error');
});

test('the urls are the brain-assist ones, the space name encoded', () => {
  assert.equal(O.policyUrl('houses'), '/assist/v1/filing/policy/houses');
  assert.equal(O.policyUrl('a b'), '/assist/v1/filing/policy/a%20b');
  assert.equal(O.SETTINGS_URL, '/assist/v1/app/settings/filing');
});

test('the Organisation section exists only when the server answers, after the others and before the server view', () => {
  assert.deepEqual(M.sectionsFor(false), M.SECTIONS);
  assert.deepEqual(M.sectionsFor(false, false, true), [...M.SECTIONS, 'organisation']);
  assert.deepEqual(M.sectionsFor(true, true, true).slice(-3), ['links', 'organisation', 'server']);
});
