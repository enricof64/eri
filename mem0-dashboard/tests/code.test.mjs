// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the web chat's ERI Code helpers (js/chat/code.js). Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as C from '../js/chat/code.js';

const RUN = [
  { seq: 1, type: 'created', mode: 'worktree', branch: 'eri/code/demo' },
  { seq: 2, type: 'user_message', text: 'Add a slugify helper', delivery: 'prompt' },
  { seq: 3, type: 'status', status: 'running' },
  { seq: 4, type: 'text_delta', delta: 'Looking ' },
  { seq: 5, type: 'text_delta', delta: 'around.' },
  { seq: 6, type: 'step', step: { id: 't5', kind: 'text', text: 'Looking around.' } },
  { seq: 7, type: 'step', step: { id: 'c1', kind: 'tool', name: 'bash', args: 'pytest -q', status: 'running' } },
  { seq: 8, type: 'terminal', tool_call_id: 'c1', text: '..F' },
  { seq: 9, type: 'step', step: { id: 'c1', kind: 'tool', name: 'bash', args: 'pytest -q', status: 'error', ms: 900, error: '1 failed' } },
  { seq: 10, type: 'terminal', tool_call_id: 'c1', text: '..F\n1 failed', final: true },
  { seq: 11, type: 'file_changed', path: 'src/text.py', added: 4, removed: 1, status: 'modified' },
  { seq: 12, type: 'usage', llm_calls: 3, input: 1200, output: 300, cache_read: 800 },
];

test('the stream builds the turn, the terminal and the files', () => {
  const s = C.reduceAll(C.newLive(), RUN);
  assert.equal(s.seq, 12);
  assert.equal(s.status, 'running');
  assert.equal(s.turns.length, 1);
  const t = s.turns[0];
  assert.equal(t.user, 'Add a slugify helper');
  assert.equal(t.text, '');                       // flushed into the text step
  assert.deepEqual(t.steps.map(x => x.kind), ['text', 'tool']);
  assert.equal(t.steps[1].status, 'error');
  assert.ok(C.running(s));
  assert.deepEqual(s.terminals, [{ id: 'c1', command: 'pytest -q', text: '..F\n1 failed', final: true }]);
  assert.equal(s.files['src/text.py'].added, 4);
  assert.equal(s.usage.llm_calls, 3);
});

test('replayed events after a reconnect are ignored', () => {
  const once = C.reduceAll(C.newLive(), RUN);
  assert.deepEqual(C.reduceAll(once, RUN.slice(-4)), once);
});

test('approvals, loop warning and done', () => {
  let s = C.reduceAll(C.newLive(), RUN);
  s = C.reduce(s, { seq: 13, type: 'approval_pending', request_id: 'r1', reason: 'package install', tool: 'bash', args: 'pip install rich' });
  assert.equal(s.status, 'waiting_approval');
  assert.deepEqual(C.pendingKeys({ status: 'running' }, s, false), ['r1']);
  s = C.reduce(s, { seq: 14, type: 'approval_resolved', request_id: 'r1', approved: false });
  assert.deepEqual(s.pending, []);
  assert.equal(s.resolved.r1, false);
  s = C.reduce(s, { seq: 15, type: 'step', step: { id: 'loop-bash', kind: 'loop_detected', tool: 'bash', count: 3 } });
  s = C.reduce(s, { seq: 16, type: 'done', status: 'loop', text: 'I stopped.', files: [
    { path: 'src/text.py', added: 5, removed: 1, status: 'modified' }, { path: 'tests/test_text.py', added: 9, removed: 0, status: 'added' }] });
  const t = s.turns[0];
  assert.equal(t.outcome, 'loop');
  assert.equal(t.text, 'I stopped.');
  assert.equal(t.steps.at(-1).kind, 'loop_detected');
  assert.deepEqual(Object.keys(s.files).sort(), ['src/text.py', 'tests/test_text.py']);
  assert.equal(s.status, 'idle');
  assert.equal(C.running(s), false);
});

test('a follow-up opens a new turn; check and finish', () => {
  let s = C.reduceAll(C.newLive(), RUN);
  s = C.reduce(s, { seq: 13, type: 'user_message', text: 'also handle accents', delivery: 'follow_up' });
  assert.equal(s.turns[0].outcome, C.CONTINUED);
  assert.equal(s.turns[1].outcome, null);
  s = C.reduce(s, { seq: 14, type: 'done', status: 'ok', text: 'Done.', files: [] });
  s = C.reduce(s, { seq: 15, type: 'check', ok: true, rc: 0, output: '5 passed' });
  assert.equal(s.check.ok, true);
  s = C.reduce(s, { seq: 16, type: 'finished', action: 'keep', branch: 'eri/code/demo', commit: 'abc123' });
  assert.equal(s.status, 'finished');
  assert.equal(C.effectiveStatus({ status: 'idle' }, s), 'finished');
});

test('brain-assist status wins where the runner knows nothing', () => {
  const live = C.newLive();
  assert.equal(C.effectiveStatus({ status: 'pending_approval' }, live), 'pending_approval');
  assert.deepEqual(C.pendingKeys({ status: 'pending_approval' }, live, true), [C.START, C.PR]);
  assert.equal(C.isActive({ status: 'pending_approval' }, live), false);
  assert.equal(C.isActive({ status: 'queued' }, live), true);
});

test('approval view: the web only shows, the phone decides', () => {
  const now = 1_000_000;
  assert.deepEqual(C.approvalView(null, null, now), { state: 'preparing' });
  assert.deepEqual(C.approvalView('a1', null, now), { state: 'waiting', id: 'a1' });       // 403: not an approver
  assert.equal(C.approvalView('a1', { status: 'pending', expires: 2000 }, now).state, 'waiting');
  assert.deepEqual(C.approvalView('a1', { status: 'denied' }, now), { state: 'decided', status: 'denied', id: 'a1' });
  assert.equal(C.approvalView('a1', { status: 'pending', expires: 500 }, now).status, 'expired');
});

test('forge targets from the capabilities', () => {
  assert.deepEqual(C.forgeTargets(null, 'pr'), []);
  const caps = { providers: {
    github: { connected: true, usable: true, push: true, pr: true, create_repo: true, connections: [{ id: 'c1', label: 'Work', login: 'demo-user' }] },
    forgejo: { connected: true, usable: false, push: false, pr: false, create_repo: false, connections: [{ id: 'c2' }] } },
  finish_actions: { worktree: ['keep', 'discard', 'pr'], new: ['keep', 'discard', 'publish'], direct: ['keep', 'discard'] } };
  assert.deepEqual(C.forgeTargets(caps, 'pr').map(x => [x.provider, x.id]), [['github', 'c1']]);
  assert.deepEqual(C.forgeTargets(caps, 'publish').map(x => x.id), ['c1']);
  assert.equal(C.forgeAction('worktree'), C.PR);
  assert.equal(C.forgeAction('new'), C.PUBLISH);
  assert.equal(C.forgeAction('direct'), null);
  assert.ok(C.offers(caps, 'new', 'publish'));
  assert.ok(!C.offers(caps, 'direct', 'pr'));
  assert.ok(C.offers(null, 'direct', 'pr'));
  assert.deepEqual(C.pendingKeys({ status: 'idle' }, C.newLive(), 'publish'), ['publish']);
});

test('slugs', () => {
  assert.equal(C.slugify('  My New Tool! '), 'my-new-tool');
  assert.ok(C.validSlug('demo-2'));
  assert.ok(!C.validSlug('-demo'));
  assert.ok(!C.validSlug(''));
});

test('SSE parser: events across chunks, pings, comments', () => {
  const p = new C.SseParser();
  const out = [
    ...p.push(': open\n\nid: 4\nda'),
    ...p.push('ta: {"seq":4}\n\n: ping\n\nid: 5\ndata: a\ndata: b\n'),
    ...p.push('\n'),
  ];
  assert.deepEqual(out, [
    { type: 'event', id: '4', data: '{"seq":4}' },
    { type: 'ping' },
    { type: 'event', id: '5', data: 'a\nb' },
  ]);
});

const DIFF = `diff --git a/src/text.py b/src/text.py
index 1111111..2222222 100644
--- a/src/text.py
+++ b/src/text.py
@@ -1,3 +1,4 @@
 import re
-def slug(s):
+def slugify(s):
+    s = s.lower()
     return s
diff --git a/tests/test_text.py b/tests/test_text.py
new file mode 100644
--- /dev/null
+++ b/tests/test_text.py
@@ -0,0 +1,2 @@
+def test_slugify():
+    assert True
diff --git a/old.txt b/old.txt
deleted file mode 100644
--- a/old.txt
+++ /dev/null
@@ -1 +0,0 @@
-bye
\\ No newline at end of file
diff --git a/logo.png b/logo.png
Binary files a/logo.png and b/logo.png differ
`;

test('diff parser: files, statuses, counts, line numbers', () => {
  const f = C.parseDiff(DIFF);
  assert.deepEqual(f.map(x => x.path), ['src/text.py', 'tests/test_text.py', 'old.txt', 'logo.png']);
  assert.deepEqual(f.map(x => x.status), ['modified', 'added', 'deleted', 'modified']);
  assert.deepEqual(f.map(x => [x.added, x.removed]), [[2, 1], [2, 0], [0, 1], [0, 0]]);
  assert.ok(f[3].binary);
  const l = f[0].lines;
  assert.equal(l[0].kind, 'hunk');
  assert.deepEqual([l[1].kind, l[1].oldNo, l[1].newNo], ['ctx', 1, 1]);
  assert.deepEqual([l[2].kind, l[2].oldNo, l[2].text], ['del', 2, 'def slug(s):']);
  assert.deepEqual([l[3].kind, l[3].newNo], ['add', 2]);
  assert.equal(l.at(-1).newNo, 4);
  assert.equal(f[2].lines.at(-1).kind, 'meta');
});

test('diff parser: a huge file is cut, an empty diff is empty', () => {
  const big = 'diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -0,0 +1,5000 @@\n'
    + Array.from({ length: 5000 }, (_, i) => `+l${i}`).join('\n');
  const f = C.parseDiff(big)[0];
  assert.equal(f.added, 5000);
  assert.equal(f.lines.length, C.MAX_LINES_PER_FILE);
  assert.equal(f.hidden, 5001 - C.MAX_LINES_PER_FILE);
  assert.deepEqual(C.parseDiff(''), []);
});

// ── P3: queue, budget, context, workspace, error codes, maintenance ─────────

test('queued status carries position and length, cleared when running and on done', () => {
  let s = C.reduce(C.newLive(), { seq: 1, type: 'status', status: 'queued', position: 2, length: 3 });
  assert.equal(s.position, 2);
  assert.equal(s.queueLength, 3);
  assert.deepEqual(C.queueView({ status: 'idle' }, s), { position: 2, length: 3 });
  s = C.reduce(s, { seq: 2, type: 'status', status: 'running' });
  assert.equal(s.position, null);
  assert.equal(s.queueLength, null);
  assert.equal(C.queueView({ status: 'running' }, s), null);
  // fallback to the session object
  assert.deepEqual(C.queueView({ status: 'queued', queue: { position: 1, length: 4 } }, C.newLive()), { position: 1, length: 4 });
});

test('usage events feed the budget bar; the session object is the fallback', () => {
  const s = C.reduce(C.newLive(), { seq: 1, type: 'usage', llm_calls: 20, input: 40000, output: 5000, cache_read: 0,
    prompt_llm_calls: 12, prompt_elapsed_s: 190, budget: { wall_s: 1200, max_llm_calls: 60 } });
  const b = C.budgetView({}, s);
  assert.equal(b.calls, 12);
  assert.equal(b.maxCalls, 60);
  assert.equal(b.text, 'LLM 12/60 · 3:10 / 20:00 · 45k token');
  assert.equal(b.pct, 20);
  // a later usage event without budget keeps the known budget
  const s2 = C.reduce(s, { seq: 2, type: 'usage', llm_calls: 21, prompt_llm_calls: 13, prompt_elapsed_s: 200 });
  assert.equal(C.budgetView({}, s2).maxCalls, 60);
  const fromSession = C.budgetView({ budget: { wall_s: 600, max_llm_calls: 0, prompt_llm_calls: 0, prompt_elapsed_s: 300 } }, C.newLive());
  assert.equal(fromSession.pct, 50);
  assert.equal(C.budgetView({}, C.newLive()), null);
});

test('duration and token formatting', () => {
  assert.equal(C.fmtDuration(0), '0:00');
  assert.equal(C.fmtDuration(3700), '1:01:40');
  assert.equal(C.fmtTokens(900), '900');
  assert.equal(C.fmtTokens(1250000), '1.3M');
});

test('context and workspace events', () => {
  let s = C.reduce(C.newLive(), { seq: 1, type: 'context', sessions: 2, graph: true, lessons: 1, doc: false, chars: 5000 });
  assert.deepEqual(C.contextParts(s.context).map(x => x.key),
    ['tab.chat.code.context.sessions', 'tab.chat.code.context.graph', 'tab.chat.code.context.lessons']);
  assert.equal(C.contextParts(s.context)[0].params.count, 2);
  assert.deepEqual(C.contextParts(null), []);
  assert.equal(C.isParked({ parked: true }, s), true);
  s = C.reduce(s, { seq: 2, type: 'workspace', state: 'restored' });
  assert.equal(C.isParked({ parked: true }, s), false);
  s = C.reduce(s, { seq: 3, type: 'workspace', state: 'bogus' });
  assert.equal(s.workspace, 'restored');
});

test('done keeps the error code; codes map to translation keys; resume', () => {
  let s = C.reduceAll(C.newLive(), [
    { seq: 1, type: 'user_message', text: 'go' },
    { seq: 2, type: 'status', status: 'running' },
    { seq: 3, type: 'done', status: 'interrupted', error: 'runner restarted', error_code: 'runner.restart' },
  ]);
  assert.equal(s.turns[0].errorCode, 'runner.restart');
  assert.equal(C.errorKey('runner.restart'), 'tab.chat.code.err.runner_restart');
  assert.equal(C.errorKey('code.disk_low'), 'tab.chat.code.err.disk_low');
  assert.equal(C.errorKey('something.else'), null);
  assert.equal(C.errorKey('toString'), null);
  assert.equal(C.canResume({ status: 'idle' }, s), true);
  // the server's flag alone is enough (e.g. after a reload with no turns)
  assert.equal(C.canResume({ status: 'idle', resumable: true }, C.newLive()), true);
  assert.equal(C.canResume({ status: 'finished', resumable: true }, C.newLive()), false);
  s = C.reduce(s, { seq: 4, type: 'status', status: 'running' });
  assert.equal(C.canResume({ status: 'running', resumable: true }, s), false);
});

test('cost text of a session', () => {
  assert.equal(C.costText({ cost: { amount: 0.5, currency: 'USD', estimated: true } }, 'en'), '≈ $0.50');
  assert.equal(C.costText({ cost: null }, 'en'), '');
  assert.equal(C.costText({}, 'en'), '');
});

test('maintenance view and gc body', () => {
  const v = C.maintenanceView({
    disk: { path: '/projects', free_gb: 20, total_gb: 100, min_free_gb: 10, ok: true },
    gc: { days: 14, enabled: true, last_run: 1000, last_result: null },
    stale: [
      { id: 'a1', title: 'Demo', branch: 'eri/code/a', age_days: 20, dirty: false, unpushed: 0, action: 'park' },
      { id: 'b2', title: 'Other', branch: 'eri/code/b', age_days: 30, dirty: false, unpushed: 3, action: 'needs_approval' },
      { id: 'c3', path: 'x', age_days: 40, dirty: true, unpushed: 0, action: 'weird' },
    ],
  });
  assert.equal(v.disk.pct, 80);
  assert.equal(v.gc.days, 14);
  assert.deepEqual(v.stale.map(x => x.action), ['park', 'needs_approval', 'skip_dirty']);
  assert.deepEqual(v.stale.map(x => x.selectable), [false, true, false]);
  assert.equal(v.stale[0].key, 'tab.chat.code.maint.action.park');
  assert.deepEqual(C.gcBody(v, []), {});
  // only rows that need approval can be listed
  assert.deepEqual(C.gcBody(v, ['a1', 'b2', 'b2', 'zz']), { delete_branches: ['b2'] });
  assert.deepEqual(C.gcResult({ status: 'approval_pending', approval_id: 'ap1' }), { pending: true, approvalId: 'ap1' });
  assert.deepEqual(C.gcResult({ parked: ['a1'], deleted: [], skipped: [{ id: 'c3', reason: 'dirty' }] }),
    { pending: false, parked: 1, deleted: 0, skipped: 1 });
  assert.equal(C.maintenanceView({}).disk, null);
});

test('an empty session waits for its first message (SPEC §28.5)', () => {
  const s = { id: 's1', status: 'idle', awaiting_first_message: true };
  assert.equal(C.awaitingFirstMessage(s, C.newLive()), true);
  assert.equal(C.awaitingFirstMessage(s, C.reduceAll(C.newLive(), [{ seq: 1, type: 'created' }])), true);
  const sent = C.reduceAll(C.newLive(), [{ seq: 2, type: 'user_message', text: 'Add tests', delivery: 'prompt' }]);
  assert.equal(C.awaitingFirstMessage(s, sent), false);
  assert.equal(C.awaitingFirstMessage({ ...s, awaiting_first_message: false }, C.newLive()), false);
  assert.equal(C.awaitingFirstMessage(null, null), false);
});

test('SPEC §203: the crash offer is an approval of the advisor_crash tool, kept whole by the reducer', () => {
  let s = C.newLive();
  s = C.reduce(s, { seq: 1, type: 'approval_pending', request_id: 'r9', reason: 'the local model is struggling: 3 failed edits',
    tool: 'advisor_crash', args: 'Turn on a paid API advisor?' });
  const p = s.pending[0];
  assert.equal(C.isAdvisorOffer(p), true);
  assert.equal(C.isAdvisorOffer({ tool: 'bash' }), false);
  assert.equal(C.isAdvisorOffer(null), false);
  assert.equal(s.status, 'waiting_approval');
});
