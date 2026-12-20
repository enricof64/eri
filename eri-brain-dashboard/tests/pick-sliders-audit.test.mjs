// SPDX-License-Identifier: MPL-2.0
// One reasoning/style selector: fails if a second implementation (a <select> of reasoning levels, or a hand-written
// «effort»/«style» rows screen) comes back in the chat or ERI Code. Build it with stepSliderHtml (js/chat/pick-sliders.js).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';

const root = new URL('../js/', import.meta.url).pathname;
const walk = d => readdirSync(d, { withFileTypes: true }).flatMap(e => e.isDirectory() ? walk(join(d, e.name)) : [join(d, e.name)]);
const files = walk(join(root, 'chat')).filter(f => f.endsWith('.js'));

test('no reasoning/style <select> or rows screen outside the shared slider', () => {
  const bad = [];
  for (const f of files) {
    const s = readFileSync(f, 'utf8');
    if (/chat-reason-pick|data-code-reason-pick|data-act="(effort|style)-(pick|open)"/.test(s)) bad.push(f);
  }
  assert.deepEqual(bad, []);
});

test('the chat picker and ERI Code both render the shared slider: Code uses the chat picker itself', () => {
  const src = f => readFileSync(join(root, 'chat', f), 'utf8');
  assert.ok(src('composer-menus.js').includes('stepSliderHtml'));
  // 19/12: ERI Code has no selector of its own, its pill opens `modelPickerHtml` (and so the same shared slider)
  assert.ok(src('code-ui-picker.js').includes('modelPickerHtml'));
  for (const f of ['code-ui-new.js', 'code-ui-session.js']) assert.ok(src(f).includes('pillHtml'), f);
});
