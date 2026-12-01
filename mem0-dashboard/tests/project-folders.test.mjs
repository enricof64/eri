// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of js/chat/project-folders.js (SPEC §21) — node --test, no DOM.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  normPath, parentPath, baseName, crumbs, fold, cleanFolders, addFolder, removeFolder, hasFolders,
  folderChip, pickerInit, pickerReduce, pickerItems, pickerQuery, sortEntries, fmtBytes,
  inlineImage, isPdf, projectUrl, safeLink, citationChips, reindexPolling, reindexLabel, MAX_FOLDERS,
  LOCAL, providerIcon, indexBadge, firstNextcloud, mergedFolders, scopeOf, scopeUrl, providerTabs, autoProvider,
} from '../js/chat/project-folders.js';

test('path normalisation refuses traversal and control characters', () => {
  assert.equal(normPath('Work//ClientX/'), '/Work/ClientX');
  assert.equal(normPath('\\Work\\Sub'), '/Work/Sub');
  assert.equal(normPath(''), '/');
  assert.equal(normPath('/a/../b'), '');
  assert.equal(normPath('/a/./b'), '');
  assert.equal(normPath('/a\u0000b'), '');
  assert.equal(normPath('/' + 'x'.repeat(600)), '');
  assert.equal(parentPath('/a/b'), '/a');
  assert.equal(parentPath('/a'), '/');
  assert.equal(parentPath('/'), null);
  assert.equal(baseName('/a/Bé'), 'Bé');
  assert.deepEqual(crumbs('/a/b').map(c => c.path), ['/', '/a', '/a/b']);
});

test('fold ignores case and accents', () => {
  assert.equal(fold('  Città  Été '), 'citta ete');
  assert.equal(fold('LAVORO'), fold('lavoro'));
});

test('folders: clean, dedupe case-insensitively, cap, add/remove', () => {
  const l = cleanFolders(['/Work', { provider: 'nextcloud', path: 'work/' }, { provider: 'other', path: '/x' },
                          { path: '/a/../b' }, '/Home']);
  assert.deepEqual(l, [{ provider: 'nextcloud', path: '/Work' }, { provider: 'nextcloud', path: '/Home' }]);
  let many = [];
  for (let i = 0; i < 9; i++) many = addFolder(many, `/f${i}`);
  assert.equal(many.length, MAX_FOLDERS);
  assert.deepEqual(removeFolder(l, '/WORK').map(f => f.path), ['/Home']);
  assert.equal(hasFolders({ knowledge_folders: l }), true);
  assert.equal(hasFolders({ knowledge_folders: [] }), false);
  assert.equal(hasFolders(null), false);
  assert.deepEqual(folderChip({ path: '/Work/Client X' }), { label: 'Client X', title: '/Work/Client X', path: '/Work/Client X',
                                                         provider: 'nextcloud', icon: providerIcon('nextcloud') });
});

test('picker: browse, loaded, up, search, stale answers', () => {
  let s = pickerInit('alice');
  assert.deepEqual(s.need, { path: '/', q: '' });
  assert.equal(pickerQuery('alice', s.need), 'owner=alice&path=%2F');
  s = pickerReduce(s, { type: 'loaded', seq: s.seq, data: { configured: true, path: '/', parent: null,
    folders: [{ name: 'zeta', path: '/zeta' }, { name: 'Alpha', path: '/Alpha' }, { name: 'bad', path: '/a/../x' }] } });
  assert.deepEqual(pickerItems(s).map(f => f.name), ['Alpha', 'zeta']);
  assert.equal(s.loading, false);
  s = pickerReduce(s, { type: 'browse', path: '/Alpha' });
  assert.equal(s.parent, '/');
  assert.deepEqual(s.need, { path: '/Alpha', q: '' });
  const stale = s.seq - 1;
  const s2 = pickerReduce(s, { type: 'loaded', seq: stale, data: { folders: [{ name: 'x', path: '/x' }] } });
  assert.deepEqual(s2.folders, s.folders);                 // a late answer is ignored
  s = pickerReduce(s, { type: 'search', q: ' cli ' });
  assert.equal(pickerQuery('alice', s.need), 'owner=alice&path=%2FAlpha&q=cli');
  s = pickerReduce(s, { type: 'loaded', seq: s.seq, data: { folders: [{ name: 'Client', path: '/Alpha/Sub/Client' }] } });
  assert.deepEqual(pickerItems(s).map(f => f.path), ['/Alpha/Sub/Client']);
  s = pickerReduce(s, { type: 'search', q: '' });
  assert.equal(s.q, '');
  assert.equal(s.need, null);
  s = pickerReduce(s, { type: 'up' });
  assert.deepEqual(s.need, { path: '/', q: '' });
  s = pickerReduce(s, { type: 'failed', seq: s.seq, code: 'folders.not_found' });
  assert.equal(s.error, 'folders.not_found');
  const root = pickerReduce({ ...pickerInit(''), parent: null }, { type: 'up' });
  assert.equal(root.need, null);
});

test('picker: not configured', () => {
  let s = pickerInit('family');
  s = pickerReduce(s, { type: 'loaded', seq: s.seq, data: { configured: false, folders: [] } });
  assert.equal(s.configured, false);
  assert.deepEqual(pickerItems(s), []);
});

test('entries, sizes, mime, urls, links', () => {
  const e = sortEntries([{ name: 'b.txt', path: '/W/b.txt' }, { name: 'Zed', path: '/W/Zed', is_dir: true },
                         { name: 'a.pdf', path: '/W/a.pdf' }]);
  assert.deepEqual(e.map(x => x.name), ['Zed', 'a.pdf', 'b.txt']);
  assert.equal(fmtBytes(512), '512 B');
  assert.equal(fmtBytes(2048), '2 KB');
  assert.equal(fmtBytes(5 * 1024 * 1024), '5.0 MB');
  assert.equal(fmtBytes(undefined), '');
  assert.equal(inlineImage('image/png'), true);
  assert.equal(inlineImage('image/svg+xml'), false);
  assert.equal(isPdf('application/pdf'), true);
  assert.equal(projectUrl('p 1', 'files/raw', { path: '/W/a b.pdf', folder: 0, x: '' }),
    '/v1/history/projects/p%201/files/raw?path=%2FW%2Fa+b.pdf&folder=0');
  assert.equal(projectUrl('p', 'reindex'), '/v1/history/projects/p/reindex');
  assert.equal(safeLink('https://cloud.example/x'), 'https://cloud.example/x');
  assert.equal(safeLink('javascript:alert(1)'), '');
});

test('citations: dedupe by path, unsafe links dropped, capped', () => {
  const c = citationChips([
    { title: 'a.pdf', path: '/W/a.pdf', link: 'https://cloud.example/a' },
    { title: 'A.pdf again', path: '/w/A.PDF' },
    { path: '/W/b.md', link: 'javascript:x' },
    { title: '' },
  ]);
  assert.deepEqual(c, [{ title: 'a.pdf', path: '/W/a.pdf', link: 'https://cloud.example/a', provider: 'nextcloud' },
                       { title: 'b.md', path: '/W/b.md', link: '', provider: 'nextcloud' }]);
  assert.equal(citationChips(Array.from({ length: 20 }, (_, i) => ({ path: `/f${i}` }))).length, 8);
  assert.deepEqual(citationChips(undefined), []);
});

test('reindex status', () => {
  assert.equal(reindexPolling({ status: 'running' }), true);
  assert.equal(reindexPolling({ status: 'done' }), false);
  assert.deepEqual(reindexLabel({ status: 'done', queued: 3, unchanged: 2, skipped: [{}] }),
    { state: 'done', vars: { queued: 3, unchanged: 2, skipped: 1 } });
  assert.equal(reindexLabel(null).state, '');
  assert.equal(reindexLabel({ status: 'error' }).state, 'error');
  assert.equal(reindexLabel({ status: 'running' }).state, 'running');
});

test('server folders (SPEC §21.10): kept apart from Nextcloud ones, never the root', () => {
  const l = cleanFolders([{ provider: 'local', path: '/projects/repo' }, '/projects/repo',
                          { provider: 'local', path: '/' }, { provider: 'local', path: 'projects/REPO/' }]);
  assert.deepEqual(l, [{ provider: 'local', path: '/projects/repo' }, { provider: 'nextcloud', path: '/projects/repo' }]);
  assert.deepEqual(removeFolder(l, '/projects/repo', 'local'), [{ provider: 'nextcloud', path: '/projects/repo' }]);
  assert.equal(firstNextcloud(l), 1);
  assert.equal(firstNextcloud([{ provider: 'local', path: '/p/x' }]), -1);
  assert.equal(folderChip(l[0]).icon, providerIcon(LOCAL));
  assert.notEqual(providerIcon(LOCAL), providerIcon('nextcloud'));
  assert.equal(addFolder([], '/p/x', LOCAL)[0].provider, 'local');
});

test('picker: provider switch, provider list from the server, query string', () => {
  let s = pickerInit('alice');
  s = pickerReduce(s, { type: 'loaded', seq: s.seq, data: { path: '/', folders: [],
    providers: [{ id: 'nextcloud', configured: false }, { id: 'local', configured: true }] } });
  assert.deepEqual(s.providers, ['local']);
  s = pickerReduce(s, { type: 'browse', path: '/Work' });
  s = pickerReduce(s, { type: 'provider', provider: 'local' });
  assert.equal(s.provider, 'local');
  assert.equal(s.path, '/');
  assert.deepEqual(s.need, { path: '/', q: '' });
  assert.equal(pickerReduce(s, { type: 'provider', provider: 'dropbox' }).provider, 'local');
  assert.equal(pickerQuery('alice', { path: '/projects' }, 'local'), 'owner=alice&provider=local&path=%2Fprojects');
  assert.equal(pickerQuery('', { path: '/' }), 'path=%2F');
});

test('index badge of a file (SPEC §21.9)', () => {
  assert.deepEqual(indexBadge({ index: { status: 'indexed', indexed_at: '2026-10-06T08:00:00+00:00' } }),
                   { key: 'indexed', date: '2026-10-06' });
  assert.deepEqual(indexBadge({ index: { status: 'not_indexed' } }), { key: 'not_indexed', date: '' });
  assert.equal(indexBadge({ index: { status: 'weird' } }), null);
  assert.equal(indexBadge({ name: 'x' }), null);
  assert.equal(citationChips([{ title: 'a', path: '/p/a', provider: 'local' }])[0].provider, 'local');
});

test('chat folders (SPEC §21.11): project first, then the chat, deduped, with origin', () => {
  const p = { id: 'p', knowledge_folders: [{ provider: 'nextcloud', path: '/Work' }] };
  const c = { id: 'c', knowledge_folders: [{ provider: 'nextcloud', path: '/work' }, '/Home'] };
  assert.deepEqual(mergedFolders(p, c), [
    { provider: 'nextcloud', path: '/Work', origin: 'project' },
    { provider: 'nextcloud', path: '/Home', origin: 'conversation' }]);
  // a new chat: its pending list replaces the conversation's
  assert.deepEqual(mergedFolders(null, null, ['/Draft']), [{ provider: 'nextcloud', path: '/Draft', origin: 'conversation' }]);
  // a system project contributes nothing
  assert.deepEqual(mergedFolders({ ...p, system: true }, null), []);
  assert.deepEqual(mergedFolders(null, null), []);
});

test('scope urls: projects and conversations', () => {
  assert.equal(scopeUrl(scopeOf('conversation', 'c 1'), 'files/preview', { path: '/W/a.md' }),
    '/v1/history/conversations/c%201/files/preview?path=%2FW%2Fa.md');
  assert.equal(scopeUrl('p', 'files'), '/v1/history/projects/p/files');
  assert.equal(scopeUrl(scopeOf('weird', 'x'), 'reindex'), '/v1/history/projects/x/reindex');
});

test('picker shows a not connected Nextcloud and moves away from it only by itself', () => {
  let s = pickerInit('alice');
  const data = { configured: false, path: '/', folders: [],
                 providers: [{ id: 'nextcloud', configured: false }, { id: 'local', configured: true }] };
  s = pickerReduce(s, { type: 'loaded', seq: s.seq, data });
  assert.deepEqual(providerTabs(s), [{ id: 'nextcloud', configured: false, active: true },
                                     { id: 'local', configured: true, active: false }]);
  assert.equal(autoProvider(s), 'local');
  s = pickerReduce(s, { type: 'provider', provider: 'local', auto: true });
  assert.equal(s.auto, true);
  // the user picks the Nextcloud tab: it stays there and says how to connect it
  s = pickerReduce(s, { type: 'provider', provider: 'nextcloud' });
  s = pickerReduce(s, { type: 'loaded', seq: s.seq, data });
  assert.equal(s.provider, 'nextcloud');
  assert.equal(s.configured, false);
  assert.equal(autoProvider(s), null);
  // only Nextcloud, not connected: nowhere to go, the hint shows
  let n = pickerInit('bob');
  n = pickerReduce(n, { type: 'loaded', seq: n.seq, data: { configured: false, providers: [{ id: 'nextcloud', configured: false }] } });
  assert.equal(autoProvider(n), null);
  assert.deepEqual(providerTabs(n), [{ id: 'nextcloud', configured: false, active: true }]);
});
