// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the context ring (js/chat/context-ring.js) and of how ERI
// Code's stream feeds it (js/chat/code.js). Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as Ring from '../js/chat/context-ring.js';
import * as C from '../js/chat/code.js';
import { groupSteps } from '../js/chat/steps.js';

const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const tr = (k, p) => `${k}${p ? JSON.stringify(p) : ''}`;

test('token amounts read like Claude Code', () => {
  assert.equal(Ring.fmtK(84000), '84k');
  assert.equal(Ring.fmtK(200000), '200k');
  assert.equal(Ring.fmtK(950), '950');
  assert.equal(Ring.fmtK(1200000), '1.2M');
  assert.equal(Ring.fmtK(null), '');
});

test('green, amber, red', () => {
  assert.equal(Ring.tone(42), 'ok');
  assert.equal(Ring.tone(49.9), 'ok');
  assert.equal(Ring.tone(50), 'warn');
  assert.equal(Ring.tone(79), 'warn');
  assert.equal(Ring.tone(80), 'high');
  assert.equal(Ring.tone(100), 'high');
  // red from the engine's own threshold when known (Android ContextRingMath: same rules)
  assert.equal(Ring.tone(74, 75), 'warn');
  assert.equal(Ring.tone(75, 75), 'high');
  assert.equal(Ring.tone(85, 0), 'high');         // nonsense threshold: 80 %
  assert.equal(Ring.tone(79, 150), 'warn');
  assert.equal(Ring.redFrom(null), 80);
  assert.equal(Ring.thresholdPct(180000, 200000), 90);
  assert.equal(Ring.thresholdPct(null, 200000), null);
  // ERI Code: Pi compacts at 90 % of the window, so 85 % is still amber
  assert.equal(Ring.ringView({ used: 170000, window: 200000, threshold: 180000 }).tone, 'warn');
  assert.equal(Ring.ringView({ used: 181000, window: 200000, threshold: 180000 }).tone, 'high');
  assert.equal(Ring.ringView({ used: 150000, window: 200000, red_at: 75 }).tone, 'high');
});

test('the view: nothing known = no ring; used/window = the popover line', () => {
  assert.equal(Ring.ringView(null), null);
  assert.equal(Ring.ringView({ used: 10 }), null);
  const v = Ring.ringView({ used: 84000, window: 200000, percent: 42, threshold: 183616, estimated: false, compactions: 0 });
  assert.equal(v.pct, 42);
  assert.equal(v.tone, 'ok');
  assert.deepEqual(Ring.popoverLines(v), [
    { key: 'tab.chat.ctx.used', params: { used: '84k', window: '200k', pct: 42 } },
    { key: 'tab.chat.ctx.auto', params: { engine: 'Pi' } },
  ]);
  // no percent from the server: computed, capped at 100
  assert.equal(Ring.ringView({ used: 250000, window: 200000 }).pct, 100);
  // right after a compaction: an estimate, and the count
  const e = Ring.ringView({ used: 32000, window: 200000, percent: 16, estimated: true, compactions: 2 });
  assert.equal(Ring.popoverLines(e)[0].key, 'tab.chat.ctx.used_estimated');
  assert.deepEqual(Ring.popoverLines(e)[2], { key: 'tab.chat.ctx.compactions', params: { n: 2 } });
  // window known, usage not (yet)
  assert.equal(Ring.popoverLines(Ring.ringView({ used: null, window: 122880 }))[0].key, 'tab.chat.ctx.unknown');
});

test('markup: escaped, accessible, the compact button follows its state', () => {
  const v = Ring.ringView({ used: 170000, window: 200000 });
  const ring = Ring.ringHtml(v, { escHtml: esc, t: tr, act: { 'data-code-act': 'ctx-ring' }, open: true });
  assert.match(ring, /class="ctx-ring ctx-ring--high"/);
  assert.match(ring, /data-code-act="ctx-ring"/);
  assert.match(ring, /aria-expanded="true"/);
  assert.match(ring, />85%</);
  const pop = Ring.popoverHtml(v, { escHtml: esc, t: tr, compact: { act: { 'data-code-act': 'compact' }, disabled: false } });
  assert.match(pop, /role="dialog"/);
  assert.match(pop, /aria-valuenow="85"/);
  assert.match(pop, /data-code-act="compact">tab.chat.ctx.compact_now</);
  assert.match(Ring.popoverHtml(v, { escHtml: esc, t: tr, compact: { busy: true } }), / disabled>tab.chat.ctx.compacting</);
  assert.doesNotMatch(Ring.popoverHtml(v, { escHtml: esc, t: tr }), /ctx-pop-btn/);
  assert.equal(Ring.ringHtml(null, { escHtml: esc, t: tr }), '');
});

test('compaction dividers', () => {
  assert.deepEqual(Ring.compactionLine({ status: 'running' }), { key: 'tab.chat.ctx.div_running', params: {} });
  assert.deepEqual(Ring.compactionLine({ status: 'ok', reason: 'threshold', before: 150000, after: 32000 }),
    { key: 'tab.chat.ctx.div_auto', params: { before: '150k', after: '32k' } });
  assert.deepEqual(Ring.compactionLine({ status: 'ok', reason: 'manual', before: 6120, after: 20 }),
    { key: 'tab.chat.ctx.div_manual', params: { before: '6k', after: '20' } });
  assert.equal(Ring.compactionLine({ status: 'error', error: 'Already compacted' }).params.why, 'Already compacted');
});

const RUN = [
  { seq: 1, type: 'user_message', text: 'Refactor the parser', delivery: 'prompt' },
  { seq: 2, type: 'status', status: 'running' },
  { seq: 3, type: 'context_usage', used: 101000, window: 122880, percent: 82.2, threshold: 106496, estimated: false, compactions: 0 },
  { seq: 4, type: 'step', step: { id: 'compaction-4', kind: 'compaction', reason: 'threshold', status: 'running' } },
  { seq: 5, type: 'step', step: { id: 'compaction-4', kind: 'compaction', reason: 'threshold', status: 'ok', before: 108000, after: 21000 } },
  { seq: 6, type: 'context_usage', used: 21000, window: 122880, percent: 17.1, threshold: 106496, estimated: true, compactions: 1 },
];

test('ERI Code: the stream feeds the ring and the divider', () => {
  const mid = C.reduceAll(C.newLive(), RUN.slice(0, 4));
  // Pi compacts at 106496/122880 = 86.7 %: at 82 % the ring is still amber (red from the threshold)
  assert.equal(Ring.ringView(C.contextUsage({}, mid)).tone, 'warn');
  assert.equal(Ring.ringView({ ...C.contextUsage({}, mid), used: 107000, percent: 87.1 }).tone, 'high');
  assert.equal(C.compacting(mid), true);
  const s = C.reduceAll(C.newLive(), RUN);
  assert.equal(C.compacting(s), false);
  const cu = C.contextUsage({}, s);
  assert.equal(cu.used, 21000);
  assert.equal(cu.estimated, true);
  assert.equal(cu.compactions, 1);
  const rows = groupSteps(s.turns[0].steps);
  assert.deepEqual(rows.map(r => [r.type, r.status, r.before, r.after]), [['compaction', 'ok', 108000, 21000]]);
});

test('ERI Code: a reopened session shows its persisted value until the stream says more', () => {
  const session = { context_usage: { used: 84000, window: 200000, percent: 42, compactions: 0 } };
  assert.equal(C.contextUsage(session, C.newLive()).used, 84000);
  assert.equal(C.contextUsage({ context_usage: null }, C.newLive()), null);
  const live = C.reduceAll(C.newLive(), [RUN[2]]);
  assert.equal(C.contextUsage(session, live).used, 101000);
});

test('ERI Code: the compaction refusals have their own words', () => {
  for (const code of ['session.busy', 'compact.empty', 'compact.already', 'compact.failed']) assert.ok(C.errorKey(code), code);
});
