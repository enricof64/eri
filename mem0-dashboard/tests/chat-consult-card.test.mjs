// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §117: the consult card model and markup.
import test from 'node:test';
import assert from 'node:assert/strict';
const { consultModel, consultCardHtml, consultPanelHtml } = await import('../js/chat/consult-card.js');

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
