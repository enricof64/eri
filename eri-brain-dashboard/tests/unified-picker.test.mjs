// SPDX-License-Identifier: MPL-2.0
// ONE model picker for ERI Chat and ERI Code (19/12): one option mapper, one picker markup, differences = the catalog's `surface`.
// Fictional data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

import { chatModelOptions, catalogSurface, rowOption } from '../js/chat/models.js';
import { codeModelChoices } from '../js/chat/code.js';
import { modelPickerHtml } from '../js/chat/composer-menus.js';

const root = join(dirname(fileURLToPath(import.meta.url)), '../js/chat');
const T = (k, p) => (p ? `${k}:${JSON.stringify(p)}` : k);
const esc = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const icon = n => `<i>${n}</i>`;

const ROWS = [
  { id: 'dense', label: 'Dense 27B', code_roles: ['executor', 'planner'], supports_thinking: true, reasoning_options: ['off', 'low', 'high'], start_reasoning: 'low', available: true, paid: false },
  { id: 'big', label: 'Big 95B', code_roles: ['executor'], available: true, paid: false },
  { id: 'v/a', label: 'Cloud A', paid: true, cloud: true, code_roles: ['executor'], available: true },
  { id: 'v/b', label: 'Cloud B', paid: true, cloud: true, code_roles: ['executor'], available: true },
];
const REG = { results: ROWS, surface: undefined };

test('Chat and Code options are built by ONE mapper (rowOption)', () => {
  const chat = chatModelOptions(REG).filter(o => !o.auto);
  const code = codeModelChoices(REG, 'executor');
  for (const c of code) {
    const base = chat.find(o => o.key === c.id);
    assert.ok(base, c.id);
    // everything the chat option has, the Code choice has too (same values)
    for (const k of Object.keys(base)) assert.deepEqual(c[k], base[k], `${c.id}.${k}`);
    assert.deepEqual(base, rowOption(ROWS.find(r => r.id === c.id)));
  }
});

test('catalogSurface: the server block wins, else the surface defaults', () => {
  assert.equal(catalogSurface(REG, 'code').sliders.style, false);
  assert.equal(catalogSurface(REG, 'chat').sliders.style, true);
  assert.equal(catalogSurface(REG, 'code').on_device, false);
  assert.deepEqual(catalogSurface(REG, 'code').roles, ['executor', 'planner']);
  const s = catalogSurface({ surface: { name: 'code', sliders: { style: true }, pins: false } }, 'code');
  assert.equal(s.sliders.style, true);
  assert.equal(s.sliders.reasoning, true);          // keys the server omits keep the default
  assert.equal(s.pins, false);
  assert.equal(catalogSurface(null, 'code').default_row, false);
});

const ctx = over => ({ options: codeModelChoices(REG, 'executor'), current: 'dense', caps: codeModelChoices(REG, 'executor')[0].caps, effort: 'low',
  moreOpen: false, lang: 'en', t: T, escHtml: esc, icon, price: () => null, pins: ['v/b'], canPin: true, ...over });

test('the same picker markup serves both surfaces; Code prefixes its acts', () => {
  const chat = modelPickerHtml(ctx({}));
  const code = modelPickerHtml(ctx({ p: 'cmp-', surface: catalogSurface(REG, 'code') }));
  assert.match(chat, /data-act="model-pick"/);
  assert.doesNotMatch(code, /data-act="model-pick"/);
  assert.match(code, /data-act="cmp-model-pick" data-key="dense"/);
  assert.match(code, /data-act="cmp-pop-close"/);
  assert.match(code, /data-act="cmp-effort-slide"/);
  // the same groups: local, then the pinned cloud model, the other one under «More»
  for (const h of [chat, code]) {
    assert.match(h, /tab\.chat\.pick\.group_local/);
    assert.match(h, /Cloud B/);
    assert.match(h, /tab\.chat\.pick\.more_count/);
  }
});

test('a surface without the Style slider / pins hides them (data, not a second picker)', () => {
  const style = { options: [0, 1], default: 0, start: 0 };
  const withStyle = modelPickerHtml(ctx({ style, styleStop: 0, surface: { sliders: { style: true } } }));
  const noStyle = modelPickerHtml(ctx({ style, styleStop: 0, surface: { sliders: { style: false } } }));
  assert.match(withStyle, /style-slide/);
  assert.doesNotMatch(noStyle, /style-slide/);
  assert.match(modelPickerHtml(ctx({})), /mpick-star/);
  assert.doesNotMatch(modelPickerHtml(ctx({ surface: { pins: false } })), /mpick-star/);
});

test('«No planner» is a first row of Local that means nothing (key empty)', () => {
  const h = modelPickerHtml(ctx({ options: codeModelChoices(REG, 'planner'), current: '', none: { label: 'No planner', help: 'Single agent' }, p: 'cmp-' }));
  assert.match(h, /data-act="cmp-model-pick" data-key=""/);
  assert.match(h, /No planner/);
  assert.match(h, /aria-selected="true"/);
  assert.match(h, /Single agent/);
});

test('ERI Code has no selector of its own: no model-menu select, no second mapper', () => {
  const src = f => readFileSync(join(root, f), 'utf8');
  assert.doesNotMatch(src('code-ui-new.js'), /menuHtml\(/);
  // the advisor is a different control (a second opinion from a paid model), not the model selector
  assert.doesNotMatch(src('code-ui-session.js').replace(/function advisorPickHtml[\s\S]*?\n}\n/, ''), /attr: 'code-model'/);
  assert.match(src('code-ui-picker.js'), /modelPickerHtml/);
});

test('the picker slider in the new-session form sets the executor reasoning (no recursion)', async () => {
  // the page modules read `document` at import (i18n); a bare stub is enough, nothing here draws
  globalThis.document ??= { documentElement: {}, addEventListener() {}, querySelector: () => null, querySelectorAll: () => [] };
  globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} };
  const { M, configure } = await import('../js/chat/code-ui-state.js');
  const { onChange } = await import('../js/chat/code-ui-events.js');
  configure({ t: T, escHtml: esc, toast() {}, errorText: String, assist: async () => ({}), lang: () => 'en' });
  M.form = { models: ROWS, executor: 'dense', planner: '', execReasoning: 'low', planReasoning: null };
  M.picker = { id: 'executor' };
  const opts = ['off', 'low', 'high'];
  onChange({ target: { tagName: 'INPUT', type: 'range', value: '2', dataset: { act: 'cmp-effort-slide', opts: JSON.stringify(opts) } } });
  assert.equal(M.form.execReasoning, 'high');
  assert.deepEqual(M.picker, { id: 'executor' });      // the sheet stays open
  // a model pick closes it and starts from the model's own reasoning
  M.picker = null; M.form = null;
});
