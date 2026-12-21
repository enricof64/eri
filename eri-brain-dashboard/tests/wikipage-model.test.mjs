// SPDX-License-Identifier: MPL-2.0
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/wiki/model.js';

const ID = '01JABCDEFGHJKMNPQRSTVWXYZ0';
const PR = 'pr_01JABCDEFGHJKMNPQRSTVWXYZ0';

test('the page hash never collides with the SiYuan wiki tab', () => {
  assert.equal(M.pageIdFromHash(`#wp/${ID}`), ID);
  assert.equal(M.pageIdFromHash('#wiki/20240101123456-abcdefg'), '');
  assert.equal(M.isWikiPageHash('#wiki/x'), false);
  assert.equal(M.isWikiPageHash(`#wp/${ID}`), true);
  assert.equal(M.pageHash('nope'), '#wp');
  assert.equal(M.projectFromSearch(`?project=${PR}`), PR);
  assert.equal(M.projectFromSearch('?project=../x'), '');
});

test('groups: Server, Home, one group per work project, then the rest', () => {
  const ws = [
    { slug: 's', kind: 'server', space: 'personal:a' }, { slug: 'h', kind: 'home', space: 'shared:family' },
    { slug: 'p', kind: 'work-project', space: 'ws_X', project_id: PR, title: 'Plan' },
    { slug: 'q', kind: 'custom', space: 'ws_X', project_id: PR, title: 'Plan 2' },
    { slug: 'c', kind: 'custom', space: 'personal:a' },
  ];
  const g = M.groupWikis(ws, { [PR]: 'Acme' });
  assert.deepEqual(g.map(x => x.id), ['server', 'home', `project:${PR}`, 'other']);
  assert.equal(g[2].title, 'Acme');
  assert.equal(g[2].wikis.length, 2);
});

test('tree rows, breadcrumbs and ancestors for a deep link', () => {
  const tree = [{ id: 'A', title: 'A', children: [{ id: null, path: 'a/f', title: 'f', children: [{ id: 'C', title: 'C', children: [] }] }] }];
  assert.deepEqual(M.breadcrumbs(tree, 'C').map(b => b.title), ['A', 'f', 'C']);
  const rows = M.flattenTree(tree, new Set(['A', 'a/f']));
  assert.deepEqual(rows.map(r => [r.node.title, r.depth]), [['A', 0], ['f', 1], ['C', 2]]);
  assert.deepEqual(M.flattenTree(tree, new Set()).map(r => r.node.title), ['A']);
  assert.ok(M.ancestorKeys(tree, 'C').includes('A'));
});

test('linkify resolves, leaves code alone and offers to create the missing', () => {
  const out = M.linkify('see [[Disk|the disk]] and [[Nope]] and `[[code]]`\n```\n[[fenced]]\n```\n![[Embed]]',
    [{ target_text: 'Disk', id: ID }]);
  assert.match(out, new RegExp(`\\[the disk\\]\\(#wp/${ID}\\)`));
  assert.match(out, /\[Nope\]\(#wp-new\/Nope\)/);
  assert.ok(out.includes('`[[code]]`') && out.includes('[[fenced]]'));
  assert.match(out, /_\(embed: Embed\)_/);
  assert.equal(M.newTitleFromHref('#wp-new/Two%20words'), 'Two words');
});

test('search chips and link suggestions', () => {
  assert.deepEqual(M.queryChips('disk tag:runbook -status:done').map(c => [c.op, c.value, c.neg]), [['tag', 'runbook', false], ['status', 'done', true]]);
  const pages = [{ id: '1', title: 'Disk replacement', aliases: ['HDD swap'] }, { id: '2', title: 'Router' }];
  assert.deepEqual(M.suggestLinks(pages, 'hdd').map(s => [s.id, s.via]), [['1', 'HDD swap']]);
  assert.deepEqual(M.suggestLinks(pages, 'dis').map(s => s.id), ['1']);
  assert.deepEqual(M.suggestLinks(pages, ''), []);
});

test('error codes map to catalogue keys', () => {
  assert.equal(M.errorKey('wiki.stale'), 'nwiki.err_stale');
  assert.equal(M.errorKey('other'), '');
  assert.equal(M.resolveStale('a ', { body: 'a', rev: 3 }).same, true);
});

import * as R from '../js/wiki/hub-model.js';

test('hub rows: null hides a kind, zero is shown, links carry ids only', () => {
  const pid = 'pr_01JABCDEFGHJKMNPQRSTVWXYZ0';
  const rows = R.rowsFrom({ project_id: pid, rows: { chat: 2, wiki: null, brain: true }, links: { web: `/projects/${pid}` } });
  assert.deepEqual(rows.map(r => [r.id, r.count]), [['chat', 2], ['brain', null]]);
  assert.deepEqual(R.rowsFrom({ project_id: pid, rows: { chat: 0, wiki: 0 } }).map(r => r.count), [0, 0]);
  assert.deepEqual(R.rowsFrom({ project_id: '../x', rows: { chat: 1 } }), []);
  assert.equal(R.projectFromUrl(`?p=${pid}`), pid);
  assert.equal(R.projectFromUrl('?p=evil'), '');
});

test('canCreateIn: writable wikis only, never a reference or SiYuan one', async () => {
  const { canCreateIn } = await import('../js/wiki/model.js');
  assert.equal(canCreateIn({ writable: true, kind: 'custom' }), true);
  assert.equal(canCreateIn({ writable: false, kind: 'custom' }), false);
  assert.equal(canCreateIn({ writable: true, kind: 'reference' }), false);
  assert.equal(canCreateIn({ writable: true, kind: 'siyuan' }), false);
  assert.equal(canCreateIn(null), false);
});

test('reference wikis are a muted last group, even inside a work space', () => {
  const ws = [
    { slug: 'k', kind: 'reference', space: 'personal:a', title: 'Kia' },
    { slug: 's', kind: 'server', space: 'personal:a' },
    { slug: 'r', kind: 'reference', space: 'ws_X', project_id: PR },
    { slug: 'c', kind: 'custom', space: 'personal:a' },
  ];
  const g = M.groupWikis(ws);
  assert.deepEqual(g.map(x => x.id), ['server', 'other', 'reference']);
  assert.equal(g[2].muted, true);
  assert.deepEqual(g[2].wikis.map(w => w.slug), ['k', 'r']);
  assert.equal(M.isReference(ws[0]), true);
  assert.equal(M.isReference(ws[1]), false);
});

test('search terms skip operators and exclusions; splitHits never merges markup with text', () => {
  assert.deepEqual(M.searchTerms('tag:ops -old "disk swap" Raid'), ['disk swap', 'raid']);
  assert.deepEqual(M.searchTerms(''), []);
  const parts = M.splitHits('Replace the Disk, then the disk tray <script>x</script>', ['disk']);
  assert.deepEqual(parts.filter(p => p.hit).map(p => p.t), ['Disk', 'disk']);
  assert.equal(parts.map(p => p.t).join(''), 'Replace the Disk, then the disk tray <script>x</script>');
  // overlapping terms: the longer one wins, no text is lost or doubled
  const o = M.splitHits('disk swap', ['disk swap', 'disk']);
  assert.deepEqual(o, [{ t: 'disk swap', hit: true }]);
  assert.deepEqual(M.splitHits('abc', []), [{ t: 'abc', hit: false }]);
  assert.deepEqual(M.splitHits('', ['a']), []);
});

test('pins toggle, cap, and follow a rename', () => {
  let l = M.togglePin([], { id: 'A', title: 'a' });
  l = M.togglePin(l, { id: 'B', title: 'b' });
  assert.deepEqual(l.map(x => x.id), ['B', 'A']);
  assert.equal(M.isPinned(l, 'A'), true);
  l = M.togglePin(l, { id: 'A' });
  assert.deepEqual(l.map(x => x.id), ['B']);
  assert.deepEqual(M.retitle(l, 'B', 'new')[0].title, 'new');
  const many = Array.from({ length: 30 }, (_, i) => ({ id: 'P' + i }));
  assert.equal(M.togglePin(many, { id: 'X' }, 20).length, 20);
  assert.deepEqual(M.togglePin(l, null), l);
});

test('a hit shows where it lives, folder pages without their file name', () => {
  const wikis = [{ space: 'personal:a', slug: 'notes', title: 'Notes' }];
  assert.equal(M.hitPlace({ space: 'personal:a', wiki: 'notes', path: 'guide/setup/_index.md' }, wikis), 'Notes / guide / setup');
  assert.equal(M.hitPlace({ space: 'personal:a', wiki: 'other', path: 'x.md' }, wikis), 'other');
  assert.equal(M.duplicateTitle('Setup ', '(copy)'), 'Setup (copy)');
});

test('the quick switcher: pinned then recent when empty; typed, fuzzy over titles and aliases, favourites first', () => {
  const pins = [{ id: 'P1', title: 'Router setup' }];
  const recent = [{ id: 'A', title: 'Disk replacement' }, { id: 'P1', title: 'Router setup' }];
  const pages = [
    { id: 'A', title: 'Disk replacement', aliases: ['HDD swap'] }, { id: 'B', title: 'Backup plan' }, { id: 'C', title: 'Network diagram', aliases: [] },
    { id: 'D', title: 'Router setup' }, { id: 'E', title: 'Disaster recovery' },
  ];
  assert.deepEqual(M.switcherItems('', { pins, recent, pages }).map(x => [x.id, x.group]), [['P1', 'pin'], ['A', 'recent']]);
  assert.deepEqual(M.switcherItems('dis', { pins, recent, pages }).map(x => x.id), ['A', 'E']);          // prefix; the recent one first
  assert.equal(M.switcherItems('hdd', { pages })[0].via, 'HDD swap');                                     // found by alias, shown with it
  assert.equal(M.switcherItems('nwd', { pages })[0].id, 'C');                                             // letters in order (fuzzy)
  assert.deepEqual(M.switcherItems('zzz', { pages }), []);
  assert.deepEqual(M.switcherItems('x', { pages }), []);                                                  // one letter does not fuzzy-match everything
  assert.equal(M.switcherItems('s', { pages: Array.from({ length: 40 }, (_, i) => ({ id: 'I' + i, title: 'sa' + i })) }).length, 12);
  assert.equal(M.fuzzyRank('Router setup', 'set'), 1);
  assert.equal(M.fuzzyRank('Router setup', 'outer'), 2);
});

test('every language offered for a code block is highlighted by the reader (same list as the phones)', async () => {
  const { langFamily } = await import('../js/chat/markdown.js');
  assert.equal(M.CODE_LANGS[0], '');
  for (const l of M.CODE_LANGS.slice(1)) assert.notEqual(langFamily(l), '', l);
  assert.equal(new Set(M.CODE_LANGS).size, M.CODE_LANGS.length);
});
