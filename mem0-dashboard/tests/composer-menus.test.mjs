// SPDX-License-Identifier: AGPL-3.0-only
// The composer's «+» menu, model picker and effort levels (SPEC §722): pure markup builders.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as CM from '../js/chat/composer-menus.js';

const escHtml = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const t = (k, p) => k + (p ? JSON.stringify(p) : '');
const icon = (n) => `<i>${n}</i>`;
const CAPS = { options: ['off', 'low', 'medium', 'high'], defaultLevel: 'medium', start: 'off', toggle: true };
const opt = (key, location, extra = {}) => ({ key, label: key || 'Auto', location, available: true, paid: location === 'api', ...extra });

test('recommended: the default level, else the start option; none without caps', () => {
  assert.equal(CM.recommended(CAPS), 'medium');
  assert.equal(CM.recommended({ options: ['off', 'on'], defaultLevel: '', start: 'off' }), 'off');
  assert.equal(CM.recommended(null), '');
});

test('isCustomEffort: only a level other than the recommended one marks the pill', () => {
  assert.equal(CM.isCustomEffort(CAPS, 'medium'), false);
  assert.equal(CM.isCustomEffort(CAPS, 'high'), true);
  assert.equal(CM.isCustomEffort(CAPS, 'off'), true);
  assert.equal(CM.isCustomEffort(null, 'high'), false);
});

test('pillMark: the thinking state is always on the pill (Off, On, or the level), none without caps', () => {
  assert.match(CM.pillMark({ caps: CAPS, effort: 'medium', t }), /levels\.medium/);
  assert.match(CM.pillMark({ caps: CAPS, effort: 'high', t }), /levels\.high/);
  assert.match(CM.pillMark({ caps: CAPS, effort: 'off', t }), /reason_select\.off/);
  assert.match(CM.pillMark({ caps: { options: ['off', 'on'] }, effort: 'on', t }), /reason_select\.on/);
  assert.equal(CM.pillMark({ caps: null, effort: 'off', t }), '');
  assert.equal(CM.pillMark({ caps: { options: [] }, effort: 'off', t }), '');
});

test('groupModels: local first; with nothing pinned only the selected API model stays up, the rest are «more»', () => {
  const list = [opt('', 'server', { auto: true }), ...['a', 'b', 'c', 'd', 'e'].map(k => opt(k, 'api'))];
  const g = CM.groupModels(list, 'e');
  assert.deepEqual(g.local.map(o => o.key), ['']);
  assert.deepEqual(g.main.map(o => o.key), ['e']);
  assert.deepEqual(g.more.map(o => o.key), ['a', 'b', 'c', 'd']);
});

test('describe: the language, then English, then a plain string, else empty', () => {
  assert.equal(CM.describe({ description: { it: 'ciao', en: 'hi' } }, 'it'), 'ciao');
  assert.equal(CM.describe({ description: { en: 'hi' } }, 'it'), 'hi');
  assert.equal(CM.describe({ description: 'x' }, 'it'), 'x');
  assert.equal(CM.describe({}, 'it'), '');
});

const ALL = { attach: {}, folder: {}, image: { on: false }, deep: { on: false }, second: { on: false } };

test('plusMenuHtml: attach, folder, image, Deep Search and Second opinion; an active one is checked', () => {
  const h = CM.plusMenuHtml({ t, escHtml, icon, items: { ...ALL, deep: { on: true } } });
  for (const a of ['attach', 'link-folder', 'image-mode', 'deep-research', 'second-open']) assert.match(h, new RegExp(`data-act="${a}"`));
  assert.match(h, /data-act="deep-research"[^>]*>.*?<i>check<\/i>/s);
  assert.ok(!/<i>check<\/i>.*data-act="second-open"/s.test(h.split('data-act="deep-research"')[0]));
});

test('plusMenuHtml: what the page does not offer is not drawn (image mode, no conversation)', () => {
  const h = CM.plusMenuHtml({ t, escHtml, icon, items: { attach: null, folder: null, image: { on: true }, deep: null, second: null } });
  assert.match(h, /data-act="image-mode"/);
  assert.match(h, /tab\.chat\.image\.remove/);
  assert.ok(!/data-act="attach"|deep-research|second-open|link-folder/.test(h));
});

const OPTS = [opt('', 'server', { auto: true, label: 'Qwen 3.8 27B', description: { en: 'Default' } }),
  ...['A', 'B', 'C', 'D'].map(k => opt(k, 'api', { cost: null }))];

test('modelPickerHtml: title, Effort row with the recommended mark, groups, a check on the selected one', () => {
  const h = CM.modelPickerHtml({ screen: 'model', options: OPTS, current: '', caps: CAPS, effort: 'medium', moreOpen: false, lang: 'en', t, escHtml, icon,
    price: o => (o.location === 'api' ? { text: '$1 / $5 per M', aria: 'spoken', title: '' } : null) });
  assert.match(h, /tab\.chat\.pick\.title/);
  assert.match(h, /data-act="effort-slide"/);
  assert.match(h, /value="2"[^>]*data-ss="effort"/);          // medium = the third stop
  assert.match(h, /pick\.recommended/);
  assert.match(h, /data-key=""[^>]*aria-selected="true"/);
  assert.match(h, /data-key="A"[^>]*aria-selected="false"/);
  assert.match(h, /\$1 \/ \$5 per M/);
  assert.match(h, /Default/);
  assert.match(h, /pick\.group_local/); assert.match(h, /pick\.group_api/);
  // nothing pinned: «more» opens by itself, so a new person does not need a second tap
  assert.ok(h.includes('data-key="D"'));
  const pinned = CM.modelPickerHtml({ screen: 'model', options: OPTS, current: '', caps: CAPS, effort: 'medium', moreOpen: false, lang: 'en', t, escHtml, icon, pins: ['A'] });
  assert.ok(pinned.includes('data-key="A"') && !pinned.includes('data-key="D"'));   // something pinned: «more» stays closed
  const open = CM.modelPickerHtml({ screen: 'model', options: OPTS, current: '', caps: CAPS, effort: 'high', moreOpen: true, lang: 'en', t, escHtml, icon });
  assert.ok(open.includes('data-key="D"'));
  assert.ok(!/stepslider-badge/.test(open));                   // «high» is not the recommended stop: no badge on its word
  assert.match(open, /value="3"[^>]*data-ss="effort"/);
});

test('modelPickerHtml: a work space list says why no personal cloud model is there (SPEC §73.2)', () => {
  const base = { screen: 'model', options: OPTS, current: '', caps: null, effort: '', moreOpen: false, lang: 'en', t, escHtml, icon };
  assert.match(CM.modelPickerHtml({ ...base, spaceScoped: true }), /pick\.space_note/);
  assert.ok(!/pick\.space_note/.test(CM.modelPickerHtml(base)));
});

test('modelPickerHtml: a model without reasoning has no Effort row', () => {
  const h = CM.modelPickerHtml({ screen: 'model', options: OPTS, current: '', caps: null, effort: '', moreOpen: false, lang: 'en', t, escHtml, icon });
  assert.ok(!h.includes('effort-slide'));
});

test('pickSlidersHtml: reasoning and style sliders share one card; the style one is sorted, absent when not adjustable', () => {
  const style = { options: [2, -2, 0, -1, 1], details: { '-2': { label: { en: 'Precise' } }, 0: { label: { en: 'Neutral' } }, 2: { label: { en: 'Very creative' } } }, start: 0 };
  const h = CM.pickSlidersHtml({ caps: CAPS, effort: 'high', style, styleStop: 2, t, escHtml });
  assert.equal((h.match(/class="mpick-card mpick-sliders"/g) || []).length, 1);
  assert.equal((h.match(/type="range"/g) || []).length, 2);
  assert.match(h, /data-act="style-slide"[^>]*data-opts="\[-2,-1,0,1,2\]"/);
  assert.match(h, /value="4"[^>]*data-ss="style"/);
  assert.match(h, /data-rec="2"/);                              // medium is recommended: marker on the third stop
  assert.match(h, /stepslider-rec/);
  const noStyle = CM.pickSlidersHtml({ caps: CAPS, effort: 'low', style: null, t, escHtml });
  assert.equal((noStyle.match(/type="range"/g) || []).length, 1);
  assert.equal(CM.pickSlidersHtml({ caps: null, effort: '', style: null, t, escHtml }), '');
  assert.match(CM.pickSlidersHtml({ caps: CAPS, effort: 'medium', stale: 'xhigh', t, escHtml }), /effort_stale/);
});

test('modelPickerHtml: the second-opinion screen lists only available API models and picks with second-pick', () => {
  const h = CM.modelPickerHtml({ screen: 'second', options: [...OPTS, opt('Z', 'api', { available: false })], current: '', secondCurrent: 'B', lang: 'en', t, escHtml, icon });
  assert.equal((h.match(/data-act="second-pick"/g) || []).length, 4);
  assert.ok(!h.includes('data-key="Z"'));
  assert.match(h, /data-key="B"[^>]*aria-selected="true"/);
  assert.ok(!h.includes('model-pick'));
});

test('markup is escaped', () => {
  const h = CM.modelPickerHtml({ screen: 'model', options: [opt('x', 'api', { label: '<b>x</b>' })], current: 'x', caps: null, lang: 'en', t, escHtml, icon });
  assert.ok(!h.includes('<b>x</b>'));
  assert.match(h, /&lt;b&gt;x&lt;\/b&gt;/);
});

test('chatModelOptions keeps the registry\'s description for the picker', async () => {
  const { chatModelOptions } = await import('../js/chat/models.js');
  const o = chatModelOptions({ results: [{ id: 'm', label: 'M', description: { it: 'uno', en: 'one' } }, { id: 'n', label: 'N' }] });
  assert.deepEqual(o[1].description, { it: 'uno', en: 'one' });
  assert.equal(o[2].description, null);
});

test('groupModels: pinned cloud models go first in the person\'s order, the selected one stays up, the rest is «more»', () => {
  const pins = ['D', 'B'];
  const g = CM.groupModels(OPTS, 'A', pins);
  assert.deepEqual(g.main.map(o => o.key), ['D', 'B', 'A']);
  assert.deepEqual(g.more.map(o => o.key), ['C']);
  assert.deepEqual(CM.groupModels(OPTS, '', []).main, []);              // none pinned on purpose
  assert.deepEqual(CM.groupModels(OPTS, '', null).main, []);       // never customised: nothing favoured
  assert.deepEqual(CM.groupModels(OPTS, '', ['gone', 'C']).main.map(o => o.key), ['C']);    // a pin the server no longer lists is ignored
});

test('modelPickerHtml: a star on cloud rows only, pressed when pinned; none when the page cannot save pins', () => {
  const base = { screen: 'model', options: OPTS, current: '', caps: null, effort: '', moreOpen: true, lang: 'en', t, escHtml, icon };
  const h = CM.modelPickerHtml({ ...base, pins: ['B'], canPin: true });
  assert.equal((h.match(/data-act="model-pin"/g) || []).length, 4);
  assert.match(h, /class="mpick-star is-on"[^>]*data-key="B"[^>]*aria-pressed="true"/);
  assert.match(h, /class="mpick-star"[^>]*data-key="A"[^>]*aria-pressed="false"/);
  assert.match(h, /pick\.pin_note/);
  assert.ok(!/model-pin/.test(CM.modelPickerHtml(base)));
});
