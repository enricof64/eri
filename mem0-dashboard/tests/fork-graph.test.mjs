// SPDX-License-Identifier: AGPL-3.0-only
// The fork graph (SPEC §87): drawing and search of js/chat/fork-graph.js. Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as FG from '../js/chat/fork-graph.js';

const A = 'a'.repeat(40), B = 'b'.repeat(40), M = 'c'.repeat(40);
const ROWS = [
  { sha: 'wip:wt-login', lane: 1, wip: true, changes: 2, segs: [[1, 1, 1, 2, 1]], parents: [B], labels: [], colour: 1 },
  { sha: M, short: 'cccccccc', lane: 0, segs: [[1, 0, 1, 2, 1], [0, 1, 0, 2, 0]], parents: [A], subject: 'Squash feat/sq (#3)',
    author: 'alice', time: 1760000000, colour: 0, labels: [{ kind: 'default', name: 'main', colour: 0 }] },
  { sha: B, short: 'bbbbbbbb', lane: 1, segs: [[1, 0, 1, 1, 1], [1, 1, 0, 2, 0]], parents: [A], subject: 'Login form', author: 'bob',
    colour: 1, labels: [{ kind: 'fork', name: 'feat/login', fork: 'wt-login', state: 'active', colour: 1, pr: { number: 7 } }] },
  { sha: A, short: 'aaaaaaaa', lane: 0, segs: [[0, 0, 0, 1, 0]], parents: [], subject: 'init <b>', author: 'alice', colour: 0, labels: [] },
];
const FORKS = [{ branch: 'feat/login', path: 'wt-login', state: 'active', stacked_on: null },
  { branch: 'feat/top', path: 'wt-top', state: 'active', stacked_on: 'feat/login' }];

test('segments: straight down in a lane, an S between lanes', () => {
  assert.equal(FG.segPath(0, [0, 1, 0, 2]), `M8 15V30`);
  const s = FG.segPath(2, [1, 1, 0, 2]);
  assert.match(s, /^M24 75C24 82\.5 8 82\.5 8 90$/);
  assert.equal(FG.lanesWidth(3), 52);
  assert.equal(FG.colourClass(9), 'fg-c1');
});

test('one SVG: a path per segment, a node per row, WIP and heads marked, numbers only', () => {
  const svg = FG.svgHtml(ROWS, 2, { sel: 2 });
  assert.equal((svg.match(/<path /g) || []).length, 6);
  assert.equal((svg.match(/<circle /g) || []).length, 4);
  assert.ok(svg.includes('fg-wip') && svg.includes('fg-head') && svg.includes('fg-sel'));
  assert.ok(svg.includes('height="120"'));
  assert.ok(!svg.includes('<b>') && !svg.includes('Login'));      // no text in the drawing
  const dim = FG.svgHtml(ROWS, 2, { hits: new Set([1]) });
  assert.equal((dim.match(/fg-dim/g) || []).length, 3 + 4);        // the other rows' nodes and segments
});

test('search: message, author, commit id, branch and folder', () => {
  assert.equal(FG.search(ROWS, ''), null);
  assert.deepEqual([...FG.search(ROWS, 'login')], [0, 2]);         // the WIP of wt-login, and the head
  assert.deepEqual([...FG.search(ROWS, 'cccc')], [1]);
  assert.deepEqual([...FG.search(ROWS, 'BOB')], [2]);
  assert.deepEqual([...FG.search(ROWS, 'feat/login')], [2]);
  assert.deepEqual([...FG.search(ROWS, 'nothing')], []);
});

test('legend, stacks, filters, fork of a row', () => {
  assert.deepEqual(FG.legend(ROWS).map(l => l.name), ['main', 'feat/login']);
  assert.deepEqual(FG.stacks(FORKS), [{ branch: 'feat/top', on: 'feat/login' }]);
  assert.equal(FG.includeParam(new Set(['abandoned', 'active'])), 'active,abandoned');
  assert.equal(FG.forkOf(ROWS[2], FORKS).path, 'wt-login');
  assert.equal(FG.forkOf(ROWS[3], FORKS), null);
  assert.equal(FG.forkOf({ labels: [{ kind: 'fork', name: 'x', fork: 'wt-x' }] }, []).path, 'wt-x');
  assert.ok(FG.isCommit(ROWS[1]) && !FG.isCommit(ROWS[0]) && !FG.isCommit(null));
  assert.equal(FG.fileDelta({ added: 3, removed: 0 }), '+3 −0');
  assert.equal(FG.fileDelta({}), '');
});

test('a few hundred rows draw quickly', () => {
  const big = Array.from({ length: 600 }, (_, i) => ({ sha: String(i).padStart(40, '0'), lane: i % 4, colour: i % 4,
    segs: [[i % 4, 0, i % 4, 1, i % 4], [i % 4, 1, (i + 1) % 4, 2, i % 4]], labels: [] }));
  const t0 = performance.now();
  const svg = FG.svgHtml(big, 4);
  assert.ok(performance.now() - t0 < 200);
  assert.equal((svg.match(/<circle /g) || []).length, 600);
});
