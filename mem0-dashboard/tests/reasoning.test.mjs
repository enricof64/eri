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

test('switching to a model without the chosen level picks its default, never off', () => {
  const caps = RS.reasoningCaps({ supports_thinking: true, reasoning_levels: ['low', 'medium'], thinking_toggle: true, default_reasoning_level: 'medium',
    reasoning_options: ['off', 'low', 'medium'], default_reasoning: 'off' });
  assert.equal(RS.currentOption(caps, 'high'), 'medium');             // not offered: the model's default level
  assert.equal(RS.currentOption(caps, 'low'), 'low');
  assert.equal(RS.currentOption(caps, false), 'off');                 // an explicit off stays off
});

test('cost hint only for higher levels of an API model', () => {
  assert.equal(RS.costHintKey('high', true), 'tab.chat.reason_select.cost_hint');
  assert.equal(RS.costHintKey('high', false), '');
  assert.equal(RS.costHintKey('low', true), '');
  assert.equal(RS.costHintKey('off', true), '');
});

// ── SPEC §831: reasoning on by default, Qwen without xhigh ──────────────────

test('a new chat: the saved choice, else on at the recommended level', () => {
  assert.equal(RS.newChatReason({ reasoningDefault: true, reasoningLevel: '' }), RS.DEFAULT, 'nothing saved: the model\'s own default');
  assert.equal(RS.newChatReason({ reasoningDefault: true, reasoningLevel: 'medium' }), 'medium', 'a saved level');
  assert.equal(RS.newChatReason({ reasoningDefault: false, reasoningLevel: 'medium' }), false, 'a saved «no» is kept');
  assert.equal(RS.newChatReason(null), false);
  const c = RS.reasoningCaps(qwen);
  assert.equal(RS.currentOption(c, RS.newChatReason({ reasoningDefault: true })), 'high', 'the picker shows «Recommended · High»');
  assert.equal(RS.currentOption(c, RS.newChatReason({ reasoningDefault: false })), 'off');
  // the level the picker's row marks as recommended is the one a new chat starts at
  assert.equal(c.defaultLevel, 'high');
});

test('a stored level the model does not offer reads as its default (single rule, no ranking)', () => {
  const row = { id: 'local-27b', label: 'Qwen 3.8 27B', supports_thinking: true,
    reasoning_levels: ['low', 'medium', 'high'], default_reasoning_level: 'high', thinking_toggle: true,
    reasoning_options: ['off', 'low', 'medium', 'high'] };
  const c = RS.reasoningCaps(row);
  assert.equal(RS.currentOption(c, 'xhigh'), 'high');
  assert.equal(RS.normalizeLevel(c.options, 'xhigh'), '');
  assert.equal(RS.normalizeLevel(c.options, 'low'), 'low');
  assert.equal(RS.normalizeLevel(c.options, ''), '');
});

test('the options and wording come from the server: made-up ids, no hard-coded names', () => {
  const row = { id: 'fake', label: 'Fake', supports_thinking: true, thinking_toggle: true,
    reasoning_levels: ['a', 'b', 'c'], default_reasoning_level: 'b',
    reasoning_options: ['off', 'a', 'b', 'c'], default_reasoning_option: 'b',
    reasoning_options_detail: [
      { id: 'off', label: { en: 'Nope', it: 'No' }, off: true, default: false },
      { id: 'a', label: { en: 'Alpha', it: 'Alfa' }, off: false, default: false },
      { id: 'b', label: { en: 'Beta' }, off: false, default: true },
      { id: 'c', label: { it: 'Gamma' }, off: false, default: false }] };
  const c = RS.reasoningCaps(row);
  assert.deepEqual(c.options, ['off', 'a', 'b', 'c']);
  assert.equal(RS.optionText('a', c.details).text, RS.pickLabel({ en: 'Alpha', it: 'Alfa' }, 'a'));
  assert.equal(RS.pickLabel({ en: 'Alpha', it: 'Alfa' }, 'a', 'it'), 'Alfa');
  assert.equal(RS.pickLabel({ en: 'Beta' }, 'b', 'it'), 'Beta', 'language missing: English');
  assert.equal(RS.pickLabel({ it: 'Gamma' }, 'c', 'fr'), 'Gamma', 'no English either: the first one');
  assert.equal(RS.pickLabel(undefined, 'zzz', 'it'), 'zzz', 'no label at all: the id');
  assert.equal(RS.currentOption(c, 'c'), 'c');
  assert.equal(RS.currentOption(c, 'medium'), 'b', 'an id the server does not offer: its default');
  assert.deepEqual(RS.turnThinking(c, 'c'), { thinking: true, reasoning_level: 'c' }, 'the id is sent verbatim');
});

test('qwen4-shaped record: off / high / xhigh only', () => {
  const c = RS.reasoningCaps({ id: 'q4', supports_thinking: true, thinking_toggle: true, reasoning_levels: ['high', 'xhigh'],
    default_reasoning_level: 'high', reasoning_options: ['off', 'high', 'xhigh'], default_reasoning_option: 'high' });
  assert.deepEqual(c.options, ['off', 'high', 'xhigh']);
  assert.equal(RS.currentOption(c, 'medium'), 'high');
  assert.equal(RS.currentOption(c, 'low'), 'high');
});

test('levels per model: switching model keeps the nearest level', () => {
  const small = RS.reasoningCaps({ id: 'm', supports_thinking: true, reasoning_levels: ['low', 'medium'], default_reasoning_level: 'medium' });
  assert.equal(RS.currentOption(small, 'high'), 'medium');
  assert.equal(RS.currentOption(small, true), 'medium', 'on = that model\'s recommended level');
});

// ── SPEC §828: the default is a setting PER MODEL ───────────────────────────

const row = (extra = {}) => ({ id: 'm', supports_thinking: true, reasoning_levels: ['low', 'medium', 'high'], default_reasoning_level: 'high',
  thinking_toggle: true, can_disable_thinking: true, reasoning_options: ['off', 'low', 'medium', 'high'], default_reasoning_option: 'high', ...extra });

test('a new chat follows the default of the model that answers', () => {
  const local = RS.reasoningCaps(row());
  const cloud = RS.reasoningCaps(row({ default_reasoning_level: 'medium', default_reasoning_option: 'medium' }));
  const offByOwner = RS.reasoningCaps(row({ default_reasoning_option: 'off' }));
  assert.equal(RS.currentOption(local, RS.DEFAULT), 'high', 'local: the recommended level');
  assert.equal(RS.currentOption(cloud, RS.DEFAULT), 'medium', 'API model: medium');
  assert.equal(RS.currentOption(offByOwner, RS.DEFAULT), 'off', 'the owner set «off» for this model');
  assert.equal(RS.currentOption(offByOwner, 'low'), 'low', 'a person\'s own pick wins');
  assert.equal(RS.currentOption(RS.reasoningCaps(row({ default_reasoning_option: undefined })), RS.DEFAULT), 'high', 'older server: the recommended level');
});

test('the picker marks the model\'s own default as recommended', async () => {
  const CM = await import('../js/chat/composer-menus.js');
  assert.equal(CM.recommended(RS.reasoningCaps(row({ default_reasoning_option: 'off' }))), 'off');
  assert.equal(CM.recommended(RS.reasoningCaps(row())), 'high');
});

test('a model that cannot run without reasoning has no «off» and never starts there', () => {
  const always = RS.reasoningCaps(row({ thinking_toggle: false, can_disable_thinking: false, reasoning_options: ['low', 'medium', 'high'], default_reasoning_level: 'medium', default_reasoning_option: 'medium' }));
  assert.deepEqual(always.options, ['low', 'medium', 'high']);
  assert.equal(RS.currentOption(always, false), 'medium');
  assert.equal(RS.currentOption(always, RS.DEFAULT), 'medium');
});

test('the per-model default select offers only what the model supports', () => {
  const c = RS.defaultChoices({ reasoning_options: ['off', 'low', 'medium', 'high'], default_reasoning_level: 'medium' });
  assert.deepEqual(c.options, ['', 'off', 'low', 'medium', 'high']);
  assert.equal(c.saved, 'medium');
  assert.equal(RS.defaultChoices({ reasoning_options: ['low', 'medium', 'high'], default_reasoning_level: 'off' }).saved, '', 'off is not offered to a model that cannot disable: nothing selected');
  assert.equal(RS.defaultChoices({ reasoning_options: ['off', 'low', 'medium', 'high'], default_reasoning_level: 'xhigh' }).saved, '', 'a level not offered reads as the default');
  assert.equal(RS.defaultChoices({ reasoning_options: [] }).show, false, 'no reasoning: no select');
  assert.equal(RS.defaultChoices({ reasoning_options: ['off', 'on'] }).options.includes('on'), false);
});

test('staleChoice names a preference the model does not offer; optionHint reads the server hint', async () => {
  const RS2 = await import('../js/chat/reasoning.js');
  const caps = RS2.reasoningCaps({ supports_thinking: true, reasoning_options_detail: [
    { id: 'off', label: { en: 'Off' }, off: true }, { id: 'deep', label: { en: 'Deep' }, hint: { en: 'Slower, costs more' } }] });
  assert.equal(RS2.staleChoice(caps, 'medium'), 'medium');
  assert.equal(RS2.staleChoice(caps, 'deep'), '');
  assert.equal(RS2.staleChoice(caps, 'default'), '');
  assert.equal(RS2.staleChoice(null, 'medium'), '');
  assert.equal(RS2.optionHint(caps, 'deep', 'en'), 'Slower, costs more');
  assert.equal(RS2.optionHint(caps, 'off', 'en'), '');
});
