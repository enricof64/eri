// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Map tab — heatmap of GPS points (Dawarich) + days with photos (Immich).
 * Endpoints: GET /api/v1/location/points?start=&end=&user_id=
 *            GET /api/v1/location/photodays?user_id=
 *
 * Restyling + i18n in the same pass (UI refactor plan §3.3).
 *
 * Leaflet comes from vendor/, not from unpkg as v1 did: the CDN made
 * offline-first a pretense and told a third party whenever someone opens this
 * brain. See vendor/README.md.
 *
 * TWO PIECES OF THE SPEC DO NOT EXIST IN THE DATA, and were not invented.
 * README §Map asks for a count «1,842 geolocated photos · 96 places» and a
 * «MOST FREQUENT PLACES» panel with place name and proportional bar.
 * Measured on the real responses, not on the documentation:
 *   /v1/location/points    → { points: [[lat,lng], …], count, start, end }
 *                            and, when the profile has no source, { no_source }.
 *                            Raw coordinates: no place name, no
 *                            frequency, no grouping by place.
 *   /v1/location/photodays → { days: [{ date, title }] } where `title` is
 *                            "Photos <date>", i.e. the date again:
 *                            no coordinates and no per-day count.
 * A place name would be obtained only with a reverse geocoder, i.e. by sending to
 * a third party exactly the coordinates that §1.6 of the plan has just stopped
 * sending. So: the count says what we truly know (GPS points and
 * days with photos) and the right-hand panel lists the days with photos — real data,
 * already present before, and useful because it filters the range. A
 * proportional bar is not there because the quantity to measure does not exist.
 */
import { escHtml, spinner, empty, icon } from '../ui.js';
import { state } from '../app.js';
import { t, n, d, lang } from '../i18n.js';
import { assist } from '../chat/client.js';
import { planBasemap, attributionParts, basemapDown, privacyKey, modeLabelKey, MODES } from './map-basemap-model.js';

let root;
let mapInstance = null;
let heatLayer = null;
let baseLayer = null;      // the basemap layer (vector, raster or MapLibre style); null = none drawn
let basemapCfg = null;     // answer of GET /v1/map/basemap, null when the endpoint is not there
let mapLoadSeq = 0;
// The header count merges two calls that return at different times:
// keeping them here and recomposing the row on every arrival prevents the second
// response from erasing the number of the first.
let pointCount = null;
let photodayCount = null;
let countError = null;

const iso = dt => dt.toISOString().slice(0, 10);

/**
 * "2026-07-29" → Date at LOCAL midnight.
 *
 * `new Date('2026-07-29')` is UTC midnight per the ECMAScript spec: west of
 * Greenwich the same string formats as the day before, and it is the kind of
 * defect that is not seen from a time zone east of Greenwich (always ahead) and is seen
 * right away by the first user in America.
 */
function localDay(isoDate) {
  const [y, m, dd] = String(isoDate).split('-').map(Number);
  return (y && m && dd) ? new Date(y, m - 1, dd) : isoDate;
}

// ── lazy loader for Leaflet ───────────────────────────────────────────────
async function loadLeaflet() {
  if (window.L) return;
  await new Promise((resolve, reject) => {
    if (!document.querySelector('link[href*="leaflet"]')) {
      const css = document.createElement('link');
      css.rel = 'stylesheet';
      // Path relative to the site root, not to the module: nginx serves
      // vendor/ like any other static asset, and leaflet.css looks for its
      // PNGs in ./images/ relative to itself — which is why
      // vendor/leaflet/images/ exists and must not be pruned.
      css.href = 'vendor/leaflet/leaflet.css';
      document.head.appendChild(css);
    }
    const s = document.createElement('script');
    s.src = 'vendor/leaflet/leaflet.js';
    s.onload = () => {
      const h = document.createElement('script');
      h.src = 'vendor/leaflet-heat/leaflet-heat.js';
      h.onload = resolve;
      h.onerror = resolve;   // without the plugin the controls remain, not the heatmap
      document.head.appendChild(h);
    };
    s.onerror = reject;
    document.head.appendChild(s);
  });
}

// ── basemap (SPEC §825) ────────────────────────────────────────────────────
// The basemap libraries are vendored and loaded only when a kind needs them: protomaps-leaflet for the
// self-hosted vector tiles, MapLibre GL (CSP build, same-origin worker) only for an external style provider.
const loaded = new Map();
function loadScript(src) {
  if (!loaded.has(src)) {
    loaded.set(src, new Promise((resolve, reject) => {
      const el = document.createElement('script');
      el.src = src;
      el.onload = resolve;
      el.onerror = () => { loaded.delete(src); reject(new Error(src)); };
      document.head.appendChild(el);
    }));
  }
  return loaded.get(src);
}
function loadCss(href) {
  if (document.querySelector(`link[href="${href}"]`)) return;
  const css = document.createElement('link');
  css.rel = 'stylesheet';
  css.href = href;
  document.head.appendChild(css);
}

async function fetchBasemap() {
  try { return await assist('/v1/map/basemap', { space: false }); } catch { return null; }
}

/** Leaflet attribution HTML from the segments; a link is drawn only when it is https (the locale supplies it). */
function attributionHtml(parts) {
  return parts.map(p => (p.href && /^https:\/\//.test(p.href)
    ? `<a href="${escHtml(p.href)}" target="_blank" rel="noopener noreferrer">${escHtml(p.text)}</a>`
    : escHtml(p.text))).join(' · ');
}

/** Builds the Leaflet layer of a plan, or null. Throws when a vendored library does not load. */
async function buildBasemapLayer(plan) {
  const attribution = attributionHtml(attributionParts(plan.attribution, t));
  if (plan.engine === 'vector') {
    await loadScript('vendor/protomaps-leaflet/protomaps-leaflet.js');
    return window.protomapsL.leafletLayer({ url: plan.url, flavor: plan.flavor, lang: plan.lang,
      maxDataZoom: plan.maxNativeZoom, attribution });
  }
  if (plan.engine === 'raster') {
    return L.tileLayer(plan.url, { maxZoom: plan.maxZoom, maxNativeZoom: plan.maxNativeZoom || plan.maxZoom, attribution });
  }
  if (plan.engine === 'style') {
    loadCss('vendor/maplibre-gl/maplibre-gl.css');
    await loadScript('vendor/maplibre-gl/maplibre-gl-csp.js');
    window.maplibregl.setWorkerUrl(new URL('vendor/maplibre-gl/maplibre-gl-csp-worker.js', document.baseURI).href);
    await loadScript('vendor/maplibre-gl-leaflet/leaflet-maplibre-gl.js');
    return L.maplibreGL({ style: plan.url, attribution, attributionControl: false, maxZoom: plan.maxZoom });
  }
  return null;
}

/** Counts tile loads/errors; when nothing ever loads, drops the basemap and says so (the heatmap stays). */
function watchBasemap(layer, plan, mapEl, note) {
  const seen = { ok: 0, err: 0 };
  const down = () => {
    if (!baseLayer || !basemapDown(seen)) return;
    try { mapInstance.removeLayer(baseLayer); } catch {}
    baseLayer = null;
    mapEl.classList.remove('mappa-canvas--tiles', 'mappa-canvas--vector');
    showNote(note, 'tab.mappa.basemap.tiles_failed');
  };
  const good = () => { seen.ok++; };
  const bad = () => { seen.err++; down(); };
  layer.on('tileload', good);
  layer.on('tileerror', bad);
  if (plan.engine === 'style') {
    const gl = layer.getMaplibreMap?.();
    if (gl) {
      gl.on('error', bad);
      gl.on('data', e => { if (e.dataType === 'source') good(); });
    }
  }
}

function showNote(note, key) {
  if (!note) return;
  note.hidden = false;
  note.textContent = t(key);
}

async function applyBasemap(plan, mapEl, note) {
  baseLayer = null;
  if (plan.engine === 'none') {
    // A grid rectangle without streets is indistinguishable from a failed load: the caption says it is deliberate
    // (or, when the choice could not be served, why).
    showNote(note, plan.notice === 'off' ? 'tab.mappa.no_tiles' : `tab.mappa.basemap.${plan.notice}`);
    return;
  }
  try {
    const layer = await buildBasemapLayer(plan);
    if (!layer) return;
    layer.addTo(mapInstance);
    baseLayer = layer;
    watchBasemap(layer, plan, mapEl, note);
    // The spec's grid is the *substitute* for the street background: under half-loaded tiles it would look
    // checkered, so it disappears. A vector basemap carries its own theme: the dark-mode inversion below must not touch it.
    mapEl.classList.add('mappa-canvas--tiles');
    if (plan.engine !== 'raster') mapEl.classList.add('mappa-canvas--vector');
  } catch {
    showNote(note, 'tab.mappa.basemap.tiles_failed');
  }
}

/** The selector next to the map: the person's choice, with the privacy sentence of what is selected. */
function renderBasemapPicker(plan) {
  const box = root.querySelector('#mappa-basemap');
  if (!box) return;
  const cfg = basemapCfg;
  const priv = privacyKey(plan.mode, cfg && cfg.provider);
  const choices = cfg && Array.isArray(cfg.choices) ? cfg.choices.filter(m => MODES.includes(m)) : [];
  const selectHtml = choices.length ? `
      <label class="mappa-date">${escHtml(t('tab.mappa.basemap.label'))}
        <select id="mappa-basemap-select" aria-describedby="mappa-privacy">
          ${choices.map(m => `<option value="${escHtml(m)}"${m === (cfg.choice || cfg.mode) ? ' selected' : ''}>${escHtml(t(modeLabelKey(m)))}</option>`).join('')}
        </select></label>` : '';
  box.innerHTML = `${selectHtml}<span id="mappa-privacy" class="mappa-note">${escHtml(t(priv.key, priv.params))}</span>`;
  const sel = box.querySelector('select');
  if (sel) sel.addEventListener('change', async () => {
    sel.disabled = true;
    try { await assist('/v1/map/basemap/me', { method: 'PUT', body: { mode: sel.value }, space: false }); } catch {}
    await init(root);
  });
}

// ── module entry point ────────────────────────────────────────────────────
export async function init(el) {
  root = el;
  // v1 recreated the map on every opening of the tab and that must be kept:
  // Leaflet measures the container at creation time, and an instance that
  // survived a `display:none` reopens with zero dimensions.
  if (mapInstance) {
    try { mapInstance.remove(); } catch {}
    mapInstance = null;
    heatLayer = null;
    baseLayer = null;
  }
  pointCount = photodayCount = countError = null;

  const today = new Date();
  const start30 = new Date(); start30.setDate(today.getDate() - 30);

  // No <h1>: the section's title and subtitle are set by the shell's topbar
  // (topbar.mappa.*), as in the other sections already redone.
  el.innerHTML = `
    <section class="mappa" aria-label="${escHtml(t('tab.mappa.region'))}">
      <div class="mappa-main">
        <div class="mappa-head">
          <div class="mappa-presets" role="group" aria-label="${escHtml(t('tab.mappa.presets_label'))}">
            <button type="button" class="mappa-preset" data-preset="7">${escHtml(t('tab.mappa.preset_7d'))}</button>
            <button type="button" class="mappa-preset" data-preset="30">${escHtml(t('tab.mappa.preset_30d'))}</button>
            <button type="button" class="mappa-preset" data-preset="90">${escHtml(t('tab.mappa.preset_90d'))}</button>
            <button type="button" class="mappa-preset" data-preset="all">${escHtml(t('tab.mappa.preset_all'))}</button>
          </div>
          <div class="mappa-dates">
            <label class="mappa-date">${escHtml(t('tab.mappa.from'))}
              <input type="date" id="mappa-start" value="${escHtml(iso(start30))}"></label>
            <label class="mappa-date">${escHtml(t('tab.mappa.to'))}
              <input type="date" id="mappa-end" value="${escHtml(iso(today))}"></label>
            <button type="button" class="btn mappa-apply" data-action="mappa-apply">${escHtml(t('tab.mappa.apply'))}</button>
          </div>
        </div>
        <div class="mappa-card">
          <div id="mappa-basemap" class="mappa-basemap"></div>
          <div class="mappa-card-head">
            <span class="mappa-card-icon" aria-hidden="true">${icon('map', { size: 19 })}</span>
            <h2 class="mappa-card-title">${escHtml(t('tab.mappa.heat_title'))}</h2>
            <span id="mappa-count" class="mappa-count" role="status"></span>
          </div>
          <div id="mappa-map" class="mappa-canvas"></div>
          <p id="mappa-note" class="mappa-note" hidden></p>
        </div>
      </div>

      <aside class="mappa-panel" aria-label="${escHtml(t('tab.mappa.panel_title'))}">
        <h2 class="mappa-panel-title">${icon('image', { size: 19 })}${escHtml(t('tab.mappa.panel_title'))}</h2>
        <p class="mappa-panel-hint">${escHtml(t('tab.mappa.panel_hint'))}</p>
        <div id="mappa-photodays" class="mappa-days">${spinner()}</div>
      </aside>
    </section>`;

  root.addEventListener('click', handleClick);
  // `change` and not `input`: a date field emits `input` on every digit typed,
  // and each would be an API call with a half-written date.
  root.querySelector('#mappa-start').addEventListener('change', () => loadPoints());
  root.querySelector('#mappa-end').addEventListener('change', () => loadPoints());
  syncPresets('30');

  await initMap();
  await Promise.all([loadPoints(), loadPhotodays()]);
}

export async function refresh() {
  if (!root) return;
  await init(root);
}

// ── mappa ────────────────────────────────────────────────────────────────────
async function initMap() {
  const mapEl = root.querySelector('#mappa-map');
  const note = root.querySelector('#mappa-note');
  if (!mapEl) return;

  try {
    await loadLeaflet();
  } catch {
    mapEl.innerHTML = empty(t('tab.mappa.leaflet_failed'));
    return;
  }
  if (!window.L) {
    mapEl.innerHTML = empty(t('tab.mappa.leaflet_missing'));
    return;
  }

  // Basemap: decided by the server (self-hosted tiles by default, an external provider when the administrator
  // set one and the person chose it, nothing when privacy is wanted). The empty background is a CHOICE, not an
  // oversight: a tile server receives on every pan and zoom the bounding box of what is being looked at, which
  // on this map is the places actually frequented. See docs/operate/map.md.
  basemapCfg = await fetchBasemap();
  const plan = planBasemap(basemapCfg, { lang, dark: document.documentElement.dataset.theme !== 'light',
    legacyUrl: window.SB_CONFIG?.mapTileUrl || '', legacyAttribution: window.SB_CONFIG?.mapTileAttribution || '' });
  mapInstance = L.map(mapEl, { maxZoom: plan.maxZoom }).setView([48.87, 2.33], 11);
  renderBasemapPicker(plan);
  await applyBasemap(plan, mapEl, note);

  if (window.L.heatLayer) {
    heatLayer = L.heatLayer([], {
      radius: 12,
      blur: 18,
      // leaflet-heat's `maxZoom` is NOT the map's maximum zoom: it is the zoom
      // at which a point reaches full intensity. The plugin multiplies each
      // point by 1/2^(maxZoom − currentZoom) (cf. `_redraw` in
      // vendor/leaflet-heat/leaflet-heat.js). Hardwired to 17, as it was until
      // 2026-08-01, on a view at zoom 6 — what fitBounds picks for a
      // month of points scattered between the Gers and Paris — each point is worth 1/2048.
      // With ~12 points per day the cells never add up enough to climb back,
      // so simpleheat drew everything at its minimum (5% opacity) on a dark
      // `--bg-2` background: the track was there, it was invisible, and
      // on the tab only the days with photos in the panel remained.
      // Keeping it aligned to the current zoom (see syncHeatIntensity)
      // the intensity no longer depends on the zoom level.
      maxZoom: mapInstance.getZoom(),
      // With intensity decoupled from zoom an explicit scale is needed, otherwise
      // the default maximum (1) saturates every cell and the heatmap becomes a uniform
      // red blotch. 3 points in the same cell = full red.
      max: 3,
      // An isolated point is worth 1/3 of the scale: without an explicit minimum it
      // would land in the transparent part of the gradient, i.e. invisible
      // again. With sparse data «I passed through here» counts more than the
      // gradation.
      minOpacity: 0.45,
      // The orb's palette (DESIGN.md §1: colour comes from the orb), read from
      // the theme's tokens so light and dark each get their own.
      ...heatGradient(),
    }).addTo(mapInstance);
    mapInstance.on('zoomend', syncHeatIntensity);
  }
}

/** `{gradient}` lilac → aqua → amber from the CSS tokens; `{}` (leaflet-heat's
 *  default) when a token is missing. */
function heatGradient() {
  const css = getComputedStyle(document.documentElement);
  const v = k => css.getPropertyValue(k).trim();
  const [a, b, c] = [v('--lilac'), v('--aqua'), v('--amber')];
  return a && b && c ? { gradient: { 0.3: a, 0.65: b, 1: c } } : {};
}

/**
 * Realigns the heatmap's `maxZoom` to the map's current zoom.
 *
 * `setOptions` redraws by itself, and does not change zoom: no risk of
 * re-entering `zoomend` forever.
 */
function syncHeatIntensity() {
  if (!heatLayer || !mapInstance) return;
  const z = mapInstance.getZoom();
  if (heatLayer.options.maxZoom !== z) heatLayer.setOptions({ maxZoom: z });
}

// ── punti GPS ────────────────────────────────────────────────────────────────
async function loadPoints() {
  const start = root.querySelector('#mappa-start')?.value;
  const end = root.querySelector('#mappa-end')?.value;
  if (!start || !end || !mapInstance) return;

  countError = null;
  pointCount = null;
  renderCount(t('tab.mappa.loading'));
  // The dates come from an <input type="date">, so the user can type
  // one that precedes the other: the API does not complain, it returns zero points, and
  // the result looks like "no data" instead of "reversed range".
  if (start > end) { countError = t('tab.mappa.range_reversed'); renderCount(); return; }

  const seq = ++mapLoadSeq;
  try {
    const r = await fetch(`/api/v1/location/points?start=${encodeURIComponent(start)}`
      + `&end=${encodeURIComponent(end)}&user_id=${encodeURIComponent(state.user)}`);
    if (!r.ok) {
      let detail = `HTTP ${r.status}`;
      try { detail = (await r.json()).detail || detail; } catch {}
      // no GPS connector at all (mem0-api answers 503 «no dawarich tokens configured»): an empty state, not an error
      if (r.status === 503 && /no dawarich/i.test(detail)) {
        if (seq === mapLoadSeq) countError = t('tab.mappa.no_gps_connector');
        renderCount();
        return;
      }
      throw new Error(detail);
    }
    const data = await r.json();
    if (seq !== mapLoadSeq) return;   // response to an already superseded request

    const points = data.points || [];
    if (heatLayer) heatLayer.setLatLngs(points);

    if (points.length) {
      mapInstance.fitBounds(L.latLngBounds(points), { padding: [30, 30], maxZoom: 14 });
      pointCount = data.count ?? points.length;
    } else if (data.no_source) {
      // A distinction that matters: "this profile has no GPS source" is not
      // "you did not leave the house". The first is configuration, the second is data.
      countError = data.detail || t('tab.mappa.no_source', { user: state.user });
    } else {
      pointCount = 0;
    }
  } catch (e) {
    if (seq === mapLoadSeq) countError = t('tab.mappa.error', { message: e.message });
  }
  renderCount();
}

// ── days with photos ─────────────────────────────────────────────────────
async function loadPhotodays() {
  const box = root.querySelector('#mappa-photodays');
  if (!box) return;
  try {
    const r = await fetch(`/api/v1/location/photodays?user_id=${encodeURIComponent(state.user)}`);
    // the photo index is not reachable or not filled yet (502/503/404 on a new install): an empty state, not an error
    if (!r.ok && [404, 502, 503].includes(r.status)) {
      photodayCount = null;
      box.innerHTML = empty(t('tab.mappa.days_unavailable'));
      return;
    }
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const days = (await r.json()).days || [];
    photodayCount = days.length;
    renderCount();
    if (!days.length) { box.innerHTML = empty(t('tab.mappa.days_empty')); return; }

    // `title` is "Photos <date>" for every day — the date a second time.
    // It does not reach the screen: it would be noise dressed up as information.
    box.innerHTML = days.map(day => `
      <button type="button" class="mappa-day" data-action="mappa-day" data-date="${escHtml(day.date)}"
              aria-pressed="false">
        <span class="tdot" data-tone="aqua" aria-hidden="true"></span>
        <span class="mappa-day-date">${escHtml(d(localDay(day.date), { dateStyle: 'medium' }))}</span>
        <span class="mappa-day-iso">${escHtml(day.date)}</span>
      </button>`).join('');
  } catch (e) {
    photodayCount = null;
    box.innerHTML = empty(t('tab.mappa.error', { message: e.message }));
  }
}

// ── testata ──────────────────────────────────────────────────────────────────
/** Recomposes the count row from the two independent loads. */
function renderCount(override) {
  const el = root?.querySelector('#mappa-count');
  if (!el) return;
  el.classList.toggle('mappa-count--err', !override && !!countError);
  if (override) { el.textContent = override; return; }
  if (countError) { el.textContent = countError; return; }

  // n() and the CLDR plurals, never `toLocaleString('it')` as before: in Italian the
  // `_many` form kicks in on multiples of 10⁶ — «1.000.000 di punti» — and it is not
  // a typo, it is the rule of the language.
  const parts = [];
  if (pointCount !== null)
    parts.push(t('tab.mappa.points', { count: pointCount, n: n(pointCount) }));
  if (photodayCount !== null)
    parts.push(t('tab.mappa.days', { count: photodayCount, n: n(photodayCount) }));
  el.textContent = parts.length ? parts.join(t('tab.mappa.count_sep')) : '';
}

function syncPresets(active) {
  for (const b of root.querySelectorAll('.mappa-preset')) {
    const on = b.dataset.preset === active;
    b.classList.toggle('active', on);
    b.setAttribute('aria-pressed', String(on));
  }
}

function clearDaySelection() {
  for (const b of root.querySelectorAll('.mappa-day')) {
    b.classList.remove('active');
    b.setAttribute('aria-pressed', 'false');
  }
}

// ── event delegation ──────────────────────────────────────────────────────
function handleClick(e) {
  if (e.target.closest('[data-action="mappa-apply"]')) {
    syncPresets(null); clearDaySelection(); loadPoints(); return;
  }

  const preset = e.target.closest('.mappa-preset');
  if (preset) {
    const days = preset.dataset.preset;
    const end = new Date();
    const start = new Date();
    // "All" is not an open interval: the API wants two dates. 2020-01-01 is
    // the same threshold as v1, and precedes any connected source.
    if (days === 'all') start.setTime(new Date('2020-01-01').getTime());
    else start.setDate(end.getDate() - parseInt(days, 10));
    root.querySelector('#mappa-start').value = iso(start);
    root.querySelector('#mappa-end').value = iso(end);
    syncPresets(days);
    clearDaySelection();
    loadPoints();
    return;
  }

  const dayBtn = e.target.closest('.mappa-day');
  if (dayBtn) {
    const date = dayBtn.dataset.date;
    root.querySelector('#mappa-start').value = date;
    root.querySelector('#mappa-end').value = date;
    syncPresets(null);
    clearDaySelection();
    dayBtn.classList.add('active');
    dayBtn.setAttribute('aria-pressed', 'true');
    loadPoints();
  }
}
