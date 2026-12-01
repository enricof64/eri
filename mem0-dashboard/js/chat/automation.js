// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Pure helpers of the chat's two automation panels — connected MCP servers
 * (SPEC §17) and scheduled tasks (SPEC §18). No DOM, no fetch: the panels
 * live in js/chat/automation-ui.js, these are unit-tested in
 * tests/automation.test.mjs.
 */

import { oauthBody } from './mcp-oauth-model.js';

/** Weekdays in display order (Monday first), as the server spells them. */
export const DAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'];
export const KINDS = ['daily', 'weekly', 'hourly', 'cron'];
export const NOTIFY = ['always', 'failure', 'never'];
export const TRANSPORTS = ['auto', 'streamable_http', 'sse'];
/** Tool-server types (SPEC §19.7): MCP, or an HTTP API described by OpenAPI. */
export const SERVER_TYPES = ['mcp', 'openapi'];

const HHMM = /^([01]\d|2[0-3]):[0-5]\d$/;

/**
 * Form values → the `schedule` object of `/v1/schedules` (only the fields of
 * the chosen kind). Returns `{ spec }` or `{ error }` with an error id the UI
 * translates (`time`, `days`, `hours`, `cron`, `kind`).
 */
export function specFromForm(f) {
  const kind = String(f.kind || '');
  const time = String(f.time || '').trim();
  if (kind === 'daily') {
    if (!HHMM.test(time)) return { error: 'time' };
    return { spec: { kind, time } };
  }
  if (kind === 'weekly') {
    const days = DAYS.filter(d => (f.days || []).includes(d));
    if (!days.length) return { error: 'days' };
    if (!HHMM.test(time)) return { error: 'time' };
    return { spec: { kind, days, time } };
  }
  if (kind === 'hourly') {
    const n = Number(f.every_hours);
    const minute = Number(f.minute || 0);
    if (!Number.isInteger(n) || n < 1 || n > 24) return { error: 'hours' };
    if (!Number.isInteger(minute) || minute < 0 || minute > 59) return { error: 'hours' };
    return { spec: { kind, every_hours: n, minute } };
  }
  if (kind === 'cron') {
    const cron = String(f.cron || '').trim().split(/\s+/).join(' ');
    if (cron.split(' ').length !== 5) return { error: 'cron' };
    return { spec: { kind, cron } };
  }
  return { error: 'kind' };
}

/** A stored `schedule` → form values (defaults for a new task). */
export function formFromSpec(spec) {
  const s = spec || {};
  return {
    kind: KINDS.includes(s.kind) ? s.kind : 'weekly',
    time: s.time || '08:00',
    days: Array.isArray(s.days) && s.days.length ? s.days.slice() : ['mon'],
    every_hours: s.every_hours || 4,
    minute: s.minute || 0,
    cron: s.cron || '0 8 * * 1',
  };
}

/**
 * Human summary of a schedule as `{ key, vars }` for t(): the caller passes
 * a day-name translator so this stays pure.
 */
export function summary(spec, dayName = d => d) {
  const s = spec || {};
  if (s.kind === 'daily') return { key: 'tab.chat.sched.sum.daily', vars: { time: s.time || '' } };
  if (s.kind === 'weekly') {
    const days = DAYS.filter(d => (s.days || []).includes(d)).map(dayName).join(', ');
    return { key: 'tab.chat.sched.sum.weekly', vars: { days, time: s.time || '' } };
  }
  if (s.kind === 'hourly') {
    const mm = String(s.minute || 0).padStart(2, '0');
    return { key: 'tab.chat.sched.sum.hourly', vars: { n: String(s.every_hours || 1), minute: mm } };
  }
  return { key: 'tab.chat.sched.sum.cron', vars: { cron: s.cron || '' } };
}

/** Run / task status → visual tone. */
export function statusTone(status) {
  switch (status) {
    case 'ok': case 'executed': return 'ok';
    case 'queued': case 'running': return 'busy';
    case 'missed': case 'interrupted': return 'warn';
    case 'failed': return 'err';
    default: return 'idle';
  }
}

/**
 * Body of `POST /v1/mcp/servers` (and of the unsaved test) from form values.
 * `type` is `mcp` or `openapi`; `spec_url` only for OpenAPI and only when typed
 * (empty = the server's `<url>/openapi.json`).
 * The secret goes only when typed: an empty field never clears or sends it.
 */
export function serverBody(f, { forTest = false } = {}) {
  const type = SERVER_TYPES.includes(f.type) ? f.type : 'mcp';
  const body = {
    type,
    url: String(f.url || '').trim(),
    transport: TRANSPORTS.includes(f.transport) ? f.transport : 'auto',
    timeout_s: Math.min(120, Math.max(2, Number(f.timeout_s) || 15)),
  };
  const spec = String(f.spec_url || '').trim();
  if (type === 'openapi' && spec) body.spec_url = spec;
  const secret = String(f.secret || '');
  if (type === 'mcp' && f.auth_type === 'oauth') {
    // SPEC §247: the person signs in at the provider; no static header at all
    body.auth_type = 'oauth';
    if (!forTest) { const o = oauthBody(f); if (Object.keys(o).length) body.oauth = o; }
  } else if (f.auth_type !== 'none' && secret.trim()) body.auth = { header: String(f.header || '').trim() || 'Authorization', value: secret };
  if (forTest) return body;
  body.name = String(f.name || '').trim();
  body.offer_to_eri = !!f.offer_to_eri;
  return body;
}

/** Why a tool is not offered → translation key (null when available). */
export function toolReasonKey(reason) {
  const known = ['not_in_allowlist', 'denied', 'disabled', 'approvals_unavailable'];
  return reason && known.includes(reason) ? `tab.chat.mcp.reason.${reason}` : null;
}

/** Tools grouped for display: available first, then by name. */
export function sortTools(tools) {
  return (tools || []).slice().sort((a, b) =>
    (b.available ? 1 : 0) - (a.available ? 1 : 0) || String(a.name).localeCompare(String(b.name)));
}
