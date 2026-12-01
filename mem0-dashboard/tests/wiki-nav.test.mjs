// SPDX-License-Identifier: AGPL-3.0-only
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/wiki/model.js';

const tree = [
  { id: 'A', title: 'A', children: [
    { id: 'A1', title: 'A1', children: [{ id: 'A1a', title: 'A1a', children: [] }] },
    { id: null, path: 'a/f', title: 'f', children: [{ id: 'A2', title: 'A2', children: [] }] },
    { id: 'A3', title: 'A3', children: [] }] },
  { id: 'B', title: 'B', children: [] },
];

test('childrenOf: direct children in order, folders keep a null id, leaves give []', () => {
  assert.deepEqual(M.childrenOf(tree, 'A').map(c => [c.id, c.title, c.count]), [['A1', 'A1', 1], [null, 'f', 1], ['A3', 'A3', 0]]);
  assert.deepEqual(M.childrenOf(tree, 'B'), []);
  assert.deepEqual(M.childrenOf(tree, 'nope'), []);
  assert.deepEqual(M.childrenOf(tree, 'a/f').map(c => c.id), ['A2']);
});

test('siblings: prev and next among the pages of the same parent', () => {
  assert.deepEqual(M.siblings(tree, 'A'), { prev: null, next: { id: 'B', title: 'B' } });
  assert.deepEqual(M.siblings(tree, 'B'), { prev: { id: 'A', title: 'A' }, next: null });
  assert.deepEqual(M.siblings(tree, 'A1'), { prev: null, next: { id: 'A3', title: 'A3' } });  // the folder is skipped
  assert.deepEqual(M.siblings(tree, 'A3'), { prev: { id: 'A1', title: 'A1' }, next: null });
  assert.deepEqual(M.siblings(tree, 'A2'), { prev: null, next: null });
  assert.deepEqual(M.siblings(tree, 'zzz'), { prev: null, next: null });
});

test('outline: headings with ids, skipping code, front matter and markers', () => {
  const md = '---\ntitle: x\n---\n# One\n```sh\n# not a heading\n```\ntext\n## Two `code` **bold**\n### [[Link|Three]] ###\n#### \n#no space';
  assert.deepEqual(M.outline(md).map(h => [h.level, h.text, h.id]), [[1, 'One', 'nw-h-0'], [2, 'Two code bold', 'nw-h-1'], [3, 'Three', 'nw-h-2']]);
  assert.deepEqual(M.outline(''), []);
});

test('crumbsCollapsed: short trails untouched, long ones keep first, an ellipsis and the current page', () => {
  const t = n => Array.from({ length: n }, (_, i) => ({ id: 'p' + i, title: 'P' + i }));
  assert.deepEqual(M.crumbsCollapsed(t(3), 4), t(3));
  const c = M.crumbsCollapsed(t(7), 4);
  assert.equal(c.length, 4);
  assert.equal(c[0].id, 'p0');
  assert.equal(c[1].ellipsis, true);
  assert.deepEqual(c[1].hidden.map(x => x.id), ['p1', 'p2', 'p3', 'p4']);
  assert.deepEqual(c.slice(2).map(x => x.id), ['p5', 'p6']);
  assert.equal(M.crumbsCollapsed(t(7), 1).length, 3);
  assert.deepEqual(M.crumbsCollapsed(null, 4), []);
});

test('pushRecent: newest first, deduplicated, capped', () => {
  let l = [];
  for (let i = 0; i < 10; i++) l = M.pushRecent(l, { id: 'i' + i, title: 'T' + i }, 8);
  assert.equal(l.length, 8);
  assert.equal(l[0].id, 'i9');
  l = M.pushRecent(l, { id: 'i5', title: 'Renamed' }, 8);
  assert.deepEqual(l.map(x => x.id).slice(0, 3), ['i5', 'i9', 'i8']);
  assert.equal(l.filter(x => x.id === 'i5').length, 1);
  assert.equal(l[0].title, 'Renamed');
  assert.deepEqual(M.pushRecent(l, null, 8), l);
});

test('wikilinkResolver: outgoing links first, then titles and aliases, case-insensitive', () => {
  const ID = '01JABCDEFGHJKMNPQRSTVWXYZ0';
  const r = M.wikilinkResolver([{ target_text: 'Home', id: ID }], [{ id: 'X', title: 'Other', aliases: ['Alias'] }]);
  assert.equal(r('home'), `#wp/${ID}`);
  assert.equal(r('Other'), M.pageHash('X'));
  assert.equal(r('alias'), M.pageHash('X'));
  assert.equal(r('missing'), null);
});

test('readOnlyReason: SiYuan pages and read-only wikis', () => {
  assert.equal(M.readOnlyReason({ props: { import_kind: 'siyuan' } }, { writable: true }), 'siyuan');
  assert.equal(M.readOnlyReason({ props: {} }, { kind: 'siyuan' }), 'siyuan');
  assert.equal(M.readOnlyReason({ props: {} }, { writable: false }), 'wiki');
  assert.equal(M.readOnlyReason({ props: {} }, { writable: true }), '');
});
