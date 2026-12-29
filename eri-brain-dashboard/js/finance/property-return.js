// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (web), «Costs and return» of a property (SPEC 922.13): what it cost to get, what it costs to run, what it brought in, and the return.
 * Pure markup + the args of the two writes; nothing here computes money. A figure the server did not give (`null`) is a dash or «to add», never 0.
 */
import { escHtml } from './esc.js';
import { basisHtml } from './screens.js';

const DASH = '—';
export const ACQ_KINDS = ['notary', 'agency', 'furniture', 'renovation', 'tax', 'other'];
const RESIDENCE_COSTS = ['condominium', 'condominium_extraordinary', 'works', 'mortgage_interest'];
const LET_COSTS = ['condominium', 'condominium_extraordinary', 'works', 'furnishing', 'utilities', 'insurance', 'property_tax', 'maintenance', 'other', 'mortgage_interest'];
/** The cost kinds a typed line may take by the use of the property: a let one carries its whole activity, an own-use one only the condominium and the works (the server enforces the same). */
export const lineCostKinds = subtype => (subtype === 'rental' ? LET_COSTS : RESIDENCE_COSTS);
/** Furniture and fit-out belongs to a let property's cost; for an own-use one it stays the owner's. */
export const acqKinds = subtype => (subtype === 'rental' ? ACQ_KINDS : ACQ_KINDS.filter(k => k !== 'furniture'));
export const LINE_INCOME_KINDS = ['rent', 'rent_short'];
const EVERY = ['month', 'quarter', 'year'];

const none = v => v === null || v === undefined;
const money = (v, ccy, h) => (none(v) ? DASH : h.money(v, { currency: ccy }));
const pct = (v, h) => (none(v) ? DASH : h.pct(v / 100, { digits: 1, signed: false }));

/**
 * The `asset_update` args that change the acquisition lines. The whole `purchase` block is sent back (the write replaces it), so the price, the date,
 * the old lump `fees` and the down payment survive. `act` = `{ add: {kind, amount, date, note} }` | `{ remove: i }` | `{ price: i, amount }` (the amount of a
 * line that was waiting for one). An empty amount on an added line means «to add later», never 0.
 */
export function purchaseLinesArgs(assetId, purchase, act) {
  const p = purchase || {};
  const out = {};
  for (const k of ['price', 'date', 'fees', 'down_payment']) if (!none(p[k]) && p[k] !== '') out[k] = p[k];
  let lines = (p.lines || []).map(l => { const x = { kind: l.kind, amount: none(l.amount) ? null : l.amount }; if (l.date) x.date = l.date; if (l.note) x.note = l.note; return x; });
  if (act.add) {
    const x = { kind: act.add.kind, amount: none(act.add.amount) || act.add.amount === '' ? null : act.add.amount };
    if (act.add.date) x.date = act.add.date;
    if (act.add.note) x.note = act.add.note;
    lines = [...lines, x];
  } else if (act.remove !== undefined) lines = lines.filter((_, i) => i !== act.remove);
  else if (act.price !== undefined) lines = lines.map((l, i) => (i === act.price ? { ...l, amount: act.amount } : l));
  if (lines.length) out.lines = lines;
  return { asset: assetId, purchase: out };
}

/** The args of `asset_line_set` for a dated running-cost or income line; an empty optional field is left out. */
export function datedLineArgs(assetId, f) {
  const a = { asset: assetId, section: f.section, kind: f.kind, amount: f.amount, date: f.date };
  if (f.every) a.every = f.every;
  if (f.every && f.until) a.until = f.until;
  if (f.note) a.note = f.note;
  return a;
}

const row = (label, value) => `<div class="fx-row"><div class="fx-l"><span>${escHtml(label)}</span></div><div class="fx-r"><span class="fx-num">${escHtml(value)}</span></div></div>`;
const sub = (label, value) => `<div class="fx-row fx-sub"><div class="fx-l"><span class="fx-muted">${escHtml(label)}</span></div><div class="fx-r"><span class="fx-num">${escHtml(value)}</span></div></div>`;
const head = (t, h) => `<h3>${escHtml(h.t(t))}</h3>`;
const acqOpts = (list, h) => list.map(k => `<option value="${escHtml(k)}">${escHtml(h.t(`finance.as.rt.ak.${k}`))}</option>`).join('');

function costBlock(r, a, h) {
  const q = r.acquisition;
  let html = head('finance.as.rt.cost', h);
  html += q.total === null || q.total === undefined ? `<p class="fx-hint">${escHtml(h.t('finance.as.rt.no_price'))}</p>` : row(h.t('finance.as.rt.cost_total'), money(q.total, r.currency, h));
  if (!none(q.price)) html += sub(h.t('finance.as.rt.price'), money(q.price, r.currency, h));
  if (!none(q.fees)) html += sub(h.t('finance.as.rt.fees'), money(q.fees, r.currency, h));
  const canEdit = !!a.scope;
  (q.lines || []).forEach((l, i) => {
    const todo = none(l.amount);
    html += `<div class="fx-row fx-sub"><div class="fx-l"><span class="fx-muted">${escHtml(h.t(`finance.as.rt.ak.${l.kind}`))}</span></div><div class="fx-r">` +
      (todo ? `<span class="fx-chip fx-chip-warn">${escHtml(h.t('finance.as.rt.to_add'))}</span>` +
        (canEdit ? ` <input id="fx-rt-pl-${escHtml(String(i))}" class="fx-field" type="number" min="0" step="0.01" inputmode="decimal" aria-label="${escHtml(h.t('finance.as.rt.amount'))}"> <button type="button" class="fx-btn" data-fx-rt-pl-set="${escHtml(String(i))}">${escHtml(h.t('finance.as.rt.save'))}</button>` : '')
        : `<span class="fx-num">${escHtml(money(l.amount, r.currency, h))}</span>`) +
      (canEdit ? ` <button type="button" class="fx-btn" data-fx-rt-pl-del="${escHtml(String(i))}" aria-label="${escHtml(h.t('finance.as.rt.remove'))}">${escHtml(h.t('finance.as.rt.remove'))}</button>` : '') + `</div></div>`;
  });
  if (q.total !== null && q.total !== undefined && !q.complete) html += `<p class="fx-hint">${escHtml(h.t('finance.as.rt.incomplete'))}</p>`;
  if (canEdit) {
    html += `<div class="fx-form"><h4>${escHtml(h.t('finance.as.rt.add_line'))}</h4>` +
      `<label class="fx-lbl" for="fx-rt-pk">${escHtml(h.t('finance.as.rt.kind'))}</label><select id="fx-rt-pk" class="fx-field">${String(acqOpts(acqKinds(a.subtype), h))}</select>` +
      `<label class="fx-lbl" for="fx-rt-pa">${escHtml(h.t('finance.as.rt.amount_opt'))}</label><input id="fx-rt-pa" class="fx-field" type="number" min="0" step="0.01" inputmode="decimal" autocomplete="off">` +
      `<label class="fx-lbl" for="fx-rt-pd">${escHtml(h.t('finance.as.rt.date_opt'))}</label><input id="fx-rt-pd" class="fx-field" type="date">` +
      `<button type="button" class="fx-btn" data-fx-rt-pl-add>${escHtml(h.t('finance.as.rt.add'))}</button></div>`;
  }
  return html;
}

function runBlock(r, h) {
  let html = head('finance.as.rt.run', h);
  if (none(r.yearly_running_cost)) html += `<p class="fx-hint">${escHtml(h.t('finance.as.rt.run_none'))}</p>`;
  else {
    html += row(h.t('finance.as.rt.run_month'), money(r.monthly_running_cost, r.currency, h)) + row(h.t('finance.as.rt.run_year'), money(r.yearly_running_cost, r.currency, h));
    html += Object.entries(r.costs_by_kind || {}).map(([k, v]) => sub(h.t(`finance.as.ck.${k}`), money(v, r.currency, h))).join('');
  }
  if ((r.missing || []).length && !none(r.operating_costs)) html += `<p class="fx-hint">${escHtml(h.t('finance.as.rt.run_missing', { kinds: r.missing.map(k => h.t(`finance.as.ck.${k}`)).join(', ') }))}</p>`;
  return html;
}

function incomeBlock(r, h) {
  let html = head('finance.as.rt.inc', h);
  if (none(r.income)) return html + `<p class="fx-hint">${escHtml(h.t('finance.as.rt.inc_none'))}</p>`;
  html += row(h.t('finance.as.rt.inc_total'), money(r.income, r.currency, h));
  return html + Object.entries(r.income_by_kind || {}).map(([k, v]) => sub(h.t(`finance.as.ck.${k}`), money(v, r.currency, h))).join('');
}

function returnBlock(r, h) {
  let html = head('finance.as.rt.ret', h);
  if (!none(r.years_held)) html += `<p class="fx-muted">${escHtml(h.t('finance.as.rt.held', { years: r.years_held }))}</p>`;
  html += row(h.t('finance.as.rt.gross'), pct(r.avg_gross_yield, h)) + row(h.t('finance.as.rt.net'), pct(r.avg_net_yield, h));
  if (r.has_loan) html += row(h.t('finance.as.rt.net_loan'), pct(r.avg_net_yield_after_interest, h));
  html += row(h.t('finance.as.rt.coc'), pct(r.cash_on_cash, h));
  if (!none(r.payback_progress)) html += row(h.t('finance.as.rt.progress'), pct(r.payback_progress, h));
  if (r.payback_date) html += row(h.t('finance.as.rt.payback_on'), String(r.payback_date).slice(0, 7));
  else if (!none(r.payback_years_remaining)) html += `<p class="fx-hint">${escHtml(h.t('finance.as.rt.payback_left', { years: r.payback_years_remaining }))}</p>`;
  return html;
}

function yearsBlock(r, h) {
  const ys = (r.by_year || []).slice().reverse();
  if (!ys.length) return '';
  const body = ys.map(y => `<tr><th scope="row">${escHtml(String(y.year))}${y.partial ? ' ' + escHtml(h.t('finance.as.rt.partial')) : ''}</th><td>${escHtml(money(y.income, r.currency, h))}</td>` +
    `<td>${escHtml(money(y.operating_costs, r.currency, h))}</td><td>${escHtml(none(y.interest) ? h.t('finance.as.rt.interest_missing') : money(y.interest, r.currency, h))}</td><td>${escHtml(pct(y.gross_yield, h))}</td><td>${escHtml(pct(y.net_yield, h))}</td></tr>`).join('');
  return head('finance.as.rt.years', h) + `<div class="fx-scroll"><table class="fx-tbl"><caption class="fx-sr">${escHtml(h.t('finance.as.rt.years'))}</caption><thead><tr><th scope="col">${escHtml(h.t('finance.as.rt.year'))}</th>` +
    [h.t('finance.as.rt.inc_total'), h.t('finance.as.rt.run'), h.t('finance.as.ck.mortgage_interest'), h.t('finance.as.rt.gross'), h.t('finance.as.rt.net')].map(x => `<th scope="col">${escHtml(x)}</th>`).join('') + `</tr></thead><tbody>${String(body)}</tbody></table></div>`;
}

function linesBlock(r, a, h) {
  if (!a.scope) return '';
  const list = (r.lines || []).map(l => `<div class="fx-row"><div class="fx-l"><span>${escHtml(h.t(`finance.as.ck.${l.kind}`))}</span><span class="fx-muted">${escHtml(l.date)}${l.every ? ' · ' + escHtml(h.t(`finance.as.rt.every.${l.every}`)) : ''}${l.until ? ' → ' + escHtml(l.until) : ''}${l.note ? ' · ' + escHtml(l.note) : ''}</span></div>` +
    `<div class="fx-r"><span class="fx-num">${escHtml(money(l.amount, r.currency, h))}</span> <button type="button" class="fx-btn" data-fx-rt-ln-del="${escHtml(String(l.id))}">${escHtml(h.t('finance.as.rt.remove'))}</button></div></div>`).join('');
  return `<h3>${escHtml(h.t('finance.as.rt.lines'))}</h3><p class="fx-hint">${escHtml(h.t('finance.as.rt.lines_hint'))}</p>${String(list)}` +
    `<div class="fx-form"><h4>${escHtml(h.t('finance.as.rt.add_dated'))}</h4>` +
    `<label class="fx-lbl" for="fx-rt-ls">${escHtml(h.t('finance.as.rt.section'))}</label><select id="fx-rt-ls" class="fx-field"><option value="cost">${escHtml(h.t('finance.as.rt.run'))}</option>${a.subtype === 'rental' ? `<option value="income">${escHtml(h.t('finance.as.rt.inc'))}</option>` : ''}</select>` +
    `<label class="fx-lbl" for="fx-rt-lk">${escHtml(h.t('finance.as.rt.kind'))}</label><select id="fx-rt-lk" class="fx-field">${[...(a.subtype === 'rental' ? LINE_INCOME_KINDS : []), ...lineCostKinds(a.subtype)].map(k => `<option value="${escHtml(k)}">${escHtml(h.t(`finance.as.ck.${k}`))}</option>`).join('')}</select>` +
    `<label class="fx-lbl" for="fx-rt-la">${escHtml(h.t('finance.as.rt.amount'))}</label><input id="fx-rt-la" class="fx-field" type="number" min="0" step="0.01" inputmode="decimal" autocomplete="off">` +
    `<label class="fx-lbl" for="fx-rt-ld">${escHtml(h.t('finance.as.rt.date'))}</label><input id="fx-rt-ld" class="fx-field" type="date">` +
    `<label class="fx-lbl" for="fx-rt-le">${escHtml(h.t('finance.as.rt.every_opt'))}</label><select id="fx-rt-le" class="fx-field"><option value="">${escHtml(DASH)}</option>${String(EVERY.map(k => `<option value="${escHtml(k)}">${escHtml(h.t(`finance.as.rt.every.${k}`))}</option>`).join(''))}</select>` +
    `<label class="fx-lbl" for="fx-rt-lu">${escHtml(h.t('finance.as.rt.until_opt'))}</label><input id="fx-rt-lu" class="fx-field" type="date">` +
    `<label class="fx-lbl" for="fx-rt-ln">${escHtml(h.t('finance.as.rt.note_opt'))}</label><input id="fx-rt-ln" class="fx-field" maxlength="200" autocomplete="off">` +
    `<button type="button" class="fx-btn" data-fx-rt-ln-add>${escHtml(h.t('finance.as.rt.add'))}</button></div>`;
}

/** The section on a property's page: `r` is the `assets/{id}/return` answer (null on a server without it: nothing is drawn). */
export function returnCard(r, a, h) {
  if (!r) return '';
  const warn = (r.meta && r.meta.warnings || []).map(w => `<p class="fx-hint">${escHtml(w)}</p>`).join('');
  return `<section class="fx-card" data-fx-rt><div class="fx-grp"><h2>${escHtml(h.t('finance.as.rt.title'))}</h2></div><p class="fx-hint">${escHtml(h.t('finance.as.rt.explain'))}</p>` +
    costBlock(r, a, h) + runBlock(r, h) + incomeBlock(r, h) + returnBlock(r, h) + yearsBlock(r, h) + linesBlock(r, a, h) + warn + String(basisHtml(r.basis, h)) + '</section>';
}
