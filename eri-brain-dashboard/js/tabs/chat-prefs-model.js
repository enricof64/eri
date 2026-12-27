// SPDX-License-Identifier: MPL-2.0
/**
 * Chat preferences model (no DOM, no imports of DOM modules) — SPEC §37.3.
 * The person's chat preferences shared with the Android app:
 * show_thinking, ironic_tone, reasoning_default, reasoning_level, default_model, projects_space
 * (where «Nuovo progetto» creates a project, SPEC §126). The server still accepts and returns `work_mode`
 * (old apps), but the web ignores it: «Modalità Lavoro» is retired (SPEC §834).
 *
 * Unit-tested in tests/chat-prefs-model.test.mjs.
 */

/**
 * Raw response from GET /v1/app/chat/prefs → normalized object.
 * Tolerant of missing keys, null values, and null input.
 *
 * Returns: {
 *   showThinking: bool (default true),
 *   ironicTone: bool (default false),
 *   board: bool (default false, SPEC §915: the chat board),
 *   reasoningDefault: bool (default TRUE since SPEC §831: a new chat reasons at the model's recommended level),
 *   reasoningLevel: string ('' when null),
 *   defaultModel: string ('' when null),
 *   projectsSpace: string ('' when null = automatic),
 *   feedbackProject: string ('' when null = no ticket; `ws_…/<project id>`, SPEC §152)
 * }
 */
export const CONTENT_LANGUAGES = ['it', 'en', 'fr'];
export const CALL_GREETINGS = ['informal', 'formal', 'playful', 'off'];

/** The language to preselect for the person: the stored one, else their UI language when ERI writes it, else English. */
export function effectiveContentLanguage(stored, uiLang) {
  if (CONTENT_LANGUAGES.includes(stored)) return stored;
  const base = String(uiLang || '').toLowerCase().split(/[-_]/)[0];
  return CONTENT_LANGUAGES.includes(base) ? base : 'en';
}

export function normalizePrefs(raw) {
  if (!raw || typeof raw !== 'object') raw = {};
  return {
    showThinking: raw.show_thinking !== false,
    ironicTone: raw.ironic_tone === true,
    board: raw.board === true,                            // SPEC §915: split a multi-question message into cards (also needs the operator's flag)
    reasoningDefault: raw.reasoning_default !== false,   // SPEC §831: on unless the person saved «no»
    reasoningLevel: raw.reasoning_level || '',
    defaultModel: raw.default_model || '',
    projectsSpace: raw.projects_space || '',
    feedbackProject: raw.feedback_project || '',
    samplingChat: raw.sampling_chat || '',
    samplingCode: raw.sampling_code || '',
    // SPEC §312: progress-list animations
    animations: ['playful', 'calm', 'off'].includes(raw.animations) ? raw.animations : 'playful',
    // the spoken opening of a voice call (server-side, `call_greeting.py`): formal | informal | playful | off; own phrase wins
    callGreeting: CALL_GREETINGS.includes(raw.call_greeting) ? raw.call_greeting : 'informal',
    callGreetingPhrase: typeof raw.call_greeting_phrase === 'string' ? raw.call_greeting_phrase : '',
    // language of what ERI writes for the person (it|en|fr); '' = not chosen yet
    contentLanguage: CONTENT_LANGUAGES.includes(raw.content_language) ? raw.content_language : '',
    // SPEC §73.3: the pinned cloud models, in order; null = never customised
    pinnedModels: Array.isArray(raw.pinned_models) ? raw.pinned_models.filter(x => typeof x === 'string') : null,
  };
}

/**
 * GET /v1/models/registry?use=chat → the chat model menu for settings.
 * First entry is always {id:'', label:null (means «Automatico»), available:true}.
 * Others: {id, label, available} from results[].
 */
export function modelChoices(registry) {
  const rows = Array.isArray(registry) ? registry : (registry && (registry.results || registry.models)) || [];
  const out = [{ id: '', label: null, available: true }];
  const seen = new Set();
  for (const r of rows) {
    if (!r || !r.id || seen.has(r.id)) continue;
    seen.add(r.id);
    out.push({ id: String(r.id), label: r.label || r.id, available: r.available !== false,
      location: r.cloud === true || r.paid === true ? 'api' : 'server' });
  }
  return out;
}

/**
 * Reasoning levels offered for a given model.
 * - If modelId is '' (Automatico): try registry's auto/default_model caps, else union of all.
 * - Otherwise: the reasoning_levels of the model with that id.
 * Deduped and order-kept.
 */
export function levelChoices(registry, modelId) {
  const rows = Array.isArray(registry) ? registry : (registry && (registry.results || registry.models)) || [];
  const rowMap = new Map();
  for (const r of rows) {
    if (r && r.id) rowMap.set(String(r.id), r);
  }

  if (modelId === '') {
    // Auto: check registry.auto and registry.default_model first
    const reg = (typeof registry === 'object' && registry) || {};
    // `default_model` is a registry row (caps under `thinking`), `auto` the caps themselves
    const named = levelsOf(reg.default_model);
    if (named.length) return named;
    if (reg.auto && Array.isArray(reg.auto.reasoning_levels)) return dedup(reg.auto.reasoning_levels);
    // Fall back to union of all models' levels
    return dedup(rows.flatMap(levelsOf));
  }

  // Explicit model
  const model = rowMap.get(modelId);
  return levelsOf(model);
}

/** The reasoning levels of one registry row (`thinking.reasoning_levels`). */
function levelsOf(row) {
  const lv = row && row.thinking && row.thinking.reasoning_levels;
  return Array.isArray(lv) ? dedup(lv) : [];
}

/** Deduplicate while keeping order. */
function dedup(arr) {
  const seen = new Set();
  return arr.filter(x => {
    if (seen.has(x)) return false;
    seen.add(x);
    return true;
  });
}

/**
 * GET /v1/spaces → the «Spazio dei nuovi progetti» menu: '' (automatic), 'personal',
 * then the active work spaces. Empty when the person has no work space (nothing to choose).
 */
export function projectsSpaceChoices(spaces) {
  const work = (Array.isArray(spaces) ? spaces : []).filter(s => s && s.kind === 'work'
    && (s.status || 'active') === 'active');
  if (!work.length) return [];
  return [{ id: '', label: null }, { id: 'personal', label: null },
    ...work.map(s => ({ id: s.id, label: s.name || s.id }))];
}

/**
 * Single field change → PUT body: one of the seven fields.
 * field: 'show_thinking' | 'ironic_tone' | 'reasoning_default' | 'reasoning_level' | 'default_model' | 'projects_space'
 * value: boolean (for 'show_thinking', 'ironic_tone', 'reasoning_default') or string (for 'reasoning_level', 'default_model', 'projects_space')
 *        For string fields, '' is sent as '' (clears to null on the server).
 *
 * Returns the object to PUT.
 */
export function prefsPatch(field, value) {
  const map = {
    'show_thinking': 'show_thinking',
    'ironic_tone': 'ironic_tone',
    'board': 'board',
    'reasoning_default': 'reasoning_default',
    'reasoning_level': 'reasoning_level',
    'default_model': 'default_model',
    'projects_space': 'projects_space',
    'feedback_project': 'feedback_project',
    'sampling_chat': 'sampling_chat',
    'sampling_code': 'sampling_code',
    'animations': 'animations',
    'content_language': 'content_language',
    'call_greeting': 'call_greeting',
    'call_greeting_phrase': 'call_greeting_phrase',
    'pinned_models': 'pinned_models',
  };
  const key = map[field];
  if (!key) return {};
  return { [key]: value };
}

/**
 * GET /v1/app/chat/sampling → the style menus (SPEC §199): `profiles` = [{id, label}], `defaults` = {chat, code}.
 * Empty profiles = the server has none (older brain-assist): no menu.
 */
export function samplingChoices(raw) {
  const rows = (raw && Array.isArray(raw.profiles)) ? raw.profiles : [];
  return {
    profiles: rows.filter(r => r && r.id).map(r => ({ id: String(r.id), label: r.label || String(r.id) })),
    defaults: (raw && raw.defaults) || {},
  };
}
