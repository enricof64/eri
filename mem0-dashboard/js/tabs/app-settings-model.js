// SPDX-License-Identifier: AGPL-3.0-only
/**
 * App settings model (no DOM) — SPEC §182. The person's settings of the apps,
 * edited here first and in the apps in parity through the same API:
 * GET/PUT /v1/app/settings (wake phrase, earcon volume and «mute in Do Not
 * Disturb», calls «Wi-Fi only», the apps whose screen the Assist never reads),
 * and the phones' device-bound settings, listed read-only. §182.5 adds the
 * apps' theme, the offline voice (mode, language, Wi-Fi-only download), ERI
 * Chat (focus mode per orientation, «resume the last chat») and ERI Note
 * (text size, «ERI reads the notes», hidden list).
 *
 * Unit-tested in tests/app-settings.test.mjs.
 */

export const DEFAULTS = Object.freeze({
  wake_phrase: 'jarvis',
  earcon_volume: 0.35,
  earcon_mute_in_dnd: true,
  calls_wifi_only: true,
  screen_excluded_apps: Object.freeze([]),
  // §182.5: the other apps' preferences
  theme: 'system',
  voice_offline_mode: 'auto',
  voice_offline_lang: 'auto',
  voice_offline_wifi_only: true,
  chat_focus_portrait: false,
  chat_focus_landscape: false,
  chat_gallery_resume_last: false,
  notes_text_size: 'normal',
  notes_eri_reads: true,
  notes_list_hidden: false,
});

/** Fields with a fixed list of values (the server sends `choices`; these are the fallback, first = default). */
export const CHOICES = Object.freeze({
  wake_phrase: Object.freeze(['jarvis', 'ehi-eri']),
  theme: Object.freeze(['system', 'light', 'dark']),
  voice_offline_mode: Object.freeze(['auto', 'private']),
  voice_offline_lang: Object.freeze(['auto', 'it', 'fr', 'en']),
  notes_text_size: Object.freeze(['normal', 'small', 'large']),
});

/** On/off fields. */
export const BOOLS = Object.freeze(['earcon_mute_in_dnd', 'calls_wifi_only', 'voice_offline_wifi_only',
  'chat_focus_portrait', 'chat_focus_landscape', 'chat_gallery_resume_last', 'notes_eri_reads', 'notes_list_hidden']);

/** The device-bound keys a phone reports, in display order (unknown keys follow, as sent). */
export const DEVICE_KEYS = ['wake_word_on', 'calls_card', 'calls_import', 'calls_folder_set',
  'agenda_phone_upload', 'places_enabled', 'push_enabled',
  // SPEC brain-assist §188.4: ERI Chat, Note and Task report theirs too
  'notifications_allowed', 'location_share', 'car_ready', 'exact_alarms'];

/** GET /v1/app/settings → a tolerant view (missing keys = defaults). */
export function normalizeSettings(raw) {
  const r = raw && typeof raw === 'object' ? raw : {};
  const s = r.settings && typeof r.settings === 'object' ? r.settings : {};
  const choices = {};
  const settings = {};
  for (const [k, fallback] of Object.entries(CHOICES)) {
    const c = Array.isArray(r.choices?.[k]) && r.choices[k].length ? r.choices[k].map(String) : [...fallback];
    choices[k] = c;
    settings[k] = c.includes(s[k]) ? s[k] : (c.includes(DEFAULTS[k]) ? DEFAULTS[k] : c[0]);
  }
  for (const k of BOOLS) settings[k] = typeof s[k] === 'boolean' ? s[k] : DEFAULTS[k];
  const vol = Number(s.earcon_volume);
  settings.earcon_volume = Number.isFinite(vol) && vol >= 0 && vol <= 1 ? vol : DEFAULTS.earcon_volume;
  settings.screen_excluded_apps = Array.isArray(s.screen_excluded_apps) ? s.screen_excluded_apps.map(String) : [];
  return {
    settings,
    stored: Array.isArray(r.stored) ? r.stored.map(String) : [],
    choices,
    maxApps: Number(r.limits?.screen_excluded_apps) || 100,
    devices: Array.isArray(r.devices) ? r.devices.filter(d => d && d.id) : [],
  };
}

/** 0..1 → a whole percentage for the slider. */
export const volumePercent = v => Math.round(Math.min(1, Math.max(0, Number(v) || 0)) * 100);

/**
 * A package pattern as the phone accepts it (ExcludedApps.normalizePattern):
 * lowercase, no spaces, letters/digits/`.`/`_`/`*`; `*` alone is refused.
 * null = not valid.
 */
export function normalizePattern(raw) {
  const p = String(raw ?? '').trim().toLowerCase().replace(/ /g, '');
  if (!p || p === '*' || p.length > 120 || !/^[a-z0-9._*]+$/.test(p)) return null;
  return p;
}

/** The textarea (one pattern per line, commas too) → {apps, invalid}. */
export function parseApps(text, max = 100) {
  const apps = [];
  const invalid = [];
  for (const line of String(text ?? '').split(/[\n,]/)) {
    if (!line.trim()) continue;
    const p = normalizePattern(line);
    if (p === null) invalid.push(line.trim());
    else if (!apps.includes(p)) apps.push(p);
  }
  if (apps.length > max) invalid.push(`> ${max}`);
  return { apps, invalid };
}

/** One control's change → the PUT body. */
export function settingsPatch(field, value) {
  if (field === 'earcon_volume') return { earcon_volume: Math.min(100, Math.max(0, Number(value) || 0)) / 100 };
  if (BOOLS.includes(field)) return { [field]: value === true };
  if (field in CHOICES) return { [field]: String(value) };
  if (field === 'screen_excluded_apps') return { screen_excluded_apps: Array.isArray(value) ? value : parseApps(value).apps };
  throw new Error(`unknown app setting: ${field}`);
}

/** The phones' reports → rows for the read-only list, newest first, known keys first. */
export function deviceRows(devices) {
  return (devices || []).filter(d => d && d.id).map(d => {
    const local = d.local && typeof d.local === 'object' ? d.local : {};
    const keys = [...DEVICE_KEYS.filter(k => k in local), ...Object.keys(local).filter(k => !DEVICE_KEYS.includes(k)).sort()];
    return {
      id: String(d.id),
      label: String(d.label || ''),
      app: String(d.app || ''),
      updatedAt: Number(d.updated_at) || 0,
      items: keys.map(k => ({ key: k, value: local[k] })),
    };
  }).sort((a, b) => b.updatedAt - a.updatedAt);
}
