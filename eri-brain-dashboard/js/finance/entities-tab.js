// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (web), participations and companies («Beni», SPEC 926): the list of entities and invitations, one entity's page (register as a chart
 * with its table, members, what it holds), and the blocks of a stake inside an asset's page (stake percent, cost basis, returns, shareholder loans).
 *
 * Shown only where the server declares `entities` (FINANCE_ENTITIES_ENABLED). Every write is a direct edit of the person's own data through
 * `assets/write` (the agent asks a phone card instead). Nothing here computes money: it draws what the server answered, and a figure the server did
 * not give (`null`) is a dash, never a zero. Nobody's name or amount leaves the screen: a row of another member is what the server said it is.
 * Pure `render*` (markup) + `createEntitiesTab` (the actions, the DOM read at click time).
 */
import { escHtml } from './esc.js';
import { basisHtml } from './screens.js';
import { colorAt, dataTable } from './charts.js';

const DASH = '—';
const KINDS = ['company', 'vehicle', 'partnership', 'other'];
const METHODS = ['stake_value', 'net_equity', 'historical_cost'];
const HOLDERS = ['me', 'eri_member', 'external', 'treasury'];

/** The server declares participations. */
export function hasEntities(assets) { return !!(assets && assets.meta && assets.meta.capabilities && assets.meta.capabilities.entities === true); }

const note = st => (st && st.en && st.en.msg ? `<p class="fx-hint" role="status">${escHtml(st.en.msg)}</p>` : '');
const num = (v, ccy, h) => (v === null || v === undefined ? DASH : h.money(v, { currency: ccy }));
const pc = (v, h) => (v === null || v === undefined ? DASH : h.pct(v / 100, { digits: 1, signed: false }));
const line = (label, value, cls = '') => `<div class="fx-row"><div class="fx-l"><span>${escHtml(label)}</span></div><div class="fx-r"><span class="fx-num ${String(cls)}">${escHtml(value)}</span></div></div>`;
const kindLabel = (k, h) => (KINDS.includes(k) ? h.t(`finance.en.kind.${k}`) : k);

/** A stacked bar of the register, with a text alternative and the same numbers as a table (never colour alone: each segment is also in the table). */
export function registerChart(rows, unlisted, name, h) {
  const items = (rows || []).filter(r => typeof r.percent === 'number' && r.percent > 0);
  if (!items.length) return '';
  let x = 0;
  const segHtml = items.map((r, i) => {
    const w = Math.max(0, Math.min(100, r.percent));
    const out = `<rect x="${Number((x * 4).toFixed(2))}" y="0" width="${Number((w * 4).toFixed(2))}" height="22" fill="${escHtml(colorAt(i))}"/>`;
    x += w;
    return out;
  }).join('');
  const restHtml = unlisted > 0 ? `<rect x="${Number((x * 4).toFixed(2))}" y="0" width="${Number((unlisted * 4).toFixed(2))}" height="22" fill="none" stroke="var(--t3)" stroke-dasharray="4 3"/>` : '';
  const label = h.t('finance.en.chart', { name, summary: items.map(r => `${r.holder_label} ${r.percent}%`).join(', ') + (unlisted > 0 ? `, ${h.t('finance.en.unlisted', { pct: unlisted })}` : '') });
  return `<svg class="fx-chart" viewBox="0 0 400 22" width="100%" role="img" aria-label="${escHtml(label)}">${segHtml}${restHtml}</svg>` +
    dataTable({ caption: h.t('finance.en.register'), columns: [h.t('finance.en.col.holder'), h.t('finance.en.col.kind'), h.t('finance.en.col.percent')],
      rows: items.map(r => [r.holder_label, h.t(`finance.en.holder.${r.kind}`), pc(r.percent, h)]).concat(unlisted > 0 ? [[h.t('finance.en.unlisted', { pct: unlisted }), DASH, pc(unlisted, h)]] : []) });
}

function addForm(h) {
  const opt = (v, label, sel) => `<option value="${escHtml(v)}"${sel ? ' selected' : ''}>${escHtml(label)}</option>`;
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.en.add'))}</h2></div><div class="fx-form">` +
    `<label class="fx-lbl" for="fx-en-name">${escHtml(h.t('finance.en.f.name'))}</label><input id="fx-en-name" class="fx-field" maxlength="120" autocomplete="off">` +
    `<label class="fx-lbl" for="fx-en-kind">${escHtml(h.t('finance.en.f.kind'))}</label><select id="fx-en-kind" class="fx-field">${String(KINDS.map(k => opt(k, h.t(`finance.en.kind.${k}`), k === 'company')).join(''))}</select>` +
    `<label class="fx-lbl" for="fx-en-ccy">${escHtml(h.t('finance.en.f.currency'))}</label><input id="fx-en-ccy" class="fx-field" maxlength="3" value="EUR" autocomplete="off">` +
    `<label class="fx-lbl" for="fx-en-eq">${escHtml(h.t('finance.en.f.equity'))}</label><input id="fx-en-eq" class="fx-field" type="number" step="0.01" inputmode="decimal" autocomplete="off">` +
    `<label class="fx-lbl" for="fx-en-mine">${escHtml(h.t('finance.en.f.mypercent'))}</label><input id="fx-en-mine" class="fx-field" type="number" min="0" max="100" step="0.0001" inputmode="decimal" autocomplete="off">` +
    `<button type="button" class="fx-btn" data-fx-en-save>${escHtml(h.t('finance.en.f.save'))}</button> <button type="button" class="fx-btn" data-fx-en-cancel>${escHtml(h.t('finance.en.f.cancel'))}</button>` +
    `</div></section>`;
}

/** The list: one row per entity, the invitations first with Accept, and the add button. `d` = `Entities` (or null). */
export function renderEntities(d, st, h) {
  if (!d) return '';
  const rows = d.entities || [];
  const invites = rows.filter(e => e.accepted === false);
  const mine = rows.filter(e => e.accepted !== false);
  let html = `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.en.title'))}</h2><button type="button" class="fx-btn" data-fx-en-add>${escHtml(h.t('finance.en.add'))}</button></div>${note(st)}`;
  html += invites.map(e => `<div class="fx-row"><div class="fx-l"><span>${escHtml(e.name)}</span><span class="fx-chip fx-chip-warn">${escHtml(h.t('finance.en.invited'))}</span></div>` +
    `<div class="fx-r"><button type="button" class="fx-btn" data-fx-en-accept="${escHtml(e.id)}">${escHtml(h.t('finance.en.accept'))}</button> <button type="button" class="fx-btn" data-fx-en-decline="${escHtml(e.id)}">${escHtml(h.t('finance.en.decline'))}</button></div></div>`).join('');
  html += mine.length ? mine.map(e => {
    const me = (e.register || []).find(r => r.kind === 'me');
    return `<button type="button" class="fx-row fx-rowbtn" data-fx-en-open="${escHtml(e.id)}"><div class="fx-l"><span>${escHtml(e.name)}</span><span class="fx-muted">${escHtml(kindLabel(e.kind, h))} · ${escHtml(h.t(`finance.en.role.${e.role}`))}${e.status === 'closed' ? ' · ' + escHtml(h.t('finance.en.status.closed')) : ''}</span></div>` +
      `<div class="fx-r"><span class="fx-num">${escHtml(me ? pc(me.percent, h) : DASH)}</span><span class="fx-muted">${escHtml(e.equity === null || e.equity === undefined ? h.t('finance.en.noequity') : h.money(e.equity, { currency: e.currency }))}</span></div></button>`;
  }).join('') : (invites.length ? '' : `<p class="fx-hint">${escHtml(h.t('finance.en.empty'))}</p>`);
  html += basisHtml(d.basis, h) + '</section>';
  if (st.en && st.en.form) html += addForm(h);
  return html;
}

function heldCard(look, h) {
  if (!look || !(look.items || []).length) return '';
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.en.held.title'))}</h2></div><p class="fx-muted">${escHtml(h.t('finance.en.held.note'))}</p>` +
    look.items.map(i => (i.mine
      ? `<div class="fx-row"><div class="fx-l"><span>${escHtml(i.name || DASH)}</span><span class="fx-muted">${escHtml(h.t(`finance.en.held.${i.kind}`))}</span></div><div class="fx-r"><span class="fx-num">${escHtml(num(i.value, i.currency, h))}</span>` +
        `<button type="button" class="fx-btn" data-fx-en-unhold="${escHtml(i.kind)}|${escHtml(i.id)}">${escHtml(h.t('finance.en.unhold'))}</button></div></div>`
      : `<div class="fx-row"><div class="fx-l"><span class="fx-muted">${escHtml(h.t('finance.en.held.other'))}</span></div></div>`)).join('') +
    (look.totals || []).map(t => `<div class="fx-grp fx-grp-h"><h3>${escHtml(h.t('finance.en.held.total', { count: t.count }))}</h3><span class="fx-num">${escHtml(h.money(t.value, { currency: t.currency }))}</span></div>`).join('') +
    basisHtml(look.basis, h) + '</section>';
}

function rowForms(e, h) {
  const opt = (v, label) => `<option value="${escHtml(v)}">${escHtml(label)}</option>`;
  let html = `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.en.row.title'))}</h2></div><div class="fx-form">` +
    `<label class="fx-lbl" for="fx-en-mypct">${escHtml(h.t('finance.en.f.mypercent'))}</label><input id="fx-en-mypct" class="fx-field" type="number" min="0" max="100" step="0.0001" inputmode="decimal" autocomplete="off">` +
    `<button type="button" class="fx-btn" data-fx-en-myrow="${escHtml(e.id)}">${escHtml(h.t('finance.en.row.set'))}</button></div>`;
  if (e.role === 'owner') {
    html += `<div class="fx-form"><h3>${escHtml(h.t('finance.en.row.external'))}</h3>` +
      `<label class="fx-lbl" for="fx-en-xlabel">${escHtml(h.t('finance.en.f.label'))}</label><input id="fx-en-xlabel" class="fx-field" maxlength="120" autocomplete="off">` +
      `<label class="fx-lbl" for="fx-en-xkind">${escHtml(h.t('finance.en.f.holder'))}</label><select id="fx-en-xkind" class="fx-field">${String(opt('external', h.t('finance.en.holder.external')))}${String(opt('treasury', h.t('finance.en.holder.treasury')))}</select>` +
      `<label class="fx-lbl" for="fx-en-xpct">${escHtml(h.t('finance.en.f.percent'))}</label><input id="fx-en-xpct" class="fx-field" type="number" min="0" max="100" step="0.0001" inputmode="decimal" autocomplete="off">` +
      `<button type="button" class="fx-btn" data-fx-en-xrow="${escHtml(e.id)}">${escHtml(h.t('finance.en.row.add'))}</button></div>` +
      `<div class="fx-form"><h3>${escHtml(h.t('finance.en.invite'))}</h3><label class="fx-lbl" for="fx-en-who">${escHtml(h.t('finance.en.f.person'))}</label><input id="fx-en-who" class="fx-field" maxlength="64" autocomplete="off">` +
      `<button type="button" class="fx-btn" data-fx-en-invite="${escHtml(e.id)}">${escHtml(h.t('finance.en.invite'))}</button></div>` +
      `<div class="fx-form"><h3>${escHtml(h.t('finance.en.f.equity'))}</h3><label class="fx-lbl" for="fx-en-neweq">${escHtml(h.t('finance.en.f.equity'))}</label><input id="fx-en-neweq" class="fx-field" type="number" step="0.01" inputmode="decimal" autocomplete="off">` +
      `<label class="fx-lbl" for="fx-en-neweqd">${escHtml(h.t('finance.en.f.equity_as_of'))}</label><input id="fx-en-neweqd" class="fx-field" type="date">` +
      `<button type="button" class="fx-btn" data-fx-en-equity="${escHtml(e.id)}">${escHtml(h.t('finance.en.f.save'))}</button></div>`;
  }
  return html + `<button type="button" class="fx-btn" data-fx-en-leave="${escHtml(e.id)}">${escHtml(h.t('finance.en.leave'))}</button></section>`;
}

/** One entity's page. `d` = `EntityDetail`. */
export function renderEntity(d, st, h) {
  const e = d.entity;
  const reg = e.register || [];
  let html = `<section class="fx-card"><div class="fx-grp"><button type="button" class="fx-btn" data-fx-en-back>${escHtml(h.t('finance.en.back'))}</button><h2>${escHtml(e.name)}</h2></div>` +
    `<p class="fx-muted">${escHtml(kindLabel(e.kind, h))} · ${escHtml(h.t(`finance.en.role.${e.role}`))} · ${escHtml(h.t(`finance.en.status.${e.status}`))}</p>${note(st)}` +
    `<div class="fx-grp fx-grp-h"><h3>${escHtml(h.t('finance.en.equity'))}</h3><span class="fx-num">${escHtml(e.equity === null || e.equity === undefined ? h.t('finance.en.noequity') : h.money(e.equity, { currency: e.currency }))}</span></div>` +
    (e.equity_as_of ? `<p class="fx-muted">${escHtml(h.t('finance.en.equity_asof', { date: h.day(e.equity_as_of, 'medium') }))}</p>` : '') +
    `<div class="fx-grp"><h2>${escHtml(h.t('finance.en.register'))}</h2></div>` + registerChart(reg, e.unlisted_percent || 0, e.name, h) +
    reg.map(r => `<div class="fx-row"><div class="fx-l"><span>${escHtml(r.holder_label)}</span><span class="fx-muted">${escHtml(h.t(`finance.en.holder.${r.kind}`))}${r.third_party ? ' · ' + escHtml(h.t('finance.en.third_party')) : ''}</span></div><div class="fx-r"><span class="fx-num">${escHtml(pc(r.percent, h))}</span></div></div>`).join('') +
    (e.unlisted_percent > 0 ? `<p class="fx-hint">${escHtml(h.t('finance.en.unlisted', { pct: e.unlisted_percent }))}</p>` : '') +
    `<div class="fx-grp fx-grp-h"><h3>${escHtml(h.t('finance.en.members'))}</h3><span class="fx-muted">${escHtml((e.members || []).join(', '))}</span></div>` +
    basisHtml(e.basis, h) + '</section>';
  html += rowForms(e, h) + heldCard(d.look_through, h);
  return html;
}

const stakeLoansCard = (l, h) => {
  if (!l) return '';
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.en.loans.title'))}</h2></div><p class="fx-muted">${escHtml(h.t('finance.en.loans.note'))}</p>` +
    (l.loans || []).map(x => `<div class="fx-row"><div class="fx-l"><span>${escHtml(h.t('finance.en.loans.residual'))}</span><span class="fx-muted">${escHtml(h.t('finance.as.asof', { date: h.day(x.residual_as_of, 'medium') }))}${x.rate_annual !== null && x.rate_annual !== undefined ? ' · ' + escHtml(String(x.rate_annual)) + '%' : ''}</span>` +
      (x.subordinated ? `<span class="fx-chip">${escHtml(h.t('finance.en.loans.sub'))}</span>` : '') + (x.stale ? `<span class="fx-chip fx-chip-warn">${escHtml(h.t('finance.en.loans.stale'))}</span>` : '') +
      `</div><div class="fx-r"><span class="fx-num">${escHtml(num(x.principal_residual, l.currency, h))}</span><button type="button" class="fx-btn" data-fx-en-loandel="${escHtml(x.id)}">${escHtml(h.t('finance.en.loans.remove'))}</button></div></div>`).join('') +
    ((l.loans || []).length ? line(h.t('finance.en.loans.total'), num(l.total_residual, l.currency, h)) : '') + basisHtml(l.basis, h) +
    `<div class="fx-form"><label class="fx-lbl" for="fx-en-ln-i">${escHtml(h.t('finance.en.loans.initial'))}</label><input id="fx-en-ln-i" class="fx-field" type="number" min="0" step="0.01" inputmode="decimal" autocomplete="off">` +
    `<label class="fx-lbl" for="fx-en-ln-r">${escHtml(h.t('finance.en.loans.residual'))}</label><input id="fx-en-ln-r" class="fx-field" type="number" min="0" step="0.01" inputmode="decimal" autocomplete="off">` +
    `<label class="fx-lbl" for="fx-en-ln-d">${escHtml(h.t('finance.en.loans.as_of'))}</label><input id="fx-en-ln-d" class="fx-field" type="date">` +
    `<button type="button" class="fx-btn" data-fx-en-loanadd>${escHtml(h.t('finance.en.loans.add'))}</button></div></section>`;
};

function returnsCard(p, a, h) {
  if (!p) return '';
  const warnHtml = ((p.meta && p.meta.warnings) || []).map(w => `<p class="fx-hint">${escHtml(w)}</p>`).join('');
  const mult = p.multiple === null || p.multiple === undefined ? DASH : `${p.multiple.toFixed(2)}×`;
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.en.returns.title'))}</h2><span class="fx-muted">${escHtml(p.date_from)} → ${escHtml(p.date_to)}</span></div>` +
    line(h.t('finance.en.returns.distributions'), num(p.distributions_received, p.currency, h)) + line(h.t('finance.en.returns.yoc'), pc(p.yield_on_cost, h)) +
    line(h.t('finance.en.returns.yov'), pc(p.yield_on_value, h)) + line(h.t('finance.en.returns.gain'), num(p.total_gain, p.currency, h)) +
    line(h.t('finance.en.returns.multiple'), mult) + line(h.t('finance.en.returns.mwr'), pc(p.money_weighted_return, h)) +
    `<p class="fx-hint">${escHtml(h.t('finance.en.returns.counted', { count: p.n_confirmed }))}</p>${warnHtml}${String(basisHtml(p.basis, h))}</section>`;
}

/** The blocks a stake adds to an asset's page. `d` = `{ asset, profitability, stakeLoans, stakeDetail }`. Empty for an asset with no stake. */
export function renderStakeBlocks(d, st, h) {
  const a = d.asset;
  if (!a || !a.stake) return '';
  const s = a.stake;
  const detail = d.stakeDetail;
  let html = `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.en.stake.title'))}</h2></div>` +
    line(h.t('finance.en.stake.entity'), s.entity_name) + line(h.t('finance.en.stake.percent'), pc(s.stake_percent, h)) +
    line(h.t('finance.en.stake.basis'), num(s.cost_basis, a.currency, h)) + line(h.t('finance.en.stake.method_label'), METHODS.includes(s.valuation_method) ? h.t(`finance.en.stake.method.${s.valuation_method}`) : s.valuation_method) +
    (s.shareholders_summary ? `<p class="fx-muted">${escHtml(s.shareholders_summary)}</p>` : '') +
    `<p class="fx-hint">${escHtml(h.t('finance.en.stake.once', { pct: a.my_share_percent === null || a.my_share_percent === undefined ? 100 : a.my_share_percent }))}</p>`;
  if (detail && detail.net_equity_estimate !== null && detail.net_equity_estimate !== undefined) {
    html += `<p class="fx-muted">${escHtml(h.t('finance.en.stake.ne', { amount: h.money(detail.net_equity_estimate, { currency: a.currency }) }))}</p>` +
      `<button type="button" class="fx-btn" data-fx-en-ne="${escHtml(a.id)}">${escHtml(h.t('finance.en.stake.ne_go'))}</button>`;
  }
  html += (detail ? basisHtml(detail.basis, h) : '') + '</section>';
  return html + returnsCard(d.profitability, a, h) + stakeLoansCard(d.stakeLoans, h);
}

/** The actions. `get(name, params)` reads, `client.post(name, body)` writes (`assets/write`), `reload()` repaints from the server. */
export function createEntitiesTab({ client, st, h, get, reload }) {
  const say = m => { st.en = st.en || {}; st.en.msg = m; };
  const val = id => { const n = typeof document !== 'undefined' ? document.getElementById(id) : null; return n ? n.value : ''; };
  async function write(operation, args) {
    try {
      const r = await client.post('assets/write', { operation, args });
      say(r && r.message ? r.message : h.t('finance.en.saved'));
    } catch (e) {
      say(e && e.status === 409 ? h.t('finance.en.moved') : e && e.status === 403 ? h.t('finance.en.forbidden') : e && e.code === 'finance.entity_register_invalid' ? h.t('finance.en.invalid') : (e && e.message) || h.t('finance.en.failed'));
    }
    await reload();
  }
  const safe = async (name, params) => { try { return await get(name, params); } catch (e) { if (e && e.name === 'AbortError') throw e; return null; } };
  const loadEntities = () => safe('entities');
  const loadEntity = async id => ({ detail: await get(`entities/${encodeURIComponent(id)}`) });
  /** The extra reads of a stake's page. */
  async function loadStake(asset, today) {
    const base = `assets/${encodeURIComponent(asset.id)}`;
    const year = String(today || '').slice(0, 4);
    return { profitability: await safe(`${base}/profitability`, year ? { from: `${year}-01-01` } : {}), stakeLoans: await safe(`${base}/shareholder-loans`), stakeDetail: await safe(`${base}/stake`) };
  }
  function handle(e) {
    const q = sel => e.target.closest(sel);
    let n;
    st.en = st.en || {};
    if ((n = q('[data-fx-en-open]'))) { st.en.open = n.dataset.fxEnOpen; st.en.form = false; st.en.msg = ''; st.as = st.as || {}; st.as.open = null; reload(); }
    else if (q('[data-fx-en-back]')) { st.en.open = null; st.en.msg = ''; reload(); }
    else if (q('[data-fx-en-add]')) { st.en.form = !st.en.form; reload(); }
    else if (q('[data-fx-en-cancel]')) { st.en.form = false; reload(); }
    else if (q('[data-fx-en-save]')) {
      const args = { name: val('fx-en-name').trim(), kind: val('fx-en-kind'), currency: val('fx-en-ccy').trim().toUpperCase() };
      if (val('fx-en-eq')) args.equity = val('fx-en-eq');
      if (val('fx-en-mine')) args.register = [{ holder: 'eri_member', percent: val('fx-en-mine') }];
      st.en.form = false;
      write('entity_create', args);
    }
    else if ((n = q('[data-fx-en-accept]'))) write('entity_accept', { entity: n.dataset.fxEnAccept });
    else if ((n = q('[data-fx-en-decline]'))) write('entity_leave', { entity: n.dataset.fxEnDecline });
    else if ((n = q('[data-fx-en-myrow]'))) write('shareholder_set', { entity: n.dataset.fxEnMyrow, holder: 'eri_member', percent: val('fx-en-mypct') });
    else if ((n = q('[data-fx-en-xrow]'))) { const args = { entity: n.dataset.fxEnXrow, holder: val('fx-en-xkind') || 'external', percent: val('fx-en-xpct') }; if (val('fx-en-xlabel')) args.label = val('fx-en-xlabel'); write('shareholder_set', args); }
    else if ((n = q('[data-fx-en-invite]'))) write('entity_invite', { entity: n.dataset.fxEnInvite, person: val('fx-en-who').trim() });
    else if ((n = q('[data-fx-en-equity]'))) { const args = { entity: n.dataset.fxEnEquity, equity: val('fx-en-neweq') }; if (val('fx-en-neweqd')) args.equity_as_of = val('fx-en-neweqd'); write('entity_update', args); }
    else if ((n = q('[data-fx-en-leave]'))) { st.en.open = null; write('entity_leave', { entity: n.dataset.fxEnLeave }); }
    else if ((n = q('[data-fx-en-unhold]'))) { const [kind, id] = n.dataset.fxEnUnhold.split('|'); write('entity_hold', { entity: st.en.open, [kind]: id, remove: true }); }
    else if ((n = q('[data-fx-en-ne]'))) write('stake_net_equity_estimate', { asset: n.dataset.fxEnNe });
    else if (q('[data-fx-en-loanadd]')) write('shareholder_loan_set', { asset: st.as && st.as.open, principal_initial: val('fx-en-ln-i'), principal_residual: val('fx-en-ln-r'), residual_as_of: val('fx-en-ln-d') });
    else if ((n = q('[data-fx-en-loandel]'))) write('shareholder_loan_set', { asset: st.as && st.as.open, loan: n.dataset.fxEnLoandel, remove: true });
    else return false;
    return true;
  }
  return { handle, write, loadEntities, loadEntity, loadStake, HOLDERS };
}
