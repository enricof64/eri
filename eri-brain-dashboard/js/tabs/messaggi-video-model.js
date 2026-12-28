// SPDX-License-Identifier: MPL-2.0
/**
 * Video calls in the Messages tab, the pure part (tested in tests/messaggi-video.test.mjs): the form -> the
 * POST /v1/calls/video body, error codes -> message keys, link memory. No DOM, no network.
 *
 * The end-to-end key lives only in the `#fragment` of the links the server returns at creation. `LinkMemory` keeps them in the
 * page's memory (never localStorage, never a cookie): after a reload the list still shows the calls but cannot show a link again.
 */

export const DEFAULT_MINUTES = 60;

/** The form values -> the API body. Only fields the person chose are sent; e2ee is always explicit. */
export function createBody(f) {
  const minutes = Math.max(1, Math.min(24 * 60, Math.round(Number(f.minutes) || DEFAULT_MINUTES)));
  const body = { ttl_s: minutes * 60, e2ee: f.e2ee !== false, lobby: !!f.lobby, recording: f.recording ? 'host' : 'off' };
  const title = String(f.title ?? '').trim();
  if (title) body.title = title.slice(0, 120);
  const pw = String(f.password ?? '').trim();
  if (pw) body.password = pw.slice(0, 128);
  return body;
}

/** Server error code -> catalogue key of a short message. */
export function errorKey(code) {
  if (code === 'video.off' || code === 'video.not_configured' || code === 'video.killed') return 'tab.messaggi.video.not_ready';
  if (code === 'video.recorder_unavailable') return 'tab.messaggi.video.e_recorder';
  if (code === 'video.key_required') return 'tab.messaggi.video.e_key';
  if (code === 'video.rate_limited') return 'tab.messaggi.video.e_rate';
  if (code === 'video.too_many_active') return 'tab.messaggi.video.e_active';
  return 'tab.messaggi.video.error';
}

/** The fragment (the E2EE key) of a link, or '' when it has none. */
export function keyOf(url) {
  const i = String(url ?? '').indexOf('#');
  return i < 0 ? '' : url.slice(i + 1);
}

/** In-memory links by call id. A reload empties it on purpose (the key is not stored anywhere). */
export class LinkMemory {
  constructor() { this.m = new Map(); }
  remember(res) { this.m.set(res.call_id, { guest: res.guest_url, host: res.host_url }); }
  guest(id) { return this.m.get(id)?.guest || ''; }
  host(id) { return this.m.get(id)?.host || ''; }
  /** The key from a remembered link, to hand back to `rotate` so the new guest link can carry it. */
  key(id) { return keyOf(this.host(id) || this.guest(id)); }
  setGuest(id, url) { const e = this.m.get(id); if (e) e.guest = url; }
  forget(id) { this.m.delete(id); }
}

export function hhmm(epochSeconds, locale) {
  try { return new Date(epochSeconds * 1000).toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit' }); } catch { return ''; }
}

/** The record button of a call row: shown only for a call made with `recording: host`; the action is the opposite of the state. */
export function recordAction(call) {
  if (call?.features?.recording !== 'host') return null;
  return call.recording_state === 'recording' ? 'stop' : 'start';
}
