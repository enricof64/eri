// SPDX-License-Identifier: MPL-2.0
// SPEC §117: the consult card model and markup.
import test from 'node:test';
import assert from 'node:assert/strict';
const { consultModel, consultCardHtml, consultPanelHtml, consultGroupModel, consultGroupHtml } = await import('../js/chat/consult-card.js');

const running = {
  id: 'c1', kind: 'tool', name: 'consult_agent', status: 'running', agent: 'ERI Fiscale', at: 1_000_000,
  sub: [{ id: 'a', name: 'fisco_cerca', args: 'testo=TVA', status: 'ok', ms: 900 }, { id: 'b', name: 'fisco_leggi', args: 'id=12', status: 'running' }],
};

test('running: current call, elapsed from the start time', () => {
  const m = consultModel(running, 1_007_000);
  assert.equal(m.state, 'running'); assert.equal(m.elapsed, 7000);
  assert.equal(m.currentName, 'fisco_leggi'); assert.equal(m.currentArgs, 'id=12'); assert.ok(m.canOpen);
});

test('finished uses its own duration and keeps the thought; old servers have none', () => {
  const m = consultModel({ ...running, status: 'ok', ms: 12500, think: ' look it up ' }, 5);
  assert.equal(m.state, 'done'); assert.equal(m.elapsed, 12500); assert.equal(m.think, 'look it up');
  const old = consultModel({ kind: 'tool', status: 'error' });
  assert.equal(old.state, 'failed'); assert.equal(old.agent, '?'); assert.ok(!old.canOpen); assert.equal(old.elapsed, null);
});

test('card is collapsed by default, shows Open only with something to open, escapes names', () => {
  const html = consultCardHtml({ ...running, agent: 'A<b>' }, 'm1:0:0');
  assert.ok(html.startsWith('<details class="chat-consult chat-consult--running"'));
  assert.ok(!/ open[ >]/.test(html.split('>')[0]));
  assert.ok(html.includes('data-consult-open="m1:0:0"') && !html.includes('A<b>'));
  assert.ok(!consultCardHtml({ kind: 'tool', status: 'ok', agent: 'X' }, 'k2').includes('data-consult-open'));
});

test('panel shows the reasoning and every call', () => {
  const html = consultPanelHtml(consultModel({ ...running, status: 'ok', think: 'because <x>' }));
  assert.ok(html.includes('because &lt;x&gt;') && html.includes('fisco leggi') && html.includes('fisco cerca'));
});

test('a specialist that asked back shows «waiting» and its question; a resumed consult says «Continued»', () => {
  const waiting = consultModel({ ...running, status: 'ok', ms: 4000, waiting: 'Which year?' });
  assert.equal(waiting.state, 'waiting'); assert.equal(waiting.waiting, 'Which year?');
  const html = consultCardHtml({ ...running, status: 'ok', ms: 4000, waiting: 'Which <year>?' }, 'w1');
  assert.ok(html.includes('chat-consult--waiting') && html.includes('chat-consult-question') && !html.includes('<year>'));
  const resumed = consultModel({ kind: 'tool', status: 'running', agent: 'X', resumed: true });
  assert.equal(resumed.state, 'running'); assert.equal(resumed.resumed, true);
  assert.ok(consultCardHtml({ kind: 'tool', status: 'running', agent: 'X', resumed: true }, 'r1').includes('consult_continued'));
});

// ── the web on par with the phone, and past it (consulting an agent used to read «Asking an agent…»,
// «1 step so far · agent», with the card hidden in the collapsed fold) ─────────────────────────────
const { timelineModel, nowLine, consultNow } = await import('../js/chat/steps.js');

const unraid = {
  id: 't1-c9', kind: 'tool', name: 'consult_agent', status: 'running', agent: 'ERI Ops', at: 1_000_000,
  args: 'agent=ERI Ops question=Trova il piano nella cartella dei piani',
  sub: [{ id: 's1', name: 'mcp__server-ops__list_dir', args: 'path=/srv/repos/plans', status: 'ok', ms: 300 },
        { id: 's2', name: 'mcp__server-ops__read_file', args: 'path=/srv/repos/plans/rust-master-plan.md offset=22987', status: 'running' }],
};

test('the live line names the agent and what IT is doing, not the question ERI passed', () => {
  const v = nowLine([unraid]);
  assert.equal(v.kind, 'consult'); assert.equal(v.agent, 'ERI Ops');
  assert.equal(v.sub, 'mcp__server-ops__read_file'); assert.equal(v.detail, 'rust-master-plan.md');
  assert.equal(consultNow({ ...unraid, status: 'ok' }), null);
  assert.equal(nowLine([{ id: 'x', kind: 'tool', name: 'web_search', status: 'running', args: 'query=meteo' }]).kind, 'tool');
});

test('a consult is a card of its own, never folded; a turn with only a consult has no «1 step so far» fold', () => {
  const only = timelineModel([unraid]);
  assert.equal(only.work, null);
  assert.equal(only.consults.length, 1); assert.equal(only.consults[0].calls[0].agent, 'ERI Ops');
  const mixed = timelineModel([{ id: 'w', kind: 'tool', name: 'web_search', status: 'ok', ms: 5 }, unraid]);
  assert.equal(mixed.work.rows.length, 1); assert.equal(mixed.work.rows[0].name, 'web_search');
  assert.equal(mixed.work.current.agent, 'ERI Ops');           // the fold says «· ERI Ops», not «· agent»
  assert.equal(mixed.consults.length, 1);
});

test('the card says what was asked, the current call in words, how many calls, and offers Stop while running', () => {
  const m = consultModel(unraid, 1_042_000);
  assert.equal(m.question, 'Trova il piano nella cartella dei piani');
  assert.equal(m.currentHint, 'rust-master-plan.md');
  const html = consultCardHtml(unraid, 'm9:0:0');
  assert.ok(html.includes('chat-consult-asked') && html.includes('consult_asked'));
  assert.ok(html.includes('data-consult-stop') && html.includes('role="status"'));
  assert.ok(html.includes('consult_calls_n'));
  assert.ok(!consultCardHtml({ ...unraid, status: 'ok', ms: 5000 }, 'm9:0:1').includes('data-consult-stop'));
});

test('a failed consult shows its error and how many calls failed; the panel repeats the request', () => {
  const failed = { ...unraid, status: 'error', ms: 240000, error: 'timeout after 240 s',
    sub: [{ name: 'mcp__server-ops__read_file', status: 'error', error: 'host access unavailable' }] };
  const m = consultModel(failed);
  assert.equal(m.state, 'failed'); assert.equal(m.error, 'timeout after 240 s'); assert.equal(m.failedCalls, 1);
  const html = consultCardHtml(failed, 'f1');
  assert.ok(html.includes('timeout after 240 s') && html.includes('consult_failed_n'));
  const panel = consultPanelHtml(m);
  assert.ok(panel.includes('chat-consult-q') && panel.includes('Trova il piano') && panel.includes('role="alert"'));
  // a consult that only has the request to show can still be opened
  assert.ok(consultModel({ kind: 'tool', status: 'ok', agent: 'X', args: 'question=hi' }).canOpen);
});

test('the card wears a state chip for each of the four states', () => {
  for (const [step, st] of [[running, 'running'], [{ ...running, status: 'ok' }, 'done'], [{ ...running, status: 'error' }, 'failed'], [{ ...running, status: 'ok', waiting: 'Which?' }, 'waiting']]) {
    assert.ok(consultCardHtml(step, 'k').includes(`chat-consult-chip chat-consult-chip--${st}`), st);
  }
});

test('parallel consults: one header with counts, the group state follows the most urgent card', () => {
  const steps = [running, { ...running, agent: 'ERI Casa', status: 'ok', ms: 900 }, { ...running, agent: 'A<b>', status: 'error' }];
  const g = consultGroupModel(steps, 1_001_000);
  assert.deepEqual([g.count, g.running, g.done, g.failed, g.waiting, g.state], [3, 1, 1, 1, 0, 'running']);
  assert.equal(consultGroupModel([{ ...running, status: 'ok' }, { ...running, status: 'error' }]).state, 'failed');
  assert.equal(consultGroupModel([{ ...running, status: 'ok' }, { ...running, status: 'ok', waiting: 'q' }]).state, 'waiting');
  assert.equal(consultGroupModel([]).state, 'done');
  const html = consultGroupHtml(steps, i => `k${i}`);
  assert.ok(html.startsWith('<div class="chat-consult-group chat-consult-group--running"'));
  assert.equal((html.match(/<details class="chat-consult /g) || []).length, 3);
  assert.ok(!html.includes('A<b>'));
});

test('a single consult has no group header', () => {
  const html = consultGroupHtml([running], i => `k${i}`);
  assert.ok(html.startsWith('<details class="chat-consult ') && !html.includes('chat-consult-group'));
});

test('a finished consult previews the first lines of its answer and says why it was asked; unknown values stay hidden', () => {
  const done = { ...running, status: 'ok', ms: 900, answer_head: ' The balance is <b>1234</b> EUR. ', why: 'keyword' };
  const m = consultModel(done);
  assert.equal(m.answerHead, 'The balance is <b>1234</b> EUR.'); assert.equal(m.why, 'keyword');
  const html = consultCardHtml(done, 'k');
  assert.ok(html.includes('chat-consult-result') && html.includes('1234&lt;/b&gt;') && !html.includes('<b>1234'));
  assert.ok(html.includes('chat-consult-why'));
  assert.ok(consultPanelHtml(m).includes('chat-consult-why'));
  // still running, a waiting question or an old server: no preview, no line
  assert.equal(consultModel({ ...running, answer_head: 'x' }).answerHead, '');
  assert.equal(consultModel({ ...done, why: 'guess' }).why, '');
  const old = consultCardHtml({ ...running, status: 'ok' }, 'k');
  assert.ok(!old.includes('chat-consult-result') && !old.includes('chat-consult-why'));
});
