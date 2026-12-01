// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §123: the web chat's one reasoning selector (js/chat/reasoning.js).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as RS from '../js/chat/reasoning.js';
import { chatModelOptions } from '../js/chat/models.js';

const qwen = { supports_thinking: true, reasoning_levels: ['low', 'medium', 'high'], default_reasoning_level: 'high',
  thinking_toggle: true, reasoning_options: ['off', 'low', 'medium', 'high'], default_reasoning: 'off' };

test('options come from the server, in order, off first', () => {
  const c = RS.reasoningCaps(qwen);
  assert.deepEqual(c.options, ['off', 'low', 'medium', 'high']);
  assert.equal(c.start, 'off');
  assert.equal(RS.reasoningCaps({ supports_thinking: false }), null, 'no reasoning: no selector');
  assert.equal(RS.reasoningCaps(null), null);
});

test('older server: options derived from the old fields', () => {
  assert.deepEqual(RS.reasoningCaps({ supports_thinking: true, reasoning_levels: ['low', 'high'] }).options, ['off', 'low', 'high']);
  assert.deepEqual(RS.reasoningCaps({ supports_thinking: true }).options, ['off', 'on']);
  const always = RS.reasoningCaps({ supports_thinking: true, reasoning_levels: ['low', 'medium'], default_reasoning_level: 'medium', thinking_toggle: false });
  assert.deepEqual(always.options, ['low', 'medium']);
  assert.equal(RS.currentOption(always, false), 'medium', 'always thinks: never «No»');
});

test('the selector says what the next message does', () => {
  const c = RS.reasoningCaps(qwen);
  assert.equal(RS.currentOption(c, false), 'off');
  assert.equal(RS.currentOption(c, true), 'high', 'on: the model default level');
  assert.equal(RS.currentOption(c, 'low'), 'low');
  assert.equal(RS.currentOption(c, 'bogus'), 'high');
  assert.equal(RS.currentOption(null, true), '');
});

test('pick and turn fields', () => {
  const c = RS.reasoningCaps(qwen);
  assert.equal(RS.pickReason('off'), false);
  assert.equal(RS.pickReason('on'), true);
  assert.equal(RS.pickReason('medium'), 'medium');
  assert.deepEqual(RS.turnThinking(c, 'off'), { thinking: false });
  assert.deepEqual(RS.turnThinking(c, 'high'), { thinking: true, reasoning_level: 'high' });
  assert.deepEqual(RS.turnThinking(RS.reasoningCaps({ supports_thinking: true }), 'on'), { thinking: true });
  assert.deepEqual(RS.turnThinking(RS.legacyCaps(), 'on'), {}, 'legacy: the reasoning model is sent instead');
});

test('labels', () => {
  assert.equal(RS.optionText('off').key, 'tab.chat.reason_select.off');
  assert.deepEqual(RS.optionText('high'), { key: 'tab.chat.reason_select.level', level: 'high' });
  assert.equal(RS.levelKey('xhigh'), 'tab.chat.reason_select.levels.xhigh');
  assert.equal(RS.levelKey('turbo'), '');
});

test('model options carry the caps (Automatico from default_model)', () => {
  const opts = chatModelOptions({ results: [{ id: 'plain', label: 'Plain', supports_thinking: false }],
    default_model: { id: 'base', ...qwen }, auto: qwen });
  assert.deepEqual(opts[0].thinking.options, ['off', 'low', 'medium', 'high']);
  assert.equal(opts[0].capsKnown, true);
  assert.equal(opts[1].thinking, null);
  assert.equal(opts[1].capsKnown, true);
  const old = chatModelOptions([{ id: 'x' }]);
  assert.equal(old[0].capsKnown, false, 'older server: legacy toggle');
  assert.equal(old[1].capsKnown, false);
});

test('an API model with thinking levels (SPEC §286) gets the same selector as a local one', async () => {
  const { reasoningCaps } = await import('../js/chat/reasoning.js');
  const row = { id: 'p1/claude-x', paid: true, supports_thinking: true, thinking_toggle: true,
    reasoning_levels: ['low', 'medium', 'high'], default_reasoning_level: 'medium',
    reasoning_options: ['off', 'low', 'medium', 'high'], default_reasoning: 'off' };
  const c = reasoningCaps(row);
  assert.deepEqual(c.options, ['off', 'low', 'medium', 'high']);
  assert.equal(c.start, 'off');                      // a chat starts without thinking: nothing is billed by surprise
  assert.equal(reasoningCaps({ id: 'p1/plain', paid: true, supports_thinking: false }), null);
});

test('switching to a model without the chosen level picks the nearest one, never off', () => {
  const caps = RS.reasoningCaps({ supports_thinking: true, reasoning_levels: ['low', 'medium'], thinking_toggle: true,
    reasoning_options: ['off', 'low', 'medium'], default_reasoning: 'off' });
  assert.equal(RS.currentOption(caps, 'high'), 'medium');
  assert.equal(RS.currentOption(caps, 'xhigh'), 'medium');
  assert.equal(RS.currentOption(caps, 'low'), 'low');
  assert.equal(RS.currentOption(caps, false), 'off');                 // an explicit off stays off
  assert.equal(RS.nearestLevel(['low', 'high'], 'medium'), 'low');    // a tie goes to the cheaper level
  assert.equal(RS.nearestLevel(['low'], 'weird'), '');
});

test('cost hint only for higher levels of an API model', () => {
  assert.equal(RS.costHintKey('high', true), 'tab.chat.reason_select.cost_hint');
  assert.equal(RS.costHintKey('high', false), '');
  assert.equal(RS.costHintKey('low', true), '');
  assert.equal(RS.costHintKey('off', true), '');
});
