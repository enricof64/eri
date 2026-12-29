// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (web), Assets («Beni», SPEC 922): the list with debt and equity, one asset's page (value history, estimates waiting for
 * approval, debt, rental figures, movements, documents), the add form and the co-owned block of the household.
 *
 * Shown only where the server declares `asset_valuations` (the ERI store is on); otherwise the page keeps the read-only list of slice 1.
 * Every write is a direct edit of the person's own data through `assets/write` (the agent asks a phone card instead). Nothing here
 * computes money: it draws what the server answered, and a figure the server did not give (`null`) is a dash, never a zero.
 * Pure `render*` (markup) + `createAssetsTab` (the actions, the DOM read at click time).
 */
import { escHtml } from './esc.js';
import { basisHtml } from './screens.js';
import { bars, dataTable, lineArea } from './charts.js';
import { datedLineArgs, purchaseLinesArgs, returnCard } from './property-return.js';

const DASH = '—';
const CATS = ['real_estate', 'vehicle', 'watch', 'precious_metal', 'art', 'collection', 'jewellery', 'business', 'other', 'equity_stake'];
const ADD_CATS = CATS.filter(c => c !== 'equity_stake');   // a stake is added from the participations card (SPEC 926), never as a plain asset
const SUBTYPES = ['residence_primary', 'residence_secondary', 'rental', 'for_sale', 'land', 'garage', 'other'];
const RENT_MODES = ['fixed', 'short_term', 'mixed'];
const INCOME_KINDS = ['rent', 'rent_short'];
const COST_KINDS = ['condominium', 'property_tax', 'insurance', 'maintenance', 'utilities', 'mortgage_interest', 'mortgage_principal', 'agency_fee', 'other', 'condominium_extraordinary', 'works', 'furnishing'];

/** The ERI store answers: the rich screens apply. */
export function isRich(assets) { return !!(assets && assets.meta && assets.meta.capabilities && assets.meta.capabilities.asset_valuations === true); }

const note = st => (st && st.as && st.as.msg ? `<p class="fx-hint" role="status">${escHtml(st.as.msg)}</p>` : '');
const num = (v, ccy, h) => (v === null || v === undefined ? DASH : h.money(v, { currency: ccy }));
const pct = (v, h) => (v === null || v === undefined ? DASH : h.pct(v / 100, { digits: 1, signed: false }));
const cat = (c, h) => (CATS.includes(c) ? h.t(`finance.as.cat.${c}`) : c);

function rowOf(a, h) {
  const chipsHtml = [];
  if (a.stale) chipsHtml.push(`<span class="fx-chip fx-chip-warn">${escHtml(h.t(a.value === null || a.value === undefined ? 'finance.as.novalue' : 'finance.as.overdue'))}</span>`);
  if (a.pending_estimate) chipsHtml.push(`<span class="fx-chip">${escHtml(h.t('finance.as.estimate.pending'))}</span>`);
  if (a.my_share_percent && a.my_share_percent < 100) chipsHtml.push(`<span class="fx-chip">${escHtml(h.t('finance.as.share', { pct: a.my_share_percent }))}</span>`);
  const debtHtml = a.debt === null || a.debt === undefined ? '' : `<span class="fx-muted">${escHtml(h.t('finance.as.equity'))} ${escHtml(num(a.equity, a.currency, h))} · ${escHtml(h.t('finance.as.ltv'))} ${escHtml(pct(a.ltv, h))}</span>`;
  const whenHtml = a.value_as_of ? escHtml(h.t('finance.as.asof', { date: h.day(a.value_as_of, 'medium') })) : escHtml(h.t('finance.as.novalue'));
  return `<button type="button" class="fx-row fx-rowbtn" data-fx-as-open="${escHtml(a.id)}"><div class="fx-l"><span>${escHtml(a.name)}</span><span class="fx-muted">${escHtml(cat(a.category, h))}</span>${String(chipsHtml.join(''))}</div>` +
    `<div class="fx-r"><span class="fx-num">${escHtml(num(a.value, a.currency, h))}</span><span class="fx-muted">${whenHtml}</span>${debtHtml}</div></button>`;
}

/**
 * The rows, in the server's sections when it sent `groups` (Property, Investment property, Vehicles, Valuables, Stakes and other), each with its subtotal per
 * currency; an older server sends none and the flat list is drawn. A row the sections do not name is still drawn (last): nothing is ever dropped.
 */
function bodyOf(rows, groups, h) {
  if (!Array.isArray(groups) || !groups.length) return rows.map(a => rowOf(a, h)).join('');
  const byId = new Map(rows.map(a => [a.id, a]));
  const seen = new Set();
  let out = groups.map(g => {
    const mine = (g.asset_ids || []).map(i => byId.get(i)).filter(Boolean);
    mine.forEach(a => seen.add(a.id));
    if (!mine.length) return '';
    const subs = (g.totals || []).map(t => `<span class="fx-num">${escHtml(h.money(t.value, { currency: t.currency }))}</span>`).join(' ');
    const cnt = (g.totals || []).reduce((n, t) => n + t.count, 0);
    const nov = g.count_no_value ? `<p class="fx-hint">${escHtml(h.t('finance.as.grp.no_value', { count: g.count_no_value }))}</p>` : '';
    return `<div class="fx-grp fx-grp-h" data-fx-as-group="${escHtml(g.key)}"><h3>${escHtml(h.t(`finance.as.grp.${g.key}`))}</h3>${subs}</div>` +
      (cnt ? `<p class="fx-muted">${escHtml(h.t('finance.as.grp.subtotal', { count: cnt }))}</p>` : '') + nov + mine.map(a => rowOf(a, h)).join('');
  }).join('');
  out += rows.filter(a => !seen.has(a.id)).map(a => rowOf(a, h)).join('');
  return out;
}

function addForm(h) {
  const opt = (v, label, sel) => `<option value="${escHtml(v)}"${sel ? ' selected' : ''}>${escHtml(label)}</option>`;
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.as.addtitle'))}</h2></div><div class="fx-form">` +
    `<label class="fx-lbl" for="fx-as-name">${escHtml(h.t('finance.as.f.name'))}</label><input id="fx-as-name" class="fx-field" maxlength="120" autocomplete="off">` +
    `<label class="fx-lbl" for="fx-as-cat">${escHtml(h.t('finance.as.f.category'))}</label><select id="fx-as-cat" class="fx-field">${String(ADD_CATS.map(c => opt(c, h.t(`finance.as.cat.${c}`), c === 'real_estate')).join(''))}</select>` +
    `<label class="fx-lbl" for="fx-as-sub">${escHtml(h.t('finance.as.f.subtype'))}</label><select id="fx-as-sub" class="fx-field">${String(opt('', DASH, true))}${String(SUBTYPES.map(c => opt(c, h.t(`finance.as.sub.${c}`))).join(''))}</select>` +
    `<label class="fx-lbl" for="fx-as-ccy">${escHtml(h.t('finance.as.f.currency'))}</label><input id="fx-as-ccy" class="fx-field" maxlength="3" value="EUR" autocomplete="off">` +
    `<label class="fx-lbl" for="fx-as-val">${escHtml(h.t('finance.as.f.value'))}</label><input id="fx-as-val" class="fx-field" type="number" min="0" step="0.01" inputmode="decimal" autocomplete="off">` +
    `<label class="fx-lbl" for="fx-as-date">${escHtml(h.t('finance.as.f.date'))}</label><input id="fx-as-date" class="fx-field" type="date">` +
    `<button type="button" class="fx-btn" data-fx-as-save>${escHtml(h.t('finance.as.f.save'))}</button> <button type="button" class="fx-btn" data-fx-as-cancel>${escHtml(h.t('finance.as.f.cancel'))}</button>` +
    `</div></section>`;
}

/** The list: every asset one row, the totals, the debts, and the add button. `d` = `{ assets, liabilities }`. */
export function renderList(d, st, h) {
  const rows = (d.assets && d.assets.assets) || [];
  const debts = (d.liabilities && d.liabilities.liabilities) || [];
  let html = `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.as.title'))}</h2><button type="button" class="fx-btn" data-fx-as-add>${escHtml(h.t('finance.as.add'))}</button></div>${note(st)}`;
  html += rows.length ? bodyOf(rows, d.assets.groups, h) : `<p class="fx-hint">${escHtml(h.t('finance.as.empty_eri'))}</p>`;
  html += (d.assets.totals || []).map(t => `<div class="fx-grp fx-grp-h"><h3>${escHtml(h.t('finance.as.total', { count: t.count }))}</h3><span class="fx-num">${escHtml(h.money(t.value, { currency: t.currency }))}</span></div>`).join('');
  html += basisHtml(d.assets.basis, h) + '</section>';
  if (st.as && st.as.form) html += addForm(h);
  if (debts.length) {
    html += `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.as.liabilities'))}</h2></div>` + debts.map(l => {
      const bits = [];
      if (l.rate_annual !== null && l.rate_annual !== undefined) bits.push(`${l.rate_annual}%${l.rate_kind ? ' ' + h.t(`finance.as.rate.${l.rate_kind}`) : ''}`);
      if (l.instalment) bits.push(`${h.money(l.instalment, { currency: l.currency })}/${h.t(`finance.as.every.${l.instalment_every || 'month'}`)}`);
      return `<div class="fx-row"><div class="fx-l"><span>${escHtml(l.name)}</span><span class="fx-muted">${escHtml(bits.join(' · '))}</span></div>` +
        `<div class="fx-r"><span class="fx-num fx-dn">${escHtml(l.principal_residual === null || l.principal_residual === undefined ? DASH : h.money(-Math.abs(l.principal_residual), { currency: l.currency }))}</span></div></div>`;
    }).join('') + basisHtml(d.liabilities.basis, h) + '</section>';
  }
  return html;
}

function estimateBanner(a, h) {
  const p = a.pending_estimate;
  if (!p) return '';
  const range = p.low !== null && p.low !== undefined && p.high !== null && p.high !== undefined ? ` (${h.money(p.low, { currency: p.currency })} – ${h.money(p.high, { currency: p.currency })})` : '';
  return `<div class="fx-note" role="status"><p>${escHtml(h.t('finance.as.estimate.banner', { amount: h.money(p.amount, { currency: p.currency }), date: h.day(p.date, 'medium') }))}${escHtml(range)}</p>` +
    `<button type="button" class="fx-btn" data-fx-as-accept="${escHtml(String(p.id))}">${escHtml(h.t('finance.as.estimate.approve'))}</button> ` +
    `<button type="button" class="fx-btn" data-fx-as-ignore="${escHtml(String(p.id))}">${escHtml(h.t('finance.as.estimate.ignore'))}</button></div>`;
}

/** The optional market indicator (SPEC 922.6): area x a price per m2 the person typed. Display only, beside the declared value; the form is how they turn it on or off. */
function indicatorBlock(a, h) {
  if (a.category !== 'real_estate' || !a.scope) return '';
  const m = a.market_indicator;
  const at = a.attributes || {};
  let out = `<h3>${escHtml(h.t('finance.as.mi.title'))}</h3>`;
  if (m) {
    out += `<div class="fx-row"><div class="fx-l"><span>${escHtml(h.t('finance.as.mi.value'))}</span><span class="fx-muted">${escHtml(m.area_m2)} m2 x ${escHtml(h.money(m.per_m2, { currency: m.currency }))}${m.source ? ' · ' + escHtml(m.source) : ''}${m.as_of ? ' · ' + escHtml(m.as_of) : ''}</span></div>` +
      `<div class="fx-r"><span class="fx-num">${escHtml(h.money(m.amount, { currency: m.currency }))}</span>${m.versus_declared_percent === null || m.versus_declared_percent === undefined ? '' : `<span class="fx-muted">${escHtml(h.t('finance.as.mi.vs', { pct: h.pct(m.versus_declared_percent / 100, { digits: 1 }) }))}</span>`}</div></div>`;
  }
  out += `<p class="fx-hint">${escHtml(h.t('finance.as.mi.note'))}</p><div class="fx-form">` +
    `<label class="fx-lbl" for="fx-as-miarea">${escHtml(h.t('finance.as.mi.area'))}</label><input id="fx-as-miarea" class="fx-field" type="number" min="0" step="0.1" inputmode="decimal" value="${escHtml(at.area_m2 === undefined ? '' : String(at.area_m2))}">` +
    `<label class="fx-lbl" for="fx-as-miprice">${escHtml(h.t('finance.as.mi.price'))}</label><input id="fx-as-miprice" class="fx-field" type="number" min="0" step="1" inputmode="decimal" value="${escHtml(at.ref_price_m2 === undefined ? '' : String(at.ref_price_m2))}">` +
    `<label class="fx-lbl" for="fx-as-misrc">${escHtml(h.t('finance.as.mi.source'))}</label><input id="fx-as-misrc" class="fx-field" maxlength="200" autocomplete="off" value="${escHtml(at.ref_price_source === undefined ? '' : String(at.ref_price_source))}">` +
    `<button type="button" class="fx-btn" data-fx-as-mi="save">${escHtml(h.t('finance.as.mi.save'))}</button>` +
    (m ? ` <button type="button" class="fx-btn" data-fx-as-mi="clear">${escHtml(h.t('finance.as.mi.clear'))}</button>` : '') + '</div>';
  return out;
}

/** The `attributes` to save for the indicator: the person's other attributes stay, the indicator keys are set or removed (`attributes` is replaced as a whole by the write). */
export function indicatorAttributes(current, form, clear) {
  const out = { ...(current || {}) };
  for (const k of ['ref_price_m2', 'ref_price_source', 'ref_price_date']) delete out[k];
  if (clear) return out;
  if (form.area !== '' && form.area !== undefined) out.area_m2 = Number(form.area);
  if (form.price !== '' && form.price !== undefined) out.ref_price_m2 = Number(form.price);
  if (form.source) out.ref_price_source = form.source;
  if (form.price !== '' && form.price !== undefined) out.ref_price_date = form.today || undefined;
  if (out.ref_price_date === undefined) delete out.ref_price_date;
  return out;
}

/** The property sheet of a `real_estate` asset (SPEC 922): purchase and gain, ownership, the linked mortgage with its rate, the declared values over time, the notes. */
function propertyCard(d, h) {
  const a = d.asset;
  if (a.category !== 'real_estate') return '';
  const line = (k, v) => `<div class="fx-row"><div class="fx-l"><span>${escHtml(h.t(k))}</span></div><div class="fx-r"><span class="fx-num">${escHtml(v)}</span></div></div>`;
  const pu = a.purchase || {};
  let html = `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.as.card.title'))}</h2></div>`;
  if (pu.price !== undefined && pu.price !== null || pu.date || pu.fees !== undefined && pu.fees !== null || pu.down_payment !== undefined && pu.down_payment !== null) {
    html += `<h3>${escHtml(h.t('finance.as.card.purchase'))}</h3>`;
    if (pu.price !== undefined && pu.price !== null) html += line('finance.as.card.price', num(pu.price, a.currency, h));
    if (pu.date) html += line('finance.as.card.date', h.day(pu.date, 'medium'));
    if (pu.fees !== undefined && pu.fees !== null) html += line('finance.as.card.fees', num(pu.fees, a.currency, h));
    if (pu.down_payment !== undefined && pu.down_payment !== null) html += line('finance.as.card.down', num(pu.down_payment, a.currency, h));
  }
  if (a.value_total !== undefined && a.value_total !== null && a.value_total !== a.value) html += line('finance.as.card.value_total', num(a.value_total, a.currency, h));
  if (a.gain !== undefined && a.gain !== null) html += line('finance.as.card.gain', `${num(a.gain, a.currency, h)} (${pct(a.gain_percent, h)})`);
  const owners = a.owners || [];
  if (owners.length) {
    const sum = owners.reduce((n, o) => n + o.share_percent, 0);
    html += `<h3>${escHtml(h.t('finance.as.card.owners'))}</h3>` + owners.map(o => `<div class="fx-row"><div class="fx-l"><span>${escHtml(o.person)}</span></div><div class="fx-r"><span class="fx-num">${escHtml(pct(o.share_percent, h))}</span></div></div>`).join('');
    if (sum < 99.995) html += line('finance.as.card.others', pct(100 - sum, h));
  }
  const debts = ((d.liabilities && d.liabilities.liabilities) || []).filter(l => (l.asset_ids || []).includes(a.id));
  for (const l of debts) {
    html += `<h3>${escHtml(h.t('finance.as.card.mortgage'))}: ${escHtml(l.name)}</h3>`;
    if (l.principal_residual !== undefined && l.principal_residual !== null) html += line('finance.as.card.residual', num(l.principal_residual, l.currency, h));
    if (l.principal_initial !== undefined && l.principal_initial !== null) html += line('finance.as.card.initial', num(l.principal_initial, l.currency, h));
    if (l.rate_annual !== undefined && l.rate_annual !== null) html += line('finance.as.card.rate', `${l.rate_annual}%${l.rate_kind ? ' ' + h.t(`finance.as.rate.${l.rate_kind}`) : ''}`);
    if (l.instalment) html += line('finance.as.card.instalment', `${h.money(l.instalment, { currency: l.currency })}/${h.t(`finance.as.every.${l.instalment_every || 'month'}`)}`);
    if (l.next_due) html += line('finance.as.card.next_due', h.day(l.next_due, 'medium'));
    if (l.maturity_date) html += line('finance.as.card.maturity', h.day(l.maturity_date, 'medium'));
  }
  if (debts.length && a.equity !== undefined && a.equity !== null) html += line('finance.as.card.equity', num(a.equity, a.currency, h));
  const vals = ((d.valuations && d.valuations.valuations) || []).filter(v => v.accepted).slice().sort((x, y) => String(x.date).localeCompare(String(y.date)));
  const pts = vals.map(v => ({ date: v.date, value: v.amount }));
  if (pu.price && pu.date && !vals.some(v => v.date <= pu.date)) pts.unshift({ date: pu.date, value: pu.price });
  const chart = lineArea(pts, { fmt: v => h.money(v, { currency: a.currency }), label: h.t('finance.as.card.chart'), gid: 'fxas' });
  if (chart) html += `<h3>${escHtml(h.t('finance.as.card.chart'))}</h3>${String(chart)}`;
  html += indicatorBlock(a, h);
  const attrs = Object.entries(a.attributes || {});
  if (attrs.length) html += `<h3>${escHtml(h.t('finance.as.card.details'))}</h3>` + attrs.map(([k, v]) => `<div class="fx-row"><div class="fx-l"><span>${escHtml(k.replace(/_/g, ' '))}</span></div><div class="fx-r"><span class="fx-num">${escHtml(String(v))}</span></div></div>`).join('');
  if (a.notes) html += `<h3>${escHtml(h.t('finance.as.card.notes'))}</h3><p class="fx-muted">${escHtml(a.notes)}</p>`;
  return html + '</section>';
}

/**
 * «Use of the property»: residence, let, for sale. A let property is an investment: the form takes how it is let (fixed rent, short-term stays or both),
 * since when, the account that receives the income and the words that platform payouts carry. Saving it proposes the matching movements; nothing counts until
 * the person confirms it (the movements list below). Only for a real-estate asset the person has in the ERI store.
 */
function registerCard(d, h) {
  const a = d.asset;
  if (a.category !== 'real_estate' || !a.scope) return '';
  const r = a.rental || {};
  const opt = (v, label, sel) => `<option value="${escHtml(v)}"${sel ? ' selected' : ''}>${escHtml(label)}</option>`;
  const accts = ((d.accounts && d.accounts.accounts) || []);
  const linked = (a.links && a.links.accounts) || [];
  const cur = r.rent_account || linked[0] || '';
  const kw = (r.income_keywords || []).join(', ');
  const let_ = a.subtype === 'rental';
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.as.reg.title'))}</h2></div><div class="fx-form">` +
    `<label class="fx-lbl" for="fx-as-ruse">${escHtml(h.t('finance.as.reg.use'))}</label><select id="fx-as-ruse" class="fx-field">${String(opt('', DASH, !a.subtype))}${String(SUBTYPES.map(c => opt(c, h.t(`finance.as.sub.${c}`), c === a.subtype)).join(''))}</select>` +
    `<p class="fx-hint">${escHtml(h.t('finance.as.reg.invest_hint'))}</p>` +
    `<label class="fx-lbl" for="fx-as-rmode">${escHtml(h.t('finance.as.reg.howlet'))}</label><select id="fx-as-rmode" class="fx-field">${String(RENT_MODES.map(m => opt(m, h.t(`finance.as.reg.mode.${m}`), m === (r.mode || 'fixed'))).join(''))}</select>` +
    `<label class="fx-lbl" for="fx-as-rsince">${escHtml(h.t('finance.as.reg.since'))}</label><input id="fx-as-rsince" class="fx-field" type="date" value="${escHtml(r.lease_start || '')}">` +
    `<label class="fx-lbl" for="fx-as-rrent">${escHtml(h.t('finance.as.reg.rent'))}</label><input id="fx-as-rrent" class="fx-field" type="number" min="0" step="0.01" inputmode="decimal" value="${escHtml(r.rent_expected_monthly === undefined ? '' : String(r.rent_expected_monthly))}">` +
    `<label class="fx-lbl" for="fx-as-rday">${escHtml(h.t('finance.as.reg.day'))}</label><input id="fx-as-rday" class="fx-field" type="number" min="1" max="31" inputmode="numeric" value="${escHtml(r.rent_day === undefined ? '' : String(r.rent_day))}">` +
    `<label class="fx-lbl" for="fx-as-racct">${escHtml(h.t('finance.as.reg.account'))}</label><select id="fx-as-racct" class="fx-field">${String(opt('', h.t('finance.as.reg.no_account'), !cur))}${String(accts.map(x => opt(x.id, x.name, x.id === cur)).join(''))}</select>` +
    `<label class="fx-lbl" for="fx-as-rkw">${escHtml(h.t('finance.as.reg.keywords'))}</label><input id="fx-as-rkw" class="fx-field" maxlength="400" autocomplete="off" value="${escHtml(kw)}">` +
    `<p class="fx-hint">${escHtml(h.t('finance.as.reg.keywords_hint'))}</p>` +
    `<button type="button" class="fx-btn" data-fx-as-reg="${let_ ? 'let' : 'plain'}">${escHtml(h.t('finance.as.reg.save'))}</button></div></section>`;
}

/** The ordered writes that register a use: the block first, then the keyword rules (short-term income), then the account (the rest of its credits is fixed rent). */
export function registerOps(assetId, form) {
  const ops = [];
  const sub = form.use || '';
  const args = { asset: assetId, subtype: sub };
  const mode = form.mode || 'fixed';
  if (sub === 'rental') {
    const rental = { mode };
    if (form.since) rental.lease_start = form.since;
    if (form.rent !== '' && form.rent !== undefined && form.rent !== null) rental.rent_expected_monthly = form.rent;
    if (form.day) rental.rent_day = form.day;
    if (form.account) rental.rent_account = form.account;
    const kws = String(form.keywords || '').split(',').map(x => x.trim().toLowerCase()).filter(Boolean);
    if (kws.length) rental.income_keywords = kws;
    args.rental = rental;
    ops.push(['asset_update', args]);
    if (form.account) {
      if (mode !== 'fixed') for (const k of kws) ops.push(['asset_rule_set', { asset: assetId, account: form.account, contains: k, cost_kind: 'rent_short' }]);
      ops.push(['asset_account_default', { asset: assetId, account: form.account, cost_kind: mode === 'short_term' ? 'rent_short' : 'rent' }]);
    }
  } else {
    args.rental = null;
    ops.push(['asset_update', args]);
  }
  return ops;
}

function profitCard(p, a, h) {
  if (!p) return '';
  const warnHtml = (p.meta.warnings || []).map(w => `<p class="fx-hint">${escHtml(w)}</p>`).join('');
  const line = (k, v) => `<div class="fx-row"><div class="fx-l"><span>${escHtml(h.t(k))}</span></div><div class="fx-r"><span class="fx-num">${escHtml(v)}</span></div></div>`;
  const vs = p.versus_expected === null || p.versus_expected === undefined ? DASH : h.pct(p.versus_expected, { digits: 1 });
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.as.rental.title'))}</h2><span class="fx-muted">${escHtml(p.date_from)} → ${escHtml(p.date_to)}</span></div>` +
    line('finance.as.rental.received', num(p.rent_received, p.currency, h)) + line('finance.as.rental.noi', num(p.noi, p.currency, h)) +
    line('finance.as.yield.gross', pct(p.gross_yield, h)) + line('finance.as.yield.net', pct(p.net_yield, h)) + line('finance.as.cash_on_cash', pct(p.cash_on_cash, h)) +
    line('finance.as.rental.vs_expected', vs) +
    (p.vacancy_months && p.vacancy_months.length ? `<p class="fx-hint">${escHtml(h.t('finance.as.rental.vacancy', { months: p.vacancy_months.join(', ') }))}</p>` : '') +
    analysisBlock(p, h) +
    `<p class="fx-hint">${escHtml(h.t('finance.as.tx.counted', { yes: p.n_confirmed, no: p.n_unconfirmed }))}</p>${warnHtml}${String(basisHtml(p.basis, h))}</section>`;
}

/** The analysis of the whole period (SPEC 922.5): income by source, month by month, what is left after the loan, the yields on the purchase price. Absent figures are dashes. */
function analysisBlock(p, h) {
  const has = v => v !== null && v !== undefined;
  const line = (k, v) => `<div class="fx-row"><div class="fx-l"><span>${escHtml(h.t(k))}</span></div><div class="fx-r"><span class="fx-num">${escHtml(v)}</span></div></div>`;
  let out = '';
  const src = Object.entries(p.income_by_kind || {});
  if (src.length) out += `<h3>${escHtml(h.t('finance.as.an.by_source'))}</h3>` + src.map(([k, v]) => line(`finance.as.ck.${k}`, h.money(v, { currency: p.currency }))).join('');
  const cost = Object.entries(p.costs_by_kind || {});
  if (cost.length) out += `<h3>${escHtml(h.t('finance.as.an.costs'))}</h3>` + cost.map(([k, v]) => line(`finance.as.ck.${k}`, h.money(v, { currency: p.currency }))).join('');
  if (has(p.monthly_avg_noi)) out += line('finance.as.an.avg', h.money(p.monthly_avg_noi, { currency: p.currency })) + `<p class="fx-hint">${escHtml(h.t('finance.as.an.avg_hint'))}</p>`;
  if (has(p.financing)) out += line('finance.as.an.financing', h.money(p.financing, { currency: p.currency })) + line('finance.as.an.cash_flow', num(p.cash_flow, p.currency, h));
  if (has(p.gross_yield_purchase)) out += line('finance.as.an.y_purchase', pct(p.gross_yield_purchase, h));
  if (has(p.net_yield_purchase)) out += line('finance.as.an.yn_purchase', pct(p.net_yield_purchase, h));
  if (has(p.months) && has(p.months_with_income)) out += line('finance.as.an.months_income', h.t('finance.as.an.months_value', { yes: p.months_with_income, all: p.months }));
  const m = (p.monthly || []).slice(-24);
  if (m.length) {
    out += `<h3>${escHtml(h.t('finance.as.an.monthly'))}</h3>` + bars(m.map(x => ({ label: x.month.slice(2), income: x.income, expenses: x.costs })), { fmt: v => h.money(v, { currency: p.currency }), label: h.t('finance.as.an.monthly') }) +
      dataTable({ caption: h.t('finance.as.an.table'), columns: ['', h.t('finance.as.rental.received'), h.t('finance.as.an.costs'), h.t('finance.as.rental.noi')], rows: m.map(x => [x.month, h.money(x.income, { currency: p.currency }), h.money(x.costs, { currency: p.currency }), h.money(x.net, { currency: p.currency })]) });
  }
  if (out && (p.income_by_kind || {}).rent_short !== undefined) out += `<p class="fx-hint">${escHtml(h.t('finance.as.an.no_occupancy'))}</p>`;
  return out;
}

const kindOptions = (h, sel) => [...INCOME_KINDS, ...COST_KINDS].map(k => `<option value="${escHtml(k)}"${k === sel ? ' selected' : ''}>${escHtml(h.t(`finance.as.ck.${k}`))}</option>`).join('');

function ruleForm(h) {
  return `<div class="fx-form"><h3>${escHtml(h.t('finance.as.rule.title'))}</h3>` +
    `<label class="fx-lbl" for="fx-as-rltext">${escHtml(h.t('finance.as.rule.text'))}</label><input id="fx-as-rltext" class="fx-field" maxlength="40" autocomplete="off">` +
    `<label class="fx-lbl" for="fx-as-rlkind">${escHtml(h.t('finance.as.rule.kind'))}</label><select id="fx-as-rlkind" class="fx-field">${String(kindOptions(h, 'condominium'))}</select>` +
    `<button type="button" class="fx-btn" data-fx-as-rule>${escHtml(h.t('finance.as.rule.add'))}</button></div>`;
}

function txCard(t, h) {
  if (!t || !t.transactions.length) return '';
  const pending = t.transactions.filter(x => !x.confirmed).length;
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.as.tx.title'))}</h2>` +
    (pending ? `<button type="button" class="fx-btn" data-fx-as-confirm>${escHtml(h.t('finance.as.tx.confirm_all', { count: pending }))}</button>` : '') + `</div>` +
    t.transactions.slice(0, 40).map(x => `<div class="fx-row"><div class="fx-l"><span>${escHtml(x.description || DASH)}</span><span class="fx-muted">${escHtml(x.day ? h.day(x.day, 'medium') : DASH)} · ${escHtml(x.cost_kind)}</span>` +
      (x.confirmed ? '' : `<span class="fx-chip fx-chip-warn">${escHtml(h.t('finance.as.tx.unconfirmed'))}</span>`) + `</div><div class="fx-r"><span class="fx-num">${escHtml(x.amount === null || x.amount === undefined ? DASH : h.money(x.amount))}</span>` +
      `<select class="fx-field" id="fx-as-mk-${escHtml(x.id)}" aria-label="${escHtml(h.t('finance.as.tx.mark'))}">${String(kindOptions(h, x.cost_kind))}</select>` +
      `<button type="button" class="fx-btn" data-fx-as-mark="${escHtml(x.id)}">${escHtml(h.t('finance.as.tx.mark_go'))}</button></div></div>`).join('') + '</section>';
}

function ruleCard(d, h) {
  const a = d.asset;
  return a.category === 'real_estate' && a.scope ? `<section class="fx-card">${String(ruleForm(h))}</section>` : '';
}

function docsCard(docs, recon, h) {
  const rows = (docs && docs.documents) || [];
  if (!rows.length) return '';
  const pairs = (recon && recon.pairs) || [];
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.as.docs.title'))}</h2></div>` + rows.map(d => {
    if (!d.available) return `<div class="fx-row"><div class="fx-l"><span class="fx-muted">${escHtml(h.t('finance.as.docs.unavailable'))}</span></div></div>`;
    const stateHtml = d.state === 'paid' ? `<span class="fx-chip fx-chip-ok">${escHtml(h.t('finance.as.docs.invoice_paid', { date: d.paid_on ? h.day(d.paid_on, 'medium') : DASH }))}</span>`
      : d.state === 'unpaid' ? `<span class="fx-chip fx-chip-warn">${escHtml(h.t('finance.as.docs.invoice_unpaid'))}</span>` : '';
    const pair = pairs.find(p => p.document_id === d.id);
    const markHtml = pair ? `<button type="button" class="fx-btn" data-fx-as-pay="${escHtml(d.id)}|${escHtml(pair.transaction_id)}">${escHtml(h.t('finance.as.docs.mark_paid'))}</button>` : '';
    return `<div class="fx-row"><div class="fx-l"><span>${escHtml(d.title || d.id)}</span><span class="fx-muted">${escHtml(h.t(`finance.as.docs.role.${d.role}`))}</span>${stateHtml}</div>` +
      `<div class="fx-r"><span class="fx-num">${escHtml(d.amount === null || d.amount === undefined ? DASH : h.money(d.amount))}</span>${markHtml}</div></div>`;
  }).join('') + '</section>';
}

function attachCard(a, h) {
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.as.attach.title'))}</h2></div><p class="fx-muted">${escHtml(h.t('finance.as.attach.body'))}</p>` +
    `<div class="fx-form"><label class="fx-lbl" for="fx-as-asub">${escHtml(h.t('finance.as.f.subtype'))}</label><select id="fx-as-asub" class="fx-field"><option value="">—</option>` +
    (a.category === 'real_estate' ? SUBTYPES.map(c => `<option value="${escHtml(c)}">${escHtml(h.t(`finance.as.sub.${c}`))}</option>`).join('') : '') + '</select>' +
    `<button type="button" class="fx-btn" data-fx-as-attach="${escHtml(a.id)}" data-fx-as-aname="${escHtml(a.name)}" data-fx-as-acat="${escHtml(a.category)}" data-fx-as-accy="${escHtml(a.currency)}">${escHtml(h.t('finance.as.attach.go'))}</button></div></section>`;
}

function estimatesCard(p, h) {
  const rows = (p && p.providers) || [];
  if (!p || !p.enabled || !rows.length) return '';
  const health = x => (x.health ? `<span class="fx-chip${x.health.state === 'ok' ? ' fx-chip-ok' : ' fx-chip-warn'}">${escHtml(h.t(`finance.as.prov.${x.health.state}`))}</span>` : '');
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.as.prov.title'))}</h2></div><p class="fx-muted">${escHtml(h.t('finance.as.prov.body'))}</p>` + rows.map(x =>
    `<div class="fx-row"><div class="fx-l"><span>${escHtml(x.id)}</span><span class="fx-muted">${escHtml(h.t('finance.as.prov.needs', { needs: (x.needs || []).join(', ') }))}</span>` +
    (x.suggested ? `<span class="fx-chip">${escHtml(h.t('finance.as.prov.suggested'))}</span>` : '') + health(x) + `</div>` +
    `<div class="fx-r"><button type="button" class="fx-btn" data-fx-as-est="${escHtml(x.id)}|${x.on ? 'off' : 'on'}">${escHtml(h.t(x.on ? 'finance.as.prov.turn_off' : 'finance.as.prov.turn_on'))}</button></div></div>`).join('') +
    (rows.some(x => x.on) ? `<button type="button" class="fx-btn" data-fx-as-refresh>${escHtml(h.t('finance.as.prov.refresh'))}</button>` : '') + '</section>';
}

/** One asset's page. `d` = `{ asset, valuations, profitability, transactions, documents, reconciliation }` (each may be null). */
export function renderDetail(d, st, h) {
  const a = d.asset;
  const kind = a.value_kind === 'estimate' ? h.t('finance.as.kind.estimate') : h.t('finance.as.kind.declared');
  let html = `<section class="fx-card"><div class="fx-grp"><button type="button" class="fx-btn" data-fx-as-back>${escHtml(h.t('finance.as.back'))}</button><h2>${escHtml(a.name)}</h2></div>` +
    `<p class="fx-muted">${escHtml(cat(a.category, h))}${a.subtype ? ' · ' + escHtml(h.t(`finance.as.sub.${a.subtype}`)) : ''}${a.my_share_percent && a.my_share_percent < 100 ? ' · ' + escHtml(h.t('finance.as.share', { pct: a.my_share_percent })) : ''}</p>` +
    `<div class="fx-grp fx-grp-h"><h3>${escHtml(h.t('finance.as.val'))}</h3><span class="fx-num">${escHtml(num(a.value, a.currency, h))}</span></div>` +
    `<p class="fx-muted">${escHtml(a.value_as_of ? h.t('finance.as.asof', { date: h.day(a.value_as_of, 'medium') }) : h.t('finance.as.novalue'))} · ${escHtml(kind)}${a.stale ? ` · ${escHtml(h.t('finance.as.overdue'))}` : ''}</p>` +
    note(st) + (a.scope ? estimateBanner(a, h) : '');
  if (a.debt !== null && a.debt !== undefined) {
    html += `<div class="fx-row"><div class="fx-l"><span>${escHtml(h.t('finance.as.debt'))}</span></div><div class="fx-r"><span class="fx-num fx-dn">${escHtml(num(a.debt, a.currency, h))}</span></div></div>` +
      `<div class="fx-row"><div class="fx-l"><span>${escHtml(h.t('finance.as.equity'))}</span></div><div class="fx-r"><span class="fx-num">${escHtml(num(a.equity, a.currency, h))}</span></div></div>` +
      `<div class="fx-row"><div class="fx-l"><span>${escHtml(h.t('finance.as.ltv'))}</span></div><div class="fx-r"><span class="fx-num">${escHtml(pct(a.ltv, h))}</span></div></div>`;
  }
  // a Wealthfolio asset with no ERI details yet has no `scope`: every write would be refused (404), so the controls are not offered
  const formHtml = a.scope ? `<div class="fx-form"><h3>${escHtml(h.t('finance.as.setvalue.title'))}</h3>` +
    `<label class="fx-lbl" for="fx-as-amt">${escHtml(h.t('finance.as.f.value'))}</label><input id="fx-as-amt" class="fx-field" type="number" min="0" step="0.01" inputmode="decimal" autocomplete="off">` +
    `<label class="fx-lbl" for="fx-as-vdate">${escHtml(h.t('finance.as.f.date'))}</label><input id="fx-as-vdate" class="fx-field" type="date">` +
    `<label class="fx-lbl" for="fx-as-vnote">${escHtml(h.t('finance.as.setvalue.note'))}</label><input id="fx-as-vnote" class="fx-field" maxlength="200" autocomplete="off">` +
    `<button type="button" class="fx-btn" data-fx-as-setvalue>${escHtml(h.t('finance.as.setvalue.save'))}</button></div>` : '';
  html += `${formHtml}</section>`;
  const vals = (d.valuations && d.valuations.valuations) || [];
  if (vals.length) {
    html += `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.as.history'))}</h2></div>` + vals.slice(0, 30).map(v =>
      `<div class="fx-row"><div class="fx-l"><span>${escHtml(h.day(v.date, 'medium'))}</span><span class="fx-muted">${escHtml(v.source)}</span>` +
      (v.kind === 'estimate' ? `<span class="fx-chip">${escHtml(h.t('finance.as.kind.estimate'))}</span>` : '') + (v.accepted ? '' : `<span class="fx-chip fx-chip-warn">${escHtml(h.t('finance.as.estimate.pending'))}</span>`) +
      `</div><div class="fx-r"><span class="fx-num">${escHtml(h.money(v.amount, { currency: v.currency }))}</span></div></div>`).join('') + basisHtml(d.valuations.basis, h) + '</section>';
  }
  html += registerCard(d, h) + propertyCard(d, h);
  if (a.category === 'real_estate') html += returnCard(d.ret, a, h);
  if (a.subtype === 'rental') html += profitCard(d.profitability, a, h);
  html += (a.scope ? '' : attachCard(a, h)) + (a.scope ? estimatesCard(d.providers, h) : '') + txCard(d.transactions, h) + ruleCard(d, h) + docsCard(d.documents, d.reconciliation, h);
  return html;
}

/** The co-owned assets in the household screen (SPEC 922.3): names, category and share-weighted values; an owner who did not agree has no figure. */
export function renderHouseholdAssets(rows, h) {
  if (!rows || !rows.length) return '';
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.as.hh.title'))}</h2></div>` + rows.map(a =>
    `<div class="fx-row"><div class="fx-l"><span>${escHtml(a.name)}</span><span class="fx-muted">${escHtml(cat(a.category, h))}</span>` +
    a.owners.map(o => `<span class="fx-muted">${escHtml(o.person)}: ${escHtml(o.shared ? (o.value === null || o.value === undefined ? DASH : h.money(o.value, { currency: a.currency })) : h.t('finance.as.hh.not_shared'))}</span>`).join('') +
    `</div><div class="fx-r"><span class="fx-num">${escHtml(a.counted === null || a.counted === undefined ? DASH : h.money(a.counted, { currency: a.currency }))}</span></div></div>`).join('') + '</section>';
}

/**
 * The actions. `get(name, params)` reads, `client.post(name, body)` writes (`assets/write`), `reload()` repaints from the server.
 * Every write is one `assets/write`; a refusal (409: the data moved) says so and reloads.
 */
export function createAssetsTab({ client, st, h, get, reload }) {
  const say = m => { st.as = st.as || {}; st.as.msg = m; };
  const val = id => { const n = typeof document !== 'undefined' ? document.getElementById(id) : null; return n ? n.value : ''; };
  async function write(operation, args) {
    try {
      const r = await client.post('assets/write', { operation, args });
      say(r && r.message ? r.message : h.t('finance.as.saved'));
    } catch (e) {
      say(e && e.status === 409 ? h.t('finance.as.moved') : (e && e.message) || h.t('finance.as.failed'));
    }
    await reload();
  }
  /** Several writes in order; the first refusal stops the rest, one repaint at the end. */
  async function writeMany(ops, okMessage) {
    try {
      for (const [operation, args] of ops) await client.post('assets/write', { operation, args });
      say(okMessage || h.t('finance.as.saved'));
    } catch (e) {
      say(e && e.status === 409 ? h.t('finance.as.moved') : (e && e.message) || h.t('finance.as.failed'));
    }
    await reload();
  }
  async function loadExtra(id) {
    const safe = async (name, params) => { try { return await get(name, params); } catch (e) { if (e && e.name === 'AbortError') throw e; return null; } };
    const base = `assets/${encodeURIComponent(id)}`;
    const asset = (await get(base)).asset;
    st.as = st.as || {};
    st.as.attrs = asset.attributes || {};
    st.as.purchase = asset.purchase || null;      // the purchase block is replaced as a whole: the line editor sends the rest back          // the write replaces `attributes` as a whole: the form sends the others back
    const out = { asset, valuations: await safe(`${base}/valuations`), liabilities: await safe('liabilities'), profitability: null, transactions: await safe(`${base}/transactions`),
      documents: await safe(`${base}/documents`), reconciliation: null };
    out.ret = asset.category === 'real_estate' ? await safe(`${base}/return`) : null;
    out.accounts = asset.scope && asset.category === 'real_estate' ? await safe('accounts') : null;
    out.providers = asset.scope ? await safe('assets/providers', { category: asset.category, asset: id }) : null;
    if (asset.subtype === 'rental') {
      const r = asset.rental || {};
      const from = r.lease_start || (asset.purchase && asset.purchase.date) || '';           // from the start of the lease (or the purchase) to today
      out.profitability = await safe(`${base}/profitability`, from ? { from } : undefined);
    }
    if (out.documents && out.documents.documents.length) out.reconciliation = await safe('assets/reconciliation', { asset: id });
    return out;
  }
  function handle(e) {
    const q = sel => e.target.closest(sel);
    let n;
    st.as = st.as || {};
    if ((n = q('[data-fx-as-open]'))) { st.as.open = n.dataset.fxAsOpen; st.as.form = false; st.as.msg = ''; reload(); }
    else if (q('[data-fx-as-back]')) { st.as.open = null; st.as.msg = ''; reload(); }
    else if (q('[data-fx-as-add]')) { st.as.form = !st.as.form; reload(); }
    else if (q('[data-fx-as-cancel]')) { st.as.form = false; reload(); }
    else if (q('[data-fx-as-save]')) {
      const args = { name: val('fx-as-name').trim(), category: val('fx-as-cat'), currency: val('fx-as-ccy').trim().toUpperCase() };
      if (val('fx-as-sub')) args.subtype = val('fx-as-sub');
      if (val('fx-as-val')) { args.value = val('fx-as-val'); if (val('fx-as-date')) args.value_date = val('fx-as-date'); }
      st.as.form = false;
      write('asset_create', args);
    }
    else if (q('[data-fx-as-setvalue]')) { const args = { asset: st.as.open, amount: val('fx-as-amt') }; if (val('fx-as-vdate')) args.date = val('fx-as-vdate'); if (val('fx-as-vnote').trim()) args.note = val('fx-as-vnote').trim(); write('asset_set_value', args); }
    else if (q('[data-fx-as-reg]')) {
      const num = id => val(id).trim();
      writeMany(registerOps(st.as.open, { use: val('fx-as-ruse'), mode: val('fx-as-rmode'), since: val('fx-as-rsince'), rent: num('fx-as-rrent'), day: num('fx-as-rday'),
        account: val('fx-as-racct'), keywords: val('fx-as-rkw') }), h.t('finance.as.reg.proposed'));
    }
    else if ((n = q('[data-fx-as-mark]'))) write('asset_link_transaction', { asset: st.as.open, transactions: [n.dataset.fxAsMark], cost_kind: val(`fx-as-mk-${n.dataset.fxAsMark}`) });
    else if ((n = q('[data-fx-as-mi]'))) {
      const clear = n.dataset.fxAsMi === 'clear';
      write('asset_update', { asset: st.as.open, attributes: indicatorAttributes(st.as.attrs, { area: val('fx-as-miarea').trim(), price: val('fx-as-miprice').trim(), source: val('fx-as-misrc').trim(), today: new Date().toISOString().slice(0, 10) }, clear) });
    }
    else if (q('[data-fx-rt-pl-add]')) write('asset_update', purchaseLinesArgs(st.as.open, st.as.purchase, { add: { kind: val('fx-rt-pk'), amount: val('fx-rt-pa'), date: val('fx-rt-pd') } }));
    else if ((n = q('[data-fx-rt-pl-set]'))) write('asset_update', purchaseLinesArgs(st.as.open, st.as.purchase, { price: Number(n.dataset.fxRtPlSet), amount: val(`fx-rt-pl-${n.dataset.fxRtPlSet}`) }));
    else if ((n = q('[data-fx-rt-pl-del]'))) write('asset_update', purchaseLinesArgs(st.as.open, st.as.purchase, { remove: Number(n.dataset.fxRtPlDel) }));
    else if (q('[data-fx-rt-ln-add]')) write('asset_line_set', datedLineArgs(st.as.open, { section: val('fx-rt-ls'), kind: val('fx-rt-lk'), amount: val('fx-rt-la'), date: val('fx-rt-ld'), every: val('fx-rt-le'), until: val('fx-rt-lu'), note: val('fx-rt-ln').trim() }));
    else if ((n = q('[data-fx-rt-ln-del]'))) write('asset_line_set', { asset: st.as.open, delete_line: Number(n.dataset.fxRtLnDel) });
    else if (q('[data-fx-as-rule]')) write('asset_rule_set', { asset: st.as.open, contains: val('fx-as-rltext').trim(), cost_kind: val('fx-as-rlkind') });
    else if ((n = q('[data-fx-as-accept]'))) write('asset_accept_estimate', { asset: st.as.open, valuation_id: Number(n.dataset.fxAsAccept) });
    else if ((n = q('[data-fx-as-ignore]'))) write('asset_ignore_estimate', { asset: st.as.open, valuation_id: Number(n.dataset.fxAsIgnore) });
    else if ((n = q('[data-fx-as-attach]'))) {
      const args = { name: n.dataset.fxAsAname, category: n.dataset.fxAsAcat, currency: n.dataset.fxAsAccy, provider_asset_id: n.dataset.fxAsAttach };
      if (val('fx-as-asub')) args.subtype = val('fx-as-asub');
      write('asset_create', args);
    }
    else if ((n = q('[data-fx-as-est]'))) { const [provider, to] = n.dataset.fxAsEst.split('|'); write('asset_estimate_setting', { asset: st.as.open, provider, enabled: to === 'on' }); }
    else if (q('[data-fx-as-refresh]')) write('asset_refresh_estimates', { asset: st.as.open });
    else if (q('[data-fx-as-confirm]')) write('asset_confirm_links', { asset: st.as.open });
    else if ((n = q('[data-fx-as-pay]'))) { const [document, transaction] = n.dataset.fxAsPay.split('|'); write('asset_confirm_payment', { asset: st.as.open, document, transaction }); }
    else return false;
    return true;
  }
  return { handle, loadExtra, write, writeMany, COST_KINDS };
}
