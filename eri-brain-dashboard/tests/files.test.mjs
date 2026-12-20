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
