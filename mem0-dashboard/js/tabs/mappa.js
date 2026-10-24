/**
 * Tab Mappa — heatmap dei punti GPS (Dawarich) + giorni con foto (Immich).
 * Endpoint: GET /api/v1/location/points?start=&end=&user_id=
 *           GET /api/v1/location/photodays?user_id=
 *
 * Restyling + i18n nello stesso passaggio (UI refactor plan §3.3).
 *
 * Leaflet arriva da vendor/, non da unpkg come faceva la v1: la CDN rendeva
 * l'offline-first una finzione e diceva a un terzo quando qualcuno apre questo
 * cervello. Vedi vendor/README.md.
 *
 * DUE PEZZI DELLA SPECIFICA NON ESISTONO NEI DATI, e non sono stati inventati.
 * README §Mappa chiede un conteggio «1.842 foto geolocalizzate · 96 luoghi» e un
 * pannello «LUOGHI PIÙ FREQUENTI» con nome del luogo e barra proporzionale.
 * Misurato sulle risposte vere, non sulla documentazione:
 *   /v1/location/points    → { points: [[lat,lng], …], count, start, end }
 *                            e, quando il profilo non ha sorgente, { no_source }.
 *                            Coordinate grezze: nessun toponimo, nessuna
 *                            frequenza, nessun raggruppamento per luogo.
 *   /v1/location/photodays → { days: [{ date, title }] } dove `title` è
 *                            "Photos <data>", cioè la data un'altra volta:
 *                            niente coordinate e niente conteggio per giorno.
 * Un nome di luogo si otterrebbe solo con un reverse-geocoder, cioè spedendo a
 * un terzo esattamente le coordinate che il §1.6 del piano ha appena smesso di
 * spedire. Quindi: il conteggio dice quello che sappiamo davvero (punti GPS e
 * giorni con foto) e il pannello di destra elenca i giorni con foto — dato vero,
 * già presente prima, e utile perché filtra l'intervallo. Una barra
 * proporzionale non c'è perché non esiste la grandezza da misurare.
 */
import { escHtml, spinner, empty, icon } from '../ui.js';
import { state } from '../app.js';
import { t, n, d } from '../i18n.js';

let root;
let mapInstance = null;
let heatLayer = null;
let mapLoadSeq = 0;
// Il conteggio in testata unisce due chiamate che tornano in momenti diversi:
// tenerle qui e ricomporre la riga a ogni arrivo evita che la seconda risposta
// cancelli il numero della prima.
let pointCount = null;
let photodayCount = null;
let countError = null;

const iso = dt => dt.toISOString().slice(0, 10);

/**
 * "2026-07-29" → Date a mezzanotte LOCALE.
 *
 * `new Date('2026-07-29')` è mezzanotte UTC per specifica ECMAScript: a ovest di
 * Greenwich la stessa stringa si formatta come il giorno prima, ed è il tipo di
 * difetto che non si vede da un fuso a est di Greenwich (sempre in avanti) e si vede
 * subito dal primo utente in America.
 */
function localDay(isoDate) {
  const [y, m, dd] = String(isoDate).split('-').map(Number);
  return (y && m && dd) ? new Date(y, m - 1, dd) : isoDate;
}

// ── caricatore pigro di Leaflet ──────────────────────────────────────────────
async function loadLeaflet() {
  if (window.L) return;
  await new Promise((resolve, reject) => {
    if (!document.querySelector('link[href*="leaflet"]')) {
      const css = document.createElement('link');
      css.rel = 'stylesheet';
      // Percorso relativo alla radice del sito, non al modulo: nginx serve
      // vendor/ come qualunque altro asset statico, e leaflet.css cerca i suoi
      // PNG in ./images/ relativo a sé stesso — che è il motivo per cui
      // vendor/leaflet/images/ esiste e non va potata.
      css.href = 'vendor/leaflet/leaflet.css';
      document.head.appendChild(css);
    }
    const s = document.createElement('script');
    s.src = 'vendor/leaflet/leaflet.js';
    s.onload = () => {
      const h = document.createElement('script');
      h.src = 'vendor/leaflet-heat/leaflet-heat.js';
      h.onload = resolve;
      h.onerror = resolve;   // senza plugin restano i controlli, non la heatmap
      document.head.appendChild(h);
    };
    s.onerror = reject;
    document.head.appendChild(s);
  });
}

// ── ingresso del modulo ──────────────────────────────────────────────────────
export async function init(el) {
  root = el;
  // La v1 ricreava la mappa a ogni apertura della scheda e la cosa va tenuta:
  // Leaflet misura il contenitore al momento della creazione, e un'istanza
  // sopravvissuta a un `display:none` riapre con dimensioni zero.
  if (mapInstance) {
    try { mapInstance.remove(); } catch {}
    mapInstance = null;
    heatLayer = null;
  }
  pointCount = photodayCount = countError = null;

  const today = new Date();
  const start30 = new Date(); start30.setDate(today.getDate() - 30);

  // Nessun <h1>: titolo e sottotitolo della sezione li mette la topbar dello
  // shell (topbar.mappa.*), come nelle altre sezioni già rifatte.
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
  // `change` e non `input`: un campo data emette `input` a ogni cifra digitata,
  // e ognuna sarebbe una chiamata all'API con una data mezza scritta.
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

  mapInstance = L.map(mapEl).setView([48.87, 2.33], 11);

  // Lo sfondo raster è OPT-IN, e il default vuoto è la scelta, non una
  // dimenticanza. Un tile server riceve a ogni pan e zoom la bounding box di
  // ciò che si sta guardando: su questa mappa sono i luoghi realmente
  // frequentati, ricostruibili in poche sessioni. Cablato su
  // tile.openstreetmap.org, come era fino al 29/07, significava spedirli a un
  // terzo per il solo fatto di aprire la scheda — su un prodotto il cui banner
  // dice che nessun dato lascia il server.
  //
  // Senza tile la mappa non è vuota: heatmap e marcatori sono disegnati dal
  // nostro GeoJSON e restano tutti. Si perdono le strade sotto, cioè il
  // contesto, non i dati. Chi lo vuole indietro punta MAP_TILE_URL a un
  // tileserver locale, o accetta esplicitamente quello pubblico.
  const tileUrl = window.SB_CONFIG?.mapTileUrl || '';
  if (tileUrl) {
    L.tileLayer(tileUrl, {
      maxZoom: 19,
      attribution: window.SB_CONFIG?.mapTileAttribution || ''
    }).addTo(mapInstance);
    // La griglia della specifica è il *sostituto* dello sfondo stradale: sotto
    // i tile mezzi caricati si vedrebbe a scacchi, quindi sparisce.
    mapEl.classList.add('mappa-canvas--tiles');
  } else if (note) {
    // Un rettangolo a griglia senza strade è indistinguibile da un caricamento
    // fallito, ed è il modo più rapido per far archiviare come guasto una scelta
    // deliberata. La didascalia dice che è deliberata, e cosa si sta vedendo.
    note.hidden = false;
    note.textContent = t('tab.mappa.no_tiles');
  }

  if (window.L.heatLayer) {
    heatLayer = L.heatLayer([], {
      radius: 12,
      blur: 18,
      // `maxZoom` di leaflet-heat NON è il massimo zoom della mappa: è lo zoom
      // al quale un punto raggiunge intensità piena. Il plugin moltiplica ogni
      // punto per 1/2^(maxZoom − zoomCorrente) (cfr. `_redraw` in
      // vendor/leaflet-heat/leaflet-heat.js). Cablato a 17, come era fino al
      // 2026-08-01, su una vista a zoom 6 — quello che fitBounds sceglie per un
      // mese di punti sparsi fra il Gers e Parigi — ogni punto vale 1/2048.
      // Con ~12 punti al giorno le celle non si sommano mai abbastanza per
      // risalire, quindi simpleheat disegnava tutto al suo minimo (5% di
      // opacità) su fondo `--bg-2` scuro: la traccia c'era, era invisibile, e
      // sulla scheda restavano solo i giorni con foto nel pannello.
      // Tenendolo allineato allo zoom corrente (vedi syncHeatIntensity)
      // l'intensità non dipende più dal livello di zoom.
      maxZoom: mapInstance.getZoom(),
      // Con l'intensità sganciata dallo zoom serve una scala esplicita, altrimenti
      // il massimo di default (1) satura ogni cella e la heatmap diventa una
      // macchia rossa uniforme. 3 punti nella stessa cella = rosso pieno.
      max: 3,
      // Un punto isolato vale 1/3 della scala: senza un minimo esplicito
      // finirebbe nella parte trasparente del gradiente, cioè di nuovo
      // invisibile. Con dati radi «sono passato di qui» conta più della
      // sfumatura.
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
 * Riallinea `maxZoom` della heatmap allo zoom corrente della mappa.
 *
 * `setOptions` rifà da sé il redraw, e non cambia zoom: nessun rischio di
 * rientrare in `zoomend` all'infinito.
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
  // Le date arrivano da un <input type="date">, quindi l'utente può digitarne
  // una che precede l'altra: l'API non se ne lamenta, restituisce zero punti, e
  // il risultato sembra "nessun dato" invece di "intervallo rovesciato".
  if (start > end) { countError = t('tab.mappa.range_reversed'); renderCount(); return; }

  const seq = ++mapLoadSeq;
  try {
    const r = await fetch(`/api/v1/location/points?start=${encodeURIComponent(start)}`
      + `&end=${encodeURIComponent(end)}&user_id=${encodeURIComponent(state.user)}`);
    if (!r.ok) {
      let detail = `HTTP ${r.status}`;
      try { detail = (await r.json()).detail || detail; } catch {}
      throw new Error(detail);
    }
    const data = await r.json();
    if (seq !== mapLoadSeq) return;   // risposta di una richiesta già superata

    const points = data.points || [];
    if (heatLayer) heatLayer.setLatLngs(points);

    if (points.length) {
      mapInstance.fitBounds(L.latLngBounds(points), { padding: [30, 30], maxZoom: 14 });
      pointCount = data.count ?? points.length;
    } else if (data.no_source) {
      // Distinzione che conta: "questo profilo non ha una sorgente GPS" non è
      // "non sei uscito di casa". Il primo è configurazione, il secondo è dato.
      countError = data.detail || t('tab.mappa.no_source', { user: state.user });
    } else {
      pointCount = 0;
    }
  } catch (e) {
    if (seq === mapLoadSeq) countError = t('tab.mappa.error', { message: e.message });
  }
  renderCount();
}

// ── giorni con foto ──────────────────────────────────────────────────────────
async function loadPhotodays() {
  const box = root.querySelector('#mappa-photodays');
  if (!box) return;
  try {
    const r = await fetch(`/api/v1/location/photodays?user_id=${encodeURIComponent(state.user)}`);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const days = (await r.json()).days || [];
    photodayCount = days.length;
    renderCount();
    if (!days.length) { box.innerHTML = empty(t('tab.mappa.days_empty')); return; }

    // `title` vale "Photos <data>" per ogni giorno — la data una seconda volta.
    // Non finisce a schermo: sarebbe rumore travestito da informazione.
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
/** Ricompone la riga di conteggio dai due caricamenti indipendenti. */
function renderCount(override) {
  const el = root?.querySelector('#mappa-count');
  if (!el) return;
  el.classList.toggle('mappa-count--err', !override && !!countError);
  if (override) { el.textContent = override; return; }
  if (countError) { el.textContent = countError; return; }

  // n() e i plurali CLDR, mai `toLocaleString('it')` come prima: in italiano la
  // forma `_many` scatta sui multipli di 10⁶ — «1.000.000 di punti» — e non è
  // un refuso, è la regola della lingua.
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

// ── delega degli eventi ──────────────────────────────────────────────────────
function handleClick(e) {
  if (e.target.closest('[data-action="mappa-apply"]')) {
    syncPresets(null); clearDaySelection(); loadPoints(); return;
  }

  const preset = e.target.closest('.mappa-preset');
  if (preset) {
    const days = preset.dataset.preset;
    const end = new Date();
    const start = new Date();
    // "Tutto" non è un intervallo aperto: l'API vuole due date. Il 2020-01-01 è
    // la stessa soglia della v1, e precede qualunque sorgente collegata.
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
