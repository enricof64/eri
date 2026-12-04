// SPDX-License-Identifier: AGPL-3.0-only
/** Pure helpers of Impostazioni → Conservazione dei dati grezzi (SPEC §822). No DOM, no network. */

export const MAX_DAYS = 3650;

/** The UI order of the classes; an unknown class from a newer server is shown after these. */
export const CLASS_ORDER = ['calls', 'journal_audio', 'capture', 'feedback', 'supersession', 'sms'];

/** A number of days from the text field: 0 = forever, 1..MAX_DAYS; anything else is null (not sent). */
export function parseDays(text) {
  const s = String(text ?? '').trim();
  if (!/^\d{1,4}$/.test(s)) return null;
  const n = Number(s);
  return n <= MAX_DAYS ? n : null;
}

export function normalizeRetention(data) {
  const d = data && typeof data === 'object' ? data : {};
  const rank = id => { const i = CLASS_ORDER.indexOf(id); return i < 0 ? CLASS_ORDER.length : i; };
  const classes = (Array.isArray(d.classes) ? d.classes : [])
    .filter(c => c && typeof c.id === 'string')
    .map(c => ({
      id: c.id, days: Number.isFinite(c.days) ? c.days : 0, defaultDays: Number.isFinite(c.default_days) ? c.default_days : 90,
      custom: !!c.custom,
      preview: c.preview && typeof c.preview === 'object'
        ? { eligible: c.preview.eligible | 0, undistilled: c.preview.undistilled | 0, kept: c.preview.kept | 0 } : null,
    }))
    .sort((a, b) => rank(a.id) - rank(b.id));
  return { mode: ['off', 'dry_run', 'live'].includes(d.mode) ? d.mode : 'dry_run', classes };
}

/** Folds the calls preview (brain-assist owns that class) into the list. Counts only, never content. */
export function withCallsPreview(model, calls) {
  if (!calls || typeof calls !== 'object' || !calls.preview) return model;
  const p = calls.preview;
  return { ...model, classes: model.classes.map(c => c.id === 'calls'
    ? { ...c, preview: { eligible: p.eligible | 0, undistilled: p.undistilled | 0, kept: p.kept | 0 } } : c) };
}
