// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Agent roster, alarm clock and limits (docs/brain-assist/SPEC.md §425) — the pure part: the state chip, sorting,
 * the usage meter, the alarm-clock presets in plain words and the body of the limits form. No DOM, no fetch, so
 * `node --test` covers it (tests/roster.test.mjs); the pages are js/chat/roster-ui.js and js/chat/studio-alarm.js.
 *
 * Nothing here decides anything: the state is the server's (derived from schedules, runs, proposals and
 * approvals), the flags come from the catalogue, and the limits are checked and enforced by the server.
 */

/** In display order: what needs a look first. */
export const STATES = ['working', 'waiting_for_you', 'idle', 'paused'];
/** A state this build does not know is shown as idle (additive states must never break an older client). */
export const stateOf = s => (STATES.includes(s) ? s : 'idle');
/** The `data-tone` of the chip (css `.chat-auto-badge`). */
export const tone = s => ({ working: 'busy', waiting_for_you: 'warn', idle: 'ok', paused: 'idle' }[stateOf(s)]);

/** Rows by state (working, waiting, idle, paused), then by name. Never mutates the input. */
export function sortRoster(rows) {
  return (rows || []).filter(r => r && r.id).slice().sort((a, b) =>
    STATES.indexOf(stateOf(a.state)) - STATES.indexOf(stateOf(b.state)) || String(a.name || '').localeCompare(String(b.name || '')));
}

/** The number on the tab: agents that wait for the person. */
export const waitingCount = rows => (rows || []).filter(r => r && stateOf(r.state) === 'waiting_for_you').length;

/** Total pending approvals and proposals of a row (0 when the server did not say). */
export const pendingOf = r => {
  const p = (r && r.pending) || {};
  return { approvals: Math.max(0, Number(p.approvals) || 0), proposals: Math.max(0, Number(p.proposals) || 0) };
};

/** 0..100 for a meter, null when there is no cap. */
export function pct(used, cap) {
  const c = Number(cap);
  if (!Number.isFinite(c) || c <= 0) return null;
  return Math.max(0, Math.min(100, Math.floor(100 * (Number(used) || 0) / c)));
}

/** Meter rows of the `usage` block: `[{kind, used, cap, pct}]` (a missing cap has pct null). */
export function meters(u) {
  const x = u || {};
  return [
    { kind: 'runs', used: Number(x.runs_today) || 0, cap: x.cap_runs || null, pct: pct(x.runs_today, x.cap_runs) },
    { kind: 'tokens', used: Number(x.month_tokens) || 0, cap: x.cap_tokens || null, pct: pct(x.month_tokens, x.cap_tokens) },
  ];
}

/** `blocked` (limit reached), `warn` (close) or `ok`: the server's words, never recomputed here. */
export const meterTone = u => (u && u.blocked ? 'err' : u && u.warn ? 'warn' : 'ok');

/** Compact numbers for tokens: 1,240 · 12.5k · 1.2M. */
export function compact(n) {
  const v = Number(n) || 0;
  if (v >= 1e6) return `${(v / 1e6).toFixed(v >= 1e7 ? 0 : 1).replace(/\.0$/, '')}M`;
  if (v >= 1e4) return `${(v / 1e3).toFixed(v >= 1e5 ? 0 : 1).replace(/\.0$/, '')}k`;
  return String(Math.round(v));
}

// ── alarm clock ─────────────────────────────────────────────────────────────

const HHMM = /^([01]\d|2[0-3]):[0-5]\d$/;

/** Plain-words presets of the alarm clock; `time` applies to the first three. */
export const PRESETS = ['daily', 'weekdays', 'monday', 'hourly4'];
export const usesTime = id => id !== 'hourly4';

/** Preset + time → the `schedule` object of `/v1/schedules`, or `{error}` (`preset`, `time`). */
export function specOf(preset, time) {
  if (!PRESETS.includes(preset)) return { error: 'preset' };
  if (usesTime(preset) && !HHMM.test(String(time || ''))) return { error: 'time' };
  switch (preset) {
    case 'daily': return { spec: { kind: 'daily', time } };
    case 'weekdays': { const [h, m] = time.split(':').map(Number); return { spec: { kind: 'cron', cron: `${m} ${h} * * 1-5` } }; }
    case 'monday': return { spec: { kind: 'weekly', days: ['mon'], time } };
    default: return { spec: { kind: 'hourly', every_hours: 4, minute: 0 } };
  }
}

/** The preset a stored spec corresponds to (`custom` otherwise): the list says «Every Monday», not a cron. */
export function presetOf(spec) {
  const s = spec || {};
  if (s.kind === 'daily') return { id: 'daily', time: s.time || '' };
  if (s.kind === 'weekly' && Array.isArray(s.days) && s.days.length === 1 && s.days[0] === 'mon') return { id: 'monday', time: s.time || '' };
  if (s.kind === 'hourly' && s.every_hours === 4 && !s.minute) return { id: 'hourly4', time: '' };
  const m = s.kind === 'cron' ? /^(\d{1,2}) (\d{1,2}) \* \* 1-5$/.exec(String(s.cron || '')) : null;
  if (m) return { id: 'weekdays', time: `${m[2].padStart(2, '0')}:${m[1].padStart(2, '0')}` };
  return { id: 'custom', time: '' };
}

/** The agent's own schedules, newest alarm last (the server returns creation order). */
export const ownSchedules = (list, agentId) => (list || []).filter(s => s && s.agent_id === agentId);

/**
 * W4's line under a schedule: «checked 14:02, nothing new». Present only when the server returns the checks fields
 * (the flag is on) and the schedule has checks; `time` is the epoch seconds of the last check.
 */
export function checkedLine(s) {
  if (!s || !Array.isArray(s.checks) || !s.checks.length || !s.last_checked_at) return null;
  return { key: Number(s.quiet_streak) > 0 ? 'tab.chat.alarm.checked_quiet' : 'tab.chat.alarm.checked', at: s.last_checked_at };
}

/** Body of `POST /v1/schedules` for the agent's new alarm clock, or `{error}` (`prompt`, `preset`, `time`). */
export function newScheduleBody({ agentId, name, prompt, preset, time }) {
  const p = String(prompt || '').trim();
  if (!p) return { error: 'prompt' };
  const sp = specOf(preset, time);
  if (sp.error) return { error: sp.error };
  return { body: { name: String(name || '').trim().slice(0, 80) || 'Alarm clock', prompt: p.slice(0, 4000),
    schedule: sp.spec, agent_id: agentId, notify: 'failure' } };
}

// ── limits ──────────────────────────────────────────────────────────────────

/** Number field → null (clear), a positive whole number, or NaN (invalid). */
const whole = v => { const s = String(v ?? '').trim(); if (s === '') return null; const n = Number(s); return Number.isInteger(n) && n > 0 ? n : NaN; };

/**
 * The limits form → `{caps}` for `PATCH /v1/agents/{id}` (null clears a limit), or `{error}` naming the field.
 * The money cap is NOT here: it is the «Monthly budget» of the main form (the server keeps one money cap), so this
 * form can neither overwrite nor clear it.
 */
export function capsBody(f) {
  const out = { stops: 'unattended' };
  const runs = whole(f.daily_runs);
  if (Number.isNaN(runs)) return { error: 'daily_runs' };
  const tokens = whole(f.monthly_tokens);
  if (Number.isNaN(tokens)) return { error: 'monthly_tokens' };
  out.daily_runs = runs;
  out.monthly_tokens = tokens;
  return { caps: out };
}

/** The stored caps → form values (empty strings for no cap). */
export function capsForm(agent) {
  const c = (agent && agent.caps) || {};
  return { daily_runs: c.daily_runs ?? '', monthly_tokens: c.monthly_tokens ?? '' };
}

/** The money cap, read-only here: the agent's monthly budget (a number) or null. */
export const moneyCap = agent => {
  const m = Number(agent && agent.budget && agent.budget.monthly);
  return Number.isFinite(m) && m > 0 ? m : null;
};

/** i18n key suffix for a failed save, or '' to show the server's own text. */
export function capsErrorKey(err) {
  const c = err && err.code;
  if (c === 'agents.caps_invalid') return 'invalid';
  if (c === 'agents.caps_off') return 'off';
  return '';
}

/** Which blocks of the edit-screen section the server offers (catalogue flags, never probed). */
export function sectionFlags(caps) {
  const c = caps || {};
  return { home: !!c.home_channel, alarm: !!(c.home_channel || c.roster), limits: !!c.caps, enforced: !!c.caps_enforced,
    any: !!(c.home_channel || c.roster || c.caps) };
}
