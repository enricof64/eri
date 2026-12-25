// SPDX-License-Identifier: MPL-2.0
import './_i18n-stub.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as M from '../js/assistant-name-model.js';

test('check accepts letters, marks, digits, space, hyphen and both apostrophes', () => {
  for (const ok of ['Nova', 'Luna Rossa', "D'Arc", 'Zoë', 'Anne-Marie', 'Mira 2', 'Nora’s', 'Ёлка', 'सूर्य']) {
    assert.equal(M.check(ok).ok, true, ok);
  }
});

test('check normalises: NFC, trim, collapsed spaces', () => {
  assert.equal(M.check('  Luna   Rossa ').name, 'Luna Rossa');
  assert.equal(M.check('Zoë').name, 'Zoë');
});

test('check rejects with a reason the form can explain', () => {
  assert.equal(M.check('').reason, 'empty');
  assert.equal(M.check('   ').reason, 'empty');
  assert.equal(M.check(null).reason, 'empty');
  assert.equal(M.check('a'.repeat(25)).reason, 'too_long');
  assert.equal(M.check('a'.repeat(24)).ok, true);
  for (const bad of ['<b>Nova</b>', 'No{va}', 'Nova\nLuna', 'Nova"', 'Nova`', '«Nova»', 'Nova‮', 'a​b']) {
    assert.equal(M.check(bad).reason, 'charset', JSON.stringify(bad));
  }
  assert.equal(M.check('1234').reason, 'no_letter');
  assert.equal(M.check("'-'").reason, 'no_letter');
});

test('length counts characters, not UTF-16 units', () => {
  assert.equal(M.check('𝒩'.repeat(24)).ok, true);
  assert.equal(M.check('𝒩'.repeat(25)).reason, 'too_long');
});

test('server rejections map to a message; unknown things get the generic one', () => {
  assert.equal(M.reasonFromError({ status: 422, code: 'assistant_name.reserved' }), 'reserved');
  assert.equal(M.reasonFromError({ status: 422, code: 'assistant_name.too_long' }), 'too_long');
  assert.equal(M.reasonFromError({ status: 422, code: 'assistant_name.invalid_chars' }), 'charset');
  for (const [c, r] of [['empty', 'empty'], ['no_letter', 'no_letter'], ['invalid_type', 'invalid'], ['weird', 'invalid']]) {
    assert.equal(M.reasonFromError({ status: 422, code: `assistant_name.${c}` }), r, c);
  }
  assert.equal(M.reasonFromError({ status: 404, code: '' }), 'unavailable');
  assert.equal(M.reasonFromError({ status: 502, code: 'unavailable' }), 'generic');
  assert.equal(M.reasonFromError(null), 'generic');
  assert.equal(M.reasonKey('reserved'), 'assistantname.err.reserved');
  assert.equal(M.reasonKey('anything'), 'assistantname.err.generic');
});

test('feature check and resolution of the current name', () => {
  assert.equal(M.supported({ assistant_name: 'ERI' }), false);
  assert.equal(M.supported({ assistant_name: 'Nova', assistant_name_source: 'user' }), true);
  assert.equal(M.supported(null), false);
  assert.equal(M.currentName({ assistant_name: ' Nova ' }), 'Nova');
  assert.equal(M.currentName({}), 'ERI');
  assert.equal(M.sourceOf({ assistant_name_source: 'user' }), 'user');
  assert.equal(M.sourceOf({ assistant_name_source: 'x' }), 'default');
  assert.deepEqual(M.putBody('Luna'), { name: 'Luna' });
  assert.deepEqual(M.putBody(null), { name: null });
});

test('IT and EN strings exist for every key the form uses, with the same placeholders', () => {
  const en = JSON.parse(readFileSync(new URL('../locales/en.json', import.meta.url), 'utf8'));
  const it = JSON.parse(readFileSync(new URL('../locales/it.json', import.meta.url), 'utf8'));
  const flat = (o, p = '') => Object.entries(o).flatMap(([k, v]) => (typeof v === 'object' ? flat(v, `${p}${k}.`) : [[`${p}${k}`, v]]));
  const fe = Object.fromEntries(flat(en.assistantname, 'assistantname.'));
  const fi = Object.fromEntries(flat(it.assistantname, 'assistantname.'));
  const keys = Object.keys(fe);
  assert.ok(keys.length >= 15);
  const ph = s => (s.match(/\{\w+\}/g) || []).sort().join();
  for (const k of keys) {
    assert.ok(fi[k], `missing it: ${k}`);
    assert.equal(ph(fi[k]), ph(fe[k]), k);
  }
  for (const r of ['empty', 'too_long', 'charset', 'no_letter', 'reserved', 'invalid', 'unavailable', 'generic']) {
    assert.ok(fe[M.reasonKey(r)], r);
  }
});

test('the form is wired into the first-run flow and the chat settings', () => {
  const onb = readFileSync(new URL('../js/onboarding.js', import.meta.url), 'utf8');
  const prefs = readFileSync(new URL('../js/settings/chat-prefs.js', import.meta.url), 'utf8');
  assert.match(onb, /mountAssistantName\(box, \{ mode: 'onboarding' \}\)/);
  assert.match(prefs, /mountAssistantName\(.*mode: 'settings'/);
});
