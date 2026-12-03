// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Basemap of the Map tab (SPEC §825): pure model, no DOM. tests/map-basemap.test.mjs pins it.
 *
 * Four kinds of basemap, decided by brain-assist (GET /v1/map/basemap) and by the person's choice:
 *   none      nothing is requested; heatmap only (the tab's original behaviour).
 *   self      the Protomaps vector tiles of THIS server, drawn in the browser by protomaps-leaflet.
 *   provider  an external raster or style provider; the browser only ever talks to this origin: brain-assist
 *             fetches the tiles with the administrator's key, so the key never reaches the page and the CSP
 *             (`img-src`/`connect-src 'self'`) needs no extra origin.
 *
 * The URLs below are paths on THIS origin (the dashboard's nginx proxies them), never a third party.
 */

export const MODES = ['none', 'self', 'provider'];
export const KINDS = ['raster_url', 'style_url'];
export const SELF_TILES = '/assist/v1/map/tiles/{z}/{x}/{y}.mvt';      // identity-free route, public OSM data
export const PROVIDER_TILES = '/assist/v1/map/basemap/tile/{z}/{x}/{y}';
export const PROVIDER_STYLE = '/assist/v1/map/basemap/style';
export const DATA_MAX_ZOOM = 15;                                        // the self-hosted extract stops at z15
export const MAP_MAX_ZOOM = 19;
export const FAILURE_LIMIT = 4;                                         // tile errors with no tile ever loaded = give up

const PLACEHOLDERS = new Set(['z', 'x', 'y', 's', 'key', 'r']);

/**
 * What the Map tab should draw for the answer of GET /v1/map/basemap.
 * `cfg` null = the endpoint is not there (an older server) or failed: the legacy `SB_CONFIG.mapTileUrl` raster
 * override still works, otherwise nothing is requested.
 * -> { engine: 'none'|'vector'|'raster'|'style', url?, flavor?, lang?, maxZoom, maxNativeZoom?, attribution, notice, mode }
 */
export function planBasemap(cfg, { lang = 'en', dark = false, legacyUrl = '', legacyAttribution = '' } = {}) {
  if (!cfg || typeof cfg !== 'object') {
    return legacyUrl
      ? { engine: 'raster', url: legacyUrl, maxZoom: MAP_MAX_ZOOM, attribution: { kind: 'text', text: legacyAttribution }, notice: null, mode: 'legacy' }
      : { engine: 'none', maxZoom: MAP_MAX_ZOOM, attribution: null, notice: 'off', mode: 'none' };
  }
  const why = cfg.fallback ? `fallback_${cfg.fallback}` : null;
  if (cfg.mode === 'self') {
    return { engine: 'vector', url: SELF_TILES, flavor: dark ? 'dark' : 'light', lang: lang || 'en', maxZoom: MAP_MAX_ZOOM,
      maxNativeZoom: DATA_MAX_ZOOM, attribution: { kind: 'self' }, notice: null, mode: 'self' };
  }
  const p = cfg.provider;
  if (cfg.mode === 'provider' && p && (p.kind === 'raster_url' || p.kind === 'style_url')) {
    const maxZoom = clampZoom(p.max_zoom);
    const attribution = { kind: 'text', text: String(p.attribution || '') };
    return p.kind === 'raster_url'
      ? { engine: 'raster', url: PROVIDER_TILES, maxZoom, maxNativeZoom: maxZoom, attribution, notice: null, mode: 'provider', label: p.label || '' }
      : { engine: 'style', url: PROVIDER_STYLE, maxZoom, attribution, notice: null, mode: 'provider', label: p.label || '' };
  }
  return { engine: 'none', maxZoom: MAP_MAX_ZOOM, attribution: null, notice: why || 'off', mode: 'none' };
}

export function clampZoom(z) {
  const n = Number.isInteger(z) ? z : MAP_MAX_ZOOM;
  return Math.min(22, Math.max(1, n));
}

/** The privacy sentence to show next to the selector for a mode (locale key + params). */
export function privacyKey(mode, provider) {
  if (mode === 'self') return { key: 'tab.mappa.basemap.privacy_self', params: {} };
  if (mode === 'provider') return { key: 'tab.mappa.basemap.privacy_provider', params: { label: (provider && (provider.label || 'provider')) || 'provider' } };
  return { key: 'tab.mappa.basemap.privacy_none', params: {} };
}

/** The label of a mode in the selector. */
export function modeLabelKey(mode) {
  return `tab.mappa.basemap.mode_${MODES.includes(mode) ? mode : 'none'}`;
}

/** Tile errors with no tile ever loaded: the basemap is considered down. */
export function basemapDown({ ok, err }) {
  return ok === 0 && err >= FAILURE_LIMIT;
}

/** Client-side mirror of brain-assist's check_template: a locale key for the first problem, or null. */
export function templateProblem(url, kind) {
  const u = String(url || '').trim();
  if (!u) return 'tab.mappa.basemap.err_url_empty';
  if (!/^https:\/\//i.test(u)) return 'tab.mappa.basemap.err_https';
  if (/[\s\u0000-\u001f]/.test(u) || u.includes('#')) return 'tab.mappa.basemap.err_url_chars';
  const names = [...u.matchAll(/\{([^{}]*)\}/g)].map(m => m[1]);
  if (/[{}]/.test(u.replace(/\{[^{}]*\}/g, ''))) return 'tab.mappa.basemap.err_placeholders';
  if (names.some(n => !PLACEHOLDERS.has(n))) return 'tab.mappa.basemap.err_placeholders';
  const authority = u.slice(8).split(/[/?#]/, 1)[0];
  if (authority.includes('@')) return 'tab.mappa.basemap.err_credentials';
  if (authority.includes('{') && (authority.split('{').length > 2 || !authority.startsWith('{s}.'))) return 'tab.mappa.basemap.err_host_placeholder';
  if (kind === 'raster_url') {
    for (const p of ['z', 'x', 'y']) if (names.filter(n => n === p).length !== 1) return 'tab.mappa.basemap.err_zxy';
  } else if (names.some(n => ['z', 'x', 'y', 's', 'r'].includes(n))) return 'tab.mappa.basemap.err_style_placeholders';
  return null;
}

/**
 * The PUT body for the provider form, or `{ error: <locale key> }`. `key`: undefined keeps the stored one,
 * '' removes it. Never logs or returns the key anywhere but the request body.
 */
export function providerBody(f, { hasKey = false } = {}) {
  const kind = KINDS.includes(f.kind) ? f.kind : 'raster_url';
  const bad = templateProblem(f.url, kind);
  if (bad) return { error: bad };
  const attribution = String(f.attribution || '').replace(/\s+/g, ' ').trim();
  if (!attribution || attribution.length > 200 || /[<>]/.test(attribution)) return { error: 'tab.mappa.basemap.err_attribution' };
  const key = typeof f.key === 'string' ? f.key.trim() : '';
  if (/\s/.test(key)) return { error: 'tab.mappa.basemap.err_key_chars' };
  const needsKey = String(f.url).includes('{key}');
  if (needsKey && !key && (!hasKey || f.clearKey)) return { error: 'tab.mappa.basemap.err_key_needed' };
  const body = { kind, url: String(f.url).trim(), attribution, label: String(f.label || '').trim().slice(0, 60),
    max_zoom: clampZoom(Number(f.max_zoom) || MAP_MAX_ZOOM), key_param: String(f.key_param || 'key').trim() || 'key',
    default_mode: MODES.includes(f.default_mode) ? f.default_mode : undefined,
    allow_person_choice: typeof f.allow_person_choice === 'boolean' ? f.allow_person_choice : undefined };
  if (f.clearKey) body.key = '';
  else if (key) body.key = key;
  return { body };
}

/** The attribution line as an array of {text, href?} segments (links come from the locale, never from a provider). */
export function attributionParts(attr, t) {
  if (!attr) return [];
  if (attr.kind === 'self') {
    return [{ text: t('tab.mappa.basemap.attr_osm'), href: t('tab.mappa.basemap.osm_copyright_url') },
      { text: t('tab.mappa.basemap.attr_protomaps'), href: t('tab.mappa.basemap.protomaps_url') }];
  }
  return attr.text ? [{ text: attr.text }] : [];
}
