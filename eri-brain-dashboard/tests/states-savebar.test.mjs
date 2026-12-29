// SPDX-License-Identifier: MPL-2.0
// Skeleton / error block (js/states.js) and the save-bar state machine (js/savebar.js). Fictional data only.
import './_i18n-stub.mjs';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
const { skeleton, errorState, SKELETON_WIDTHS } = await import('../js/states.js');
const { SaveState } = await import('../js/savebar.js');

test('skeleton: N lines, bounded, announced as busy', () => {
  assert.equal((skeleton(3).match(/sk-line/g) || []).length, 3);
  assert.equal((skeleton(99).match(/sk-line/g) || []).length, 12);
  assert.equal((skeleton(0).match(/sk-line/g) || []).length, 4);
  assert.match(skeleton(2), /role="status" aria-busy="true"/);
  assert.ok(SKELETON_WIDTHS.every(w => w > 0 && w <= 100));
});

test('errorState escapes the message and offers retry unless asked not to', () => {
  const h = errorState('<b>x</b> & "y"');
  assert.ok(!h.includes('<b>x'));
  assert.match(h, /data-retry/);
  assert.match(h, /role="alert"/);
  assert.ok(!errorState('boom', { retry: false }).includes('data-retry'));
});

test('SaveState: hidden until edited, Cancel restores, Save promotes the draft', () => {
  const s = new SaveState({ a: '1', b: '2' });
  assert.equal(s.visible, false);
  s.edit({ a: '9', b: '2' });
  assert.equal(s.dirty, true); assert.equal(s.visible, true);
  s.edit({ a: '1', b: '2' });
  assert.equal(s.visible, false, 'reverting by hand hides the bar');
  s.edit({ a: '9', b: '2' });
  assert.deepEqual(s.cancel(), { a: '1', b: '2' }); assert.equal(s.visible, false);
  s.edit({ a: '9', b: '2' });
  assert.equal(s.begin(), true); assert.equal(s.begin(), false, 'no double save');
  s.succeed(); assert.equal(s.dirty, false); assert.equal(s.visible, false);
});

test('SaveState: a failed save keeps the bar and the draft', () => {
  const s = new SaveState({ a: '1' });
  s.edit({ a: '2' }); s.begin(); s.fail('offline');
  assert.equal(s.status, 'error'); assert.equal(s.error, 'offline'); assert.equal(s.visible, true);
  assert.deepEqual(s.draft, { a: '2' });
  assert.equal(s.begin(), true, 'retry is possible');
});

test('locale keys used by the shared states exist in en and it', () => {
  for (const l of ['en', 'it']) {
    const j = JSON.parse(readFileSync(new URL(`../locales/${l}.json`, import.meta.url), 'utf8'));
    for (const k of ['loading', 'retry', 'error_generic', 'unsaved_changes', 'saving', 'save_failed']) assert.ok(j.common?.[k], `${l}: common.${k}`);
  }
});
