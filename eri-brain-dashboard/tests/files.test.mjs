// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/files/model.js';

test('url keeps the space encoded and drops empty parameters', () => {
  assert.equal(M.url('personal-alice', 'docs', { status: 'review', q: '', limit: 50, tag: null }),
    '/files-api/v1/files/personal-alice/docs?status=review&limit=50');
  assert.equal(M.url('a b', 'trash'), '/files-api/v1/files/a%20b/trash');
});

test('sizes are human', () => {
  assert.equal(M.fmtSize(0), '0 B');
  assert.equal(M.fmtSize(1536), '1.5 KB');
  assert.equal(M.fmtSize(10 * 1024 * 1024), '10 MB');
  assert.equal(M.fmtSize(-1), '');
  assert.equal(M.fmtSize('x'), '');
});

test('deadlines are classified against today', () => {
  assert.equal(M.daysUntil('2027-01-31', '2027-01-01'), 30);
  assert.equal(M.dueClass('2026-12-01', '2026-12-20'), 'overdue');
  assert.equal(M.dueClass('2026-12-25', '2026-12-20'), 'soon');
  assert.equal(M.dueClass('2027-06-01', '2026-12-20'), 'later');
  assert.equal(M.dueClass('nonsense', '2026-12-20'), '');
});

test('a row never trusts a field to exist', () => {
  const r = M.rowOf({ id: 'x', name: 'a.pdf', doc: { doc_type: 'invoice', confidence: 0.9, tags: ['a'], deadlines: 'no' } });
  assert.deepEqual([r.type, r.confidence, r.tags, r.deadlines], ['invoice', 0.9, ['a'], []]);
  assert.equal(M.rowOf(null).name, '');
});

test('only the fields a person changed are sent', () => {
  assert.deepEqual(M.changedFields({ doc_type: 'invoice', correspondent: 'Acme' }, { doc_type: 'invoice', correspondent: ' Acme Energy ' }),
    { correspondent: 'Acme Energy' });
  assert.deepEqual(M.changedFields({ doc_type: 'a' }, { doc_type: 'a' }), {});
});

// ---- F2: browsing ----

test('urls for search, pages, thumbnails and previews', () => {
  assert.equal(M.searchUrl('café menu', { limit: 20 }), '/files-api/v1/files/search?q=caf%C3%A9+menu&limit=20');
  assert.equal(M.searchUrl('a', { space: 'personal-alice' }), '/files-api/v1/files/search?q=a&limit=50&space=personal-alice');
  assert.equal(M.treeUrl('s', '', '', 200), '/files-api/v1/files/s/tree?limit=200');
  assert.equal(M.treeUrl('s', 'id-1', 'f 1.txt', 5), '/files-api/v1/files/s/tree?parent=id-1&after=f+1.txt&limit=5');
  assert.equal(M.thumbUrl('s', 'x/y'), '/files-api/v1/files/s/items/x%2Fy/thumb?size=128');
  assert.equal(M.previewUrl('s', 'i'), '/files-api/v1/files/s/items/i/preview');
});

test('what can be previewed follows the file name', () => {
  assert.equal(M.previewKind('A.JPG'), 'image');
  assert.equal(M.previewKind('notes.md'), 'markdown');
  assert.equal(M.previewKind('a.pdf'), 'pdf');
  assert.equal(M.previewKind('main.rs'), 'text');
  assert.equal(M.previewKind('x.zip'), 'none');
  assert.equal(M.previewKind('README'), 'none');
  assert.equal(M.previewKind(null), 'none');
});

test('a virtual list draws only the rows near the viewport', () => {
  const w = (scrollTop, count = 50_000) => M.windowRange({ scrollTop, viewport: 480, rowH: 48, count, overscan: 4 });
  assert.deepEqual(w(0), { start: 0, end: 15, top: 0, total: 2_400_000 });
  const mid = w(48 * 10_000);
  assert.equal(mid.start, 9_996);
  assert.ok(mid.end - mid.start <= 20, 'never more than a screenful plus overscan');
  assert.equal(mid.top, 9_996 * 48);
  const end = w(48 * 49_995);
  assert.equal(end.end, 50_000);
  assert.deepEqual(M.windowRange({ scrollTop: 0, viewport: 480, count: 0 }), { start: 0, end: 0, top: 0, total: 0 });
  assert.deepEqual(M.windowRange({ scrollTop: -50, viewport: 100, rowH: 10, count: 3, overscan: 0 }).start, 0);
});

test('a late answer never overwrites a newer one', () => {
  const g = M.makeGate();
  const ab = g.next();
  const abc = g.next();
  assert.equal(g.current(ab), false, '"ab" came back after "abc" was asked');
  assert.equal(g.current(abc), true);
  g.bump();
  assert.equal(g.current(abc), false, 'a keystroke invalidates what is in flight');
});

function fakeLoader() {
  const calls = [], pending = new Map();
  const load = (u, signal) => new Promise(res => {
    calls.push(u);
    pending.set(u, { res, signal });
  });
  return { calls, pending, load, finish: u => pending.get(u).res(`blob:${u}`) };
}

test('thumbnails load a few at a time and the rest wait', async () => {
  const f = fakeLoader();
  const q = new M.FetchQueue(2, f.load);
  const ps = ['a', 'b', 'c', 'd'].map(k => q.enqueue(k, `/u/${k}`));
  await Promise.resolve(); await Promise.resolve();
  assert.deepEqual(f.calls, ['/u/a', '/u/b']);
  assert.equal(q.inFlight, 2); assert.equal(q.queued, 2);
  f.finish('/u/a');
  assert.equal(await ps[0], 'blob:/u/a');
  await new Promise(r => setTimeout(r, 0));
  assert.deepEqual(f.calls, ['/u/a', '/u/b', '/u/c']);
  assert.equal(q.enqueue('c', '/u/c'), q.running.get('c').promise, 'the same key is not asked twice');
  f.finish('/u/b'); f.finish('/u/c');
  await new Promise(r => setTimeout(r, 0));
  f.finish('/u/d');
  assert.equal(await ps[3], 'blob:/u/d');
});

test('leaving a folder cancels queued thumbnails without starting them and aborts running ones', async () => {
  const f = fakeLoader();
  const q = new M.FetchQueue(1, f.load);
  const p1 = q.enqueue('a', '/u/a'), p2 = q.enqueue('b', '/u/b'), p3 = q.enqueue('c', '/u/c');
  await Promise.resolve(); await Promise.resolve();
  q.cancel('b'); // scrolled away while queued
  assert.equal(await p2, undefined);
  q.cancelAll(); // navigation
  assert.equal(await p3, undefined);
  assert.equal(f.pending.get('/u/a').signal.aborted, true, 'the running request is aborted');
  f.finish('/u/a');
  assert.equal(await p1, undefined, 'an answer that arrives after the abort is dropped');
  await new Promise(r => setTimeout(r, 0));
  assert.deepEqual(f.calls, ['/u/a'], 'b and c never started');
});

// ---- the read-only server view (spec 992) ----

test('the Server section exists only where the helper answers', () => {
  assert.ok(!M.sectionsFor(false).includes('server'));
  assert.deepEqual(M.sectionsFor(true).slice(-1), ['server']);
});

test('host-ro urls keep their own prefix and drop empty parameters and false flags', () => {
  assert.equal(M.roUrl('list', { root: 'cache', path: '', after: null, limit: 200, wake: false }), '/host-ro-api/v1/ro/list?root=cache&limit=200');
  assert.equal(M.roUrl('size', { root: 'disk1', path: 'a b', wake: true }), '/host-ro-api/v1/ro/size?root=disk1&path=a+b&wake=1');
  assert.ok(!M.roUrl('roots').includes('/files-api/'));
});

test('a host preview is decided by the type the helper sent', () => {
  assert.equal(M.roPreviewKind('image/png'), 'image');
  assert.equal(M.roPreviewKind('text/plain; charset=utf-8'), 'text');
  for (const c of ['application/octet-stream', 'text/html', 'image/svg+xml', 'image/svg+xml;x', 'image/png-evil', '', null, undefined]) {
    assert.equal(M.roPreviewKind(c), 'none', String(c));
  }
});

test('host paths join and climb without ever producing a dot segment', () => {
  assert.equal(M.roJoin('', 'a'), 'a');
  assert.equal(M.roJoin('a/b', 'c'), 'a/b/c');
  assert.equal(M.roParent('a/b/c'), 'a/b');
  assert.equal(M.roParent('a'), '');
});

test('the Server view is read-only by construction: no write verbs, no storage, no secrets in URLs', async () => {
  const { readFile } = await import('node:fs/promises');
  const src = await readFile(new URL('../js/files/server.js', import.meta.url), 'utf8');
  for (const verb of ['PUT', 'PATCH']) assert.ok(!new RegExp(`method:\\s*'${verb}'`).test(src), verb);
  assert.ok(!/localStorage|sessionStorage|indexedDB|document\.cookie/.test(src), 'secrets stay in memory');
  assert.ok(!/\?token=|&token=|access_token/.test(src), 'the token travels in a header only');
  // the only DELETEs are the helper's session logout and the cancel of a size job (a walk must not outlive its page)
  const dels = src.match(/[^\n]*method:\s*'DELETE'[^\n]*/g) || [];
  assert.equal(dels.length, 2);
  assert.ok(dels.some(l => l.includes('/v1/ro/session')));
  assert.ok(dels.some(l => l.includes('size/')));
  // leaving a folder, locking and destroying all cancel what is running
  assert.match(src, /async function draw\(\) \{\s*if \(S\.dead\) return;\s*cancelJobs\(\);/);
  assert.match(src, /function lock\(\) \{ cancelJobs\(\);/);
  assert.match(src, /destroy\(\) \{\s*cancelJobs\(\);/);
});

test('thumbWanted: a row that has a thumbnail or whose last request failed is not requested again', () => {
  const blobs = new Map([['a', 'blob:1']]);
  const failed = new Set(['b']);
  assert.equal(M.thumbWanted('a', blobs, failed), false);
  assert.equal(M.thumbWanted('b', blobs, failed), false);
  assert.equal(M.thumbWanted('c', blobs, failed), true);
});
