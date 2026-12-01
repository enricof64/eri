// SPDX-License-Identifier: AGPL-3.0-only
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
