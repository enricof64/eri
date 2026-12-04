// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the «Background jobs» settings helpers (js/settings/job-models-model.js). Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as JM from '../js/settings/job-models-model.js';

const QWEN = {
  id: 'local-a', label: 'Local A', paid: false, available: true, supports_thinking: true, thinking_toggle: true,
  reasoning_levels: ['low', 'high'], default_reasoning_level: 'high', default_reasoning_option: 'off',
  reasoning_options: ['off', 'low', 'high'],
  reasoning_options_detail: [
    { id: 'off', label: { en: 'No thinking', it: 'Senza' }, off: true, default: true },
    { id: 'low', label: { en: 'Brief' }, off: false, default: false },
    { id: 'high', label: { en: 'Deep' }, off: false, default: false },
  ],
};
const PLAIN = { id: 'local-b', label: 'Local B', paid: false, supports_thinking: false };
const API = { id: 'p/api-x', label: 'API X', paid: true, available: true, supports_thinking: true, reasoning_options: ['low'],
  reasoning_levels: ['low'], default_reasoning_option: 'low', thinking_toggle: false };
const DOC = {
  jobs: [
    { id: 'briefing', service: 'brain-assist', data: 'private', model: 'default', reasoning: '',
      effective: { model: 'local-a', option: 'off', source: 'inherited', blocked: false } },
    { id: 'news_digest', data: 'public', model: 'local-a', reasoning: 'high', effective: { model: 'local-a', option: 'high', source: 'stored' } },
    null, {},
  ],
  models: [QWEN, PLAIN, API, null, {}],
  default: { model: 'local-a', reasoning: 'off', builtin_model: 'today',
    effective: { model: 'local-a', option: 'off', source: 'stored', blocked: false } },
  cloud_for_private: false,
};

test('normalize keeps what the server sent and survives junk', () => {
  const d = JM.normalize(DOC);
  assert.deepEqual(d.jobs.map(j => j.id), ['briefing', 'news_digest']);
  assert.equal(d.jobs[0].private, true);
  assert.equal(d.jobs[1].private, false);
  assert.equal(d.jobs[0].inherits, true);
  assert.equal(d.jobs[1].inherits, false);
  assert.deepEqual([d.defaultRow.id, d.defaultRow.model, d.defaultRow.builtinModel], ['default', 'local-a', 'today']);
  assert.deepEqual(d.models.map(m => [m.id, m.paid]), [['local-a', false], ['local-b', false], ['p/api-x', true]]);
  const empty = JM.normalize(null);
  assert.deepEqual([empty.jobs, empty.models, empty.cloudForPrivate, empty.defaultRow.model], [[], [], false, 'default']);
});

test('API models are not offered to a private job unless the install allows cloud', () => {
  const d = JM.normalize(DOC);
  assert.deepEqual(JM.groupModels(d.models, d.jobs[0], false).api, []);
  assert.deepEqual(JM.groupModels(d.models, d.jobs[0], true).api.map(m => m.id), ['p/api-x']);
  assert.deepEqual(JM.groupModels(d.models, d.jobs[1], false).api.map(m => m.id), ['p/api-x']);   // public data
  assert.deepEqual(JM.groupModels(d.models, d.jobs[0], false).local.map(m => m.id), ['local-a', 'local-b']);
});

test('the thinking choices are the server\'s own options and wording', () => {
  const d = JM.normalize(DOC);
  const c = JM.thinkingChoices(d.models[0]);
  assert.equal(c.show, true);
  assert.deepEqual(c.options.map(o => o.id), ['off', 'low', 'high']);
  assert.deepEqual(c.options.map(o => o.text), ['No thinking', 'Brief', 'Deep']);
  assert.equal(c.defaultId, 'off');
  assert.deepEqual(c.options.filter(o => o.isDefault).map(o => o.id), ['off']);
  assert.equal(JM.thinkingChoices(d.models[1]).show, false);                 // no thinking record: no selector
  assert.deepEqual(JM.thinkingChoices(d.models[2]).options.map(o => o.id), ['low']);
  assert.equal(JM.thinkingChoices(null).show, false);
});

test('a saved option the model no longer offers is shown as the model default', () => {
  const d = JM.normalize(DOC);
  const c = JM.thinkingChoices(d.models[0]);
  assert.equal(JM.shownOption({ reasoning: 'high' }, c), 'high');
  assert.equal(JM.shownOption({ reasoning: 'xhigh' }, c), '');
  assert.equal(JM.shownOption({ reasoning: '' }, c), '');
});

test('the save body forgets the choice for «default» and carries the option only with a model', () => {
  assert.deepEqual(JM.putBody('default', 'high'), { model: 'default' });
  assert.deepEqual(JM.putBody('', 'high'), { model: 'default' });
  assert.deepEqual(JM.putBody('local-a', 'high'), { model: 'local-a', reasoning: 'high' });
  assert.deepEqual(JM.putBody('local-a', undefined), { model: 'local-a', reasoning: '' });
});

test('«default (current: ...)» names the model and the server\'s wording of the option in force', () => {
  const d = JM.normalize(DOC);
  const cur = JM.describeEffective(d.models, d.jobs[0].effective);
  assert.equal(cur.model, 'Local A');
  assert.equal(cur.option.text, 'No thinking');
  assert.deepEqual(JM.describeEffective(d.models, { model: 'gone', option: '' }), { model: 'gone', option: null });
  assert.equal(JM.describeEffective(d.models, { model: 'local-b', option: '' }).option, null);   // no thinking record
});

test('the default of all jobs is saved through the reserved id and treated as private data', () => {
  const d = JM.normalize(DOC);
  assert.equal(JM.DEFAULT_ID, 'default');
  assert.deepEqual(JM.groupModels(d.models, d.defaultRow, false).api, []);
  assert.deepEqual(JM.putBody(d.defaultRow.model, 'off'), { model: 'local-a', reasoning: 'off' });
});

test('isDirty: only a real change marks the row', () => {
  const d = JM.normalize(DOC);
  const job = d.jobs[1];                                  // local-a / high
  const choices = JM.thinkingChoices(d.models[0]);
  assert.equal(JM.isDirty(job, 'local-a', 'high', choices), false);
  assert.equal(JM.isDirty(job, 'local-a', 'low', choices), true);
  assert.equal(JM.isDirty(job, 'default', '', choices), true);
  assert.equal(JM.isDirty(d.jobs[0], 'default', '', null), false);
  assert.equal(JM.isDirty(d.jobs[0], 'local-a', '', choices), true);
});
