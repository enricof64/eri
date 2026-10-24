/**
 * Scheda Finanza — patrimonio netto e conti, letti da Wealthfolio nel momento
 * in cui si apre la sezione.
 *
 * Endpoint: GET /api/v1/finance/overview?user_id=
 *
 * Era un segnaposto dichiarato («connettore non collegato», venti righe): la
 * rotta non esisteva. Ora esiste ed è un PASSANTE dal vivo, non una lettura del
 * RAG — gli snapshot indicizzati sono settimanali, e una scheda che mostrasse il
 * patrimonio di domenica scorsa dicendo «oggi» sbaglierebbe in silenzio.
 *
 * LA FRESCHEZZA È IL VINCOLO PRINCIPALE DI QUESTA SCHEDA, e non un dettaglio di
 * rifinitura. Wealthfolio valuta a FINE GIORNATA: `as_of` non è l'istante della
 * chiamata, è la data dell'ultima valutazione, e le valutazioni NON sono
 * allineate fra loro. Un esempio (valori inventati) di come può presentarsi:
 *
 *     Conto corrente A   120.000,00 €   as_of 2026-01-05   ← dieci giorni indietro
 *     Conto corrente B    -1.500,00 €   as_of 2026-01-15
 *     Conto titoli        10.000,00 €   as_of 2026-01-02
 *
 * cioè il conto che pesa quasi tutto il totale è il più vecchio, mentre il campo
 * `as_of` di primo livello — che è il MASSIMO delle date, non il minimo — dice
 * 2026-01-15. Mostrare il totale al centesimo accanto a quella data sola sarebbe
 * la bugia peggiore che questa scheda possa dire: un numero preciso, datato
 * oggi, composto in larga parte da una valutazione di dieci giorni fa.
 *
 * Da qui le tre regole di questo file:
 *   1. il totale porta l'INTERVALLO delle valutazioni (dalla più vecchia alla
 *      più recente), non la sola più recente;
 *   2. ogni conto porta la SUA data e la sua età, sulla riga del conto — non in
 *      una nota a piè di pagina, dove nessuno la legge mentre guarda il numero;
 *   3. i conti indietro rispetto alla data più recente sono marcati, con quanti
 *      giorni di ritardo hanno.
 *
 * I SALDI NEGATIVI NON SONO ERRORI. Sono scoperti di conto corrente (il
 * «Conto corrente B» dell'esempio) e vanno letti come tali: si mostrano col loro
 * segno, mai in valore assoluto, con un'etichetta testuale che dice «scoperto»
 * accanto al colore — perché un rosso da solo, per chi non distingue i colori,
 * è indistinguibile da un numero qualunque. Il totale li somma, e deve: è quel
 * che significa «patrimonio NETTO».
 *
 * COSA NON C'È, e non è stato inventato: il sottotitolo della sezione promette
 * «patrimonio, conti e MOVIMENTI». I movimenti non ci sono perché la rotta non
 * li restituisce — `/v1/finance/overview` legge `/api/v1/accounts` e
 * `/api/v1/valuations/latest` di Wealthfolio, cioè saldi, non transazioni. Una
 * lista di movimenti finta, in una sezione che parla di soldi, non è un
 * segnaposto: è un estratto conto sbagliato.
 */
import { api } from '../api.js';
import { escHtml, spinner, agoText, icon } from '../ui.js';
import { showTab, state } from '../app.js';
import { t, n, d } from '../i18n.js';

let root;
// Contatore di richiesta: cambiare utente mentre una fetch è in volo farebbe
// arrivare la risposta del profilo precedente dentro la scheda del nuovo. È lo
// stesso motivo per cui mappa.js tiene `mapLoadSeq`.
let seq = 0;

export async function init(el) {
  root = el;
  el.innerHTML = `<section class="fin" aria-label="${escHtml(t('tab.finanza.region'))}">
      <div class="fin-body" id="fin-body">${spinner()}</div>
    </section>`;
  // Delegato sul contenitore della scheda: i bottoni (riprova, vai alle
  // impostazioni) nascono e muoiono a ogni ridisegno, quindi non possono
  // portarsi dietro un listener proprio.
  el.addEventListener('click', e => {
    if (e.target.closest('[data-action="goto-settings"]')) showTab('sistema');
    if (e.target.closest('[data-action="fin-retry"]')) load();
    const ask = e.target.closest('[data-ask]');
    if (ask) import('../dock.js').then(m => m.askDock(ask.dataset.ask));
  });
  await load();
}

export async function refresh() { if (root) await load(); }

// ── caricamento e i quattro stati ────────────────────────────────────────────
/* Gli stati sono quattro e non due, e la differenza fra il terzo e il quarto è
 * la ragione per cui `api()` ora porta con sé il codice di stato:
 *
 *   attesa        · lo spinner
 *   dati          · la scheda vera
 *   non collegato · 404 — il profilo non ha Wealthfolio configurato. NON è un
 *                   errore: è esattamente lo stato che il segnaposto mostrava
 *                   prima, «connettore non collegato» con il collegamento a
 *                   Impostazioni, e va conservato tale e quale. Succede davvero:
 *                   il profilo `bob` risponde 404 oggi.
 *   errore        · 502 e tutto il resto — Wealthfolio non risponde. Qui il
 *                   motivo del server si mostra per intero, perché è l'unica
 *                   informazione che distingue «il container è fermo» da «le
 *                   credenziali non sono più valide», e chi guarda la dashboard
 *                   è la stessa persona che può rimediare.
 */
async function load() {
  const mio = ++seq;
  const box = root.querySelector('#fin-body');
  box.innerHTML = spinner();
  try {
    const dati = await api('/v1/finance/overview?user_id=' + encodeURIComponent(state.user));
    if (mio !== seq) return;
    render(dati);
  } catch (e) {
    if (mio !== seq) return;
    box.innerHTML = e.status === 404 ? notLinked() : errorBox(e.message);
  }
}

function notLinked() {
  return `<div class="not-linked">
      <span class="not-linked-glyph" aria-hidden="true">§</span>
      <h2>${escHtml(t('tab.finanza.not_linked_title'))}</h2>
      <p>${escHtml(t('tab.finanza.not_linked_body'))}</p>
      <button type="button" data-action="goto-settings">${escHtml(t('common.open_settings'))}</button>
    </div>`;
}

function errorBox(msg) {
  return `<div class="fin-err" role="alert">
      <h2>${escHtml(t('tab.finanza.error_title'))}</h2>
      <p class="fin-err-why">${escHtml(t('tab.finanza.error_reason', { message: msg }))}</p>
      <p>${escHtml(t('tab.finanza.error_help'))}</p>
      <button type="button" class="btn btn-sm" data-action="fin-retry">${escHtml(t('tab.finanza.retry'))}</button>
    </div>`;
}

// ── date e denaro ────────────────────────────────────────────────────────────
/**
 * "2026-07-22" → Date a mezzanotte LOCALE.
 *
 * Stessa trappola documentata in js/tabs/mappa.js: `new Date('2026-07-22')` è
 * mezzanotte UTC per specifica ECMAScript, quindi a ovest di Greenwich la
 * stessa stringa si formatta come il giorno PRIMA. Su una data di valutazione
 * l'errore è invisibile da qui (Europe/Paris è sempre in avanti) e visibile al
 * primo utente in America, che vedrebbe ogni conto vecchio di un giorno.
 */
function localDay(iso) {
  const [y, m, g] = String(iso || '').split('-').map(Number);
  return (y && m && g) ? new Date(y, m - 1, g) : null;
}

/** Giorni interi fra due date ISO 'YYYY-MM-DD'. Zero se una delle due manca. */
function daysBetween(daIso, aIso) {
  const a = localDay(daIso), b = localDay(aIso);
  if (!a || !b) return 0;
  return Math.round((b - a) / 86400000);
}

const fmtDay = iso => d(localDay(iso) || iso, { dateStyle: 'medium' });

/**
 * Importo formattato nella valuta di base del portafoglio.
 *
 * ATTENZIONE, e vale la pena scriverlo: il campo `valore` che la rotta
 * restituisce è `totalValueBase` di Wealthfolio, cioè un importo GIÀ CONVERTITO
 * nella valuta di base — mentre `valuta` è la valuta del CONTO. Sui dati di oggi
 * coincidono (tutti EUR), ma il giorno in cui compare un conto in USD scrivere
 * «1.333,82 USD» accanto a un numero che è in euro sarebbe un errore da migliaia
 * di unità, non un dettaglio tipografico.
 *
 * La rotta non dichiara la valuta di base, quindi la si deduce: è la valuta più
 * frequente fra i conti. Dove la deduzione non regge — un conto la cui `valuta`
 * è diversa da quella dedotta — la riga porta un'etichetta che dice la valuta
 * originale del conto, senza toccare il numero.
 */
function baseCurrency(conti) {
  const conteggi = new Map();
  for (const c of conti) {
    const v = c.valuta || 'EUR';
    conteggi.set(v, (conteggi.get(v) || 0) + 1);
  }
  let migliore = 'EUR', max = 0;
  for (const [v, k] of conteggi) if (k > max) { migliore = v; max = k; }
  return migliore;
}

const money = (v, cur) => n(Number(v) || 0, { style: 'currency', currency: cur || 'EUR' });

// ── resa ─────────────────────────────────────────────────────────────────────
/* DESIGN.md §4 «Finanza»: the net worth large with its group mix as one
 * stacked bar, a single overdraft alert with «Chiedi a ERI», then the
 * accounts — accounts at zero folded away.
 *
 * NOT HERE, on purpose: the 30-day delta of the design. /v1/finance/overview
 * returns the latest valuation of each account and no history; a delta would
 * be a number made up in the page. It comes when the route returns one. */
function render(dati) {
  const conti = Array.isArray(dati.conti) ? dati.conti : [];
  const gruppi = Array.isArray(dati.per_gruppo) ? dati.per_gruppo : [];
  const box = root.querySelector('#fin-body');

  // No accounts: not a failure and not «not linked». The connector answered;
  // the portfolio is empty. Saying so beats a zero total that reads «broke».
  if (!conti.length) {
    box.innerHTML = `<div class="fin-empty">
        <h2>${escHtml(t('tab.finanza.empty_title'))}</h2>
        <p>${escHtml(t('tab.finanza.empty_body'))}</p>
      </div>`;
    return;
  }

  const base = baseCurrency(conti);
  box.innerHTML = totaleHtml(dati, conti, gruppi, base)
    + scopertoHtml(conti, base)
    + contiHtml(conti, dati.as_of, base);
}

/* Group tones for the stacked bar and its legend dots, in order. */
const TONES = ['lilac', 'aqua', 'amber', 'ink', 'rose'];

/** The total, the range of valuations it is made of, the mix by group. */
function totaleHtml(dati, conti, gruppi, base) {
  const date = conti.map(c => c.as_of).filter(Boolean).sort();
  const piuVecchia = date[0] || '';
  const piuRecente = dati.as_of || date[date.length - 1] || '';
  const ritardo = daysBetween(piuVecchia, piuRecente);

  // The freshness line sits next to the number, in the same card: a number
  // without its date reads as «now».
  const quando = piuRecente
    ? t('tab.finanza.as_of', { date: fmtDay(piuRecente), ago: agoText(localDay(piuRecente)) })
    : t('tab.finanza.as_of_unknown');
  // The spread shows only when it exists (never «0 days»).
  const scarto = ritardo > 0
    ? '<p class="fin-stale"><span class="tdot" data-tone="amber" aria-hidden="true"></span>'
      + escHtml(t('tab.finanza.spread', { count: ritardo, date: fmtDay(piuVecchia) })) + '</p>'
    : '';

  return '<section class="fin-top" aria-label="' + escHtml(t('tab.finanza.total_label')) + '">'
    + '<div class="fin-top-l">' + escHtml(t('tab.finanza.total_label')) + '</div>'
    + '<div class="fin-top-v">' + escHtml(money(dati.totale, base)) + '</div>'
    + '<p class="fin-when">' + escHtml(quando) + '</p>'
    + scarto
    + gruppiHtml(gruppi, base)
    + '<p class="fin-note">' + escHtml(t('tab.finanza.total_note')) + '</p>'
    + '</section>';
}

/**
 * The mix by group as ONE stacked bar (DESIGN.md §4), with a legend.
 *
 * The bar holds the groups with a positive value, each as its share of their
 * sum: a stacked bar cannot hold a negative segment. A negative group is not
 * dropped — it is in the legend with its sign, after the others. Widths are
 * one-off layout computed here (§2.3 allows it inline).
 */
function gruppiHtml(gruppi, base) {
  if (!gruppi.length) return '';
  const pos = gruppi.filter(g => (Number(g.valore) || 0) > 0);
  const sum = pos.reduce((a, g) => a + Number(g.valore), 0);
  const tone = new Map(gruppi.map((g, i) => [g, TONES[i % TONES.length]]));
  let bar = '';
  if (sum > 0) {
    bar = '<div class="fin-stack" aria-hidden="true">' + pos.map(g =>
      '<i data-tone="' + escHtml(tone.get(g)) + '" style="width:'
      + String((Number(g.valore) / sum * 100).toFixed(2)) + '%"></i>').join('') + '</div>';
  }
  const legend = gruppi.map(g => {
    const v = Number(g.valore) || 0;
    return '<li class="fin-leg">'
      + '<span class="tdot" data-tone="' + escHtml(tone.get(g)) + '" aria-hidden="true"></span>'
      + '<span class="fin-leg-n">' + escHtml(g.gruppo && g.gruppo !== '—' ? g.gruppo : t('tab.finanza.no_group')) + '</span>'
      + '<span class="fin-leg-v" data-sign="' + escHtml(v < 0 ? 'neg' : 'pos') + '">' + escHtml(money(v, base)) + '</span>'
      + '</li>';
  }).join('');
  return '<div class="fin-groups" role="group" aria-label="' + escHtml(t('tab.finanza.groups_label')) + '">'
    + bar + '<ul class="fin-legend">' + legend + '</ul></div>';
}

/**
 * One overdraft alert for the whole page (DESIGN.md §4), not one per row:
 * the rows keep their SCOPERTO badge, the alert says it once and offers ERI.
 * The amount is the sum of the negative balances — what is overdrawn.
 */
function scopertoHtml(conti, base) {
  const neg = conti.filter(c => (Number(c.valore) || 0) < 0);
  if (!neg.length) return '';
  const tot = neg.reduce((a, c) => a + Number(c.valore), 0);
  const amount = money(tot, base);
  const names = neg.map(c => c.nome || t('tab.finanza.unnamed')).join(', ');
  const text = neg.length === 1
    ? t('tab.finanza.overdraft_single', { name: names, amount })
    : t('tab.finanza.overdraft_n', { count: neg.length, names, amount });
  const prompt = t('tab.finanza.overdraft_prompt', { names, amount });
  return '<section class="fin-alert" role="note" aria-label="' + escHtml(t('tab.finanza.overdraft')) + '">'
    + '<span class="tdot" data-tone="rose" aria-hidden="true"></span>'
    + '<p class="fin-alert-t">' + escHtml(text) + '</p>'
    + '<button type="button" class="fin-ask" data-ask="' + escHtml(prompt) + '">'
    +   icon('auto_awesome', { size: 16 }) + escHtml(t('tab.finanza.ask_eri')) + '</button>'
    + '</section>';
}

/** The accounts, one row each with its own date; accounts at zero folded. */
function contiHtml(conti, asOf, base) {
  const vivi = conti.filter(c => (Number(c.valore) || 0) !== 0);
  const zero = conti.filter(c => (Number(c.valore) || 0) === 0);
  let righe = '';
  for (const c of vivi) righe += contoRow(c, asOf, base);
  let piegati = '';
  if (zero.length) {
    let z = '';
    for (const c of zero) z += contoRow(c, asOf, base);
    piegati = '<details class="fin-zero"><summary>'
      + icon('expand_more', { size: 18 })
      + escHtml(t('tab.finanza.zero_accounts', { count: zero.length })) + '</summary>'
      + '<ul class="fin-list">' + z + '</ul></details>';
  }
  return '<section class="fin-accounts" aria-label="' + escHtml(t('tab.finanza.accounts_label')) + '">'
    + '<h2 class="fin-h">' + icon('account_balance_wallet', { size: 19 }) + escHtml(t('tab.finanza.accounts_label'))
    + '<span class="fin-h-n">' + escHtml(n(conti.length)) + '</span></h2>'
    + '<ul class="fin-list">' + righe + '</ul>'
    + piegati
    + '</section>';
}

function contoRow(c, asOf, base) {
  const v = Number(c.valore) || 0;
  const negativo = v < 0;
  const ritardo = daysBetween(c.as_of, asOf);
  const gruppo = c.gruppo || '';

  // Labels in WORDS, not colour alone: between a balance and an overdraft
  // there are thousands of euros, and red alone says nothing to someone who
  // does not tell colours apart.
  const badge = negativo
    ? '<span class="sbadge" data-tone="rose">' + escHtml(t('tab.finanza.overdraft').toUpperCase()) + '</span>'
    : '';
  // The account's currency only when it differs from the one the number is
  // in (see totalValueBase above money()).
  const valuta = (c.valuta && c.valuta !== base)
    ? '<span class="sbadge" data-tone="amber">' + escHtml(t('tab.finanza.account_currency', { currency: c.valuta })) + '</span>'
    : '';
  const quando = c.as_of
    ? t('tab.finanza.valued_on', { date: fmtDay(c.as_of), ago: agoText(localDay(c.as_of)) })
    : t('tab.finanza.as_of_unknown');
  const ritardoTxt = ritardo > 0
    ? '<span class="fin-lag">' + escHtml(t('tab.finanza.lag', { count: ritardo })) + '</span>'
    : '';

  return '<li class="fin-row">'
    + '<div class="fin-row-id">'
    +   '<span class="fin-name">' + escHtml(c.nome || t('tab.finanza.unnamed')) + '</span>'
    +   (gruppo ? '<span class="fin-grp-tag">' + escHtml(gruppo) + '</span>' : '')
    +   badge + valuta
    + '</div>'
    + '<div class="fin-row-v" data-sign="' + escHtml(negativo ? 'neg' : 'pos') + '">'
    +   escHtml(money(v, base)) + '</div>'
    + '<div class="fin-row-w">'
    +   '<span class="fin-when-s">' + escHtml(quando) + '</span>' + ritardoTxt
    + '</div>'
    + '</li>';
}
