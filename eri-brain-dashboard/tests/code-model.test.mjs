// SPDX-License-Identifier: MPL-2.0
// Unit tests of ERI Code's model choice (SPEC §125, js/chat/code.js). Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as C from '../js/chat/code.js';
import { groupSteps, applyStep } from '../js/chat/steps.js';

// a tiny i18n: the chat selector's strings
const IT = {
  'tab.chat.reason_select.off': 'No ragionamento',
  'tab.chat.reason_select.on': 'Ragiona',
  'tab.chat.reason_select.level': 'Ragiona · {level}',
  'tab.chat.reason_select.levels.low': 'Basso',
  'tab.chat.reason_select.levels.high': 'Alto',
  'tab.chat.reason_select.levels.xhigh': 'Molto alto',
};
const t = (k, p) => (IT[k] || k).replace(/\{(\w+)\}/g, (_, n) => (p && p[n] !== undefined ? p[n] : n === 'assistantName' ? 'ERI' : ''));

const CAPS = { supports_thinking: true, reasoning_levels: ['low', 'medium', 'high'], default_reasoning_level: 'medium',
  thinking_toggle: true, reasoning_options: ['off', 'low', 'medium', 'high'], default_reasoning: 'off' };
const MODELS = {
  results: [
    { id: 'demo-base', label: 'Demo 27B', code_roles: ['executor', 'planner'], available: true, ...CAPS, start_reasoning: 'high' },
    { id: 'demo-base-high', label: 'Demo 27B', code_roles: ['executor', 'planner'], available: true, ...CAPS,
      variant_of: 'demo-base', variant_reasoning: 'high' },
    { id: 'demo-plain', label: 'Plain 8B', code_roles: ['executor'], available: true, supports_thinking: false, reasoning_options: [] },
    { id: 'cloud-x', label: 'Cloud X', code_roles: ['executor'], available: false, reason: 'no key', paid: true, cloud: true,
      cost: { input_per_mtok: 3, output_per_mtok: 15, currency: 'USD' }, cost_note: 'Billed by the vendor.',
      supports_thinking: true, reasoning_options: ['low', 'high'], start_reasoning: null },
  ],
  defaults: { code_executor: 'demo-base-high', code_planner: null },
};

test('choices fold variant rows and carry location + caps', () => {
  const ex = C.codeModelChoices(MODELS, 'executor');
  assert.deepEqual(ex.map(m => m.id), ['demo-base', 'demo-plain', 'cloud-x']);
  assert.equal(ex[0].label, 'Demo 27B');
  assert.equal(ex[0].location, 'server');
  assert.deepEqual(ex[0].caps.options, ['off', 'low', 'medium', 'high']);
  assert.equal(ex[1].caps, null, 'explicit empty reasoning_options = no selector');
  assert.equal(ex[2].location, 'api');
  assert.equal(ex[2].available, false);
  assert.equal(ex[2].costNote, 'Billed by the vendor.');
  assert.deepEqual(C.codeModelChoices(MODELS, 'planner').map(m => m.id), ['demo-base']);
  assert.deepEqual(C.codeModelChoices(null, 'executor'), []);
});

test('a stored variant id selects its base with the variant reasoning', () => {
  assert.deepEqual(C.resolveStoredChoice(MODELS, 'demo-base-high'), { model: 'demo-base', reasoning: 'high' });
  assert.deepEqual(C.resolveStoredChoice(MODELS, 'demo-plain'), { model: 'demo-plain', reasoning: null });
  assert.equal(C.resolveStoredChoice(MODELS, 'gone'), null);
  assert.equal(C.resolveStoredChoice(MODELS, null), null);
});

test('start and kept reasoning options', () => {
  const [base, plain, cloud] = C.codeModelChoices(MODELS, 'executor');
  assert.equal(C.startOption(base), 'high');
  assert.equal(C.startOption(plain), null);
  assert.equal(C.startOption(cloud), 'low', 'no start_reasoning: the caps start');
  assert.equal(C.reasoningOf(base, 'low'), 'low');
  assert.equal(C.reasoningOf(base, 'xhigh'), 'high', 'not offered: its start');
  assert.equal(C.reasoningOf(plain, 'high'), null);
  assert.equal(C.reasoningOf(undefined, 'high'), null);
});

test('display text: label · reasoning, raw id only on older servers', () => {
  assert.equal(C.reasoningText('off', t), 'No ragionamento');
  assert.equal(C.reasoningText('on', t), 'Ragiona');
  assert.equal(C.reasoningText('high', t), 'Ragiona · Alto');
  assert.equal(C.reasoningText('xhigh', t), 'Ragiona · Molto alto');
  assert.equal(C.reasoningText('turbo', t), 'Ragiona · Turbo');
  assert.equal(C.reasoningText(null, t), '');
  const info = { id: 'demo-base-high', model: 'demo-base', label: 'Demo 27B', reasoning: 'high', paid: false, cloud: false };
  assert.equal(C.codeModelText(info, t), 'Demo 27B · Ragiona · Alto');
  assert.equal(C.codeModelText({ ...info, reasoning: null }, t), 'Demo 27B');
  assert.equal(C.codeModelText({ ...info, reasoning: 'off' }, t), 'Demo 27B · No ragionamento');
  const s = { model: 'demo-base-high', model_info: info, planner_model: null, planner_model_info: null };
  assert.equal(C.sessionModelText(s, 'executor', t), 'Demo 27B · Ragiona · Alto');
  assert.equal(C.sessionModelText(s, 'planner', t), '');
  assert.equal(C.sessionModelText({ model: 'demo-base', planner_model: 'demo-x' }, 'planner', t), 'demo-x');
  const f = C.bannerFacts({ ...s, planner_model: 'demo-base', planner_model_info: { ...info, reasoning: 'low' } }, t);
  assert.equal(f.model, 'Demo 27B · Ragiona · Alto');
  assert.equal(f.planner, 'Demo 27B · Ragiona · Basso');
  assert.equal(C.bannerFacts({ model: 'demo-raw' }).model, 'demo-raw');
  assert.equal(C.bannerFacts({}).model, '—');
});

test('the session choice and when it can change', () => {
  const info = { id: 'demo-base-high', model: 'demo-base', label: 'Demo 27B', reasoning: 'high' };
  assert.deepEqual(C.sessionChoice({ id: 's1', model: 'demo-base-high', model_info: info }, MODELS), { model: 'demo-base', reasoning: 'high' });
  assert.deepEqual(C.sessionChoice({ id: 's1', model: 'demo-base-high' }, MODELS), { model: 'demo-base', reasoning: 'high' });
  assert.deepEqual(C.sessionChoice({ id: 's1', model: 'other' }, MODELS), { model: 'other', reasoning: null });
  const idle = { id: 's1', status: 'idle' };
  assert.equal(C.canChangeModel(idle, C.newLive()), true);
  assert.equal(C.canChangeModel({ ...idle, status: 'running' }, C.newLive()), false);
  assert.equal(C.canChangeModel({ ...idle, status: 'queued' }, C.newLive()), false);
  assert.equal(C.canChangeModel(idle, { ...C.newLive(), status: 'waiting_approval' }), false);
  assert.equal(C.canChangeModel({ ...idle, status: 'finished' }, C.newLive()), false);
  assert.equal(C.canChangeModel({ ...idle, status: 'pending_approval' }, C.newLive()), false);
});

test('model change body and endpoint', () => {
  const cur = { model: 'demo-base', reasoning: 'high' };
  assert.deepEqual(C.modelChangeBody(cur, 'demo-plain', null), { model: 'demo-plain' });
  assert.deepEqual(C.modelChangeBody(cur, 'cloud-x', 'low'), { model: 'cloud-x', reasoning: 'low' });
  assert.deepEqual(C.modelChangeBody(cur, 'demo-base', 'off'), { reasoning: 'off' }, 'same model: only the reasoning');
  assert.equal(C.modelChangeBody(cur, 'demo-base', 'high'), null);
  assert.equal(C.modelChangePath('ab_1'), '/v1/code/sessions/ab_1/model');
});

test('the model event is recorded; its step renders as a model row', () => {
  let s = C.newLive();
  s = C.reduce(s, { seq: 1, type: 'model', from: 'demo-base', model: 'demo-plain', planner_model: null });
  assert.deepEqual(s.modelChange, { from: 'demo-base', model: 'demo-plain', planner_model: null });
  s = C.reduce(s, { seq: 2, type: 'step', step: { id: 'model-1', kind: 'model', name: 'demo-base', text: 'Demo 27B', mode: 'high', status: 'ok' } });
  const steps = s.turns[s.turns.length - 1].steps;
  assert.equal(steps.length, 1);
  assert.deepEqual(groupSteps(steps), [{ type: 'model', key: 'model-1', model: 'demo-base', text: 'Demo 27B', mode: 'high' }]);
  assert.deepEqual(groupSteps(applyStep([], { id: 'm2', kind: 'model', name: 'demo-plain', status: 'ok' })),
    [{ type: 'model', key: 'm2', model: 'demo-plain', text: 'demo-plain', mode: '' }]);
});
