// SPDX-License-Identifier: MPL-2.0
// The Settings chat (SPEC §838): a temporary chat with a closed toolset; it stores nothing and never sends a key as text.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = readFileSync(new URL('../js/chat/setup-chat.js', import.meta.url), 'utf8');
const code = src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

test('the hello opens a temporary setup chat that can draw only the secure card', () => {
  assert.match(code, /ephemeral: true, setup: true, cards: \['secret'\]/);
  assert.match(code, /r\.ephemeral === true/, 'nothing is sent before the server confirmed it will not save the chat');
});

test('the transcript lives in the DOM only: no storage, no console, no innerHTML, no beacon', () => {
  for (const banned of [/localStorage/, /sessionStorage/, /indexedDB/, /console\./, /innerHTML/, /sendBeacon/, /document\.cookie/]) {
    assert.doesNotMatch(code, banned, String(banned));
  }
});

test('the follow-up after a card carries only the card id, never text', () => {
  assert.match(code, /turn\('', \{ secret_card_id: id \}\)/);
});

test('the Settings page has the chat as a card in Connections, for everyone', () => {
  const pages = readFileSync(new URL('../js/tabs/settings-pages-model.js', import.meta.url), 'utf8');
  assert.match(pages, /\{ id: 'setup', legacy: 'setup', needs: \['assist'\] \}/);
  const sis = readFileSync(new URL('../js/tabs/sistema.js', import.meta.url), 'utf8');
  assert.match(sis, /\{ id: 'setup',\s+admin: false, group: 'personale' \}/);
});

test('Level 2: the file is loaded by the person, to the server, never read by the model; a cloud model asks first', () => {
  assert.match(code, /assist\('\/v1\/setup\/discovery'/);
  assert.match(code, /e\.status === 409 && !confirmCloud/);
  assert.match(code, /confirm_cloud: confirmCloud/);
});

test('Level 3: proposals are shown with the exact lines, approval and download are the only actions, nothing executes', () => {
  assert.match(code, /\/v1\/setup\/host-changes/);
  assert.match(code, /p\.preview\.added/);
  assert.match(code, /host_banner/);
  assert.match(code, /download: 'eri-changes\.json'/);
  assert.doesNotMatch(code, /eval\(|new Function|innerHTML/);
});

// The composer used to print "[object HTMLTextAreaElement]": el() took (tag, attrs, text) while the call site passed nodes.
test('el() appends node kids, strings and arrays (no "[object ...]" in the composer)', async () => {
  const m = /function el\(tag[\s\S]*?\n\}\n/.exec(src);
  assert.ok(m, 'el() is still defined in setup-chat.js');
  class N {
    constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.className = ''; }
    append(...k) { this.kids.push(...k); }
    setAttribute(k, v) { this.attrs[k] = v; }
    addEventListener() {}
    set textContent(v) { this.kids = [String(v)]; }
  }
  const el = new Function('document', `${m[0]}; return el;`)({ createElement: t => new N(t) });
  const a = el('textarea'), b = el('button', {}, 'Send');
  const box = el('div', { class: 'x' }, a, b, [el('span', {}, 'y'), null, false]);
  assert.equal(box.kids.length, 3);
  assert.equal(box.kids[0], a);
  assert.equal(b.kids[0], 'Send');
  assert.equal(box.className, 'x');
  assert.equal(el('p', {}, 'text').kids[0], 'text');
  assert.equal(el('p', {}).kids.length, 0);
});
