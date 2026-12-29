// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), Accounts and Holdings, read only: the account list, the detail of an investment account
 * (positions, movements, dividends) and of a bank account (transactions with search and filters), the holdings of every
 * investment account as one list, and one holding's detail. Routes used: `accounts`, `accounts/<id>/investment`,
 * `accounts/<id>/bank` (the server does the search: `q`, `category`, `direction`).
 *
 * Nothing here writes. Sorting and the name filters are client-side; the transaction search asks the server, because the
 * ledger can be long. No search text or filter is put in the URL.
 */
import { escHtml } from '../finance/esc.js';
import { trend, arrow } from '../finance/format.js';
import { routeHref } from './router.js';
import { accountGroups, accountKind, holdingsFrom, concentration, sortBy, flattenLedger } from './model.js';
import { amtHtml, deltaHtml, cardHtml, barHtml, partMissingHtml, basisHtml, segmentHtml, chartWidth } from './parts.js';
import { bars, tableHtml } from './chart.js';
import { errorHtml, messageHtml } from './states.js';

const kindOf = e => (e && e.kind) || 'error';
const settled = async p => { try { return { ok: await p }; } catch (e) { if (e && e.name === 'AbortError') throw e; return { error: kindOf(e) }; } };
const enc = id => encodeURIComponent(id);

/** The two tabs of the section: accounts and holdings (links, so the back button and a bookmark work). */
function tabsHtml(h, current) {
  const link = (id, label) => `<a class="fa-tab" href="${escHtml(routeHref(id))}"${current === id ? ' aria-current="page"' : ''}>${escHtml(label)}</a>`;
  return `<nav class="fa-tabs" aria-label="${escHtml(h.t('finance.app.nav.accounts'))}">${String(link('accounts', h.t('finance.app.acc.tab_accounts')))}${String(link('holdings', h.t('finance.app.nav.holdings')))}</nav>`;
}

async function loadInvestments(client, accounts, signal) {
  const inv = (accounts || []).filter(a => a.kind === 'investment' && a.active !== false);
  const res = await Promise.all(inv.map(a => settled(client.get(`accounts/${enc(a.id)}/investment`, { period: 'ALL' }, { signal }))));
  return { list: res.filter(r => r.ok).map(r => r.ok), failed: res.filter(r => r.error).length };
}

const pctCls = v => `fa-${trend(v)}`;
function gainHtml(h, gain, ratio) {
  if (gain === null || gain === undefined) return `<span class="fa-muted">${escHtml(h.f.money(null))}</span>`;
  return `<span class="fa-gain ${escHtml(pctCls(gain))}"><span aria-hidden="true">${escHtml(arrow(gain))}</span> ${String(amtHtml(h, gain, { signed: true }))} <span class="fa-num">${escHtml(h.f.pct(ratio))}</span></span>`;
}

/* ═════════ Accounts: the list ═════════ */

export const accounts = {
  async load({ client, route, prefs, signal }) {
    if (prefs.person === 'family') return { family: true };
    const list = await client.get('accounts', {}, { signal });
    if (!route.id) return { list };
    const acc = (list.accounts || []).find(a => a.id === route.id);
    if (!acc) throw Object.assign(new Error('unknown account'), { kind: 'not_found' });
    const kind = accountKind(acc);
    if (kind === 'investment') return { list, acc, kind, inv: await client.get(`accounts/${enc(acc.id)}/investment`, { period: 'ALL' }, { signal }) };
    if (kind === 'bank') return { list, acc, kind, bank: await client.get(`accounts/${enc(acc.id)}/bank`, {}, { signal }), filter: { q: '', dir: 'all', cat: '' } };
    return { list, acc, kind };
  },

  render(data, ctx) {
    const { h } = ctx;
    if (data.family) return messageHtml(h, { kind: 'info', title: h.t('finance.app.acc.family_title'), body: h.t('finance.app.acc.family_body') });
    if (!data.acc) return `${String(tabsHtml(h, 'accounts'))}${String(listHtml(data.list, h))}`;
    return `<p class="fa-back"><a class="fa-link" href="${escHtml(routeHref('accounts'))}">← ${escHtml(h.t('finance.app.back_accounts'))}</a></p>` +
      (data.kind === 'investment' ? investmentHtml(data, ctx) : data.kind === 'bank' ? bankHtml(data, h) : otherHtml(data.acc, h));
  },

  after(el, data, ctx) {
    if (data.family) return;
    const q = el.querySelector('#fa-acc-q');
    if (q) {
      const rows = [...el.querySelectorAll('[data-acc-name]')];
      const live = el.querySelector('#fa-acc-count');
      q.addEventListener('input', () => {
        const needle = q.value.trim().toLowerCase();
        let n = 0;
        for (const r of rows) { const hit = !needle || r.dataset.accName.includes(needle); r.hidden = !hit; if (hit) n++; }
        el.querySelectorAll('.fa-agroup').forEach(g => { g.hidden = !g.querySelector('[data-acc-name]:not([hidden])'); });
        live.textContent = ctx.h.t('finance.app.acc.shown', { count: n });
      });
    }
    if (data.kind === 'bank') wireBank(el, data, ctx);
    if (data.kind === 'investment') wireInvestment(el, data, ctx);
  },
};

function listHtml(list, h) {
  const groups = accountGroups(list);
  if (!groups.length) return messageHtml(h, { kind: 'empty', title: h.t('finance.app.acc.none_title'), body: h.t('finance.app.acc.none_body'), action: { href: h.href('legacy'), label: h.t('finance.app.open_legacy') } });
  const grand = groups.reduce((s, g) => s + g.total, 0);
  const groupsHtml = groups.map(g => {
    const rowsHtml = g.accounts.map(a => {
      const kind = accountKind(a);
      const name = escHtml(a.name);
      const nameHtml = kind === 'other' ? `<span>${String(name)}</span>` : `<a href="${escHtml(routeHref('accounts', a.id))}">${String(name)}</a>`;
      const metaHtml = [h.t('finance.app.acc.kind.' + (['bank', 'savings', 'investment', 'loan'].includes(a.kind) ? a.kind : 'other')), ...(a.tags || []).filter(t => ['shared', 'card', 'rental'].includes(t)).map(t => h.t('finance.app.acc.tag.' + t)), a.as_of ? `${h.t('finance.basis.as_of')} ${h.f.day(a.as_of, 'short')}` : ''].filter(Boolean).map(escHtml).join(' · ');
      return `<li data-acc-name="${escHtml(`${a.name} ${a.institution || ''}`.toLowerCase())}"><div class="fa-acc-main">${nameHtml}<span class="fa-muted">${metaHtml}</span></div>${String(amtHtml(h, a.value))}</li>`;
    }).join('');
    return `<div class="fa-agroup"><div class="fa-agroup-h"><h3>${escHtml(g.group || h.t('finance.app.other'))}</h3>${String(amtHtml(h, g.total))}${String(barHtml(grand ? g.total / grand : 0))}</div><ul class="fa-rows">${rowsHtml}</ul></div>`;
  }).join('');
  const filter = `<div class="fa-filter"><input id="fa-acc-q" type="search" placeholder="${escHtml(h.t('finance.app.acc.filter'))}" aria-label="${escHtml(h.t('finance.app.acc.filter'))}" autocomplete="off"><span id="fa-acc-count" class="fa-sr" aria-live="polite"></span></div>`;
  return cardHtml({ id: 'fa-acc', title: h.t('finance.app.nav.accounts'), toolsHtml: `<span class="fa-muted">${escHtml(h.t('finance.app.acc.total'))} ${String(amtHtml(h, grand))}</span>`, bodyHtml: `${String(filter)}${groupsHtml}${String(basisHtml(h, list.basis))}` });
}

function otherHtml(acc, h) {
  const body = `<p class="fa-kv-big">${String(amtHtml(h, acc.value))}</p>` + partMissingHtml(h, 'finance.app.acc.no_detail') +
    `<p><a class="fa-btn" href="${escHtml(h.href('legacy'))}">${escHtml(h.t('finance.app.open_legacy'))}</a></p>`;
  return cardHtml({ id: 'fa-acc-d', title: acc.name, bodyHtml: body });
}

/* ═════════ Account detail: investment ═════════ */

function positionsTableHtml(rows, h, sort) {
  const th = (key, label, num) => {
    const on = sort.key === key;
    return `<th scope="col"${on ? ` aria-sort="${sort.dir === 'asc' ? 'ascending' : 'descending'}"` : ''}><button type="button" class="fa-sort" data-sort="${escHtml(key)}">${escHtml(label)}${on ? `<span aria-hidden="true">${sort.dir === 'asc' ? ' ↑' : ' ↓'}</span>` : ''}</button></th>`;
  };
  const body = sortBy(rows, sort.key, sort.dir).map(p => {
    const name = p.symbol ? `<a href="${escHtml(routeHref('holdings', p.symbol))}">${escHtml(p.name)}</a>` : escHtml(p.name);
    return `<tr data-row-name="${escHtml(`${p.name} ${p.symbol || ''}`.toLowerCase())}"><th scope="row">${String(name)}<span class="fa-muted">${escHtml(p.symbol || '')}</span></th>` +
      `<td>${escHtml(h.f.qty(p.quantity))}</td><td>${String(amtHtml(h, p.value))}</td><td>${String(amtHtml(h, p.cost))}</td><td>${String(gainHtml(h, p.gain, p.gain_ratio))}</td>` +
      `<td class="fa-num">${escHtml(h.f.pct(p.weight, { signed: false, digits: 1 }))}</td></tr>`;
  }).join('');
  return `<div class="fa-scroll"><table class="fa-table fa-sticky"><caption class="fa-sr">${escHtml(h.t('finance.inv.tab.positions'))}</caption><thead><tr>${String(th('name', h.t('finance.col.name')))}${String(th('quantity', h.t('finance.col.qty')))}${String(th('value', h.t('finance.col.value')))}${String(th('cost', h.t('finance.app.col.cost')))}${String(th('gain', h.t('finance.app.col.gain')))}${String(th('weight', h.t('finance.col.weight')))}</tr></thead><tbody>${String(body)}</tbody></table></div>`;
}

function movementRowHtml(m, h) {
  const type = h.t(`finance.movement.${m.type}`);
  const sym = m.symbol ? ` <span class="fa-muted">${escHtml(m.symbol)}</span>` : '';
  const qty = m.quantity ? `<span class="fa-muted fa-num">${escHtml(h.f.qty(m.quantity))}${m.price ? ' × ' + escHtml(h.f.money(m.price, { decimals: 2 })) : ''}</span>` : '';
  return `<tr data-row-name="${escHtml(`${type} ${m.symbol || ''} ${m.note || ''}`.toLowerCase())}" data-type="${escHtml(m.type)}"><th scope="row">${escHtml(h.f.day(m.date, 'short'))}</th><td class="fa-left">${escHtml(type)}${String(sym)} ${String(qty)}</td><td>${String(amtHtml(h, m.amount, { signed: true }))}</td></tr>`;
}

function dividendsHtml(divs, h, ctx) {
  if (!divs.length) return partMissingHtml(h, 'finance.inv.nodividends');
  const groups = divs.map(d => ({ label: h.f.day(d.date, 'short'), values: [d.amount] }));
  const label = h.t('finance.div.chart');
  const svg = bars(groups, { width: chartWidth(ctx, false), height: 170, label, fmtY: v => (h.f.hidden ? '' : h.f.money(v, { compact: true })) });
  const tbl = tableHtml({ summary: h.t('finance.app.table'), caption: label, columns: [h.t('finance.col.date'), h.t('finance.col.value')], rows: divs.map(d => [h.f.day(d.date), h.f.money(d.amount)]) });
  return `<div class="fa-chart-box">${String(svg)}</div>${String(tbl)}<p class="fa-basis">${escHtml(h.t('finance.div.note'))}</p>`;
}

function investmentHtml(data, ctx) {
  const { h } = ctx;
  const inv = data.inv, acc = inv.account || data.acc;
  const st = ctx.invState || (ctx.invState = {});
  const sort = data.sort || (data.sort = { key: 'value', dir: 'desc' });
  const r = inv.returns || {};
  const kpis = [
    [h.t('finance.nw.region') && h.t('finance.col.value'), amtHtml(h, acc.value)],
    [h.t('finance.inv.cash'), amtHtml(h, acc.cash)],
    [h.t('finance.inv.unrealised'), amtHtml(h, r.unrealised_gain, { signed: true })],
    [h.t('finance.app.ov.twr'), `<span class="fa-num">${escHtml(h.f.pct(r.twr_annualised, { digits: 1 }))}</span>`],
    [h.t('finance.app.ov.mwr'), `<span class="fa-num">${escHtml(h.f.pct(r.mwr_annualised, { digits: 1 }))}</span>`],
    [h.t('finance.app.ov.dividends'), amtHtml(h, r.dividends)],
    [h.t('finance.app.ov.fees'), amtHtml(h, r.fees)],
  ].map(([k, v]) => `<div class="fa-kv"><dt>${escHtml(k)}</dt><dd>${String(v)}</dd></div>`).join('');
  const head = cardHtml({ id: 'fa-inv-h', title: acc.name, toolsHtml: `<span class="fa-muted">${escHtml([acc.institution, acc.as_of ? `${h.t('finance.basis.as_of')} ${h.f.day(acc.as_of, 'short')}` : ''].filter(Boolean).join(' · '))}</span>`, bodyHtml: `<dl class="fa-kvs">${String(kpis)}</dl>${String(basisHtml(h, inv.basis))}`, cls: 'fa-span-2' });
  const positions = inv.positions && inv.positions.length
    ? `<div class="fa-filter"><input id="fa-pos-q" type="search" placeholder="${escHtml(h.t('finance.app.acc.filter'))}" aria-label="${escHtml(h.t('finance.app.acc.filter'))}" autocomplete="off"></div>${String(positionsTableHtml(inv.positions.map(p => ({ ...p, name: p.name || p.symbol })), h, sort))}`
    : partMissingHtml(h, 'finance.inv.nopositions');
  const posCard = cardHtml({ id: 'fa-pos', title: h.t('finance.inv.tab.positions'), bodyHtml: positions, cls: 'fa-span-2' });
  const types = [...new Set((inv.movements || []).map(m => m.type))];
  const mvControls = types.length ? `<div class="fa-filter"><input id="fa-mv-q" type="search" placeholder="${escHtml(h.t('finance.app.acc.filter'))}" aria-label="${escHtml(h.t('finance.app.acc.filter'))}" autocomplete="off"><select id="fa-mv-type" aria-label="${escHtml(h.t('finance.app.mv.type'))}"><option value="">${escHtml(h.t('finance.app.mv.all'))}</option>${String(types.map(t => `<option value="${escHtml(t)}">${escHtml(h.t(`finance.movement.${t}`))}</option>`).join(''))}</select></div>` : '';
  const mvBody = (inv.movements || []).length
    ? `${String(mvControls)}<div class="fa-scroll"><table class="fa-table"><caption class="fa-sr">${escHtml(h.t('finance.inv.tab.movements'))}</caption><thead><tr><th scope="col">${escHtml(h.t('finance.col.date'))}</th><th scope="col" class="fa-left">${escHtml(h.t('finance.app.mv.type'))}</th><th scope="col">${escHtml(h.t('finance.col.value'))}</th></tr></thead><tbody id="fa-mv-body">${String(inv.movements.map(m => movementRowHtml(m, h)).join(''))}</tbody></table></div><p id="fa-mv-count" class="fa-sr" aria-live="polite"></p>`
    : partMissingHtml(h, 'finance.inv.nomovements');
  const mvCard = cardHtml({ id: 'fa-mv', title: h.t('finance.inv.tab.movements'), bodyHtml: mvBody });
  const divCard = cardHtml({ id: 'fa-div', title: h.t('finance.inv.tab.dividends'), bodyHtml: dividendsHtml(inv.dividends || [], h, ctx) });
  const legacy = `<p class="fa-muted">${escHtml(h.t('finance.app.acc.lots_note'))} <a class="fa-link" href="${escHtml(h.href('legacy'))}">${escHtml(h.t('finance.app.open_legacy'))}</a></p>`;
  void st;
  return `<div class="fa-grid-ov">${String(head)}${String(posCard)}${String(mvCard)}${String(divCard)}</div>${String(legacy)}`;
}

function wireInvestment(el, data, ctx) {
  const pq = el.querySelector('#fa-pos-q');
  if (pq) pq.addEventListener('input', () => filterRows(el.querySelector('#fa-pos table tbody'), pq.value));
  el.querySelectorAll('.fa-sort').forEach(b => b.addEventListener('click', () => {
    const key = b.dataset.sort;
    data.sort = { key, dir: data.sort.key === key && data.sort.dir === 'desc' ? 'asc' : 'desc' };
    ctx.rerender();
    const again = ctx.main.querySelector(`.fa-sort[data-sort="${key}"]`); if (again) again.focus();
  }));
  const mq = el.querySelector('#fa-mv-q'), mt = el.querySelector('#fa-mv-type');
  const apply = () => {
    const n = filterRows(el.querySelector('#fa-mv-body'), mq ? mq.value : '', mt ? mt.value : '');
    const live = el.querySelector('#fa-mv-count'); if (live) live.textContent = ctx.h.t('finance.app.acc.shown', { count: n });
  };
  if (mq) mq.addEventListener('input', apply);
  if (mt) mt.addEventListener('change', apply);
}

/** Shows only the rows whose `data-row-name` contains the needle (and whose `data-type` is `type` when given); returns how many are shown. */
function filterRows(tbody, needle, type = '') {
  if (!tbody) return 0;
  const n = String(needle || '').trim().toLowerCase();
  let shown = 0;
  for (const tr of tbody.querySelectorAll('tr')) {
    const hit = (!n || (tr.dataset.rowName || '').includes(n)) && (!type || tr.dataset.type === type);
    tr.hidden = !hit; if (hit) shown++;
  }
  return shown;
}

/* ═════════ Account detail: bank ═════════ */

function ledgerHtml(bank, h) {
  const rows = flattenLedger(bank);
  if (!rows.length) return partMissingHtml(h, 'finance.bank.nomatch');
  const days = (bank.days || []).map(d => {
    const items = (d.items || []).map(t => {
      const dir = t.amount > 0 ? 'in' : 'out';
      const cat = t.category ? `<span class="fa-chip">${escHtml(t.category)}</span>` : `<span class="fa-chip fa-chip-dim">${escHtml(h.t('finance.bank.uncategorised'))}</span>`;
      const joint = t.joint ? ` <span class="fa-chip">${escHtml(h.t('finance.bank.joint'))}</span>` : '';
      return `<tr><th scope="row" class="fa-left">${escHtml(t.description || t.merchant || '')}${String(joint)}</th><td class="fa-left">${String(cat)}</td><td><span class="fa-${String(t.amount > 0 ? 'up' : 'dn')}"><span aria-hidden="true">${escHtml(arrow(t.amount))}</span><span class="fa-sr">${escHtml(h.t(`finance.bank.${dir}`))}</span> ${String(amtHtml(h, t.amount, { signed: true }))}</span></td></tr>`;
    }).join('');
    return `<tbody><tr class="fa-day"><th scope="rowgroup" colspan="2" class="fa-left">${escHtml(h.f.day(d.date, 'long'))}</th><td>${String(amtHtml(h, d.total, { signed: true }))}</td></tr>${String(items)}</tbody>`;
  }).join('');
  return `<div class="fa-scroll"><table class="fa-table fa-ledger"><caption class="fa-sr">${escHtml(h.t('finance.app.nav.accounts'))}</caption><thead><tr><th scope="col" class="fa-left">${escHtml(h.t('finance.col.name'))}</th><th scope="col" class="fa-left">${escHtml(h.t('finance.bank.category'))}</th><th scope="col">${escHtml(h.t('finance.col.value'))}</th></tr></thead>${String(days)}</table></div>`;
}

function bankSummary(bank, h) {
  return h.t('finance.bank.summary', { shown: bank.matched, count: bank.count, in: h.f.money(bank.total_in), out: h.f.money(bank.total_out) });
}

function bankHtml(data, h) {
  const bank = data.bank, acc = data.acc;
  const f = data.filter;
  const dirs = ['all', 'in', 'out'].map(d => ({ value: d, label: h.t(`finance.bank.${d}`) }));
  const cats = (bank.categories || []).map(c => `<option value="${escHtml(c)}"${c === f.cat ? ' selected' : ''}>${escHtml(c)}</option>`).join('');
  const controls = `<div class="fa-filter"><input id="fa-bank-q" type="search" value="${escHtml(f.q)}" placeholder="${escHtml(h.t('finance.bank.search'))}" aria-label="${escHtml(h.t('finance.bank.search'))}" autocomplete="off">` +
    `${String(segmentHtml(dirs, f.dir, 'bdir', h.t('finance.bank.direction')))}<select id="fa-bank-cat" aria-label="${escHtml(h.t('finance.bank.category'))}"><option value="">${escHtml(h.t('finance.bank.allcats'))}</option>${String(cats)}</select></div>`;
  const head = cardHtml({ id: 'fa-bank-h', title: acc.name, toolsHtml: `<span class="fa-muted">${escHtml([acc.institution, acc.as_of ? `${h.t('finance.basis.as_of')} ${h.f.day(acc.as_of, 'short')}` : ''].filter(Boolean).join(' · '))}</span>`, bodyHtml: `<dl class="fa-kvs"><div class="fa-kv"><dt>${escHtml(h.t('finance.col.value'))}</dt><dd>${String(amtHtml(h, bank.balance))}</dd></div></dl>${String(basisHtml(h, bank.basis))}`, cls: 'fa-span-2' });
  const list = cardHtml({ id: 'fa-ledger-card', title: h.t('finance.app.acc.transactions'), bodyHtml: `${String(controls)}<p id="fa-bank-sum" class="fa-muted" aria-live="polite">${escHtml(bankSummary(bank, h))}</p><div id="fa-ledger" aria-busy="false">${String(ledgerHtml(bank, h))}</div>`, cls: 'fa-span-2' });
  return `<div class="fa-grid-ov">${String(head)}${String(list)}</div>`;
}

function wireBank(el, data, ctx) {
  const { h } = ctx;
  const q = el.querySelector('#fa-bank-q'), cat = el.querySelector('#fa-bank-cat');
  const box = el.querySelector('#fa-ledger'), sum = el.querySelector('#fa-bank-sum');
  let timer = 0, seq = 0;
  async function run() {
    const mine = ++seq;
    box.setAttribute('aria-busy', 'true');
    const f = data.filter;
    try {
      const bank = await ctx.client.get(`accounts/${enc(data.acc.id)}/bank`, { q: f.q, category: f.cat, direction: f.dir === 'all' ? '' : f.dir }, { signal: ctx.signal });
      if (mine !== seq) return;
      data.bank = bank;
      box.innerHTML = ledgerHtml(bank, h);
      sum.textContent = bankSummary(bank, h);
    } catch (e) {
      if (mine !== seq || (e && e.name === 'AbortError')) return;
      box.innerHTML = errorHtml(h, kindOf(e));
    } finally { if (mine === seq) box.setAttribute('aria-busy', 'false'); }
  }
  q.addEventListener('input', () => { data.filter.q = q.value; clearTimeout(timer); timer = setTimeout(run, 250); });
  cat.addEventListener('change', () => { data.filter.cat = cat.value; run(); });
  el.querySelectorAll('[data-bdir]').forEach(b => b.addEventListener('click', () => {
    data.filter.dir = b.dataset.bdir;
    el.querySelectorAll('[data-bdir]').forEach(x => x.setAttribute('aria-pressed', String(x === b)));
    run();
  }));
}

/* ═════════ Holdings ═════════ */

export const holdings = {
  async load({ client, route, prefs, signal }) {
    if (prefs.person === 'family') return { family: true };
    const accountsResp = await client.get('accounts', {}, { signal });
    const { list, failed } = await loadInvestments(client, accountsResp.accounts, signal);
    const all = holdingsFrom(list);
    if (route.id) {
      const one = all.find(x => x.symbol === route.id || x.name === route.id);
      if (!one) throw Object.assign(new Error('unknown holding'), { kind: 'not_found' });
      return { all, one, invs: list, failed };
    }
    return { all, invs: list, failed, sort: { key: 'value', dir: 'desc' } };
  },

  render(data, ctx) {
    const { h } = ctx;
    if (data.family) return messageHtml(h, { kind: 'info', title: h.t('finance.app.acc.family_title'), body: h.t('finance.app.acc.family_body') });
    if (data.one) return holdingDetailHtml(data, ctx);
    return `${String(tabsHtml(h, 'holdings'))}${String(holdingsListHtml(data, h))}`;
  },

  after(el, data, ctx) {
    if (data.family || data.one) return;
    const q = el.querySelector('#fa-hold-q');
    if (q) q.addEventListener('input', () => {
      const n = filterRows(el.querySelector('#fa-hold tbody'), q.value);
      el.querySelector('#fa-hold-count').textContent = ctx.h.t('finance.app.acc.shown', { count: n });
    });
    el.querySelectorAll('.fa-sort').forEach(b => b.addEventListener('click', () => {
      const key = b.dataset.sort;
      data.sort = { key, dir: data.sort.key === key && data.sort.dir === 'desc' ? 'asc' : 'desc' };
      ctx.rerender();
      const again = ctx.main.querySelector(`.fa-sort[data-sort="${key}"]`); if (again) again.focus();
    }));
  },
};

function holdingsListHtml(data, h) {
  if (!data.all.length) return messageHtml(h, { kind: 'empty', title: h.t('finance.app.hold.none_title'), body: h.t('finance.app.hold.none_body'), action: { href: h.href('accounts'), label: h.t('finance.app.back_accounts') } });
  const sort = data.sort;
  const th = (key, label) => {
    const on = sort.key === key;
    return `<th scope="col"${on ? ` aria-sort="${sort.dir === 'asc' ? 'ascending' : 'descending'}"` : ''}><button type="button" class="fa-sort" data-sort="${escHtml(key)}">${escHtml(label)}${on ? `<span aria-hidden="true">${sort.dir === 'asc' ? ' ↑' : ' ↓'}</span>` : ''}</button></th>`;
  };
  const rows = sortBy(data.all, sort.key, sort.dir).map(x => {
    const accs = x.accounts.map(a => a.name).join(', ');
    return `<tr data-row-name="${escHtml(`${x.name} ${x.symbol} ${accs}`.toLowerCase())}"><th scope="row"><a href="${escHtml(routeHref('holdings', x.symbol || x.name))}">${escHtml(x.name)}</a><span class="fa-muted">${escHtml(x.symbol)}</span></th>` +
      `<td>${escHtml(h.f.qty(x.quantity))}</td><td>${String(amtHtml(h, x.value))}</td><td>${String(amtHtml(h, x.cost))}</td><td>${String(gainHtml(h, x.gain, x.gain_ratio))}</td><td class="fa-weight"><span class="fa-num">${escHtml(h.f.pct(x.weight, { signed: false, digits: 1 }))}</span>${String(barHtml(x.weight))}</td></tr>`;
  }).join('');
  const table = `<div class="fa-filter"><input id="fa-hold-q" type="search" placeholder="${escHtml(h.t('finance.app.acc.filter'))}" aria-label="${escHtml(h.t('finance.app.acc.filter'))}" autocomplete="off"><span id="fa-hold-count" class="fa-sr" aria-live="polite"></span></div>` +
    `<div class="fa-scroll"><table class="fa-table fa-sticky"><caption class="fa-sr">${escHtml(h.t('finance.app.nav.holdings'))}</caption><thead><tr>${String(th('name', h.t('finance.col.name')))}${String(th('quantity', h.t('finance.col.qty')))}${String(th('value', h.t('finance.col.value')))}${String(th('cost', h.t('finance.app.col.cost')))}${String(th('gain', h.t('finance.app.col.gain')))}${String(th('weight', h.t('finance.col.weight')))}</tr></thead><tbody>${String(rows)}</tbody></table></div>`;
  const total = data.all.reduce((s, x) => s + x.value, 0);
  const conc = concentration(data.all);
  const concHtml = conc ? `<p class="fa-conc">${escHtml(h.t('finance.app.hold.conc', { name: conc.name, top1: h.f.pct(conc.top1, { signed: false, digits: 0 }), top3: h.f.pct(conc.top3, { signed: false, digits: 0 }) }))}</p>` : '';
  const failed = data.failed ? partMissingHtml(h, 'finance.app.hold.partial') : '';
  return cardHtml({ id: 'fa-hold', title: h.t('finance.app.nav.holdings'), toolsHtml: `<span class="fa-muted">${escHtml(h.t('finance.app.acc.total'))} ${String(amtHtml(h, total))}</span>`, bodyHtml: `${concHtml}${String(table)}${String(failed)}` });
}

function holdingDetailHtml(data, ctx) {
  const { h } = ctx;
  const x = data.one;
  const back = `<p class="fa-back"><a class="fa-link" href="${escHtml(routeHref('holdings'))}">← ${escHtml(h.t('finance.app.hold.back'))}</a></p>`;
  const kpis = [[h.t('finance.col.qty'), escHtml(h.f.qty(x.quantity))], [h.t('finance.col.value'), amtHtml(h, x.value)], [h.t('finance.app.col.cost'), amtHtml(h, x.cost)], [h.t('finance.app.col.gain'), gainHtml(h, x.gain, x.gain_ratio)], [h.t('finance.col.weight'), `<span class="fa-num">${escHtml(h.f.pct(x.weight, { signed: false, digits: 1 }))}</span>`]]
    .map(([k, v]) => `<div class="fa-kv"><dt>${escHtml(k)}</dt><dd>${String(v)}</dd></div>`).join('');
  const head = cardHtml({ id: 'fa-hd', title: `${String(x.name)}${x.symbol ? ' · ' + x.symbol : ''}`, toolsHtml: x.as_of ? `<span class="fa-muted">${escHtml(h.t('finance.basis.as_of'))} ${escHtml(h.f.day(x.as_of, 'short'))}</span>` : '', bodyHtml: `<dl class="fa-kvs">${String(kpis)}</dl>`, cls: 'fa-span-2' });
  const per = data.invs.map(inv => ({ inv, p: (inv.positions || []).find(p => (p.symbol || p.name) === (x.symbol || x.name)) })).filter(r => r.p);
  const perRows = per.map(({ inv, p }) => `<tr><th scope="row"><a href="${escHtml(routeHref('accounts', inv.account.id))}">${escHtml(inv.account.name)}</a></th><td>${escHtml(h.f.qty(p.quantity))}</td><td>${String(amtHtml(h, p.value))}</td><td>${String(gainHtml(h, p.gain, p.gain_ratio))}</td></tr>`).join('');
  const perCard = cardHtml({ id: 'fa-hd-acc', title: h.t('finance.app.hold.in_accounts'), bodyHtml: `<div class="fa-scroll"><table class="fa-table"><caption class="fa-sr">${escHtml(h.t('finance.app.hold.in_accounts'))}</caption><thead><tr><th scope="col">${escHtml(h.t('finance.col.name'))}</th><th scope="col">${escHtml(h.t('finance.col.qty'))}</th><th scope="col">${escHtml(h.t('finance.col.value'))}</th><th scope="col">${escHtml(h.t('finance.app.col.gain'))}</th></tr></thead><tbody>${String(perRows)}</tbody></table></div>` });
  const mv = data.invs.flatMap(inv => (inv.movements || []).filter(m => m.symbol && m.symbol === x.symbol).map(m => ({ ...m, acct: inv.account.name }))).sort((a, b) => (a.date < b.date ? 1 : -1));
  const mvBody = mv.length ? `<div class="fa-scroll"><table class="fa-table"><caption class="fa-sr">${escHtml(h.t('finance.inv.tab.movements'))}</caption><thead><tr><th scope="col">${escHtml(h.t('finance.col.date'))}</th><th scope="col" class="fa-left">${escHtml(h.t('finance.app.mv.type'))}</th><th scope="col">${escHtml(h.t('finance.col.value'))}</th></tr></thead><tbody>${String(mv.map(m => movementRowHtml(m, h)).join(''))}</tbody></table></div>` : partMissingHtml(h, 'finance.inv.nomovements');
  const mvCard = cardHtml({ id: 'fa-hd-mv', title: h.t('finance.inv.tab.movements'), bodyHtml: mvBody });
  const divs = data.invs.flatMap(inv => (inv.dividends || []).filter(d => d.symbol === x.symbol)).sort((a, b) => (a.date < b.date ? -1 : 1));
  const divCard = cardHtml({ id: 'fa-hd-div', title: h.t('finance.inv.tab.dividends'), bodyHtml: dividendsHtml(divs, h, ctx) });
  return `${String(back)}<div class="fa-grid-ov">${String(head)}${String(perCard)}${String(mvCard)}${String(divCard)}</div>`;
}
