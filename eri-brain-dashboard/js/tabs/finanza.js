// SPDX-License-Identifier: MPL-2.0
/**
 * Finance tab — net worth and accounts, read from Wealthfolio at the moment
 * the section is opened.
 *
 * Endpoint: GET /api/v1/finance/overview?user_id=
 *
 * It was a declared placeholder («connector not linked», twenty lines): the
 * route did not exist. Now it exists and is a live PASS-THROUGH, not a read of the
 * RAG — the indexed snapshots are weekly, and a tab that showed last
 * Sunday's net worth saying «today» would be wrong in silence.
 *
 * FRESHNESS IS THE MAIN CONSTRAINT OF THIS TAB, and not a finishing
 * detail. Wealthfolio values at END OF DAY: `as_of` is not the instant of the
 * call, it is the date of the last valuation, and the valuations are NOT
 * aligned with each other. An example (made-up values) of how it can look:
 *
 *     Checking account A   120,000.00 €   as_of 2026-01-05   ← ten days behind
 *     Checking account B    -1,500.00 €   as_of 2026-01-15
 *     Securities account    10,000.00 €   as_of 2026-01-02
 *
 * that is, the account that weighs almost all of the total is the oldest, while the
 * top-level `as_of` field — which is the MAXIMUM of the dates, not the minimum — says
 * 2026-01-15. Showing the total to the cent next to that date alone would be
 * the worst lie this tab can tell: a precise number, dated
 * today, made up largely of a valuation from ten days ago.
 *
 * Hence the three rules of this file:
 *   1. the total carries the RANGE of the valuations (from the oldest to the
 *      most recent), not just the most recent;
 *   2. each account carries ITS date and its age, on the account's row — not in
 *      a footnote, where nobody reads it while looking at the number;
 *   3. accounts behind the most recent date are marked, with how many
 *      days late they are.
 *
 * NEGATIVE BALANCES ARE NOT ERRORS. They are checking-account overdrafts (the
 * «Checking account B» of the example) and must be read as such: they are shown with their
 * sign, never as an absolute value, with a text label saying «overdrawn»
 * next to the color — because a red alone, for someone who cannot distinguish colors,
 * is indistinguishable from any other number. The total sums them, and must: that is
 * what «NET worth» means.
 *
 * WHAT IS NOT THERE, and was not invented: the section subtitle promises
 * «net worth, accounts and TRANSACTIONS». The transactions are not there because the route does not
 * return them — `/v1/finance/overview` reads Wealthfolio's `/api/v1/accounts` and
 * `/api/v1/valuations/latest`, i.e. balances, not transactions. A fake
 * list of transactions, in a section about money, is not a
 * placeholder: it is a wrong bank statement.
 */
import { api } from '../api.js';
import { escHtml, spinner, agoText, icon } from '../ui.js';
import { showTab, state } from '../app.js';
import { t, n, d } from '../i18n.js';
import { createClient, demoAllowed } from '../finance/client.js';

let root;
// The new ERI Finance page (SPEC §902), when the read contract answers (SPEC §900, `FINANCE_VIEW_ENABLED`); null while
// the section shows the overview below.
let page = null;
// Request counter: switching user while a fetch is in flight would make the
// previous profile's response land inside the new one's tab. It is the
// same reason mappa.js keeps `mapLoadSeq`.
let seq = 0;

export async function init(el) {
  root = el;
  if (page) { page.destroy(); page = null; }
  el.innerHTML = spinner();
  // The new page needs the contract's switch on and a provider that answers `status`. Anything else (switch off,
  // an older server, an error) leaves the overview below exactly as it was, with a quiet note when the switch is off:
  // the section never disappears and never shows a blank page.
  const client = createClient({ demo: demoAllowed() });
  let viewOff = false;
  try {
    const status = await client.get('status');
    const m = await import('../finance/page.js');
    page = m.mount(el, { client, gotoSettings: () => showTab('sistema'), status,
      setContext: label => import('../dock.js').then(d => d.setDockPage('finanza', label)).catch(() => {}) });
    return;
  } catch (e) {
    viewOff = !e || e.kind === 'disabled' || e.kind === 'not_found';
  }
  el.innerHTML = `<section class="fin" aria-label="${escHtml(t('tab.finanza.region'))}">
      ${viewOff ? `<p class="fin-note" role="note">${escHtml(t('finance.legacy.note'))}</p>` : ''}
      ${viewOff ? '' : `<p class="fin-note"><a href="finance.html">${escHtml(t('finance.app.open_new'))}</a></p>`}
      <div class="fin-body" id="fin-body">${spinner()}</div>
    </section>`;
  // Delegated on the tab's container: the buttons (retry, go to
  // settings) are born and die on every redraw, so they cannot
  // carry their own listener.
  el.addEventListener('click', e => {
    if (e.target.closest('[data-action="goto-settings"]')) showTab('sistema');
    if (e.target.closest('[data-action="fin-retry"]')) load();
    const ask = e.target.closest('[data-ask]');
    if (ask) import('../dock.js').then(m => m.askDock(ask.dataset.ask));
  });
  await load();
}

export async function refresh() { if (page) page.refresh(); else if (root) await load(); }

// ── caricamento e i quattro stati ────────────────────────────────────────────
/* The states are four and not two, and the difference between the third and the fourth is
 * the reason `api()` now carries the status code with it:
 *
 *   waiting       · the spinner
 *   data          · the real tab
 *   not linked    · 404 — the profile has no Wealthfolio configured. It is NOT an
 *                   error: it is exactly the state the placeholder showed
 *                   before, «connector not linked» with the link to
 *                   Settings, and it must be kept as is. It really happens:
 *                   the `bob` profile answers 404 today.
 *   error         · 502 and everything else — Wealthfolio does not respond. Here the
 *                   server's reason is shown in full, because it is the only
 *                   piece of information that distinguishes «the container is stopped» from
 *                   «the credentials are no longer valid», and whoever looks at the dashboard
 *                   is the same person who can fix it.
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
 * "2026-07-22" → Date at LOCAL midnight.
 *
 * Same trap documented in js/tabs/mappa.js: `new Date('2026-07-22')` is
 * UTC midnight per the ECMAScript spec, so west of Greenwich the
 * same string formats as the day BEFORE. On a valuation date the
 * error is invisible from here (Europe/Paris is always ahead) and visible to the
 * first user in America, who would see every account a day old.
 */
function localDay(iso) {
  const [y, m, g] = String(iso || '').split('-').map(Number);
  return (y && m && g) ? new Date(y, m - 1, g) : null;
}

/** Whole days between two ISO dates 'YYYY-MM-DD'. Zero if either is missing. */
function daysBetween(daIso, aIso) {
  const a = localDay(daIso), b = localDay(aIso);
  if (!a || !b) return 0;
  return Math.round((b - a) / 86400000);
}

const fmtDay = iso => d(localDay(iso) || iso, { dateStyle: 'medium' });

/**
 * Amount formatted in the portfolio's base currency.
 *
 * WARNING, and it is worth writing down: the `valore` field the route
 * returns is Wealthfolio's `totalValueBase`, i.e. an amount ALREADY CONVERTED
 * into the base currency — while `valuta` is the currency of the ACCOUNT. On today's data
 * they coincide (all EUR), but the day a USD account appears, writing
 * «1,333.82 USD» next to a number that is in euros would be an error of thousands
 * of units, not a typographic detail.
 *
 * The route does not declare the base currency, so it is deduced: it is the most
 * frequent currency among the accounts. Where the deduction does not hold — an account whose `valuta`
 * differs from the deduced one — the row carries a label saying the account's
 * original currency, without touching the number.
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
