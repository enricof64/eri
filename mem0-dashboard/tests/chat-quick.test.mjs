// SPEC §560: the quick bar of the desktop app, page side.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { isBar, orbMode, barHeight, heightChanged, safeConvId, BAR_MIN_H, BAR_MAX_H } from '../js/chat-quick-model.js';

const DASH = new URL('..', import.meta.url).pathname;
const read = p => readFileSync(join(DASH, p), 'utf8');

test('the bar is only for ?quick=bar (the old ?quick=1 window and the normal page are untouched)', () => {
  assert.ok(isBar('?quick=bar') && isBar('?x=1&quick=bar') && isBar('?quick=bar&x=1'));
  for (const no of ['', '?quick=1', '?quick=barn', '?notquick=bar', '?c=abc', undefined]) assert.ok(!isBar(no), String(no));
  // the classic script and the model agree on the same pattern
  const boot = read('js/quick-boot.js');
  assert.match(boot, /quick=bar/);
  assert.match(boot, /data-quick/);
});

test('the orb thinks while an answer runs and listens while the microphone is on', () => {
  assert.equal(orbMode({}), 'idle');
  assert.equal(orbMode({ answering: true }), 'thinking');
  assert.equal(orbMode({ dictating: true }), 'listening');
  assert.equal(orbMode({ answering: true, dictating: true }), 'listening');
});

test('the window grows with the answer, between the field alone and 480', () => {
  assert.equal(barHeight({ composer: 56 }), 58 < BAR_MIN_H ? BAR_MIN_H : 58);
  assert.equal(barHeight({ composer: 10 }), BAR_MIN_H, 'never below the minimum');
  const small = barHeight({ composer: 56, logContent: 100, hasMessages: true });
  assert.ok(small > 56 + 100 && small < BAR_MAX_H);
  assert.equal(barHeight({ composer: 56, logContent: 5000, hasMessages: true }), BAR_MAX_H, 'long answers scroll inside');
  assert.equal(barHeight({ composer: 56, logContent: 5000, hasMessages: false }), 58 < BAR_MIN_H ? BAR_MIN_H : 58, 'no messages: no log');
  assert.equal(barHeight({ composer: NaN, logContent: 'x', hasMessages: true }), BAR_MIN_H);
});

test('a resize hint is sent only for a real change', () => {
  assert.ok(heightChanged(NaN, 60) && heightChanged(60, 90) && !heightChanged(60, 61) && !heightChanged(90, 90));
});

test('only a plain id travels to the shell', () => {
  assert.equal(safeConvId('abc_12-X'), 'abc_12-X');
  for (const bad of ['', 'a/b', 'a b', '../x', 'x'.repeat(65), null, undefined]) assert.equal(safeConvId(bad), '');
});

test('chat.html loads the bar (boot script before the first paint, stylesheet) and the page imports it lazily', () => {
  const html = read('chat.html');
  assert.ok(html.indexOf('js/quick-boot.js') > 0 && html.indexOf('js/quick-boot.js') < html.indexOf('css/fonts.css'));
  assert.match(html, /css\/chat-quick\.css/);
  const page = read('js/chat-page.js');
  assert.match(page, /import\('\.\/chat-quick\.js'\)/);
  assert.ok(!/^import .*chat-quick/m.test(page), 'a dynamic import: the normal chat page pays nothing');
});

test('every rule of chat-quick.css is scoped to the bar', () => {
  const css = read('css/chat-quick.css').replace(/\/\*[\s\S]*?\*\//g, '');
  for (const sel of css.split('}').map(b => b.split('{')[0].trim()).filter(Boolean)) {
    for (const one of sel.split(',').map(x => x.trim())) assert.match(one, /^html(:not\()?\[data-quick="bar"\]/, one);
  }
});

test('both languages have the open-in-big-chat label', () => {
  for (const l of ['en', 'it']) assert.ok(JSON.parse(read(`locales/${l}.json`)).chatpage.quick_open, l);
});
