// SPDX-License-Identifier: AGPL-3.0-only
// «Response style» (SPEC §831): the pure model, the wiring in onboarding and Settings, the locale keys.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import * as S from '../js/style-model.js';

const DASH = join(dirname(fileURLToPath(import.meta.url)), '..');
const list = enabled => ({ skills: [{ id: 'other', enabled: true }, { id: 'adhd-focus', enabled }] });

test('the style is the adhd-focus skill; unknown or unreadable means Standard', () => {
  assert.equal(S.STYLE_SKILL, 'adhd-focus');
  assert.equal(S.currentStyle(list(true)), 'focus');
  assert.equal(S.currentStyle(list(false)), 'standard');
  for (const bad of [null, undefined, {}, { skills: [] }, { skills: 'x' }, { skills: [{ id: 'adhd-focus' }] }]) {
    assert.equal(S.currentStyle(bad), 'standard');
  }
});

test('a choice is always explicit: Standard writes false, it never resets to the default', () => {
  assert.deepEqual(S.styleBody('focus'), { enabled: true });
  assert.deepEqual(S.styleBody('standard'), { enabled: false });
  assert.throws(() => S.styleBody('adhd'));
});

test('the control is shown only when the server has the skill', () => {
  assert.equal(S.styleAvailable(list(false)), true);
  assert.equal(S.styleAvailable({ skills: [{ id: 'other' }] }), false);
  assert.equal(S.styleAvailable(null), false);
});

test('onboarding keeps its three steps (the saved flow.step values) and gains the choice inside «intro»', () => {
  const M = readFileSync(join(DASH, 'js/onboarding-model.js'), 'utf8');
  assert.match(M, /STEPS = \['intro', 'memories', 'connect'\]/);
  const ui = readFileSync(join(DASH, 'js/onboarding.js'), 'utf8');
  assert.match(ui, /id="onb-style"/);
  assert.match(ui, /styleBody\(el\.value\)/);
  assert.ok(!/styleBody\('focus'\)/.test(ui), 'nothing is chosen for the person');
});

test('Settings → Chat has the same control, hidden without the skill', () => {
  const src = readFileSync(join(DASH, 'js/settings/chat-prefs.js'), 'utf8');
  assert.match(src, /styleAvailable\(styleData\)/);
  assert.match(src, /\/v1\/skills\/\$\{ST\.STYLE_SKILL\}\/state/);
});

test('every style string exists in en and it, with the same keys', () => {
  const L = l => JSON.parse(readFileSync(join(DASH, `locales/${l}.json`), 'utf8'));
  const en = L('en'), it = L('it');
  for (const get of [d => d.onboarding.style, d => d.tab.sistema.chatprefs]) {
    for (const k of Object.keys(get(en))) assert.ok(k in get(it), k);
  }
  for (const k of ['label', 'standard', 'focus', 'hint', 'error']) assert.ok(en.onboarding.style[k] && it.onboarding.style[k], k);
  for (const k of ['style_label', 'style_standard', 'style_focus', 'style_note']) {
    assert.ok(en.tab.sistema.chatprefs[k] && it.tab.sistema.chatprefs[k], k);
  }
});
