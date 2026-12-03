// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The composer's one reasoning selector (SPEC §123): «No ragionamento» /
 * «Ragiona · Alto» …, driven by the model metadata of
 * `GET /v1/models/registry?use=chat` (`reasoning_options`, `default_reasoning`;
 * older servers: derived from `supports_thinking` / `reasoning_levels` /
 * `thinking_toggle`). Pure: unit-tested in tests/reasoning.test.mjs.
 *
 * The chat keeps its choice as `false` (off), `true` (on, the model's default
 * level) or a level name — the same values the per-conversation store and
 * the «reasoning_default» / «reasoning_level» preferences already hold.
 */

export const OFF = 'off';
export const ON = 'on';
/** A new chat's «no choice yet»: on whatever the model's own default says (SPEC §828), resolved when the chat starts. */
export const DEFAULT = 'default';

const LEVEL_RX = /^[a-z][a-z0-9_-]{0,15}$/;

/**
 * Levels beyond `high` (SPEC §831): a Qwen model takes low/medium/high only (the template's top value is what `high`
 * sends already, and an unsupported one errors). The server's registry no longer lists them for Qwen; this keeps an
 * older server's row honest too. Any other model keeps what it lists.
 */
export const TOP_LEVELS = ['xhigh', 'max'];
const isQwen = row => /qwen/i.test(`${row && row.id || ''} ${row && row.label || ''}`);

/** Caps of a registry row (or of `auto`) → `{options, levels, defaultLevel, toggle}`, or null (no reasoning). */
export function reasoningCaps(row) {
  if (!row || row.supports_thinking !== true) return null;
  const keep = x => LEVEL_RX.test(String(x)) && !(isQwen(row) && TOP_LEVELS.includes(x));
  const levels = (Array.isArray(row.reasoning_levels) ? row.reasoning_levels : []).filter(keep);
  const toggle = row.thinking_toggle !== false;
  let options = Array.isArray(row.reasoning_options) ? row.reasoning_options.filter(keep) : [];
  if (!options.length) options = (toggle ? [OFF] : []).concat(levels.length ? levels : [ON]);
  const defaultLevel = levels.includes(row.default_reasoning_level) ? row.default_reasoning_level : (levels[0] || '');
  const start = options.includes(row.default_reasoning) ? row.default_reasoning : (options.includes(OFF) ? OFF : defaultLevel || options[0]);
  // SPEC §828: the model's own default (set where the model is configured: `off` or a level); older servers: the recommended level
  const startOption = options.includes(row.default_reasoning_option) ? row.default_reasoning_option : (defaultLevel || '');
  return { options, levels, defaultLevel, toggle, start, startOption };
}

/**
 * What a NEW chat starts from (SPEC §831): the person's saved choice, else reasoning ON at the model's recommended level
 * (`DEFAULT` = the default of whichever model answers, set per model where it is configured: off, or a level; resolved by `currentOption`). A person who
 * saved «no» (`reasoningDefault: false`) starts off; a saved level starts at that level.
 */
export function newChatReason(prefs) {
  if (!prefs || prefs.reasoningDefault === false) return false;
  return prefs.reasoningLevel || DEFAULT;
}

/** A level the picker's model lacks → the nearest it has (`xhigh` → `high` on Qwen); others unchanged; '' = none. */
export function normalizeLevel(options, level) {
  if (!level || !RANK.includes(String(level))) return level || '';
  return (options || []).includes(level) ? level : nearestLevel(options, level);
}

/** An older server (no caps) with the legacy reasoning model: the toggle as two options. */
export function legacyCaps() {
  return { options: [OFF, ON], levels: [], defaultLevel: '', toggle: true, start: OFF, legacy: true };
}

/** The option in force for the next message: what the selector says. */
export function currentOption(caps, reason) {
  if (!caps || !caps.options.length) return '';
  const { options } = caps;
  if (reason === DEFAULT) {      // a new chat: the model's own default, the recommended level when it has none
    if (caps.startOption && options.includes(caps.startOption)) return caps.startOption;
    return currentOption(caps, true);
  }
  if ((reason === false || reason === OFF || reason == null) && caps.toggle && options.includes(OFF)) return OFF;
  if (typeof reason === 'string' && reason !== OFF && options.includes(reason)) return reason;
  const near = nearestLevel(options, reason);
  if (near) return near;
  if (caps.defaultLevel && options.includes(caps.defaultLevel)) return caps.defaultLevel;
  if (options.includes(ON)) return ON;
  return options.find(o => o !== OFF) || options[0];
}

const RANK = ['minimal', 'low', 'medium', 'high', 'xhigh', 'max'];

/**
 * Switching to a model that lacks the chosen level (`high` -> a model with low/medium): the NEAREST level it
 * offers, never silently «off». '' when `reason` is not a known level or the model offers none.
 */
export function nearestLevel(options, reason) {
  const r = RANK.indexOf(String(reason));
  if (r < 0) return '';
  let best = '';
  let bestD = Infinity;
  for (const o of options || []) {
    const i = RANK.indexOf(o);
    if (i < 0) continue;
    const d = Math.abs(i - r);
    if (d < bestD || (d === bestD && i < RANK.indexOf(best))) { best = o; bestD = d; }
  }
  return best;
}

/** Locale key of the cost hint of a level on an API model (thinking is billed as output), else ''. */
export function costHintKey(option, paid) {
  return paid && ['medium', 'high', 'xhigh', 'max'].includes(option) ? 'tab.chat.reason_select.cost_hint' : '';
}

/** A pick in the selector → the chat's stored value. */
export function pickReason(option) {
  if (option === OFF) return false;
  if (option === ON) return true;
  return option;
}

/** The turn's fields: `thinking` + `reasoning_level` (none for the legacy toggle or no reasoning). */
export function turnThinking(caps, option) {
  if (!caps || caps.legacy || !option) return {};
  if (option === OFF) return { thinking: false };
  return option === ON ? { thinking: true } : { thinking: true, reasoning_level: option };
}

/** Locale key + params of an option's text in the selector. */
export function optionText(option) {
  if (option === OFF) return { key: 'tab.chat.reason_select.off' };
  if (option === ON) return { key: 'tab.chat.reason_select.on' };
  return { key: 'tab.chat.reason_select.level', level: option };
}

/** Locale key of a level's name (`minimal`..`ultra`, fixed English terms in every language); others are shown as sent. */
export function levelKey(level) {
  return ['minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra'].includes(level) ? `tab.chat.reason_select.levels.${level}` : '';
}

/**
 * The «Default reasoning» select of a model's settings (SPEC §828), the same for a local model and an API model:
 * `row` carries `reasoning_options` (what the model supports; `off` only when it can run without reasoning) and
 * `default_reasoning_level` (what the owner saved, '' = the class default). Returns `{show, saved, options}`:
 * `options` = [''(class default) + the supported ones]; a saved level the model lacks reads as the nearest one.
 */
export function defaultChoices(row) {
  const opts = (row && Array.isArray(row.reasoning_options) ? row.reasoning_options : []).filter(o => o !== ON && LEVEL_RX.test(String(o)));
  if (!opts.length) return { show: false, saved: '', options: [] };
  const saved = String((row && row.default_reasoning_level) || '');
  const kept = !saved ? '' : opts.includes(saved) ? saved : nearestLevel(opts, saved);
  return { show: true, saved: kept, options: ['', ...opts] };
}
