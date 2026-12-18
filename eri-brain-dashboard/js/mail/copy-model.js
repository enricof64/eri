// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail, the copy of a mailbox (SPEC §941.3-§941.4): modes, the plan to confirm, the backfill job's controls and labels,
 * the limits form. Pure: no DOM, no imports, driven directly by the node tests.
 */
export const MODES = ['live', 'index', 'full'];

/** The modes this mailbox may be switched to now (the server says: a personal mailbox, a usable store). */
export function modeChoices(box) {
  const ok = new Set(Array.isArray(box && box.copy_modes) && box.copy_modes.length ? box.copy_modes : ['live']);
  return MODES.map(id => ({ id, enabled: ok.has(id), current: !!box && box.mode === id }));
}

export function bigSize(n) {
  n = Number(n) || 0;
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i += 1; }
  return `${i === 0 ? n : n.toFixed(n >= 10 ? 0 : 1)} ${u[i]}`;
}

/** «about 3 h», «about 12 min», «under a minute»: the parts for the translator, not a sentence. */
export function etaParts(sec) {
  const s = Number(sec);
  if (!Number.isFinite(s) || s < 0) return null;
  if (s < 60) return { unit: 'lt_min', n: 0 };
  if (s < 3600) return { unit: 'min', n: Math.round(s / 60) };
  if (s < 86400) return { unit: 'h', n: Math.round(s / 3600) };
  return { unit: 'd', n: Math.round(s / 86400) };
}

/** What the confirmation dialog says about a plan (`{from, to, delete_messages, delete_bytes, start_job, estimate}`). */
export function planFacts(plan) {
  const p = plan || {};
  return { from: p.from, to: p.to, deleteMessages: Number(p.delete_messages) || 0, deleteBytes: Number(p.delete_bytes) || 0,
    deleteBlobs: Number(p.delete_blobs) || 0, startJob: !!p.start_job, destructive: p.to === 'live' || (p.from === 'full' && p.to === 'index'),
    estimate: p.estimate ? { messages: Number(p.estimate.messages) || 0, bytes: Number(p.estimate.bytes_est) || 0,
      ci: Array.isArray(p.estimate.bytes_ci) ? p.estimate.bytes_ci : null, free: Number(p.estimate.free_bytes) || 0,
      eta: etaParts(p.estimate.eta_s_at_default_rate) } : null };
}

const LIVE = new Set(['queued', 'running', 'throttled', 'paused', 'canceling']);

/** A job as the screen needs it: progress as a number AND as words (the bar is never the only signal), and which buttons exist. */
export function jobFacts(job) {
  if (!job) return null;
  const total = Math.max(0, Number(job.total_est) || 0);
  const handled = (Number(job.done) || 0) + (Number(job.skipped) || 0);
  const pct = total ? Math.min(100, Math.floor((handled / total) * 100)) : (job.state === 'done' || job.state === 'done_with_gaps' ? 100 : 0);
  const st = job.state;
  return { id: job.id, state: st, reason: job.reason || '', pct, handled, total, done: Number(job.done) || 0, failed: Number(job.failed) || 0,
    bytes: Number(job.bytes) || 0, rate: Number(job.rate_per_s) || 0, eta: etaParts(job.eta_s), throttle: job.throttle || null,
    live: LIVE.has(st), phase: job.phase || '',
    canStart: st === 'paused' && !job.started_at, canPause: st === 'queued' || st === 'running' || st === 'throttled',
    canResume: st === 'paused' && !!job.started_at, canCancel: LIVE.has(st) && st !== 'canceling',
    canRetry: (st === 'done_with_gaps' || st === 'failed') && (Number(job.failed) || 0) > 0 };
}

/** Pause reasons the server gives, mapped to the i18n suffix (an unknown one reads as «paused»). */
export function reasonKey(r) {
  return ['user', 'disk_low', 'quota_reached', 'daily_cap', 'needs_reauth', 'rate_limited', 'provider_error', 'gaps'].includes(r) ? r : 'other';
}

/** Should the page keep polling this job? */
export const watching = job => !!job && (job.state === 'running' || job.state === 'queued' || job.state === 'throttled' || job.state === 'canceling');

/** The limits form: text fields in, the payload the server clamps out (empty = leave the default). */
export function limitsPayload(form) {
  const out = {};
  const num = (k, v, mul = 1) => { const n = parseInt(v, 10); if (Number.isFinite(n) && n >= 0) out[k] = n * mul; };
  if (form.rate_per_s !== '' && form.rate_per_s != null) num('rate_per_s', form.rate_per_s);
  if (form.max_gb !== '' && form.max_gb != null) num('max_bytes', form.max_gb, 1024 ** 3);
  if (form.max_message_mb !== '' && form.max_message_mb != null) num('max_message_mb', form.max_message_mb);
  if (/^\d{4}-\d{2}-\d{2}$/.test(String(form.since || ''))) out.since = form.since;
  return out;
}

export function limitsForm(limits) {
  const l = limits || {};
  return { rate_per_s: String(l.rate_per_s ?? ''), max_gb: l.max_bytes ? String(Math.round(l.max_bytes / 1024 ** 3)) : '', max_message_mb: String(l.max_message_mb ?? ''), since: l.since || '' };
}
