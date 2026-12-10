// SPDX-License-Identifier: AGPL-3.0-only
// The shared stepped slider: step <-> option mapping, disabled stops, markup.
import test from 'node:test';
import assert from 'node:assert/strict';
import { stepIndex, stepOption, stepAdjustable, sliderOption, stepSliderHtml } from '../js/chat/pick-sliders.js';

const OPTS = ['off', 'low', 'medium', 'high'];

test('stepIndex / stepOption: each option maps to its position and back; stale values read as the fallback', () => {
  OPTS.forEach((o, i) => { assert.equal(stepIndex(OPTS, o), i); assert.equal(stepOption(OPTS, String(i)), o); });
  assert.equal(stepIndex(OPTS, 'max', 'medium'), 2);
  assert.equal(stepIndex(OPTS, 'max', 'gone'), 0);
  assert.equal(stepIndex(OPTS, null), 0);
  assert.equal(stepOption(OPTS, '9'), 'high'); assert.equal(stepOption(OPTS, '-3'), 'off');
  assert.equal(stepOption(OPTS, '1.6'), 'medium'); assert.equal(stepOption(OPTS, 'x'), 'off');
  assert.equal(stepOption([], '0'), null);
});

test('a slider with fewer than two stops is disabled; none draws nothing', () => {
  assert.ok(stepAdjustable(['a', 'b'])); assert.ok(!stepAdjustable(['a'])); assert.ok(!stepAdjustable([]));
  assert.match(stepSliderHtml({ title: 'R', options: ['on'], labels: ['On'], current: 'on' }), /disabled/);
  assert.ok(!/stepslider-rec|stepslider-ends/.test(stepSliderHtml({ title: 'R', options: ['on'], labels: ['On'], current: 'on', recommended: 'on' })));
  assert.equal(stepSliderHtml({ title: 'R', options: [], labels: [] }), '');
  assert.ok(!/ disabled/.test(stepSliderHtml({ title: 'R', options: ['a', 'b'], labels: ['A', 'B'], current: 'a' })));
  assert.match(stepSliderHtml({ title: 'R', options: ['a', 'b'], labels: ['A', 'B'], current: 'a', disabled: true }), / disabled/);
});

test('markup: range with step bounds, spoken value, end labels, recommended badge/marker, escaped', () => {
  const h = stepSliderHtml({ id: 'effort', act: 'effort-slide', title: 'Reasoning', options: OPTS, labels: ['Off', 'Low', 'Medium', '<b>High</b>'],
    current: 'medium', recommended: 'medium', recLabel: 'Recommended' });
  assert.match(h, /min="0" max="3" step="1" value="2"/);
  assert.match(h, /aria-valuetext="Medium, Recommended"/);
  assert.match(h, /stepslider-badge">Recommended/);
  assert.match(h, /--ss-at:0\.6667/);
  assert.match(h, /<span>Off<\/span><span>&lt;b&gt;High&lt;\/b&gt;<\/span>/);
  assert.ok(!h.includes('<b>High'));
  const el = { dataset: { opts: JSON.stringify(OPTS) }, value: '3' };
  assert.equal(sliderOption(el), 'high');
  assert.equal(sliderOption({ dataset: { opts: '{bad' }, value: '1' }), null);
});
