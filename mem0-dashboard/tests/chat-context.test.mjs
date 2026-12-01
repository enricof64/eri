// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of ERI Chat's context ring and condensation divider (SPEC §34):
// `node --test mem0-dashboard/tests/`. Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  chatUsage, chatRing, fmtTokens, chatPopoverLines, chatRingHtml, chatPopoverHtml,
  dividerAfter, dividerHtml, condenseErrorKey,
} from '../js/chat/chat-context.js';

const CTX = { used_tokens: 12400, window_tokens: 32768, percent: 37.8, condense_at: 0.75,
  condensed: false, auto: true, condensations: 0, model: 'eri-tastiera' };
const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;');
const t = (k, p) => k + (p ? JSON.stringify(p) : '');

test('the server context maps onto the ring shape', () => {
  assert.equal(chatUsage(null), null);
  assert.deepEqual(chatUsage(CTX), { used: 12400, window: 32768, percent: 37.8, threshold: 75, red_at: 75,
    estimated: false, compactions: 0 });
  const v = chatRing(CTX);
  assert.equal(v.pct, 38);
  assert.equal(v.tone, 'ok');
  assert.equal(chatRing({ ...CTX, percent: 62 }).tone, 'warn');
  assert.equal(chatRing({ ...CTX, percent: 91 }).tone, 'high');
  // red from the server's condense_at (75 %), not the generic 80 %: same rule as Android
  assert.equal(chatRing({ ...CTX, percent: 74.9 }).tone, 'warn');
  assert.equal(chatRing({ ...CTX, percent: 75 }).tone, 'high');
  assert.equal(chatRing({ ...CTX, percent: 61, condense_at: 0.6 }).tone, 'high');
  // nonsense threshold: the server default (75 %)
  assert.equal(chatRing({ ...CTX, percent: 76, condense_at: 0 }).tone, 'high');
  assert.equal(chatRing({ ...CTX, percent: 70, condense_at: 7 }).tone, 'warn');
  assert.equal(chatRing({ used_tokens: 10 }), null);           // no window: no ring
});

test('token counts are short and localised', () => {
  assert.equal(fmtTokens(12400, 'it'), '12,4k');
  assert.equal(fmtTokens(12400, 'en'), '12.4k');
  assert.equal(fmtTokens(32768, 'it'), '32,8k');
  assert.equal(fmtTokens(128000, 'it'), '128k');
  assert.equal(fmtTokens(3000, 'it'), '3k');
  assert.equal(fmtTokens(950, 'it'), '950');
  assert.equal(fmtTokens(null), '');
});

test('popover lines: numbers, automatic threshold, condensations', () => {
  const lines = chatPopoverLines(CTX, 'it');
  assert.deepEqual(lines[0], { key: 'tab.chat.context.used',
    params: { used: '12,4k', window: '32,8k', pct: 38 } });
  assert.deepEqual(lines[1], { key: 'tab.chat.context.auto_at', params: { pct: 75 } });
  assert.equal(lines.length, 2);
  const more = chatPopoverLines({ ...CTX, estimated: true, auto: false, condensations: 2 }, 'en');
  assert.equal(more[0].key, 'tab.chat.context.used_estimated');
  assert.equal(more[1].key, 'tab.chat.context.auto_off');
  assert.deepEqual(more[2], { key: 'tab.chat.context.condensed_n', params: { n: 2 } });
});

test('markup: ring button, popover with «Condensa ora», nothing without data', () => {
  assert.equal(chatRingHtml(null, { escHtml: esc, t }), '');
  const ring = chatRingHtml(CTX, { escHtml: esc, t, open: true });
  assert.match(ring, /data-act="ctx"/);
  assert.match(ring, /aria-expanded="true"/);
  assert.match(ring, /ctx-ring--ok/);
  const pop = chatPopoverHtml(CTX, { escHtml: esc, t, lang: 'it' });
  assert.match(pop, /data-act="ctx-condense"/);
  assert.match(pop, /aria-valuenow="38"/);
  assert.doesNotMatch(pop, /disabled/);
  assert.match(chatPopoverHtml(CTX, { escHtml: esc, t, busy: true }), /disabled>tab\.chat\.context\.condensing/);
});

test('the divider goes after the last condensed message, when it is loaded', () => {
  const msgs = [{ id: 'u1' }, { id: 'a1' }, { id: 'u2' }, { id: 'a2' }];
  assert.equal(dividerAfter(msgs, { ...CTX, condensed: true, upto_id: 'a1' }), 'a1');
  assert.equal(dividerAfter(msgs, { ...CTX, condensed: true, upto_id: 'older' }), null);
  assert.equal(dividerAfter(msgs, { ...CTX, condensed: false, upto_id: 'a1' }), null);
  assert.equal(dividerAfter(msgs, null), null);
  assert.match(dividerHtml({ escHtml: esc, t }), /role="separator"/);
});

test('errors of «Condensa ora» have their own messages', () => {
  assert.equal(condenseErrorKey('context.nothing_to_condense'), 'tab.chat.context.err_nothing');
  assert.equal(condenseErrorKey('context.busy'), 'tab.chat.context.err_busy');
  assert.equal(condenseErrorKey('history.read_only'), 'tab.chat.read_only');
  assert.equal(condenseErrorKey('context.condense_failed'), 'tab.chat.context.err_failed');
});
