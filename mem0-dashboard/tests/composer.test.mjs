// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the chat composer's pure helpers (js/chat/composer.js).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { hasDraft, insertDictation } from '../js/chat/composer.js';

test('hasDraft: blank text with no files is the only "nothing to send" case', () => {
  assert.equal(hasDraft('', false), false);
  assert.equal(hasDraft('   \n  ', false), false);
  assert.equal(hasDraft(null, false), false);
  assert.equal(hasDraft(undefined, false), false);
  assert.equal(hasDraft('  hi  ', false), true);
  assert.equal(hasDraft('', true), true);
  assert.equal(hasDraft('   ', true), true);
});

test('insertDictation: an empty or blank draft is replaced, not joined', () => {
  assert.equal(insertDictation('', 'hello there'), 'hello there');
  assert.equal(insertDictation('   ', 'hello'), 'hello');
  assert.equal(insertDictation(null, 'hello'), 'hello');
});

test('insertDictation: a non-empty draft is appended to, never overwritten', () => {
  assert.equal(insertDictation('draft', 'more'), 'draft more');
  assert.equal(insertDictation('draft ', 'more'), 'draft more');
  assert.equal(insertDictation('draft\n', 'more'), 'draft\nmore');
});

test('insertDictation: a blank transcript changes nothing', () => {
  assert.equal(insertDictation('draft', ''), 'draft');
  assert.equal(insertDictation('draft', '   '), 'draft');
});
