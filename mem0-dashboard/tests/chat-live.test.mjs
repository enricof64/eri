// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §153: results live in an open chat, visible progress, sources at the right spot.
import test from 'node:test';
import assert from 'node:assert/strict';
import { nowLine, argsHint, stepsSummary, fmtTurn, isCardRow } from '../js/chat/steps.js';
import { TurnState, adoptsResearchTurn, isServerTurn, liveCheck, shownSeq } from '../js/chat/stream.js';
import { sourceList, sourceDocHtml, quoteRegExp } from '../js/chat/citations.js';

// ── §153.1 live ─────────────────────────────────────────────────────────────
test('server turns: research, job and approval continuations are adopted', () => {
  for (const id of ['research-1', 'job-abc', 'approval-x']) {
    assert.ok(isServerTurn(id));
    assert.ok(adoptsResearchTurn({ type: 'turn_started', turn_id: id, conversation_id: 'c1' }, null, 'c1'));
  }
  assert.ok(!isServerTurn('w123'));
  assert.ok(!adoptsResearchTurn({ type: 'turn_started', turn_id: 'job-1', conversation_id: 'c2' }, null, 'c1'));
  const mine = new TurnState('w1');
  assert.ok(!adoptsResearchTurn({ type: 'turn_started', turn_id: 'job-1', conversation_id: 'c1' }, mine, 'c1'));
});

test('liveCheck: attach, reload, keep polling', () => {
  assert.deepEqual(liveCheck({ status: 'streaming', last_seq: 9, bg_pending: 0 }, 9, false),
                   { attach: true, reload: false, poll: true });
  assert.deepEqual(liveCheck({ status: 'done', last_seq: 12, bg_pending: 1 }, 9, false),
                   { attach: false, reload: true, poll: true });
  assert.deepEqual(liveCheck({ status: 'done', last_seq: 9, bg_pending: 0 }, 9, false),
                   { attach: false, reload: false, poll: false });
  // our own turn runs: neither attach nor reload under it
  assert.deepEqual(liveCheck({ status: 'streaming', last_seq: 12, bg_pending: 0 }, 9, true),
                   { attach: false, reload: false, poll: true });
  assert.deepEqual(liveCheck(null, 1, false), { attach: false, reload: false, poll: false });
});

test('shownSeq: the newest seq, local bubbles ignored', () => {
  assert.equal(shownSeq([{ seq: 3 }, { seq: 7 }, { id: 'local-x' }]), 7);
  assert.equal(shownSeq([]), 0);
});

// ── §153.2 progress ─────────────────────────────────────────────────────────
test('argsHint: query, file name, domain', () => {
  assert.equal(argsHint("query='offerta luce' limit=5"), 'offerta luce');
  assert.equal(argsHint('action=read path=/Progetti/Contratto.pdf offset=3500'), 'Contratto.pdf');
  assert.equal(argsHint('url=https://www.example.org/a?b'), 'example.org');
  assert.equal(argsHint(''), '');
});

test('nowLine: fresh status first, then the running tool, thought, writing', () => {
  const tool = { id: 's1', kind: 'tool', name: 'project_files', status: 'running', args: 'path=/X/Contratto.pdf', detail: '' };
  assert.deepEqual(nowLine([tool]), { kind: 'tool', tool: 'project_files', detail: 'Contratto.pdf' });
  assert.deepEqual(nowLine([{ ...tool, detail: 'parte 2/3' }]).detail, 'parte 2/3');
  assert.deepEqual(nowLine([tool], { status: 'Estrazione in corso: 3/7 documenti…', statusFresh: true }),
                   { kind: 'status', text: 'Estrazione in corso: 3/7 documenti…' });
  assert.equal(nowLine([{ kind: 'reasoning', status: 'running', text: 'a\nlast line' }]).detail, 'last line');
  assert.deepEqual(nowLine([{ kind: 'tool', name: 'x', status: 'ok' }], { writing: true }), { kind: 'write' });
  assert.deepEqual(nowLine([]), { kind: 'wait' });
});

test('TurnState: a step makes the status stale; attach takes the server age', () => {
  const tr = new TurnState('t1');
  tr.apply({ type: 'status', turn_id: 't1', text: 'Estrazione in corso: 1/7 documenti…' });
  assert.ok(tr.statusFresh);
  tr.apply({ type: 'step', turn_id: 't1', step: { id: 's', kind: 'tool', name: 'ask_brain', status: 'running' } });
  assert.ok(!tr.statusFresh);
  const before = Date.now();
  tr.apply({ type: 'turn_state', turn_id: 't1', status: 'streaming', text: '', age_ms: 130000 });
  assert.ok(tr.startedAt <= before - 129000);
  assert.ok(tr.elapsed() >= 130000);
});

test('stepsSummary + fmtTurn: «N passaggi · 2m 10s», cards not counted', () => {
  const steps = [{ kind: 'tool', name: 'a', status: 'ok', ms: 1000 }, { kind: 'reasoning', status: 'ok', ms: 2000 },
                 { kind: 'shared_file', file_id: 'abcdef012345', session: 's' }, { kind: 'text', text: '  ' }];
  assert.deepEqual(stepsSummary(steps), { count: 2, ms: 3000, running: false });
  assert.equal(stepsSummary(steps, 130000).ms, 130000);
  assert.equal(fmtTurn(130000), '2m 10s');
  assert.equal(fmtTurn(8000), '8 s');
  assert.equal(fmtTurn(3725000), '1h 02m');
  assert.equal(fmtTurn(0), '');
  assert.ok(isCardRow({ type: 'shared' }) && isCardRow({ type: 'codetask' }) && !isCardRow({ type: 'tool' }));
});

// ── §153.3 sources ──────────────────────────────────────────────────────────
test('sourceList keeps chunk, page and quote of a Brain source', () => {
  const [s] = sourceList([{ n: 1, kind: 'brain', doc_id: 'paperless:1', title: 'Offerta', chunk: 4, page: 2,
                            quote: ' canone mensile ' }]);
  assert.equal(s.chunk, 4); assert.equal(s.page, 2); assert.equal(s.quote, 'canone mensile');
  const [b] = sourceList([{ n: 1, kind: 'brain', doc_id: 'd', chunk: -1, page: 0, quote: '' }]);
  assert.ok(!('chunk' in b) && !('page' in b) && !('quote' in b));
});

test('sourceDocHtml: the chunk by index, the quote marked, everything escaped', () => {
  const chunks = [{ index: 0, text: 'Intro <b>' }, { index: 7, text: 'Il canone\n mensile è 40 €' }];
  const byQuote = sourceDocHtml(chunks, { quote: 'canone mensile' });
  assert.equal(byQuote.hit, 1);
  assert.match(byQuote.html, /<mark>canone\n mensile<\/mark>/);
  assert.match(byQuote.html, /Intro &lt;b&gt;/);
  assert.equal(sourceDocHtml(chunks, { chunk: 7 }).hit, 1);
  assert.equal(sourceDocHtml(chunks, { chunk: 0, quote: 'mensile è' }).hit, 1, 'the quote wins over a wrong chunk');
  assert.equal(sourceDocHtml(chunks, {}).hit, -1);
  assert.equal(quoteRegExp('ab'), null);
  assert.ok(quoteRegExp('a.b (c)').test('A.B   (C)'));
});
