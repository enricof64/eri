// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of citations and the reasoning stream (SPEC §37): `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { linkCitations, sourceList, safeUrl, domainOf, lastLine } from '../js/chat/citations.js';
import { applyReasoningDelta, applyStep } from '../js/chat/steps.js';
import { TurnState } from '../js/chat/stream.js';

const SOURCES = [
  { n: 2, kind: 'brain', title: 'Contratto', doc_id: '/remote.php/dav/files/a/c.pdf', source: 'nextcloud',
    user_id: 'alice', link: 'javascript:alert(1)' },
  { n: 1, kind: 'web', title: 'Alpha <b>', url: 'https://www.alpha.example/a' },
  { n: 3, kind: 'web', title: 'Bad', url: 'javascript:alert(1)' },
  { n: 4, kind: 'mystery', title: 'x' },
  { n: 1, kind: 'web', title: 'dup', url: 'https://dup.example/' },
];

test('sourceList keeps valid sources only, sorted, with a badge', () => {
  const l = sourceList(SOURCES);
  assert.deepEqual(l.map(s => [s.n, s.kind]), [[1, 'web'], [2, 'brain']]);
  assert.equal(l[0].domain, 'alpha.example');
  assert.equal(l[0].badge, 'A');
  assert.equal(l[1].link, '');                 // a javascript: link is never offered
  assert.equal(l[1].badge, 'N');
  assert.deepEqual(sourceList(null), []);
});

test('linkCitations turns known markers into chips, not inside code or links', () => {
  const html = '<p>Fatto [1] e [2][9].</p><pre><code>a[1]</code></pre><p><a href="x">[1]</a> <code>[2]</code></p>';
  const out = linkCitations(html, SOURCES);
  assert.equal((out.match(/class="chat-cite"/g) || []).length, 2);
  assert.ok(out.includes('data-cite="1"') && out.includes('data-cite="2"'));
  assert.ok(out.includes('[9]'));                              // unknown: plain text
  assert.ok(out.includes('<code>a[1]</code>') && out.includes('<a href="x">[1]</a>'));
  assert.ok(out.includes('Alpha &lt;b&gt;'));                 // the title is escaped
  assert.equal(linkCitations('<p>x [1]</p>', []), '<p>x [1]</p>');
});

test('while streaming every marker is an inert chip', () => {
  const out = linkCitations('<p>x [7]</p>', null, true);
  assert.ok(out.includes('chat-cite--live') && !out.includes('data-cite'));
});

test('url helpers', () => {
  assert.equal(safeUrl('https://a.example/x'), 'https://a.example/x');
  assert.equal(safeUrl('ftp://a.example'), '');
  assert.equal(safeUrl('https://u:p@a.example'), '');
  assert.equal(domainOf('https://WWW.Beta.example/p'), 'beta.example');
  assert.equal(lastLine('uno\ndue\n\n'), 'due');
  assert.equal(lastLine('x'.repeat(200), 10).length, 10);
});

test('reasoning_delta appends to the running reasoning step', () => {
  const t = new TurnState('t1');
  assert.ok(t.apply({ type: 'step', turn_id: 't1', step: { id: 'r1', kind: 'reasoning', status: 'running' } }));
  assert.ok(t.apply({ type: 'reasoning_delta', turn_id: 't1', id: 'r1', delta: 'Devo ' }));
  assert.ok(t.apply({ type: 'reasoning_delta', turn_id: 't1', id: 'r1', delta: 'pensare.' }));
  assert.equal(t.steps[0].text, 'Devo pensare.');
  assert.equal(t.apply({ type: 'reasoning_delta', turn_id: 't1', id: 'nope', delta: 'x' }), false);
  assert.equal(t.apply({ type: 'reasoning_delta', turn_id: 'other', id: 'r1', delta: 'x' }), false);
  assert.ok(t.apply({ type: 'step', turn_id: 't1',
                      step: { id: 'r1', kind: 'reasoning', status: 'ok', ms: 1200, text: 'Devo pensare.' } }));
  assert.equal(t.steps[0].status, 'ok');
  assert.equal(t.text, '');                                    // the thought never enters the answer
});

test('applyReasoningDelta ignores tool steps and empty deltas', () => {
  const l = applyStep([], { id: 's1', kind: 'tool', name: 'web_search', status: 'running' });
  assert.equal(applyReasoningDelta(l, 's1', 'x'), l);
  const r = applyStep([], { id: 'r1', kind: 'reasoning', status: 'running' });
  assert.equal(applyReasoningDelta(r, 'r1', ''), r);
});
