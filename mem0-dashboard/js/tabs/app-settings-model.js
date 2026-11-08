/**
 * App settings model (no DOM) — SPEC §179. The person's settings of the apps,
 * edited here first and in the apps in parity through the same API:
 * GET/PUT /v1/app/settings (wake phrase, earcon volume and «mute in Do Not
 * Disturb», calls «Wi-Fi only», the apps whose screen the Assist never reads),
 * and the phones' device-bound settings, listed read-only.
 *
 * Unit-tested in tests/app-settings.test.mjs.
 */

export const DEFAULTS = Object.freeze({
  wake_phrase: 'jarvis',
  earcon_volume: 0.35,
  earcon_mute_in_dnd: true,
  calls_wifi_only: true,
  screen_excluded_apps: Object.freeze([]),
});

/** The device-bound keys a phone reports, in display order (unknown keys follow, as sent). */
export const DEVICE_KEYS = ['wake_word_on', 'calls_card', 'calls_import', 'calls_folder_set',
  'agenda_phone_upload', 'places_enabled', 'push_enabled', 'car_auto_greet'];

/** GET /v1/app/settings → a tolerant view (missing keys = defaults). */
export function normalizeSettings(raw) {
  const r = raw && typeof raw === 'object' ? raw : {};
  const s = r.settings && typeof r.settings === 'object' ? r.settings : {};
  const choices = Array.isArray(r.choices?.wake_phrase) && r.choices.wake_phrase.length
    ? r.choices.wake_phrase.map(String) : ['jarvis', 'ehi-eri'];
  const vol = Number(s.earcon_volume);
  return {
    settings: {
      wake_phrase: choices.includes(s.wake_phrase) ? s.wake_phrase : choices[0],
      earcon_volume: Number.isFinite(vol) && vol >= 0 && vol <= 1 ? vol : DEFAULTS.earcon_volume,
      earcon_mute_in_dnd: s.earcon_mute_in_dnd !== false,
      calls_wifi_only: s.calls_wifi_only !== false,
      screen_excluded_apps: Array.isArray(s.screen_excluded_apps) ? s.screen_excluded_apps.map(String) : [],
    },
    stored: Array.isArray(r.stored) ? r.stored.map(String) : [],
    choices: { wake_phrase: choices },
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
  if (field === 'earcon_mute_in_dnd' || field === 'calls_wifi_only') return { [field]: value === true };
  if (field === 'wake_phrase') return { wake_phrase: String(value) };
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
