// SPDX-License-Identifier: AGPL-3.0-only
import test from 'node:test';
import assert from 'node:assert/strict';
import { effectivePins, togglePin, movePin } from '../js/chat/model-pins.js';

const CLOUD = ['a', 'b', 'c', 'd', 'e'];

test('never customised pins nothing: no provider is favoured by default', () => {
  assert.deepEqual(effectivePins(CLOUD, null), []);
  assert.deepEqual(effectivePins(CLOUD, undefined), []);
  assert.deepEqual(effectivePins([], null), []);
});

test('a saved list wins, in its order; unknown and repeated ids drop; [] is none on purpose', () => {
  assert.deepEqual(effectivePins(CLOUD, ['d', 'x', 'a', 'd']), ['d', 'a']);
  assert.deepEqual(effectivePins(CLOUD, []), []);
});

test('toggle adds at the end and removes', () => {
  assert.deepEqual(togglePin(CLOUD, null, 'b'), ['b']);
  assert.deepEqual(togglePin(CLOUD, ['a'], 'e'), ['a', 'e']);
  assert.deepEqual(togglePin(CLOUD, ['a', 'e'], 'e'), ['a']);
});

test('move swaps with the neighbour and stops at the ends', () => {
  assert.deepEqual(movePin(CLOUD, ['a', 'b', 'c'], 'c', -1), ['a', 'c', 'b']);
  assert.deepEqual(movePin(CLOUD, ['a', 'b', 'c'], 'a', -1), ['a', 'b', 'c']);
  assert.deepEqual(movePin(CLOUD, ['a', 'b', 'c'], 'c', 1), ['a', 'b', 'c']);
  assert.deepEqual(movePin(CLOUD, ['a', 'b'], 'zz', 1), ['a', 'b']);
});
