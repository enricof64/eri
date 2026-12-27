// SPDX-License-Identifier: MPL-2.0
// Unit tests of the chat preferences model (js/tabs/chat-prefs-model.js). Fictional data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as PM from '../js/tabs/chat-prefs-model.js';

const REGISTRY = {
  results: [
    { id: 'eri-nothink', label: 'ERI (fast)', available: true, thinking: { reasoning_levels: [] } },
    { id: 'eri-low', label: 'ERI Low', available: true, thinking: { reasoning_levels: ['low', 'medium'] } },
    { id: 'eri-high', label: 'ERI High', available: true, thinking: { reasoning_levels: ['low', 'medium', 'high'] } },
    { id: 'paid-model', label: 'Paid', available: false, thinking: { reasoning_levels: ['medium', 'high'] } },
  ],
  reasoning_levels: ['low', 'medium', 'high'],
  auto: { reasoning_levels: ['low', 'medium'] },
  default_model: { id: 'eri-high', thinking: { reasoning_levels: ['low', 'medium', 'high'] } },
};

test('normalizePrefs: defaults and tolerance', () => {
  const p1 = PM.normalizePrefs(null);
  assert.deepEqual(p1, { showThinking: true, ironicTone: false, board: false, reasoningDefault: true, reasoningLevel: '', defaultModel: '', projectsSpace: '', feedbackProject: '', samplingChat: '', samplingCode: '', animations: 'playful', contentLanguage: '', callGreeting: 'informal', callGreetingPhrase: '', pinnedModels: null });

  const p2 = PM.normalizePrefs({});
  assert.deepEqual(p2, { showThinking: true, ironicTone: false, board: false, reasoningDefault: true, reasoningLevel: '', defaultModel: '', projectsSpace: '', feedbackProject: '', samplingChat: '', samplingCode: '', animations: 'playful', contentLanguage: '', callGreeting: 'informal', callGreetingPhrase: '', pinnedModels: null });

  const p3 = PM.normalizePrefs({ show_thinking: false, ironic_tone: true, reasoning_default: true, reasoning_level: 'high', default_model: 'eri-high', work_mode: true });
  assert.deepEqual(p3, { showThinking: false, ironicTone: true, board: false, reasoningDefault: true, reasoningLevel: 'high', defaultModel: 'eri-high', projectsSpace: '', feedbackProject: '', samplingChat: '', samplingCode: '', animations: 'playful', contentLanguage: '', callGreeting: 'informal', callGreetingPhrase: '', pinnedModels: null });
  // «Modalità Lavoro» is retired (SPEC §834): an old server value is ignored, never surfaced
  assert.equal('workMode' in PM.normalizePrefs({ work_mode: true }), false);

  // null reasoning_level and default_model → ''
  const p4 = PM.normalizePrefs({ reasoning_level: null, default_model: null });
  assert.equal(p4.reasoningLevel, '');
  assert.equal(p4.defaultModel, '');
});

test('modelChoices: Automatico first, then available and unavailable', () => {
  const opts = PM.modelChoices(REGISTRY);
  assert.equal(opts.length, 5);
  assert.deepEqual(opts[0], { id: '', label: null, available: true });
  assert.equal(opts[1].id, 'eri-nothink');
  assert.equal(opts[1].available, true);
  assert.equal(opts[4].id, 'paid-model');
  assert.equal(opts[4].available, false);
});

test('modelChoices: null and [] registry', () => {
  assert.deepEqual(PM.modelChoices(null).map(x => x.id), ['']);
  assert.deepEqual(PM.modelChoices([]).map(x => x.id), ['']);
  assert.deepEqual(PM.modelChoices({ results: [] }).map(x => x.id), ['']);
});

test('modelChoices: deduped by id', () => {
  const dup = {
    results: [
      { id: 'eri-high', label: 'First' },
      { id: 'eri-high', label: 'Duplicate' },
    ],
  };
  const opts = PM.modelChoices(dup);
  assert.equal(opts.length, 2); // Automatico + eri-high
  assert.equal(opts[1].label, 'First');
});

test('levelChoices: for an explicit model', () => {
  const levels = PM.levelChoices(REGISTRY, 'eri-high');
  assert.deepEqual(levels, ['low', 'medium', 'high']);

  const lowLevels = PM.levelChoices(REGISTRY, 'eri-low');
  assert.deepEqual(lowLevels, ['low', 'medium']);

  const noLevels = PM.levelChoices(REGISTRY, 'eri-nothink');
  assert.deepEqual(noLevels, []);

  const unknown = PM.levelChoices(REGISTRY, 'unknown-model');
  assert.deepEqual(unknown, []);
});

test('levelChoices: for Automatico (empty id)', () => {
  // the named default model first, then auto, then the union
  assert.deepEqual(PM.levelChoices(REGISTRY, ''), ['low', 'medium', 'high']);
  assert.deepEqual(PM.levelChoices({ ...REGISTRY, default_model: null }, ''), ['low', 'medium']);

  // Without auto/default_model, fall back to union
  const noAutoRegistry = { results: REGISTRY.results };
  const unionLevels = PM.levelChoices(noAutoRegistry, '');
  assert.deepEqual(unionLevels, ['low', 'medium', 'high']); // union of all

  // Empty registry
  assert.deepEqual(PM.levelChoices(null, ''), []);
});

test('levelChoices: deduplicated and order-kept', () => {
  const dup = {
    results: [
      { id: 'a', thinking: { reasoning_levels: ['high', 'low', 'high'] } },
      { id: 'b', thinking: { reasoning_levels: ['medium', 'low'] } },
    ],
  };
  const levels = PM.levelChoices(dup, 'a');
  assert.deepEqual(levels, ['high', 'low']); // dedup but keep order
});

test('prefsPatch: each field', () => {
  assert.deepEqual(PM.prefsPatch('show_thinking', true), { show_thinking: true });
  assert.deepEqual(PM.prefsPatch('ironic_tone', false), { ironic_tone: false });
  assert.deepEqual(PM.prefsPatch('reasoning_default', true), { reasoning_default: true });
  assert.deepEqual(PM.prefsPatch('reasoning_level', 'high'), { reasoning_level: 'high' });
  assert.deepEqual(PM.prefsPatch('reasoning_level', ''), { reasoning_level: '' });
  assert.deepEqual(PM.prefsPatch('default_model', 'eri-high'), { default_model: 'eri-high' });
  assert.deepEqual(PM.prefsPatch('default_model', ''), { default_model: '' });
  assert.deepEqual(PM.prefsPatch('work_mode', true), {});   // the web no longer writes it
  assert.deepEqual(PM.prefsPatch('feedback_project', ''), { feedback_project: '' });
  assert.deepEqual(PM.prefsPatch('unknown', 'value'), {});
});

test('projects_space: normalized, patched, and its menu only with a work space', () => {
  assert.equal(PM.normalizePrefs({}).projectsSpace, '');
  assert.equal(PM.normalizePrefs({ projects_space: 'personal' }).projectsSpace, 'personal');
  assert.deepEqual(PM.prefsPatch('projects_space', ''), { projects_space: '' });
  assert.deepEqual(PM.projectsSpaceChoices([{ id: 'personal:alice', kind: 'personal' }]), []);
  assert.deepEqual(PM.projectsSpaceChoices([{ id: 'personal:alice', kind: 'personal' },
    { id: 'ws_A', kind: 'work', name: 'Progetti' }]).map(c => c.id), ['', 'personal', 'ws_A']);
});

test('Impostazioni → Chat has no «Modalità Lavoro all\'avvio» row any more (SPEC §834)', async () => {
  const { settingsSource } = await import('./_settings-src.mjs');
  const src = settingsSource();
  assert.doesNotMatch(src, /work_mode/);
});

test('modelChoices: where each model runs (SPEC §197): API for a cloud or paid one, the owner\'s server otherwise', () => {
  const opts = PM.modelChoices({ results: [
    { id: 'eri-nothink', label: 'Qwen' },
    { id: 'p1/gemini', label: 'Gemini', paid: true, cloud: true },
    { id: 'p1/glm', label: 'GLM', cloud: true },
  ] });
  assert.equal(opts[0].location, undefined);                    // «Automatico» is not a model: no tag
  assert.deepEqual(opts.slice(1).map(o => o.location), ['server', 'api', 'api']);
});

test('sampling prefs: normalize, patch, choices (SPEC §199)', () => {
  assert.equal(PM.normalizePrefs({ sampling_chat: 'creativo' }).samplingChat, 'creativo');
  assert.deepEqual(PM.prefsPatch('sampling_code', 'preciso'), { sampling_code: 'preciso' });
  assert.deepEqual(PM.samplingChoices({ profiles: [{ id: 'preciso', label: 'Preciso' }, null], defaults: { chat: 'bilanciato' } }),
    { profiles: [{ id: 'preciso', label: 'Preciso' }], defaults: { chat: 'bilanciato' } });
  assert.deepEqual(PM.samplingChoices(null), { profiles: [], defaults: {} });
});

test('animations pref (SPEC §312): playful by default, validated, patched', () => {
  assert.equal(PM.normalizePrefs({}).animations, 'playful');
  assert.equal(PM.normalizePrefs({ animations: 'calm' }).animations, 'calm');
  assert.equal(PM.normalizePrefs({ animations: 'off' }).animations, 'off');
  assert.equal(PM.normalizePrefs({ animations: 'wild' }).animations, 'playful');
  assert.deepEqual(PM.prefsPatch('animations', 'off'), { animations: 'off' });
});

test('content language pref (language policy): it|en|fr, anything else is not chosen, patched, defaults to the UI language', () => {
  assert.equal(PM.normalizePrefs({}).contentLanguage, '');
  assert.equal(PM.normalizePrefs({ content_language: 'fr' }).contentLanguage, 'fr');
  assert.equal(PM.normalizePrefs({ content_language: 'de' }).contentLanguage, '');
  assert.deepEqual(PM.prefsPatch('content_language', 'en'), { content_language: 'en' });
  assert.equal(PM.effectiveContentLanguage('fr', 'it'), 'fr');
  assert.equal(PM.effectiveContentLanguage('', 'it-CH'), 'it');
  assert.equal(PM.effectiveContentLanguage('', 'de'), 'en');
  assert.equal(PM.effectiveContentLanguage('', ''), 'en');
});

test('normalizePrefs and prefsPatch: the chat board switch (SPEC §915) is off unless saved on', () => {
  assert.equal(PM.normalizePrefs({}).board, false);
  assert.equal(PM.normalizePrefs({ board: 'yes' }).board, false);
  assert.equal(PM.normalizePrefs({ board: true }).board, true);
  assert.deepEqual(PM.prefsPatch('board', true), { board: true });
});

test('call greeting: normalised, defaulted and patched', () => {
  assert.equal(PM.normalizePrefs({ call_greeting: 'playful', call_greeting_phrase: 'Hi Nova' }).callGreeting, 'playful');
  assert.equal(PM.normalizePrefs({ call_greeting: 'loud' }).callGreeting, 'informal');
  assert.equal(PM.normalizePrefs({ call_greeting_phrase: 5 }).callGreetingPhrase, '');
  assert.deepEqual(PM.prefsPatch('call_greeting', 'off'), { call_greeting: 'off' });
  assert.deepEqual(PM.prefsPatch('call_greeting_phrase', ''), { call_greeting_phrase: '' });
});
