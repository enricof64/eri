// SPDX-License-Identifier: AGPL-3.0-only
// ERI Architect zone model (SPEC §814): `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { isAvailable, secretSlug, refOf, insertRef, applyRedaction, targetNote, lastUndoable, secretRows,
  canRestoreOriginal, errorKey } from '../js/chat/architect-model.js';

test('the zone is hidden unless the server says it is available', () => {
  assert.equal(isAvailable({ available: true }), true);
  assert.equal(isAvailable({ available: false }), false);
  assert.equal(isAvailable(null), false);
  assert.equal(isAvailable({}), false);
});

test('secret names are vault slugs', () => {
  assert.equal(secretSlug('My Notes key!'), 'my-notes-key');
  assert.equal(secretSlug('  Éléphant API '), 'elephant-api');
  assert.equal(secretSlug('???'), '');
  assert.equal(secretSlug('a'.repeat(80)).length, 48);
  assert.equal(refOf('notes'), '{{secret:notes}}');
});

test('a reference is inserted at the caret with spaces around it', () => {
  assert.equal(insertRef('use key', '{{secret:k}}'), 'use key {{secret:k}}');
  assert.equal(insertRef('use  now', '{{secret:k}}', 4), 'use {{secret:k}} now');
  assert.equal(insertRef('', '{{secret:k}}'), '{{secret:k}}');
  assert.equal(insertRef('ab', '{{secret:k}}', 99), 'ab {{secret:k}}');
});

test('the redacted text replaces the bubble of that turn only', () => {
  const msgs = [{ turnId: 'a', text: 'one' }, { turnId: 'b', text: 'my key is sk-123' }];
  const out = applyRedaction(msgs, { type: 'user_text_redacted', turn_id: 'b', text: 'my key is {{secret:captured-1}}' });
  assert.equal(out[1].text, 'my key is {{secret:captured-1}}');
  assert.equal(out[1].redacted, true);
  assert.equal(out[0].text, 'one');
  assert.equal(applyRedaction(msgs, { type: 'x' }), msgs);
  assert.equal(applyRedaction(msgs, { type: 'user_text_redacted', turn_id: 'zz', text: 't' }).length, 2);
});

test('an agent page session names its target', () => {
  const t = targetNote({ id: 'abc', name: 'Chef «x»' }, 'make it brief');
  assert.match(t, /id abc/);
  assert.match(t, /make it brief$/);
  assert.equal(targetNote(null, 'hi'), 'hi');
});

test('undo offers the newest change that can be undone', () => {
  assert.equal(lastUndoable([{ id: 1, undoable: false }, { id: 2, undoable: true }, { id: 3, undoable: true }]).id, 2);
  assert.equal(lastUndoable([]), null);
});

test('secret rows carry no value', () => {
  const r = secretRows([{ name: 'k1', label: 'L', used_by: ['mcp:a'], last_used: 5, created: 1, value: 'LEAK' }]);
  assert.deepEqual(Object.keys(r[0]).sort(), ['created', 'label', 'lastUsed', 'name', 'ref', 'used']);
  assert.equal(r[0].ref, '{{secret:k1}}');
});

test('restore original only for installed agents; errors map to keys', () => {
  assert.equal(canRestoreOriginal({ hub: { ref: 'bundled/x' } }), true);
  assert.equal(canRestoreOriginal({ name: 'mine' }), false);
  assert.equal(errorKey('builder.changed'), 'changed');
  assert.equal(errorKey('builder.surface'), 'surface');
  assert.equal(errorKey('zzz'), 'generic');
});
