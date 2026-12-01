// SPDX-License-Identifier: AGPL-3.0-only
// Wiki tab (docs/design/2026-11-16-wiki-navigation.md): the tree is built from
// SiYuan's storage PATH, never from titles, and the deep links round-trip.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  naturalCompare, pathIds, buildTree, flatDocs, trail, breadcrumb, siblings,
  expandTo, visibleRows, parseRoute, buildRoute, isWikiHash,
} from '../js/tabs/wiki-model.js';

const doc = (id, title, path, box = 'nb1', hpath) => ({ id, title, path, box, hpath: hpath || `/${title}` });
const NB = [{ id: 'nb1', name: 'Projects' }, { id: 'nb2', name: 'Lab' }];
const DOCS = [
  doc('aaa111', 'Infra', '/aaa111.sy'),
  doc('aaa222', 'Network', '/aaa111/aaa222.sy'),
  doc('aaa333', 'Notes', '/aaa111/aaa222/aaa333.sy'),
  doc('aaa444', 'Notes', '/aaa111/aaa222/aaa444.sy'),   // same title, same parent
  doc('bbb111', 'Book 10', '/bbb111.sy'),
  doc('bbb222', 'Book 2', '/bbb222.sy'),
  doc('ccc111', 'A/B', '/ccc111.sy'),                    // a «/» in the title
  doc('ddd111', 'Scratch', '/ddd111.sy', 'nb2'),
];

test('naturalCompare orders numbers as numbers', () => {
  assert.ok(naturalCompare('Book 2', 'Book 10') < 0);
  assert.ok(naturalCompare('alpha', 'Beta') < 0);
  assert.equal(naturalCompare(null, ''), 0);
});

test('pathIds reads the storage path', () => {
  assert.deepEqual(pathIds('/a/b/c.sy'), ['a', 'b', 'c']);
  assert.deepEqual(pathIds(''), []);
});

test('the tree follows the path: duplicate sibling titles stay two nodes', () => {
  const t = buildTree(DOCS, NB);
  const net = t.byId.get('aaa222');
  assert.deepEqual(net.children.map(c => c.id).sort(), ['aaa333', 'aaa444']);
  assert.equal(t.byId.get('aaa333').parent, 'aaa222');
  assert.equal(t.byId.get('aaa333').depth, 3);
});

test('a «/» in a title does not invent a folder', () => {
  const t = buildTree([doc('ccc111', 'A/B', '/ccc111.sy', 'nb1', '/A/B')], NB);
  assert.equal(t.books[0].children.length, 1);
  assert.equal(t.books[0].children[0].title, 'A/B');
});

test('books: fullest first, empty ones dropped, name from the notebook list', () => {
  const t = buildTree(DOCS, NB);
  assert.deepEqual(t.books.map(b => [b.id, b.name, b.count]), [['nb1', 'Projects', 7], ['nb2', 'Lab', 1]]);
  assert.equal(buildTree([], NB).books.length, 0);
});

test('siblings: folders first, then natural order', () => {
  const t = buildTree(DOCS, NB);
  assert.deepEqual(t.books[0].children.map(c => c.title), ['Infra', 'A/B', 'Book 2', 'Book 10']);
});

test('an orphan (parent not in the list) hangs from its notebook and is still reachable', () => {
  const t = buildTree([doc('x111111', 'Lost', '/gone11/x111111.sy')], NB);
  assert.equal(t.books[0].children[0].id, 'x111111');
  assert.equal(t.byId.get('x111111').parent, null);
});

test('a parent in another notebook, a self-parent and a loop never hang the walk', () => {
  const t = buildTree([
    doc('p111111', 'P', '/q111111/p111111.sy'),
    doc('q111111', 'Q', '/p111111/q111111.sy'),
    doc('s111111', 'S', '/s111111/s111111.sy'),
    doc('o111111', 'O', '/ddd111/o111111.sy', 'nb1'),
    doc('ddd111', 'D', '/ddd111.sy', 'nb2'),
  ], NB);
  assert.equal(t.byId.size, 5);
  assert.equal(trail(t, 'p111111').length >= 1, true);
  assert.equal(t.byId.get('o111111').parent, null);
  assert.equal(t.books.reduce((n, b) => n + b.count, 0), 5);
});

test('duplicate ids and junk rows are ignored', () => {
  const t = buildTree([DOCS[0], DOCS[0], null, { title: 'x' }], NB);
  assert.equal(t.byId.size, 1);
});

test('trail and breadcrumb: the whole path, notebook first', () => {
  const t = buildTree(DOCS, NB);
  assert.deepEqual(trail(t, 'aaa333').map(n => n.id), ['aaa111', 'aaa222', 'aaa333']);
  assert.deepEqual(breadcrumb(t, 'aaa333').map(c => [c.kind, c.title]),
    [['book', 'Projects'], ['doc', 'Infra'], ['doc', 'Network'], ['doc', 'Notes']]);
  assert.deepEqual(breadcrumb(t, 'nope'), []);
});

test('siblings: previous and next in the same folder', () => {
  const t = buildTree(DOCS, NB);
  const s = siblings(t, 'bbb222');
  assert.equal(s.prev.id, 'ccc111'); assert.equal(s.next.id, 'bbb111');
  assert.deepEqual(siblings(t, 'aaa333').prev, null);
  assert.deepEqual(siblings(t, 'missing'), { prev: null, next: null });
});

test('expandTo opens exactly the ancestors', () => {
  const t = buildTree(DOCS, NB);
  const ex = expandTo(t, 'aaa333', new Set());
  assert.deepEqual([...ex].sort(), ['aaa111', 'aaa222', 'book:nb1']);
});

test('visibleRows: closed folders hide their children, a closed book hides all', () => {
  const t = buildTree(DOCS, NB);
  const closed = visibleRows(t);
  assert.ok(!closed.some(r => r.id === 'aaa222'));
  const infra = closed.find(r => r.id === 'aaa111');
  assert.equal(infra.hasKids, true); assert.equal(infra.open, false); assert.equal(infra.depth, 1);
  const open = visibleRows(t, expandTo(t, 'aaa333', new Set()));
  assert.deepEqual(open.filter(r => r.kind === 'doc').slice(0, 4).map(r => r.id), ['aaa111', 'aaa222', 'aaa333', 'aaa444']);
  const shut = visibleRows(t, new Set(), new Set(['book:nb1']));
  assert.equal(shut.filter(r => r.kind === 'doc' && r.id !== 'ddd111').length, 0);
  assert.equal(shut.find(r => r.key === 'book:nb1').open, false);
});

test('flatDocs feeds the same builder: the fallback is a flat book', () => {
  const t = buildTree(flatDocs([{ id: 'n111111', title: 'One' }, { id: 'n222222', title: 'Two' }], 'owner-x'), []);
  assert.equal(t.books.length, 1);
  assert.deepEqual(t.books[0].children.map(c => c.title), ['One', 'Two']);
});

test('routes round-trip and reject junk', () => {
  assert.equal(buildRoute('20260101000000-abcdef1'), '#wiki/20260101000000-abcdef1');
  assert.equal(parseRoute('#wiki/20260101000000-abcdef1'), '20260101000000-abcdef1');
  assert.equal(parseRoute('#wiki/20260101000000-abcdef1/'), '20260101000000-abcdef1');
  assert.equal(buildRoute(''), '#wiki');
  assert.equal(buildRoute('a b'), '#wiki');
  assert.equal(parseRoute('#wiki'), null);
  assert.equal(parseRoute('#wiki/%E0%A4%A'), null);
  assert.equal(parseRoute('#wiki/' + 'x'.repeat(80)), null);
  assert.equal(parseRoute('#other/abcdef'), null);
  assert.equal(parseRoute('#wiki/a<script>'), null);
});

test('isWikiHash', () => {
  assert.ok(isWikiHash('#wiki')); assert.ok(isWikiHash('#wiki/abc123'));
  assert.ok(!isWikiHash('#wikipedia')); assert.ok(!isWikiHash(''));
});

// ── quick open ───────────────────────────────────────────────────────────────
import { scoreTitle, rankTitles, splitMatch, clipMarked, touchRecent, togglePin, pruneIds, shortcutAction } from '../js/tabs/wiki-model.js';

test('scoreTitle: exact > prefix > word start > substring > letters in order, accents ignored', () => {
  assert.equal(scoreTitle('Réseau', 'reseau'), 100);
  assert.equal(scoreTitle('Network setup', 'net'), 80);
  assert.equal(scoreTitle('Home network', 'net'), 60);
  assert.equal(scoreTitle('Subnetting', 'net'), 40);
  assert.equal(scoreTitle('Troubleshooting', 'tbs'), 10);
  assert.equal(scoreTitle('Troubleshooting', 'zzz'), 0);
  assert.equal(scoreTitle('x', ''), 0);
  assert.equal(scoreTitle('Troubleshooting', 'tb'), 0, 'two letters in order are not a match');
});

test('rankTitles: best first, the folder path tells equal titles apart', () => {
  const t = buildTree(DOCS, NB);
  const r = rankTitles(t, 'notes');
  assert.equal(r.length, 2);
  assert.ok(r.every(x => x.title === 'Notes' && x.where === 'Infra › Network'));
  assert.equal(rankTitles(t, 'net')[0].title, 'Network');
  // a match on the folder path only ranks below any title match
  const viaPath = rankTitles(t, 'infra');
  assert.equal(viaPath[0].title, 'Infra');
  assert.ok(viaPath.slice(1).every(x => x.score <= 20));
  assert.deepEqual(rankTitles(t, 'qqqqq'), []);
  assert.equal(rankTitles(t, 'o', 2).length, 2);
});

test('splitMatch marks every query word, keeps the original text and accents', () => {
  const segs = splitMatch('Réseau domestique', 'rese dom');
  assert.equal(segs.map(s => s.text).join(''), 'Réseau domestique');
  assert.deepEqual(segs.filter(s => s.hit).map(s => s.text), ['Rése', 'dom']);
  assert.deepEqual(splitMatch('abc', ''), [{ text: 'abc', hit: false }]);
  assert.deepEqual(splitMatch('abc', 'zzz'), [{ text: 'abc', hit: false }]);
});

test('clipMarked: short text is kept whole with its marks; long text is windowed on the first hit', () => {
  const short = clipMarked('a <mark>caddy</mark>.md');
  assert.deepEqual(short, [{ text: 'a ', hit: false }, { text: 'caddy', hit: true }, { text: '.md', hit: false }]);
  const long = clipMarked('x'.repeat(300) + '<mark>needle</mark>' + 'y'.repeat(300), 100);
  const text = long.map(s => s.text).join('');
  assert.ok(text.includes('needle') && text.startsWith('…') && text.endsWith('…'));
  assert.ok(text.length <= 102);
  assert.deepEqual(long.filter(s => s.hit).map(s => s.text), ['needle']);
  assert.ok(!text.includes('<mark>'));
});

test('recent and pinned lists are pure, bounded and pruned', () => {
  let r = [];
  for (let i = 0; i < 12; i++) r = touchRecent(r, `id${i}`);
  assert.equal(r.length, 8); assert.equal(r[0], 'id11');
  assert.deepEqual(touchRecent(['a', 'b', 'c'], 'b'), ['b', 'a', 'c']);
  assert.deepEqual(togglePin(['a'], 'b'), ['b', 'a']);
  assert.deepEqual(togglePin(['b', 'a'], 'b'), ['a']);
  const t = buildTree(DOCS, NB);
  assert.deepEqual(pruneIds(['aaa111', 'gone', 'bbb111'], t), ['aaa111', 'bbb111']);
});

test('shortcutAction: «/» searches, except while typing or with a modifier; Ctrl+K is not ours', () => {
  assert.equal(shortcutAction({ key: '/', target: { tagName: 'DIV' } }), 'search');
  assert.equal(shortcutAction({ key: '/', target: { tagName: 'TEXTAREA' } }), null);
  assert.equal(shortcutAction({ key: '/', target: { tagName: 'input' } }), null);
  assert.equal(shortcutAction({ key: '/', target: { tagName: 'DIV', isContentEditable: true } }), null);
  assert.equal(shortcutAction({ key: '/', ctrlKey: true, target: {} }), null);
  assert.equal(shortcutAction({ key: 'k', ctrlKey: true, target: {} }), null);
  assert.equal(shortcutAction({ key: 'a', target: {} }), null);
});

import { buildToc } from '../js/tabs/wiki-model.js';

test('buildToc: unique ids, repeats numbered, accents folded, small notes get none', () => {
  const toc = buildToc([
    { level: 2, text: 'Setup' }, { level: 3, text: 'Réseau & DNS' }, { level: 2, text: 'Setup' }, { level: 2, text: '???' },
  ]);
  assert.deepEqual(toc.map(x => x.id), ['wiki-h-setup', 'wiki-h-reseau-dns', 'wiki-h-setup-2', 'wiki-h-h']);
  assert.deepEqual(buildToc([{ level: 2, text: 'a' }, { level: 2, text: 'b' }]), []);
  assert.deepEqual(buildToc([{ level: 2, text: 'a' }, { level: 2, text: ' ' }, { level: 2, text: 'b' }]), []);
  assert.deepEqual(buildToc(null), []);
});
