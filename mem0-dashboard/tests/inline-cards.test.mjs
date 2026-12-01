// SPDX-License-Identifier: AGPL-3.0-only
// OpenUI cards inside the chat messages (#354): `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { ArtifactPanelState } from '../js/chat/artifacts.js';
import {
  splitRefs, clampHeight, sig, cardPending, cardText, inlineCardsHtml, INLINE_MAX_H, INLINE_MIN_H,
} from '../js/chat/inline-cards.js';

const read = p => readFileSync(fileURLToPath(new URL(p, import.meta.url)), 'utf8');
const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const t = (k) => ({ 'tab.chat.artifacts.open_full': 'Apri a tutto schermo',
  'tab.chat.artifacts.card_pending': 'Sto preparando la scheda…' }[k] || k);
const UI = { id: 'art_aaaaaa', version: 2, type: 'ui', title: 'Riepilogo task' };
const MD = { id: 'art_bbbbbb', version: 1, type: 'markdown', title: 'Nota' };

test('ui cards go inline, every other type keeps its chip', () => {
  const { inline, chips } = splitRefs([UI, MD, { id: 'bad', version: 1, type: 'ui' }]);
  assert.deepEqual(inline.map(r => r.id), ['art_aaaaaa']);
  assert.deepEqual(chips.map(r => r.id), ['art_bbbbbb']);
  assert.deepEqual(splitRefs(null), { inline: [], chips: [] });
});

test('heights are clamped to the cap', () => {
  assert.equal(clampHeight(300), 300);
  assert.equal(clampHeight(299.2), 300);
  assert.equal(clampHeight(5), INLINE_MIN_H);
  assert.equal(clampHeight(99999), INLINE_MAX_H);
  for (const bad of [0, -1, NaN, 'x', null]) assert.equal(clampHeight(bad), null);
});

test('the slot markup: escaped, bound to id and version, a full-screen button', () => {
  const html = inlineCardsHtml([{ ...UI, title: 'A "b" <i>' }], { t, escHtml: esc, theme: 'dark', lang: 'it', title: () => 'Scheda' });
  assert.match(html, /data-art-inline="art_aaaaaa" data-art-ver="2" data-art-theme="dark" data-art-lang="it"/);
  assert.match(html, /data-art-full="1"/);
  assert.match(html, /Apri a tutto schermo/);
  assert.ok(!html.includes('<i>') && html.includes('&lt;i&gt;'));
  assert.ok(!html.includes('<iframe'));                                     // frames only via the DOM API
  assert.equal(inlineCardsHtml([MD], { t, escHtml: esc, title: () => '' }), '');
  const pending = inlineCardsHtml([], { t, escHtml: esc, pending: true, title: () => '' });
  assert.match(pending, /art-inline--pending/);
  assert.match(pending, /Sto preparando la scheda/);
});

test('the signature changes with the cards, the theme and the language', () => {
  const a = inlineCardsHtml([UI], { t, escHtml: esc, theme: 'light', lang: 'it', title: () => '' });
  const b = inlineCardsHtml([{ ...UI, version: 3 }], { t, escHtml: esc, theme: 'light', lang: 'it', title: () => '' });
  const c = inlineCardsHtml([UI], { t, escHtml: esc, theme: 'dark', lang: 'it', title: () => '' });
  const s = h => /data-art-sig="([^"]+)"/.exec(h)[1];
  assert.notEqual(s(a), s(b));
  assert.notEqual(s(a), s(c));
  assert.equal(sig('abc'), sig('abc'));
  assert.notEqual(sig('abc'), sig('abd'));
});

test('a card being written: a running mostra_ui and no card yet', () => {
  const run = [{ kind: 'tool', name: 'mostra_ui', status: 'running' }];
  assert.equal(cardPending(run, []), true);
  assert.equal(cardPending(run, [UI]), false);
  assert.equal(cardPending([{ kind: 'tool', name: 'mostra_ui', status: 'ok' }], []), false);
  assert.equal(cardPending([{ kind: 'tool', name: 'web_search', status: 'running' }], []), false);
});

test('the fallback text is the card\'s own plain answer', () => {
  assert.equal(cardText(JSON.stringify({ openui: 'x', testo: 'Tre task oggi.' })), 'Tre task oggi.');
  assert.equal(cardText('nope'), '');
});

test('the inline frame gets exactly the panel\'s sandbox and is built with the DOM API', () => {
  const src = read('../js/chat/artifacts-panel.js');
  const block = src.slice(src.indexOf('function loadInline'), src.indexOf('function inlineFallback'));
  assert.match(block, /createElement\('iframe'\)/);
  assert.match(block, /setAttribute\('sandbox', IFRAME_SANDBOX\)/);
  assert.match(block, /setAttribute\('referrerpolicy', 'no-referrer'\)/);
  assert.ok(!/allow-same-origin|allow-popups|allow-top-navigation|allow-forms/.test(src));
});

test('patchLive keeps the live avatar <eri-orb> node across a streamed frame', () => {
  // No DOM in node: the live-DOM half of this module is read, not executed
  // (same approach as the iframe-sandbox check above). It guards the exact
  // regression — the avatar node being swapped for a fresh one on every
  // streamed delta, which restarts js/orb.js's motion and reallocates its
  // canvas, and was the cause of the "speaking" orb stuttering on web.
  const src = read('../js/chat/inline-cards.js');
  const fn = src.slice(src.indexOf('export function patchLive'));
  assert.match(fn, /:scope > \.chat-msg-who > \.chat-msg-av > eri-orb/);
  assert.match(fn, /newOrb\.replaceWith\(oldOrb\)/);
});

test('a new card does not open the panel (it is already in the message)', () => {
  const s = new ArtifactPanelState();
  s.setConversation('c1');
  assert.equal(s.follow(UI), false);
  assert.equal(s.open, false);
  assert.equal(s.follow(MD), true);                       // any other type still opens it
  s.show(UI.id, 2);
  assert.equal(s.follow({ ...UI, version: 3 }), true);    // shown in the panel: followed
});
