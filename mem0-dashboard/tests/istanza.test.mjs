// SPDX-License-Identifier: AGPL-3.0-only
import test from 'node:test';
import assert from 'node:assert/strict';
import { collectChanges } from '../js/tabs/istanza-model.js';

const fields = {
  assistant_name: { value: 'ERI', stored: null, source: 'default' },
  tts_voice: { value: 'giovanni', stored: 'giovanni', source: 'env' },
  timezone: { value: 'Europe/Rome', stored: 'Europe/Rome', source: 'stored' },
  stt_hints: { value: true, stored: null, source: 'default' },
};

test('only changed fields, never env-pinned ones', () => {
  assert.deepEqual(collectChanges(fields, [
    { key: 'assistant_name', value: ' Nova ' },
    { key: 'tts_voice', value: 'other' },
    { key: 'timezone', value: 'Europe/Rome' },
    { key: 'stt_hints', value: 'true' },
  ]), { assistant_name: 'Nova' });
});

test('emptying a saved field forgets it; booleans compare to the effective value', () => {
  assert.deepEqual(collectChanges(fields, [
    { key: 'timezone', value: '  ' },
    { key: 'stt_hints', value: 'false' },
    { key: 'unknown', value: 'x' },
  ]), { timezone: null, stt_hints: false });
});

test('a whole-number field: 0 is a value, emptying it forgets it', () => {
  const f = { image_gen_max_per_hour: { value: 0, stored: null, source: 'default' } };
  assert.deepEqual(collectChanges(f, [{ key: 'image_gen_max_per_hour', value: '0' }]), { image_gen_max_per_hour: '0' });
  assert.deepEqual(collectChanges(f, [{ key: 'image_gen_max_per_hour', value: '' }]), {});
  const g = { image_gen_max_per_hour: { value: 5, stored: 5, source: 'stored' } };
  assert.deepEqual(collectChanges(g, [{ key: 'image_gen_max_per_hour', value: '' }]), { image_gen_max_per_hour: null });
  assert.deepEqual(collectChanges(g, [{ key: 'image_gen_max_per_hour', value: '5' }]), {});
});

test('image model aliases are plain text fields: a CSV is sent as typed, emptying forgets it', () => {
  const f = { image_models: { value: '', stored: 'a,b', source: 'stored' }, image_model: { value: '', stored: null, source: 'default' } };
  assert.deepEqual(collectChanges(f, [{ key: 'image_models', value: 'a,b,c' }, { key: 'image_model', value: 'local-image' }]),
    { image_models: 'a,b,c', image_model: 'local-image' });
  assert.deepEqual(collectChanges(f, [{ key: 'image_models', value: '' }]), { image_models: null });
});
