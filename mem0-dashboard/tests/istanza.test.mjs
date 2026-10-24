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
