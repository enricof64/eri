// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the progress-list model (SPEC §312.5b): `node --test mem0-dashboard/tests/progress.test.mjs`.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { cleanList, counters, footer, ordered, visible, changed, snapshot, motion, stateText, liveKey, finished } from '../js/chat/progress.js';
import { progressListHtml } from '../js/chat/progress-ui.js';

const L = (specs) => cleanList({ type: 'progress_list', title: 'Books', items: specs.map(([id, status, extra], i) => ({ id, label: `Item ${i}`, status, ...(extra || {}) })) });

test('cleanList: closed vocabulary, unique ids, clamped progress, caps', () => {
  assert.equal(cleanList({ type: 'x', items: [] }), null);
  assert.equal(cleanList(null), null);
  const l = cleanList({ type: 'progress_list', items: [{ id: 'a', status: 'weird', progress: 7 }, { id: 'a', status: 'done' },
    { id: 'b', status: 'downloading', progress: -1 }, { id: 'c', status: 'done', progress: null }, 'junk'] });
  assert.deepEqual(l.items.map(i => [i.id, i.status, i.progress]), [['a', 'queued', 1], ['b', 'downloading', 0], ['c', 'done', null]]);
  assert.equal(cleanList({ type: 'progress_list', items: Array.from({ length: 300 }, (_, i) => ({ id: i })) }).items.length, 200);
});

test('counters: found counts as in progress; order and zero-hiding', () => {
  const l = L([['1', 'done'], ['2', 'done'], ['3', 'searching'], ['4', 'found'], ['5', 'not_found'], ['6', 'failed'], ['7', 'queued'], ['8', 'skipped'], ['9', 'needs_action']]);
  assert.deepEqual(counters(l.items), [
    { key: 'done', n: 2 }, { key: 'progress', n: 2 }, { key: 'queued', n: 1 }, { key: 'not_found', n: 1 },
    { key: 'needs_action', n: 1 }, { key: 'failed', n: 1 }, { key: 'skipped', n: 1 }]);
  assert.deepEqual(counters(L([['1', 'done']]).items), [{ key: 'done', n: 1 }]);
});

test('attention first (failed, needs_action, not_found), collapse after 8, footer', () => {
  const l = L([['a', 'done'], ['b', 'not_found'], ['c', 'done'], ['d', 'failed'], ['e', 'needs_action'], ['f', 'done'], ['g', 'done'], ['h', 'done'], ['i', 'done'], ['j', 'done']]);
  assert.deepEqual(ordered(l.items).slice(0, 3).map(i => i.id), ['d', 'e', 'b']);
  assert.equal(visible(l.items, false).length, 8);
  assert.equal(visible(l.items, true).length, 10);
  assert.equal(visible(l.items.slice(0, 8), false).length, 8);
  assert.deepEqual(footer(l.items), { done: 7, total: 10, review: 3, finished: true });
  assert.equal(finished(L([['a', 'done'], ['b', 'searching']]).items), false);
});

test('settled animation plays once: only rows whose status changed; first render is static', () => {
  const a = L([['1', 'searching'], ['2', 'queued']]).items;
  assert.equal(changed(null, a).size, 0);
  assert.equal(changed(new Map(), a).size, 0);
  const b = L([['1', 'done'], ['2', 'queued']]).items;
  assert.deepEqual([...changed(snapshot(a), b)], ['1']);
  assert.equal(changed(snapshot(b), b).size, 0);
});

test('motion: reduced motion always wins; unknown preference is playful', () => {
  assert.equal(motion('calm', true), 'off');
  assert.equal(motion('playful', true), 'off');
  assert.equal(motion('calm', false), 'calm');
  assert.equal(motion('off', false), 'off');
  assert.equal(motion('nonsense', false), 'playful');
  assert.equal(motion(undefined, false), 'playful');
});

test('state text and the live-region key change with counters, not with progress ticks', () => {
  assert.deepEqual(stateText({ status: 'downloading', progress: 0.456 }), { pct: 46 });
  assert.deepEqual(stateText({ status: 'downloading', progress: null }), { key: 'downloading' });
  const a = L([['1', 'downloading', { progress: 0.1 }]]).items;
  const b = L([['1', 'downloading', { progress: 0.6 }]]).items;
  assert.equal(liveKey(a), liveKey(b));
  assert.notEqual(liveKey(a), liveKey(L([['1', 'done']]).items));
});

test('html: escapes labels, reflects state classes, bar only while downloading, a11y hooks', () => {
  const t = (k, p) => k + (p ? JSON.stringify(p) : '');
  const escHtml = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const l = cleanList({ type: 'progress_list', title: '<b>x</b>', items: [
    { id: 'a', label: '<script>', status: 'downloading', progress: 0.5 }, { id: 'b', label: 'B', status: 'failed', detail: 'boom' }] });
  const html = progressListHtml(l, { key: 'k1', expanded: false, prev: snapshot([{ id: 'a', status: 'searching' }, { id: 'b', status: 'failed' }]), mode: 'calm', techOpen: false, raw: '{"a":1}' }, { t, escHtml });
  assert.ok(!html.includes('<script>') && html.includes('&lt;script&gt;'));
  assert.ok(html.includes('chat-pl-s-downloading is-new'));
  assert.ok(html.includes('chat-pl-row--fail'));
  assert.ok(html.includes('role="progressbar"') && html.includes('aria-valuenow="50"'));
  assert.ok(html.includes('role="status" aria-live="polite"'));
  assert.ok(html.includes('data-anim="calm"'));
  assert.ok(html.indexOf('chat-pl-s-failed') < html.indexOf('chat-pl-s-downloading'));     // attention first
  assert.ok(!html.includes('data-pl-toggle'));                                           // 2 rows: no collapse
  assert.ok(html.includes('<details class="chat-pl-tech" data-step-key="k1:tech">'));          // technical details closed
});
