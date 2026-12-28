// SPDX-License-Identifier: MPL-2.0
/**
 * Pure helpers of Impostazioni → Telefono e app → «La mia posizione» (GET/PUT /v1/app/location/sharing): who of the
 * household may ask ERI where you are, the separate consent for the past days, and the notice when ERI shows it.
 * No DOM, no network. The screen never sends `user_id`: that field is the administrator acting for somebody else.
 */

/** The only audience the server knows (location.py SHARE_TARGETS). */
export const FAMILY = 'family';

const OUTCOMES = new Set(['shown', 'no_connector', 'denied_consent', 'denied_history', 'denied_audience']);

/** The server's view made safe to draw. Coordinates are never part of it. */
export function normalizeSharing(data) {
  const d = data && typeof data === 'object' ? data : {};
  const share = Array.isArray(d.share_with) && d.share_with.includes(FAMILY);
  const ts = v => (typeof v === 'number' && Number.isFinite(v) && v > 0 ? v * 1000 : null);
  const lookups = (Array.isArray(d.recent_lookups) ? d.recent_lookups : []).filter(x => x && typeof x === 'object').slice(0, 10).map(x => ({
    when: ts(x.ts), who: String(x.requester_name || x.requester || '').slice(0, 60),
    outcome: OUTCOMES.has(x.outcome) ? x.outcome : (String(x.outcome || '').startsWith('error') ? 'error' : 'other'),
  }));
  return { share, history: share && d.share_history === true, notify: d.notify_on_lookup !== false,
    dawarich: d.dawarich_connected === true ? true : d.dawarich_connected === false ? false : null, lookups };
}

/** The PUT body for one switch, or null for a field this screen does not own. Turning sharing off also turns the history off. */
export function sharingPatch(field, on) {
  const v = on === true;
  if (field === 'share') return v ? { share_with: [FAMILY] } : { share_with: [], share_history: false };
  if (field === 'history') return { share_history: v };
  if (field === 'notify') return { notify_on_lookup: v };
  return null;
}

/** How a log row reads: shown, refused, or a gap on our side. */
export const outcomeKind = o => (o === 'shown' ? 'shown' : String(o).startsWith('denied') ? 'denied' : 'gap');
