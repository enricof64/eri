// SPDX-License-Identifier: MPL-2.0
// ERI Code live activity and the QuERI banner (SPEC §90). Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as C from '../js/chat/code.js';
import { QUERI_ROWS, queriSvg } from '../js/chat/queri.js';

test('the latest activity is kept; idle and done clear it', () => {
  C.setActivityClock(() => 100000);
  let s = C.reduce(C.newLive(), { seq: 1, type: 'user_message', text: 'Fix the login' });
  s = C.reduce(s, { seq: 2, type: 'activity', phase: 'tool', tool: 'bash', args: 'pytest -q', elapsed_ms: 1500 });
  assert.equal(s.activity.tool, 'bash');
  assert.equal(s.activity.receivedAt, 100000);
  assert.equal(C.activityElapsed(s.activity, 103000), 4500);
  assert.equal(C.reduce(s, { seq: 3, type: 'activity', phase: 'idle' }).activity, null);
  assert.equal(C.reduce(s, { seq: 3, type: 'done', status: 'ok', text: 'ok' }).activity, null);
  // a replayed (older) event changes nothing
  assert.equal(C.reduce(s, { seq: 2, type: 'activity', phase: 'idle' }).activity.tool, 'bash');
  C.setActivityClock(null);
});

test('activityView says the phase and its numbers', () => {
  const now = 50000;
  const gen = C.activityView({ phase: 'generating', elapsed_ms: 4200, receivedAt: now,
    llm: { tps: 64.2, tokens: 380, think_tokens: 120, ttft_ms: 3400 } }, now);
  assert.equal(gen.orb, 'speaking');
  assert.equal(gen.elapsed, '4.2 s');
  assert.deepEqual(gen.numbers, ['64 tok/s', '500 tok', 'ttft 3.4 s']);
  const pf = C.activityView({ phase: 'prefill', elapsed_ms: 0, receivedAt: now,
    llm: { prefill: { done: 6000, total: 10000, rate: 1000, estimated: true }, slots: { busy: 1, total: 2 } } }, now);
  assert.equal(pf.numbers[0], '6k/~10k tok');
  assert.deepEqual(pf.numbers[2], { key: 'slots', params: { busy: 1, total: 2 } });
  const q = C.activityView({ phase: 'queued', position: 2, length: 2, receivedAt: now,
    ahead: [{ kind: 'code', own: false, state: 'running' }] }, now);
  assert.deepEqual(q.title, { key: 'queued_pos', params: { n: 2, total: 2 } });
  assert.deepEqual(q.numbers[0], { key: 'ahead_first', params: { who: null, running: true } });
  const r = C.activityView({ phase: 'retrying', attempt: 1, max: 3, delay_ms: 8000, elapsed_ms: 3000, receivedAt: now, error: '502' }, now);
  assert.equal(r.orb, 'error');
  assert.deepEqual(r.numbers, [{ key: 'retry_in', params: { t: '5 s' } }, '502']);
  assert.equal(C.activityView(null, now), null);
});

test('numbers read like a terminal', () => {
  assert.equal(C.fmtTok(950), '950');
  assert.equal(C.fmtTok(1234), '1.2k');
  assert.equal(C.fmtTok(15098), '15k');
  assert.equal(C.fmtElapsed(400), '0.4 s');
  assert.equal(C.fmtElapsed(75000), '1:15');
  assert.equal(C.fmtRate(7.46), '7.5 tok/s');
  assert.equal(C.lastCallText({ prompt: 15098, cached: 14565, completion: 193, ttft_ms: 1940, tps: 59.4 }),
    '↑15k (15k cache) · ↓193 · ttft 1.9 s · 59 tok/s');
});

test('the banner facts and QuERI', () => {
  const f = C.bannerFacts({ repo: 'acme', branch: 'eri/code/x', model: 'eri-high', full_access: true, host_tools: false });
  assert.equal(f.project, 'acme · eri/code/x');
  assert.equal(f.fullAccess, true);
  assert.equal(QUERI_ROWS.length, 25);
  assert.ok(QUERI_ROWS.every(r => r.length === 150));
  const svg = queriSvg();
  assert.match(svg, /^<svg class="code-queri" viewBox="0 0 25 25"/);
  assert.match(svg, /fill="#000000"/);
});

test('internet after a private read in the banner (SPEC §138)', () => {
  assert.equal(C.bannerFacts({ full_access: true }).net, null);
  assert.equal(C.bannerFacts({ net_access: { state: 'guarded' } }).net, 'guarded');
  let live = C.reduce(C.newLive(), { type: 'net_access', state: 'on', by: 'phone', at: 5 });
  assert.deepEqual(live.netAccess, { state: 'on', by: 'phone', at: 5 });
  assert.equal(C.bannerFacts({ net_access: { state: 'guarded' } }, null, live).net, 'on');
  live = C.reduce(live, { type: 'net_access', state: 'off' });
  assert.equal(C.netState({}, live), 'guarded');
  live = C.reduce(live, { type: 'approval_pending', request_id: 'r', reason: 'x', net_session: true });
  assert.equal(live.pending[0].net_session, true);
});

test('activityView carries the headlines of a long reasoning, the newest four (SPEC §195)', () => {
  const a = { phase: 'thinking', since: 1, llm: { tps: 20, think_tokens: 4000, lines: ['One line here', 'Two', '', 'Three', 'Four', 'Five', 7] } };
  const v = C.activityView(a, 5000);
  assert.deepEqual(v.lines, ['Two', 'Three', 'Four', 'Five']);
  assert.deepEqual(C.activityView({ phase: 'thinking', since: 1, llm: {} }, 5000).lines, []);
  assert.deepEqual(C.activityView({ phase: 'queued', since: 1 }, 5000).lines, []);
});

test('stripView: active sessions only, waiting first, true counts, nothing when idle', () => {
  const now = 1_000_000;
  const mk = (id, status, updated, o = {}) => ({ id, status, updated, title: `Task ${id}`, ...o });
  assert.equal(C.stripView([], now), null);
  assert.equal(C.stripView([mk('a', 'finished', 1), mk('b', 'idle', 1)], now), null);
  const v = C.stripView([mk('q', 'queued', 900), mk('r', 'running', 800), mk('w', 'waiting_approval', 700),
    mk('t', 'running', 999, { origin: 'cli' }), mk('d', 'finished', 999)], now);
  assert.deepEqual(v.tiles.map(x => x.id), ['w', 'r', 'q']);
  assert.deepEqual([v.running, v.waiting, v.queued, v.total, v.more], [1, 1, 1, 3, 0]);
  const many = Array.from({ length: 9 }, (_, i) => mk(`s${i}`, 'running', i));
  const m = C.stripView(many, now, 4);
  assert.equal(m.tiles.length, 4); assert.equal(m.more, 5); assert.equal(m.running, 9);
});
