// SPDX-License-Identifier: MPL-2.0
/**
 * Pure helpers of Impostazioni → Notifiche → «Come ti avvisa ERI» (GET/PUT /v1/app/notify/prefs): for each kind of
 * notification, which channel carries it (phone push, WhatsApp or both), plus the morning briefing's switch and time.
 * No DOM, no network.
 */

/** The values the server accepts (notify.py CHANNELS), in the order they are offered. */
export const CHANNELS = ['push', 'whatsapp', 'both'];
const HHMM = /^([01]\d|2[0-3]):[0-5]\d$/;

/** The server's view made safe to draw. A category or channel this page does not know is kept (its id is the label). */
export function normalizePrefs(data) {
  const d = data && typeof data === 'object' ? data : {};
  const names = Array.isArray(d.category_names) ? d.category_names.filter(x => typeof x === 'string') : Object.keys(d.categories || {});
  const cats = d.categories && typeof d.categories === 'object' ? d.categories : {};
  const defs = d.defaults && typeof d.defaults === 'object' ? d.defaults : {};
  const av = d.available && typeof d.available === 'object' ? d.available : {};
  const num = v => (Number.isFinite(v) && v > 0 ? Math.floor(v) : 0);
  return {
    categories: names.map(id => ({ id, channel: CHANNELS.includes(cats[id]) ? cats[id] : (defs[id] || 'push'), isDefault: !CHANNELS.includes(cats[id]) || cats[id] === defs[id] })),
    push: av.push === true, whatsapp: av.whatsapp === true,
    devices: { phones: num(d.push_devices), browsers: num(d.webpush_devices), iphones: num(d.apns_devices), stale: num(d.push_stale_devices) },
    briefingEnabled: d.briefing_enabled === null || d.briefing_enabled === undefined ? null : d.briefing_enabled === true,
    briefingTime: HHMM.test(String(d.briefing_time || '')) ? d.briefing_time : '',
  };
}

/** The PUT body to move one category to one channel, or null when either is not one of ours. */
export function categoryPatch(cat, channel, known) {
  if (!CHANNELS.includes(channel) || !Array.isArray(known) || !known.includes(cat)) return null;
  return { categories: { [cat]: channel } };
}

/** The PUT body for the briefing time ('' or a malformed value is refused: null). */
export function briefingTimePatch(text) {
  const s = String(text || '').trim();
  return HHMM.test(s) ? { briefing_time: s } : null;
}

/** A channel that cannot deliver right now (WhatsApp not linked, no phone registered): the screen warns, it does not forbid. */
export function channelProblem(channel, p) {
  if (channel === 'whatsapp' && !p.whatsapp) return 'whatsapp';
  if (channel === 'push' && !p.push) return 'push';
  if (channel === 'both' && !p.push && !p.whatsapp) return 'push';
  return '';
}
