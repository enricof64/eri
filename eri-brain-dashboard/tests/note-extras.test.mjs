// SPDX-License-Identifier: MPL-2.0
// Tab Note, the other half: js/tabs/note-extras-model.js, the nginx entries and the strings in both languages. Invented data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as X from '../js/tabs/note-extras-model.js';

const flat = (o, p = '') => Object.entries(o).reduce((a, [k, v]) => (v && typeof v === 'object' ? Object.assign(a, flat(v, p + k + '.')) : (a[p + k] = v, a)), {});
const conf = readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8');
const allowed = path => [...conf.matchAll(/location ~ "(\^\/assist\/v1\/[^"]*)" \{/g)].some(m => new RegExp(m[1]).test('/assist' + path));

test('normalizeTrash: newest deletion first, junk dropped, a store without trash says so', () => {
  const v = X.normalizeTrash({ available: true, retention_days: 14, items: [null, { title: 'no id' },
    { id: '7.d100', title: 'Old', deleted_at: 100, purge_after: 900 }, { id: '8.d200', title: 'New', category: 'Home', deleted_at: 200, size: 2048 }] });
  assert.deepEqual(v.items.map(i => i.id), ['8.d200', '7.d100']);
  assert.equal(v.days, 14); assert.equal(v.available, true); assert.equal(v.items[0].category, 'Home');
  assert.equal(X.normalizeTrash({ available: false, items: [] }).available, false);
  assert.deepEqual(X.normalizeTrash(null), { available: true, days: 30, items: [] });
});

test('daysLeft and sizeText', () => {
  assert.equal(X.daysLeft(0, 0), null);
  assert.equal(X.daysLeft(86400 * 3, 0), 3);
  assert.equal(X.daysLeft(100, 5000), 0);                       // past its day: today, never negative
  assert.equal(X.sizeText(10), '10 B'); assert.equal(X.sizeText(2048), '2 KB'); assert.equal(X.sizeText(3 * 1048576), '3.0 MB');
});

test('normalizeShared: read-only notes of other people, newest first', () => {
  const v = X.normalizeShared({ notes: [null, { title: 'x' }, { uid: 'a', owner: 'nova', title: 'Old', modified: 1 }, { uid: 'b', owner: 'luna', content: '# Plan\ntext', modified: 9, role: 'write' }] });
  assert.deepEqual(v.map(n => n.uid), ['b', 'a']);
  assert.equal(X.sharedTitle(v[0], '—'), 'Plan'); assert.equal(X.sharedTitle(v[1], '—'), 'Old'); assert.equal(X.sharedTitle({ title: '', content: '' }, '—'), '—');
  assert.deepEqual(X.normalizeShared({}), []);
});

test('shares: normalise, the member shape and the body', () => {
  const v = X.normalizeShares({ members: [{ member: 'luna', role: 'write' }, { member: '' }], inherited: [{ member: 'family', role: 'x', from: 'Home' }] });
  assert.deepEqual(v, { members: [{ member: 'luna', role: 'write' }], inherited: [{ member: 'family', role: 'read', from: 'Home' }] });
  for (const ok of ['luna', 'family', 'a.b-c_d']) assert.equal(X.memberOk(ok), true, ok);
  for (const bad of ['', '..', 'a/b', '-x', 'a b', 'x'.repeat(65)]) assert.equal(X.memberOk(bad), false, bad);
  assert.deepEqual(X.shareBody(' Luna ', 'write'), { member: 'luna', role: 'write' });
  assert.deepEqual(X.shareBody('luna', 'admin'), { member: 'luna', role: 'read' });
});

test('what each store can do', () => {
  assert.equal(X.canExport({ backend: 'internal' }), true);
  assert.equal(X.canExport({ backend: 'nextcloud' }), false); assert.equal(X.canExport(null), false);
  assert.equal(X.canShare({ backend: 'files' }), true);
  assert.equal(X.canShare({ backend: 'files', read_only: true }), false); assert.equal(X.canShare({ backend: 'internal' }), false);
});

test('import: the file is checked before the request, the report is read leniently', () => {
  assert.equal(X.importProblem(null), 'not_zip');
  assert.equal(X.importProblem({ name: 'a.txt', size: 5 }), 'not_zip');
  assert.equal(X.importProblem({ name: 'a.ZIP', size: 0 }), 'empty');
  assert.equal(X.importProblem({ name: 'a.zip', size: X.MAX_IMPORT_BYTES + 1 }), 'too_big');
  assert.equal(X.importProblem({ name: 'a.zip', size: 10 }), '');
  assert.deepEqual(X.importSummary({ apply: true, notes: 5, created: 3, already_there: 2, files: 4, skipped: [1], files_skipped: [1, 2], errors: [] }),
    { apply: true, notes: 5, created: 3, already: 2, files: 4, skipped: 1, filesSkipped: 2, errors: 0 });
  assert.equal(X.importSummary(null).notes, 0);
  assert.equal(X.exportName(new Date(Date.UTC(2026, 0, 5))), 'eri-notes-20260105.zip');
});

test('nginx: the routes pass, one path segment at most, and nothing wider', () => {
  for (const p of ['/v1/notes/trash', '/v1/notes/trash/12.d1700000000', '/v1/notes/trash/My%20note.md.d1700000000/restore', '/v1/notes/export', '/v1/notes/import',
    '/v1/notes/shared', '/v1/notes/shared/it_0123-abc', '/v1/notes/42/shares', '/v1/notes/42/shares/luna']) assert.equal(allowed(p), true, p);
  for (const p of ['/v1/notes/trash/a/b', '/v1/notes/trash/a/restore/x', '/v1/notes/shared/a/b', '/v1/notes/42/shares/a/b', '/v1/notes/x/shares', '/v1/notes/42/shares/-x',
    '/v1/notes/export/x', '/v1/notes/transcribe', '/v1/notes/eri']) assert.equal(allowed(p), false, p);
});

test('strings in both languages; the tab mounts the pane', () => {
  for (const lang of ['en', 'it']) {
    const loc = flat(JSON.parse(readFileSync(new URL(`../locales/${lang}.json`, import.meta.url), 'utf8')));
    for (const k of ['open', 'aria', 'tab.trash', 'tab.shared', 'tab.vault', 'error', 'trash.intro', 'trash.unavailable', 'trash.empty', 'trash.left', 'trash.restore', 'trash.purge',
      'trash.empty_all', 'trash.restored', 'trash.purged', 'trash.purge_confirm', 'trash.empty_confirm', 'shared.intro', 'shared.empty', 'shared.from', 'vault.not_here', 'vault.export',
      'vault.export_intro', 'vault.export_go', 'vault.import', 'vault.import_intro', 'vault.file', 'vault.preview', 'vault.apply', 'vault.working', 'vault.done', 'vault.bad.not_zip',
      'vault.bad.empty', 'vault.bad.too_big', 'vault.r_notes', 'vault.r_new', 'vault.r_there', 'vault.r_files', 'vault.r_skipped', 'vault.r_errors', 'share.open', 'share.title',
      'share.none', 'share.who', 'share.who_ph', 'share.role.label', 'share.role.read', 'share.role.write', 'share.add', 'share.stop', 'share.inherited', 'share.bad', 'share.done', 'share.stopped']) {
      assert.ok(loc[`tab.note.extras.${k}`], `${lang}: ${k}`);
    }
  }
  const tab = readFileSync(new URL('../js/tabs/note.js', import.meta.url), 'utf8');
  assert.ok(tab.includes("mode === 'extras'") && tab.includes('mountExtras(') && tab.includes('mountShare('));
});
