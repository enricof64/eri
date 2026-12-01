// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Salute tab — recovery, sleep and strain scores read from Open-Wearables
 * (fed by Whoop) at the moment the section is opened.
 *
 * Endpoint: GET /api/v1/health/wearables?user_id=&limit=
 *
 * It was a declared placeholder, like Finanza. The same underlying choice applies:
 * live passthrough and not a RAG read, because the indexed daily document
 * answers «how did I sleep in July», not «how am I doing right now».
 *
 * ── 1. FRESHNESS, CATEGORY BY CATEGORY ──────────────────────────────────────
 * Here the pitfall is different from finance's, and worse. The three categories
 * do NOT have the same age. An example (invented values):
 *
 *     recovery  60      2026-01-15 08:00   ← from this morning
 *     sleep     80      2026-01-15 08:00   ← from this morning
 *     strain     8.0    2026-01-10 10:00   ← from FIVE DAYS AGO
 *
 * Three numbers side by side, without dates, read as a single snapshot of today —
 * and whoever looks concludes «today I moved very little» by
 * reading a strain from five days before. None of these three figures is
 * wrong; what would be wrong is the interface that puts them on the same footing.
 *
 * So: each category carries ITS own age next to the score — a pill
 * «oggi» / «N gg fa», amber beyond the threshold, with the explicit sentence as its accessible
 * name — and the old card recedes (opacity 0.72). No global
 * warning at the top (redesign 2026-10, DESIGN.md §4): the age sits on the card
 * it concerns, where the comparison between categories happens.
 *
 * ── 2. THE SCORE ALONE SAYS NOTHING ─────────────────────────────────────────
 * «60» means nothing. What means something are the components
 * (HRV, resting heart rate, SpO2…) and the comparison with the previous day, in which
 * the same score could have been very different. So each card shows three things besides the number:
 * the components, the trend (a few weeks of time series) and the
 * delta from the previous reading.
 *
 * ── 3. THE COMPONENTS CANNOT BE HARDWIRED ───────────────────────────────────
 * They change by category, and — measured — they also change WITHIN the same
 * category depending on the provider:
 *
 *     recovery (whoop)     hrv_rmssd_milli · spo2_percentage ·
 *                          skin_temp_celsius · resting_heart_rate
 *     sleep    (internal)  stages · duration · consistency · interruptions
 *     sleep    (whoop)     respiratory_rate · sleep_efficiency_percentage ·
 *                          sleep_consistency_percentage
 *     strain   (whoop)     kilojoule · max_heart_rate · average_heart_rate ·
 *                          percent_recorded
 *
 * A fixed list would have silently dropped the components of the day when
 * sleep comes from `internal` instead of `whoop`. We iterate over what arrives: the
 * label is looked up in the catalog and, if missing, the cleaned-up key is shown — an unknown
 * component stays readable instead of disappearing.
 *
 * ── 4. NO CHART LIBRARIES ───────────────────────────────────────────────────
 * The trend is an inline SVG `<polyline>`, drawn below. nginx.conf's CSP
 * blocks external hosts and the project doesn't have (or want) a
 * chart library: see vendor/README.md. The stroke color is
 * `currentColor`, so the line follows the theme tokens instead of hardwiring a
 * hex that ui-lint would count — and that would stay dark on the light theme.
 */
import { api } from '../api.js';
import { escHtml, spinner, agoText } from '../ui.js';
import { showTab, state } from '../app.js';
import { t, n, d } from '../i18n.js';

let root;
// See the twin note in finanza.js: it protects against a profile change with a fetch
// in flight.
let seq = 0;

/* Beyond how many hours a reading stops describing «now».
 *
 * 36 and not 24: recovery and sleep arrive once a day, in the morning, and at
 * dinner time they are already twelve hours old with nothing being wrong.
 * At a flat 24 hours every card would be marked «old» every evening, and a
 * warning that shows up every day stops being read — it is the same dynamic
 * for which the plan calls always-red checks «blindness». At 36 hours the warning
 * really means «you missed a sync». */
const SOGLIA_ORE = 36;

export async function init(el) {
  root = el;
  el.innerHTML = `<section class="sal" aria-label="${escHtml(t('tab.salute.region'))}">
      <div class="sal-body" id="sal-body">${spinner()}</div>
    </section>`;
  el.addEventListener('click', e => {
    if (e.target.closest('[data-action="goto-settings"]')) showTab('sistema');
    if (e.target.closest('[data-action="sal-retry"]')) load();
  });
  await load();
}

export async function refresh() { if (root) await load(); }

// ── caricamento e i quattro stati ────────────────────────────────────────────
/* Identical to those of finanza.js, and for the same reason: 404 means «not
 * connected» — the invitation to configure, not a failure — and 502 means that
 * Open-Wearables isn't responding, with the server's reason shown in full.
 *
 * `limit=40` and not the default 30: it is needed to cover the three categories
 * together with a margin. The limit is on the TOTAL number of scores returned, not per
 * category, so 40 scores split as 11 + 20 + 9 on the real data —
 * enough for a trend in each of the three. */
async function load() {
  const mio = ++seq;
  const box = root.querySelector('#sal-body');
  box.innerHTML = spinner();
  try {
    const dati = await api('/v1/health/wearables?user_id='
      + encodeURIComponent(state.user) + '&limit=40');
    if (mio !== seq) return;
    render(dati);
  } catch (e) {
    if (mio !== seq) return;
    box.innerHTML = e.status === 404 ? notLinked() : errorBox(e.message);
  }
}

function notLinked() {
  return `<div class="not-linked">
      <span class="not-linked-glyph" aria-hidden="true">♡</span>
      <h2>${escHtml(t('tab.salute.not_linked_title'))}</h2>
      <p>${escHtml(t('tab.salute.not_linked_body'))}</p>
      <button type="button" data-action="goto-settings">${escHtml(t('common.open_settings'))}</button>
    </div>`;
}

function errorBox(msg) {
  return `<div class="sal-err" role="alert">
      <h2>${escHtml(t('tab.salute.error_title'))}</h2>
      <p class="sal-err-why">${escHtml(t('tab.salute.error_reason', { message: msg }))}</p>
      <p>${escHtml(t('tab.salute.error_help'))}</p>
      <button type="button" class="btn btn-sm" data-action="sal-retry">${escHtml(t('tab.salute.retry'))}</button>
    </div>`;
}

// ── age of a reading ─────────────────────────────────────────────────────────
/** Hours elapsed since an ISO instant. `Infinity` if the instant isn't readable,
 *  so a malformed timestamp falls on the cautious side — «old» — instead
 *  of being presented as brand new. */
function oreDa(iso) {
  const ms = Date.now() - new Date(iso).getTime();
  return Number.isFinite(ms) ? ms / 3600000 : Infinity;
}

// ── componenti: etichette e unità ────────────────────────────────────────────
/* The units live here, in JS, and NOT in the translation catalogs. It is the same
 * choice that ui.js justifies for Intl.RelativeTimeFormat: «ms», «°C», «bpm», «kJ»
 * and «%» are SI or standard symbols, identical in all the languages that
 * this dashboard can speak. Putting them in en.json/it.json would mean
 * maintaining identical copies by hand and getting one wrong at the third language. The
 * decimal separator, which on the other hand IS localized, comes from n().
 *
 * Recognition is by key SUFFIX, not by closed list: a new
 * component ending in `_percentage` gets the percent sign
 * without anyone touching this file, which is exactly what is needed given
 * that the components change from one provider to another.
 *
 * Beware the trap of the two «percents», which are two different conventions
 * in the same response:
 *     spo2_percentage   = 98.72727    → already a percentage
 *     percent_recorded  =  0.9793487  → is a fraction, must be multiplied by 100
 * The distinction is made on the POSITION of the word in the key (`percent_`
 * prefix versus `_percentage` suffix), not on the magnitude of the value:
 * deducing it from the value («if it's ≤ 1 then it's a fraction») would work until
 * someone records an SpO2 of 0.9%, and then it would show 90%. */
const UNITA = [
  { test: k => /^percent_/.test(k),   scala: 100, dec: 1, sim: '%' },
  { test: k => /_percentage$/.test(k), scala: 1,  dec: 1, sim: '%' },
  { test: k => /_milli$/.test(k),      scala: 1,  dec: 1, sim: ' ms' },
  { test: k => /_celsius$/.test(k),    scala: 1,  dec: 1, sim: ' °C' },
  { test: k => /heart_rate$/.test(k),  scala: 1,  dec: 0, sim: ' bpm' },
  { test: k => /^kilojoule$/.test(k),  scala: 1,  dec: 0, sim: ' kJ' },
];

function fmtComponente(chiave, valore) {
  if (typeof valore !== 'number' || !Number.isFinite(valore))
    return valore === null || valore === undefined ? '—' : String(valore);
  const u = UNITA.find(x => x.test(chiave));
  const dec = u ? u.dec : 1;
  const num = n(valore * (u ? u.scala : 1), { maximumFractionDigits: dec });
  return u ? num + u.sim : num;
}

/** Label of a component: from the catalog if present, otherwise the cleaned-up
 *  key («hrv rmssd milli»). Ugly, but readable and honest — better than a
 *  row that disappears because nobody anticipated it. */
const etichettaComp = k => t(`tab.salute.comp.${k}`, null, String(k).replace(/_/g, ' '));

// ── andamento: sparkline SVG in linea ────────────────────────────────────────
/**
 * `punti` in CHRONOLOGICAL order (oldest on the left). The route gives them
 * the other way around — sorted by `quando` descending — so the caller reverses.
 *
 * Min-max normalization on the series itself and not on an absolute scale: the
 * three categories have different scales (recovery and sleep go from 0 to 100, Whoop's
 * strain from 0 to 21) and the route doesn't declare them. Inventing a maximum
 * to draw a «55 out of 100» bar would mean hardwiring here a vendor
 * rule that changes tomorrow; the relative trend, with min and max
 * written next to it, tells the truth without needing to know it.
 */
function sparkline(punti, etichetta) {
  if (punti.length < 2) return '';
  const W = 120, H = 30, P = 3;
  const vals = punti.map(p => Number(p.valore) || 0);
  const min = Math.min(...vals), max = Math.max(...vals);
  const span = max - min;
  let d1 = '';
  punti.forEach((p, i) => {
    const x = P + i * (W - 2 * P) / (punti.length - 1);
    // Flat series (min === max): the line sits at mid height instead of dividing
    // by zero. A division by zero here would give NaN inside the `points` attribute,
    // and the SVG would vanish without a console error.
    const y = span === 0 ? H / 2
      : (H - P) - ((Number(p.valore) || 0) - min) / span * (H - 2 * P);
    d1 += (i ? ' ' : '') + String(x.toFixed(1)) + ',' + String(y.toFixed(1));
  });
  const ultimo = punti[punti.length - 1];
  const cx = W - P;
  const cy = span === 0 ? H / 2
    : (H - P) - ((Number(ultimo.valore) || 0) - min) / span * (H - 2 * P);
  // `role="img"` with aria-label: for a screen reader the polyline isn't
  // readable, and the alternative text says what the line shows — how many
  // points, from which minimum to which maximum.
  return '<svg class="sal-spark" viewBox="0 0 120 30" role="img" aria-label="'
    + escHtml(etichetta) + '">'
    + '<polyline points="' + d1 + '" fill="none" stroke="currentColor" stroke-width="1.5"'
    + ' stroke-linejoin="round" stroke-linecap="round"/>'
    + '<circle cx="' + String(cx.toFixed(1)) + '" cy="' + String(cy.toFixed(1))
    + '" r="2.2" fill="currentColor"/>'
    + '</svg>';
}

// ── resa ─────────────────────────────────────────────────────────────────────
function render(dati) {
  const box = root.querySelector('#sal-body');
  const cats = Array.isArray(dati.categorie) ? dati.categorie : [];
  const serie = dati.serie || {};
  const ultimi = dati.ultimi || {};

  // Connected but with no readings: neither a failure nor «not connected». It happens with a
  // flat band or right after configuring the connector.
  if (!cats.length) {
    box.innerHTML = `<div class="sal-empty">
        <h2>${escHtml(t('tab.salute.empty_title'))}</h2>
        <p>${escHtml(t('tab.salute.empty_body'))}</p>
      </div>`;
    return;
  }

  // No global stale banner (DESIGN.md §4): each card says its own age with a
  // pill, and a stale card sits back (0.72 opacity). Comparing a fresh score
  // with a five-day-old one is still visibly wrong — on the card itself.
  let corpo = '';
  for (const c of cats) corpo += categoriaHtml(c, ultimi[c], serie[c] || []);
  box.innerHTML = corpo;
}

/** Calendar days between an instant and today (local): 0 = today. */
function giorniDa(iso) {
  const x = new Date(iso);
  if (!Number.isFinite(x.getTime())) return Infinity;
  const a = new Date(x.getFullYear(), x.getMonth(), x.getDate());
  const now = new Date();
  const b = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  return Math.max(0, Math.round((b - a) / 86400000));
}

/** The age pill: «oggi» / «N gg fa», amber when stale. The full sentence is
 *  its accessible name when stale: the tint is only how one finds it. */
function etaPill(ultimo, vecchia) {
  const gg = giorniDa(ultimo.quando);
  const testo = gg === 0 ? t('tab.salute.age_today')
    : Number.isFinite(gg) ? t('tab.salute.age_days', { count: gg }) : '—';
  const label = vecchia ? t('tab.salute.stale', { ago: agoText(ultimo.quando) }) : testo;
  return '<span class="sbadge sal-age" data-tone="' + escHtml(vecchia ? 'amber' : 'ink') + '"'
    + ' role="img" aria-label="' + escHtml(label) + '">' + escHtml(testo) + '</span>';
}

function categoriaHtml(cat, ultimo, serieCat) {
  const nome = t(`tab.salute.cat.${cat}`, null, cat);

  // Category listed but without a latest reading: we show it anyway, with
  // its explanation line. Hiding it would give a screen that changes its
  // number of cards from one day to the next without saying why.
  if (!ultimo) {
    return '<article class="sal-card">'
      + '<header class="sal-head"><h2 class="sal-cat">' + escHtml(nome) + '</h2></header>'
      + '<p class="sal-none">' + escHtml(t('tab.salute.no_reading')) + '</p>'
      + '</article>';
  }

  const ore = oreDa(ultimo.quando);
  const vecchia = ore > SOGLIA_ORE;
  const quando = ultimo.quando
    ? t('tab.salute.measured_at', {
        when: d(ultimo.quando, { dateStyle: 'medium', timeStyle: 'short' }),
        ago: agoText(ultimo.quando) })
    : t('tab.salute.measured_unknown');

  return '<article class="sal-card' + (vecchia ? ' is-stale' : '') + '">'
    + '<header class="sal-head">'
    +   '<h2 class="sal-cat">' + escHtml(nome) + '</h2>'
    +   etaPill(ultimo, vecchia)
    + '</header>'
    + '<div class="sal-main">' + punteggioHtml(ultimo, serieCat)
    +   andamentoHtml(nome, serieCat) + '</div>'
    + componentiHtml(ultimo)
    + provenienzaHtml(ultimo, quando)
    + '</article>';
}

/** The number, with the delta from the previous reading. */
function punteggioHtml(ultimo, serieCat) {
  const v = Number(ultimo.valore);
  const testo = Number.isFinite(v) ? n(v, { maximumFractionDigits: 1 }) : '—';

  // The delta is NEUTRAL, with no green and no red, and the choice is deliberate:
  // for recovery and sleep «higher» is better, for strain it is neither
  // better nor worse — it depends on what you were training for. Coloring the arrow
  // would mean hardwiring here a clinical judgment that the data doesn't contain.
  let delta = '';
  const prec = serieCat.length > 1 ? Number(serieCat[1].valore) : NaN;
  if (Number.isFinite(v) && Number.isFinite(prec) && v !== prec) {
    const diff = v - prec;
    delta = '<span class="sal-delta" data-dir="' + escHtml(diff > 0 ? 'up' : 'down') + '">'
      + escHtml((diff > 0 ? '▲ ' : '▼ ') + n(Math.abs(diff), { maximumFractionDigits: 1 }))
      + '<span class="sal-delta-l">' + escHtml(t('tab.salute.vs_previous')) + '</span>'
      + '</span>';
  }
  return '<div class="sal-score"><span class="sal-v">' + escHtml(testo) + '</span>'
    + delta + '</div>';
}

/** The polyline plus its textual legend. */
function andamentoHtml(nome, serieCat) {
  if (serieCat.length < 2)
    return '<div class="sal-trend"><span class="sal-range">'
      + escHtml(t('tab.salute.no_trend')) + '</span></div>';

  // The route sorts by `quando` DESCENDING (most recent first): the
  // copy is reversed because a chart running from right to left reads
  // the opposite of what anyone expects.
  const crono = serieCat.slice().reverse();
  const vals = crono.map(p => Number(p.valore) || 0);
  const min = Math.min(...vals), max = Math.max(...vals);
  const dal = crono[0].quando;
  const legenda = t('tab.salute.range', {
    min: n(min, { maximumFractionDigits: 1 }),
    max: n(max, { maximumFractionDigits: 1 }),
    count: crono.length,
    since: d(dal, { dateStyle: 'medium' }),
  });
  return '<div class="sal-trend">'
    + sparkline(crono, legenda)
    + '<span class="sal-range">' + escHtml(legenda) + '</span>'
    + '</div>';
}

/** The components, in the order in which the provider sends them. */
function componentiHtml(ultimo) {
  const comp = ultimo.componenti || {};
  const chiavi = Object.keys(comp);
  if (!chiavi.length)
    return '<p class="sal-none">' + escHtml(t('tab.salute.no_components')) + '</p>';
  // Three metric rows (DESIGN.md §4); the others — the provider decides how
  // many — stay one click away instead of disappearing.
  const riga = k => '<li class="sal-comp">'
    + '<span class="sal-comp-l">' + escHtml(etichettaComp(k)) + '</span>'
    + '<span class="sal-comp-v">' + escHtml(fmtComponente(k, comp[k])) + '</span>'
    + '</li>';
  const prime = chiavi.slice(0, 3).map(riga).join('');
  const altre = chiavi.slice(3);
  const piu = altre.length
    ? '<details class="sal-more"><summary>' + escHtml(t('tab.salute.more_components', { count: altre.length }))
      + '</summary><ul class="sal-comps">' + altre.map(riga).join('') + '</ul></details>'
    : '';
  return '<ul class="sal-comps">' + prime + '</ul>' + piu;
}

/** Who measured. It is not a detail: the same category changes components
 *  depending on the provider, so knowing where the number comes from explains why
 *  yesterday there were four different rows. */
function provenienzaHtml(ultimo, quando) {
  const parti = [];
  if (ultimo.provider) parti.push(t('tab.salute.provider', { provider: ultimo.provider }));
  parti.push(quando);
  return '<p class="sal-prov">' + escHtml(parti.join(' · ')) + '</p>';
}
