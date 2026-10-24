/**
 * Scheda Salute — punteggi di recupero, sonno e sforzo letti da Open-Wearables
 * (alimentato da Whoop) nel momento in cui si apre la sezione.
 *
 * Endpoint: GET /api/v1/health/wearables?user_id=&limit=
 *
 * Era un segnaposto dichiarato, come Finanza. Vale la stessa scelta di fondo:
 * passante dal vivo e non lettura del RAG, perché il documento giornaliero
 * indicizzato risponde a «come ho dormito a luglio», non a «come sto adesso».
 *
 * ── 1. LA FRESCHEZZA, CATEGORIA PER CATEGORIA ───────────────────────────────
 * Qui l'insidia è diversa da quella della finanza, e peggiore. Le tre categorie
 * NON hanno la stessa età. Un esempio (valori inventati):
 *
 *     recovery  60      2026-01-15 08:00   ← di stamattina
 *     sleep     80      2026-01-15 08:00   ← di stamattina
 *     strain     8,0    2026-01-10 10:00   ← di CINQUE GIORNI FA
 *
 * Tre numeri uno accanto all'altro, senza date, si leggono come un'unica
 * fotografia dell'oggi — e chi guarda conclude «oggi mi sono mosso pochissimo»
 * leggendo uno sforzo di cinque giorni prima. Nessuna di queste tre cifre è
 * sbagliata; sbagliata sarebbe l'interfaccia che le mette sullo stesso piano.
 *
 * Quindi: ogni categoria porta la SUA età accanto al punteggio — una pill
 * «oggi» / «N gg fa», ambra oltre la soglia, con la frase esplicita come nome
 * accessibile — e la card vecchia arretra (opacità 0,72). Niente avviso
 * globale in testa (redesign 2026-10, DESIGN.md §4): l'età sta sulla card
 * che la riguarda, dove il confronto fra categorie si fa.
 *
 * ── 2. IL PUNTEGGIO DA SOLO NON DICE NIENTE ─────────────────────────────────
 * «60» non significa nulla. Ciò che significa qualcosa sono le componenti
 * (HRV, frequenza a riposo, SpO2…) e il confronto con il giorno prima, in cui
 * lo stesso punteggio poteva essere molto diverso. Quindi ogni scheda mostra tre cose oltre al numero:
 * le componenti, l'andamento (alcune settimane di serie storica) e lo
 * scarto rispetto alla rilevazione precedente.
 *
 * ── 3. LE COMPONENTI NON SI POSSONO CABLARE ─────────────────────────────────
 * Cambiano per categoria, e — misurato — cambiano anche DENTRO la stessa
 * categoria a seconda del provider:
 *
 *     recovery (whoop)     hrv_rmssd_milli · spo2_percentage ·
 *                          skin_temp_celsius · resting_heart_rate
 *     sleep    (internal)  stages · duration · consistency · interruptions
 *     sleep    (whoop)     respiratory_rate · sleep_efficiency_percentage ·
 *                          sleep_consistency_percentage
 *     strain   (whoop)     kilojoule · max_heart_rate · average_heart_rate ·
 *                          percent_recorded
 *
 * Un elenco fisso avrebbe fatto sparire in silenzio le componenti del giorno in
 * cui il sonno arriva da `internal` invece che da `whoop`. Si scorre quello che
 * arriva: l'etichetta si cerca nel catalogo e, se non c'è, si mostra la chiave
 * ripulita — una componente sconosciuta resta leggibile invece di scomparire.
 *
 * ── 4. NIENTE LIBRERIE DI GRAFICI ───────────────────────────────────────────
 * L'andamento è un `<polyline>` SVG in linea, disegnato qui sotto. La CSP di
 * nginx.conf blocca gli host esterni e il progetto non ha (né vuole) una
 * libreria di grafici: vedi vendor/README.md. Il colore del tratto è
 * `currentColor`, così la linea segue i token del tema invece di cablare un
 * esadecimale che ui-lint conterebbe — e che resterebbe scuro sul tema chiaro.
 */
import { api } from '../api.js';
import { escHtml, spinner, agoText } from '../ui.js';
import { showTab, state } from '../app.js';
import { t, n, d } from '../i18n.js';

let root;
// Vedi la nota gemella in finanza.js: protegge dal cambio di profilo a fetch
// in volo.
let seq = 0;

/* Oltre quante ore una rilevazione smette di descrivere «adesso».
 *
 * 36 e non 24: recovery e sleep arrivano una volta al giorno, la mattina, e a
 * ora di cena sono già vecchi di dodici ore senza che ci sia nulla di storto.
 * A 24 ore secche ogni scheda sarebbe marcata «vecchia» tutte le sere, e un
 * avviso che compare ogni giorno smette di essere letto — è la stessa dinamica
 * per cui il piano chiama «cecità» i controlli sempre rossi. A 36 ore l'avviso
 * significa davvero «hai saltato una sincronizzazione». */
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
/* Identici a quelli di finanza.js, e per la stessa ragione: 404 significa «non
 * collegato» — l'invito a configurare, non un guasto — e 502 significa che
 * Open-Wearables non risponde, col motivo del server mostrato per intero.
 *
 * `limit=40` e non il default 30: serve a coprire con margine le tre categorie
 * insieme. Il limite è sul numero TOTALE di punteggi restituiti, non per
 * categoria, quindi 40 punteggi si sono divisi in 11 + 20 + 9 sui dati veri —
 * abbastanza per un andamento in ognuna delle tre. */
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

// ── età di una rilevazione ───────────────────────────────────────────────────
/** Ore trascorse da un istante ISO. `Infinity` se l'istante non è leggibile,
 *  così un timestamp malformato cade dalla parte prudente — «vecchio» — invece
 *  di essere presentato come freschissimo. */
function oreDa(iso) {
  const ms = Date.now() - new Date(iso).getTime();
  return Number.isFinite(ms) ? ms / 3600000 : Infinity;
}

// ── componenti: etichette e unità ────────────────────────────────────────────
/* Le unità stanno qui, in JS, e NON nei cataloghi di traduzione. È la stessa
 * scelta che ui.js motiva per Intl.RelativeTimeFormat: «ms», «°C», «bpm», «kJ»
 * e «%» sono simboli SI o simboli standard, identici in tutte le lingue che
 * questa dashboard può parlare. Metterli in en.json/it.json vorrebbe dire
 * mantenere a mano copie identiche e sbagliarne una alla terza lingua. Il
 * separatore decimale, che invece È localizzato, arriva da n().
 *
 * Il riconoscimento è per SUFFISSO della chiave, non per elenco chiuso: una
 * componente nuova che finisca in `_percentage` prende il segno di percentuale
 * senza che nessuno tocchi questo file, ed è esattamente ciò che serve visto
 * che le componenti cambiano da un provider all'altro.
 *
 * Attenzione alla trappola dei due «percento», che sono due convenzioni diverse
 * nella stessa risposta:
 *     spo2_percentage   = 98.72727    → è già in percento
 *     percent_recorded  =  0.9793487  → è una frazione, va moltiplicata per 100
 * La distinzione si fa sulla POSIZIONE della parola nella chiave (prefisso
 * `percent_` contro suffisso `_percentage`), non sulla grandezza del valore:
 * dedurla dal valore («se è ≤ 1 allora è una frazione») funzionerebbe finché
 * qualcuno non registra una SpO2 dello 0,9%, e allora mostrerebbe 90%. */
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

/** Etichetta di una componente: dal catalogo se c'è, altrimenti la chiave
 *  ripulita («hrv rmssd milli»). Brutta, ma leggibile e onesta — meglio di una
 *  riga che sparisce perché nessuno l'aveva prevista. */
const etichettaComp = k => t(`tab.salute.comp.${k}`, null, String(k).replace(/_/g, ' '));

// ── andamento: sparkline SVG in linea ────────────────────────────────────────
/**
 * `punti` in ordine CRONOLOGICO (il vecchio a sinistra). La rotta li dà al
 * contrario — ordinati per `quando` decrescente — quindi chi chiama inverte.
 *
 * Normalizzazione min-max sulla serie stessa e non su una scala assoluta: le
 * tre categorie hanno scale diverse (recovery e sleep vanno da 0 a 100, lo
 * strain di Whoop da 0 a 21) e la rotta non le dichiara. Inventare un massimo
 * per disegnare una barra «55 su 100» significherebbe cablare qui una regola
 * del fornitore che domani cambia; l'andamento relativo, con minimo e massimo
 * scritti accanto, dice il vero senza bisogno di saperlo.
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
    // Serie piatta (min === max): la linea sta a metà altezza invece di dividere
    // per zero. Una divisione per zero qui darebbe NaN dentro l'attributo
    // `points`, e l'SVG sparirebbe senza un errore in console.
    const y = span === 0 ? H / 2
      : (H - P) - ((Number(p.valore) || 0) - min) / span * (H - 2 * P);
    d1 += (i ? ' ' : '') + String(x.toFixed(1)) + ',' + String(y.toFixed(1));
  });
  const ultimo = punti[punti.length - 1];
  const cx = W - P;
  const cy = span === 0 ? H / 2
    : (H - P) - ((Number(ultimo.valore) || 0) - min) / span * (H - 2 * P);
  // `role="img"` con aria-label: per uno screen reader la spezzata non è
  // leggibile, e il testo alternativo dice quello che la linea mostra — quanti
  // punti, da quale minimo a quale massimo.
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

  // Collegato ma senza rilevazioni: né guasto né «non collegato». Succede col
  // bracciale scarico o appena dopo aver configurato il connettore.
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

  // Categoria elencata ma senza ultima rilevazione: la si mostra comunque, con
  // la sua riga di spiegazione. Nasconderla darebbe una schermata che cambia
  // numero di schede da un giorno all'altro senza dire perché.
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

/** Il numero, con lo scarto rispetto alla rilevazione precedente. */
function punteggioHtml(ultimo, serieCat) {
  const v = Number(ultimo.valore);
  const testo = Number.isFinite(v) ? n(v, { maximumFractionDigits: 1 }) : '—';

  // Lo scarto è NEUTRO, senza verde e senza rosso, e la scelta è deliberata:
  // per il recupero e il sonno «più alto» è meglio, per lo sforzo non è né
  // meglio né peggio — dipende da cosa si stava allenando. Colorare la freccia
  // vorrebbe dire cablare qui un giudizio clinico che i dati non contengono.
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

/** La spezzata più la sua legenda testuale. */
function andamentoHtml(nome, serieCat) {
  if (serieCat.length < 2)
    return '<div class="sal-trend"><span class="sal-range">'
      + escHtml(t('tab.salute.no_trend')) + '</span></div>';

  // La rotta ordina per `quando` DECRESCENTE (il più recente per primo): la
  // copia si inverte perché un grafico che scorre da destra a sinistra si legge
  // al contrario di come chiunque si aspetti.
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

/** Le componenti, nell'ordine in cui il fornitore le manda. */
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

/** Chi ha misurato. Non è un dettaglio: la stessa categoria cambia componenti
 *  a seconda del provider, quindi sapere da dove viene il numero spiega perché
 *  ieri c'erano quattro righe diverse. */
function provenienzaHtml(ultimo, quando) {
  const parti = [];
  if (ultimo.provider) parti.push(t('tab.salute.provider', { provider: ultimo.provider }));
  parti.push(quando);
  return '<p class="sal-prov">' + escHtml(parti.join(' · ')) + '</p>';
}
