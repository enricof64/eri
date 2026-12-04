// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §842: Settings > Models > Sampling (js/settings/sampling-model.js).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { normalizeSampling, parseTemp, samplingBody, vendorLine } from '../js/settings/sampling-model.js';

const raw = { vendor_recommended: { thinking: 1.0, nothink: 0.7 }, default_thinking: 0.8, default_nothink: 0.6, min: 0.2, max: 1.2,
  adjustable: true, adjustable_thinking: true, stored: false };

test('the record is read as the server sent it', () => {
  const r = normalizeSampling(raw);
  assert.equal(r.defaultThinking, 0.8);
  assert.equal(r.max, 1.2);
  assert.equal(vendorLine(r), '1 / 0.7');
  assert.equal(normalizeSampling(null), null, 'an older server: no section');
  assert.equal(vendorLine(normalizeSampling({ ...raw, vendor_recommended: null })), '');
});

test('inputs become the PATCH fields; junk is refused, empty is left out', () => {
  assert.deepEqual(samplingBody({ default_thinking: '0,9', default_nothink: '', min: '0.3', max: '1.1', adjustable: false }),
    { default_thinking: 0.9, min: 0.3, max: 1.1, adjustable: false });
  assert.deepEqual(samplingBody({ default_thinking: '0.9', min: '0.3' }, { withRange: false }), { default_thinking: 0.9 });
  assert.throws(() => samplingBody({ default_thinking: 'abc' }), /default_thinking/);
  assert.ok(Number.isNaN(parseTemp('x')));
  assert.equal(parseTemp(' '), null);
});
