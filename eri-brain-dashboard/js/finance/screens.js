// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (web), the screens as HTML strings: Today, Portfolio, the investment account and the bank account.
 *
 * Pure functions: data from the contract (SPEC §900) + the screen's state + a helper object `h` in, a string out.
 * No DOM, no imports of the app, so the node tests render every screen with the demo data and read the markup.
 * `h` = { t, loc, cur, money(v, opts), pct(r, opts), day(iso, style), esc }; the page builds it from i18n.js.
 *
 * Rules every screen follows (design §17-§20 of docs/design/2026-12-finance-evolution.md):
 *   - EVERY TOTAL says what it includes, what it leaves out, where it comes from and as of when (`basisHtml`);
 *   - what the provider cannot supply is «not available with this provider», never a zero and never a blank card;
 *   - colour is never the only carrier of meaning: the sign and an arrow are always written;
 *   - names that come from the person's own data (account, holding, category, merchant) are content: escaped, never translated;
 *   - institution marks are initials on a coloured circle (`avatar`): no brand logos in the repo. The hook for the provider's
 *     logo is `data-logo` on the avatar: the page may swap in a cached image the provider gave at runtime, falling back to the initials.
 */
import { escHtml } from './esc.js';
import { initials, hashIndex, clamp01, trend, arrow, DASH, fmtNum, monthLabel, monthShort, shiftMonth } from './format.js';
import { PERIODS, NW_VIEWS, ALLOC_DIMS, can, totalFor, seriesFor, seriesChange, groupAccounts, liabilitiesOf } from './contract.js';
import { lineArea, donut, bars, sparkline, sankey, dataTable, colorAt } from './charts.js';
import { planViews, MONTH_VIEWS, renderPlanView } from './plan-screens.js';

const AVATAR_COLORS = ['#F4B860', '#B3A6FF', '#7FD6C8', '#FF8A80', '#E0C48A', '#8AB4F8'];

/* ── small shared pieces ────────────────────────────────────────────────────────────────────────── */

export function avatar(name, h, { small = false, logo = '' } = {}) {
  const c = AVATAR_COLORS[hashIndex(name, AVATAR_COLORS.length)];
  return `<span class="fx-av${small ? ' fx-av-s' : ''}" style="background:${escHtml(c)}" aria-hidden="true"${logo ? ` data-logo="${escHtml(logo)}"` : ''}>${escHtml(initials(name))}</span>`;
}

/** The line under every total: what it includes / leaves out / where from / as of when. */
export function basisHtml(basis, h) {
  if (!basis) return '';
  const list = a => (a || []).filter(Boolean).join(', ');
  const parts = [];
  if ((basis.includes || []).length) parts.push(`<b>${escHtml(h.t('finance.basis.includes'))}</b> ${escHtml(list(basis.includes))}.`);
  if ((basis.excludes || []).length) parts.push(`<b>${escHtml(h.t('finance.basis.excludes'))}</b> ${escHtml(list(basis.excludes))}.`);
  const tail = [];
  if (basis.source) tail.push(`${escHtml(h.t('finance.basis.source'))} <b>${escHtml(basis.source)}</b>`);
  if (basis.as_of) tail.push(`${escHtml(h.t('finance.basis.as_of'))} <b>${escHtml(h.day(basis.as_of, 'medium'))}</b>`);
  if (tail.length) parts.push(tail.join(' · ') + '.');
  if (basis.note) parts.push(escHtml(basis.note));
  return `<p class="fx-basis">${String(parts.join(' '))}</p>`;
}

/** «Not available with this provider»: the explicit state of a missing capability (never a zero, never an empty card). */
export function unavailable(labelKey, h) {
  return `<p class="fx-hint" role="note"><span class="fx-hint-t">${escHtml(h.t(labelKey))}</span> ${escHtml(h.t('finance.unavailable.provider'))}</p>`;
}

export function segment(options, current, attr, aria, h) {
  return `<div class="fx-seg" role="group" aria-label="${escHtml(aria)}">` + options.map(o =>
    `<button type="button" data-${escHtml(attr)}="${escHtml(o.value)}" aria-pressed="${current === o.value}">${escHtml(o.label)}</button>`).join('') + '</div>';
}

function signed(v, h, opts = {}) {
  const cls = trend(v);
  return `<span class="fx-num fx-${escHtml(cls)}">${String(arrow(v) ? arrow(v) + ' ' : '')}${escHtml(h.money(v, { signed: true, ...opts }))}</span>`;
}

function pctSpan(r, h, opts = {}) {
  const cls = trend(r);
  return `<span class="fx-num fx-${escHtml(cls)}">${escHtml(h.pct(r, opts))}</span>`;
}

/** The orb that opens the ERI Finance advisor, and a few quick questions (the page wires `data-ask`). */
export function advisorBar(questions, h) {
  return `<section class="fx-card fx-advisor" aria-label="${escHtml(h.t('finance.advisor.region'))}">` +
    `<button type="button" class="fx-orb" data-ask-open aria-label="${escHtml(h.t('finance.advisor.open'))}">${h.orb ? h.orb(36) : ''}</button>` +
    `<div class="fx-sugg">` + questions.map(q => `<button type="button" data-ask="${escHtml(q.text)}">${escHtml(q.label)}</button>`).join('') + `</div></section>`;
}

/* ── the shell: sub-navigation, provider mode, source line ──────────────────────────────────────── */

export function renderShell(st, d, h) {
  const tabs = [
    { value: 'today', label: h.t('finance.nav.today') },
    { value: 'portfolio', label: h.t('finance.nav.portfolio') },
    { value: 'budget', label: h.t('finance.nav.budget') },
  ];
  // the Household tab exists only where the server says it applies to this person (a household is set up and the store is on)
  // the Assets tab (SPEC 922 slice 1) exists only where the server declares `assets` (flag on, Wealthfolio linked)
  if (st.caps && st.caps.assets === true) tabs.splice(2, 0, { value: 'assets', label: h.t('finance.nav.assets') });
  if (st.caps && st.caps.household === true) tabs.push({ value: 'household', label: h.t('finance.nav.household') });
  // the Data tab (statement upload, bank link, an account with no feed; SPEC §919) exists only where the server enabled the writes and can do one
  if (st.caps && st.caps.app_writes === true && (st.caps.statement_import === true || st.caps.bank_link === true)) tabs.push({ value: 'data', label: h.t('finance.nav.data') });
  const nav = segment(tabs, st.view, 'fx-view', h.t('finance.nav.region'), h);
  const mode = `<div class="fx-seg" role="group" aria-label="${escHtml(h.t('finance.mode.region'))}">` +
    `<button type="button" data-fx-mode="wrapper" aria-pressed="true">${escHtml(h.t('finance.mode.wrapper'))}</button>` +
    `<button type="button" data-fx-mode="native" aria-pressed="false" disabled aria-disabled="true" title="${escHtml(h.t('finance.mode.soon'))}">${escHtml(h.t('finance.mode.native'))} · ${escHtml(h.t('finance.mode.soon'))}</button></div>`;
  const meta = d && d.meta;
  const src = meta ? `<p class="fx-src">${escHtml(h.t('finance.source.line', { provider: meta.provider === 'demo' ? h.t('finance.source.demo') : meta.provider, date: h.day(meta.as_of, 'medium') }))}</p>` : '';
  return `<div class="fx-top">${String(nav)}${String(mode)}</div>${meta && meta.provider === 'demo' ? `<p class="fx-demo" role="note">${escHtml(h.t('finance.demo.notice'))}</p>` : ''}${src}`;
}

/* ── Today ──────────────────────────────────────────────────────────────────────────────────────── */

const NW_LABEL = { total: 'finance.nw.total', net: 'finance.nw.net', financial: 'finance.nw.financial' };

export function renderToday(d, st, h) {
  const nw = d.net_worth;
  const line = totalFor(nw, st.nw) || totalFor(nw, 'total');
  const view = line ? line.view : 'total';
  const points = seriesFor(nw, view);
  const ch = seriesChange(points);
  const cur = h.cur(nw.meta);
  const periodLabel = h.t(`finance.period.${st.period}`);
  const chart = lineArea(points, { fmt: v => h.money(v, { compact: true }), label: h.t('finance.chart.history', { view: h.t(NW_LABEL[view]) }), gid: 'fx-hist' });
  const chartData = points.length ? dataTable({
    caption: h.t('finance.chart.history', { view: h.t(NW_LABEL[view]) }),
    columns: [h.t('finance.col.date'), h.t('finance.col.value')],
    rows: sampleRows(points, 12).map(p => [h.day(p.date, 'medium'), h.money(p.value)]),
  }) : '';
  let hero = `<section class="fx-card fx-hero"><p class="fx-lbl">${escHtml(h.t(NW_LABEL[view]))}</p>` +
    `<p class="fx-big fx-num">${escHtml(line ? h.money(line.value) : DASH)}</p>`;
  hero += ch
    ? `<p class="fx-delta">${String(signed(ch.abs, h))} ${ch.ratio === null ? '' : pctSpan(ch.ratio, h)} <span class="fx-muted">${escHtml(periodLabel)}</span></p>`
    : `<p class="fx-delta fx-muted">${escHtml(h.t('finance.delta.none'))}</p>`;
  hero += chart || `<p class="fx-hint">${escHtml(h.t('finance.chart.nodata'))}</p>`;
  hero += chartData;
  hero += `<div class="fx-periods" role="group" aria-label="${escHtml(h.t('finance.period.region'))}">` + PERIODS.map(p =>
    `<button type="button" data-fx-period="${escHtml(p)}" aria-pressed="${st.period === p}">${escHtml(h.t(`finance.period.short.${p}`))}</button>`).join('') + '</div>';
  hero += segment(NW_VIEWS.map(v => ({ value: v, label: h.t(`finance.nwshort.${v}`) })), view, 'fx-nw', h.t('finance.nw.region'), h);
  hero += basisHtml(line && line.basis, h);
  if ((nw.stale || []).length) {
    const worst = nw.stale.reduce((a, b) => (b.days > a.days ? b : a));
    const staleLine = h.t('finance.stale.line', { label: worst.label, days: worst.days });
    const staleMore = nw.stale.length > 1 ? ' ' + h.t('finance.stale.more', { n: nw.stale.length - 1 }) : '';
    hero += `<p class="fx-stale" role="note">${escHtml(staleLine + staleMore)}</p>`;
  }
  (nw.meta.warnings || []).forEach(w => { hero += `<p class="fx-stale" role="note">${escHtml(w)}</p>`; });
  hero += '</section>';
  return hero + renderAttention(d.attention || [], h) + renderGoals(d.goals || [], h, cur) + renderMovers(d.movers, d.meta, h) +
    advisorBar([
      { label: h.t('finance.ask.why.label'), text: h.t('finance.ask.why.text', { period: periodLabel }) },
      { label: h.t('finance.ask.attention.label'), text: h.t('finance.ask.attention.text') },
      { label: h.t('finance.ask.afford.label'), text: h.t('finance.ask.afford.text') },
    ], h);
}

/** At most `n` rows of a long series for the data table (first, last and evenly spaced between). */
export function sampleRows(points, n) {
  if (points.length <= n) return points;
  const out = [];
  for (let i = 0; i < n; i++) out.push(points[Math.round(i * (points.length - 1) / (n - 1))]);
  return out;
}

const SEVERITY = { alert: 'fx-sev-alert', warn: 'fx-sev-warn', info: 'fx-sev-info' };

export function renderAttention(cards, h) {
  if (!cards.length) return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.attention.title'))}</h2></div><p class="fx-muted">${escHtml(h.t('finance.attention.none'))}</p></section>`;
  const title = c => (h.has && h.has(`finance.attention.kind.${c.kind}`)) ? h.t(`finance.attention.kind.${c.kind}`) : c.title;
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.attention.title'))}</h2><span class="fx-chip">${Number(cards.length)}</span></div>` +
    cards.map(c => `<div class="fx-alert ${SEVERITY[c.severity] || ''}"><i aria-hidden="true"></i><div><span class="fx-sevtxt">${escHtml(h.t(`finance.severity.${c.severity || 'info'}`))}</span> ${escHtml(title(c))}` +
      (c.detail ? `<small>${escHtml(c.detail)}</small>` : '') + `</div></div>`).join('') + '</section>';
}

export function renderGoals(goals, h, cur) {
  if (!goals.length) return '';
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.goals.title'))}</h2></div>` + goals.map(g => {
    const pc = Math.round(clamp01(g.progress) * 100);
    const status = g.achieved ? h.t('finance.goals.achieved') : g.on_track === true ? h.t('finance.goals.on_track') : g.on_track === false ? h.t('finance.goals.behind') : '';
    return `<div class="fx-goal"><div class="fx-grp"><span>${escHtml(g.name)}</span>${status ? `<span class="fx-chip ${g.on_track === false ? 'fx-chip-warn' : 'fx-chip-ok'}">${escHtml(status)}</span>` : ''}</div>` +
      `<div class="fx-bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Number(pc)}" aria-label="${escHtml(g.name)}"><span style="width:${Number(pc)}%"></span></div>` +
      `<p class="fx-muted fx-num">${escHtml(h.t('finance.goals.of', { current: h.money(g.current), target: h.money(g.target) }))}${g.target_date ? ' · ' + escHtml(h.t('finance.goals.by', { date: h.day(g.target_date, 'medium') })) : ''}</p></div>`;
  }).join('') + '</section>';
}

export function renderMovers(movers, meta, h) {
  const rows = movers ? [...(movers.best || []), ...(movers.worst || [])] : [];
  if (!rows.length) return '';
  const allTime = !can(meta, 'movers_period');
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.movers.title'))}</h2>` +
    `<span class="fx-muted">${escHtml(allTime ? h.t('finance.movers.alltime') : h.t(`finance.period.${movers.period || 'ALL'}`))}</span></div>` +
    rows.map(m => `<div class="fx-row"><div class="fx-l"><span>${escHtml(m.name || m.symbol)}</span><span class="fx-muted fx-num">${escHtml(h.money(m.value))}</span></div>` +
      `<div class="fx-r">${String(pctSpan(m.change_ratio, h))}<span class="fx-muted fx-num">${escHtml(h.money(m.change_abs, { signed: true }))}</span></div></div>`).join('') +
    `<p class="fx-hint">${escHtml(h.t('finance.movers.spark'))} ${escHtml(h.t('finance.unavailable.provider'))}</p></section>`;
}

/* ── Portfolio ──────────────────────────────────────────────────────────────────────────────────── */

const OPENABLE = { investment: 'investment', bank: 'bank' };

export function renderPortfolio(d, st, h) {
  const acc = d.accounts;
  const groups = groupAccounts(acc.accounts);
  const liabs = liabilitiesOf(d.net_worth);
  let html = `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.pf.title'))}</h2></div>`;
  html += groups.map(g => `<div class="fx-grp fx-grp-h"><h3>${escHtml(g.group || h.t('finance.pf.nogroup'))}</h3><span class="fx-num">${escHtml(h.money(g.total))}</span></div>` +
    g.accounts.map(a => accountRow(a, h)).join('')).join('');
  if (liabs.length) {
    const owed = liabs.reduce((s, c) => s + Math.abs(Number(c.value) || 0), 0);
    html += `<div class="fx-grp fx-grp-h"><h3>${escHtml(h.t('finance.pf.liabilities'))}</h3><span class="fx-num fx-dn">${escHtml(h.money(-owed))}</span></div>` +
      liabs.map(c => `<div class="fx-row"><div class="fx-l"><span>${escHtml(c.label)}</span><span class="fx-muted">${escHtml(c.manual ? h.t('finance.pf.manual') : '')}</span></div><div class="fx-r fx-num fx-dn">${escHtml(h.money(-Math.abs(c.value)))}</div></div>`).join('');
  }
  html += basisHtml(acc.basis, h) + '</section>';
  html += renderAllocation(d.allocation, st, h);
  return html;
}

function accountRow(a, h) {
  const open = OPENABLE[a.kind];
  const sub = open === 'investment' ? h.t('finance.pf.open.investment') : open === 'bank' ? h.t('finance.pf.open.bank') : '';
  const stale = a.as_of ? '' : `<span class="fx-muted">${escHtml(h.t('finance.pf.noasof'))}</span>`;
  const markHtml = avatar(a.institution || a.name, h, { small: true });
  const inner = `${markHtml}<div class="fx-l"><span>${escHtml(a.name)}</span>${sub ? `<span class="fx-muted">${escHtml(a.institution ? a.institution + ' · ' + sub : sub)}</span>` : (a.institution ? `<span class="fx-muted">${escHtml(a.institution)}</span>` : stale)}</div>` +
    `<div class="fx-r fx-num"><span>${escHtml(h.money(a.value, { currency: a.currency }))}</span></div>`;
  return open
    ? `<button type="button" class="fx-row fx-rowbtn" data-fx-open="${escHtml(open)}" data-fx-id="${escHtml(a.id)}">${String(inner)}<span class="fx-chev" aria-hidden="true">›</span></button>`
    : `<div class="fx-row">${String(inner)}</div>`;
}

export function renderAllocation(alloc, st, h) {
  if (!alloc) return '';
  const dim = ALLOC_DIMS.includes(st.dim) ? st.dim : 'asset';
  const slices = (alloc.slices || []).map((s, i) => ({ label: s.label, value: s.value, color: colorAt(i), ratio: s.ratio }));
  let html = `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.alloc.title'))}</h2></div>` +
    segment(ALLOC_DIMS.map(v => ({ value: v, label: h.t(`finance.alloc.dim.${v}`) })), dim, 'fx-dim', h.t('finance.alloc.region'), h);
  const total = h.money(alloc.total);
  html += `<div class="fx-donutwrap">${donut(slices, { center: [h.t('finance.alloc.total'), total], label: h.t('finance.alloc.chart', { dim: h.t(`finance.alloc.dim.${dim}`) }) })}` +
    `<ul class="fx-legend">` + slices.map(s => `<li><span><i class="fx-dot" style="background:${escHtml(s.color)}"></i>${escHtml(s.label)}</span><span class="fx-num">${escHtml(h.pct(s.ratio, { digits: 1, signed: false }))} · ${escHtml(h.money(s.value))}</span></li>`).join('') + '</ul></div>';
  html += dataTable({ caption: h.t('finance.alloc.chart', { dim: h.t(`finance.alloc.dim.${dim}`) }), columns: [h.t('finance.col.name'), h.t('finance.col.share'), h.t('finance.col.value')], rows: slices.map(s => [s.label, h.pct(s.ratio, { digits: 1, signed: false }), h.money(s.value)]) });
  if (typeof alloc.coverage_ratio === 'number' && alloc.coverage_ratio < 0.999) html += `<p class="fx-hint">${escHtml(h.t('finance.alloc.coverage', { pct: h.pct(alloc.coverage_ratio, { digits: 0, signed: false }) }))}</p>`;
  return html + basisHtml(alloc.basis, h) + '</section>';
}

/* ── the investment account ─────────────────────────────────────────────────────────────────────── */

const INV_TABS = ['positions', 'performance', 'lots', 'movements', 'dividends'];

export function renderInvestment(d, st, h) {
  const a = d.account;
  const gain = d.returns && d.returns.unrealised_gain;
  let html = `<button type="button" class="fx-back" data-fx-back>‹ ${escHtml(h.t('finance.back'))}</button>` +
    `<section class="fx-card"><div class="fx-dhead">${String(avatar(a.institution || a.name, h))}<div><h2>${escHtml(a.name)}</h2><p class="fx-muted">${escHtml([a.institution, h.t('finance.kind.investment')].filter(Boolean).join(' · '))}</p></div></div>` +
    `<p class="fx-big fx-num">${escHtml(h.money(a.value, { currency: a.currency }))}</p>` +
    (typeof gain === 'number' ? `<p class="fx-delta">${String(signed(gain, h))} <span class="fx-muted">${escHtml(h.t('finance.inv.unrealised'))}</span></p>` : '') +
    basisHtml(d.basis, h) + '</section>';
  html += `<section class="fx-card">` + segment(INV_TABS.map(v => ({ value: v, label: h.t(`finance.inv.tab.${v}`) })), st.invTab, 'fx-inv', h.t('finance.inv.region'), h) + '</section>';
  switch (st.invTab) {
    case 'performance': return html + invPerformance(d, st, h);
    case 'lots': return html + invLots(d, h);
    case 'movements': return html + invMovements(d, h);
    case 'dividends': return html + invDividends(d, h);
    default: return html + invPositions(d, h);
  }
}

function invPositions(d, h) {
  const rows = d.positions || [];
  if (!rows.length) return `<section class="fx-card"><p class="fx-muted">${escHtml(h.t('finance.inv.nopositions'))}</p></section>`;
  const cash = d.account.cash;
  return `<section class="fx-card"><div class="fx-scroll"><table class="fx-tbl"><thead><tr><th scope="col">${escHtml(h.t('finance.col.position'))}</th><th scope="col">${escHtml(h.t('finance.col.value'))}</th><th scope="col">${escHtml(h.t('finance.col.return'))}</th></tr></thead><tbody>` +
    rows.map(p => `<tr><th scope="row">${escHtml(p.name || p.symbol)}<span class="fx-muted">${escHtml(p.symbol)} · ${escHtml(h.t('finance.col.weight'))} ${escHtml(h.pct(p.weight, { digits: 1, signed: false }))}</span></th><td class="fx-num">${escHtml(h.money(p.value))}</td><td class="fx-num">${p.gain_ratio === null || p.gain_ratio === undefined ? DASH : pctSpan(p.gain_ratio, h)}</td></tr>`).join('') +
    (typeof cash === 'number' ? `<tr><th scope="row">${escHtml(h.t('finance.inv.cash'))}</th><td class="fx-num">${escHtml(h.money(cash))}</td><td class="fx-num fx-muted">${String(DASH)}</td></tr>` : '') +
    '</tbody></table></div></section>';
}

function invPerformance(d, st, h) {
  const r = d.returns || {};
  const chips = `<div class="fx-periods" role="group" aria-label="${escHtml(h.t('finance.period.region'))}">` + PERIODS.map(p =>
    `<button type="button" data-fx-invperiod="${escHtml(p)}" aria-pressed="${st.invPeriod === p}">${escHtml(h.t(`finance.period.short.${p}`))}</button>`).join('') + '</div>';
  const noReturns = r.source === 'none' || (r.twr === null && r.mwr_annualised === null);
  let html = `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.perf.title'))}</h2></div>${String(chips)}`;
  if (noReturns) return html + unavailable('finance.perf.title', h) + '</section>';
  html += `<div class="fx-two"><div><p class="fx-lbl">${escHtml(r.twr_label === 'time-weighted' ? h.t('finance.perf.twr') : r.twr_label)}</p><p class="fx-score">${String(pctSpan(r.twr, h))}</p><p class="fx-muted">${escHtml(r.twr_annualised === null || r.twr_annualised === undefined ? '' : h.t('finance.perf.annualised', { pct: h.pct(r.twr_annualised) }))}</p></div>` +
    `<div><p class="fx-lbl">${escHtml(r.mwr_label === 'money-weighted' ? h.t('finance.perf.mwr') : r.mwr_label)}</p><p class="fx-score">${String(pctSpan(r.mwr_annualised, h))}</p><p class="fx-muted">${escHtml(h.t('finance.perf.annualised_always'))}</p></div></div>`;
  const row = (labelKey, v, kind) => (typeof v === 'number'
    ? `<div class="fx-row"><div class="fx-l"><span>${escHtml(h.t(labelKey))}</span></div><div class="fx-r">${kind === 'fee' ? `<span class="fx-num fx-dn">${escHtml(h.money(-Math.abs(v)))}</span>` : signed(v, h)}</div></div>` : '');
  html += row('finance.perf.unrealised', r.unrealised_gain) + row('finance.perf.realised', r.realised_gain) + row('finance.perf.dividends', r.dividends) + row('finance.perf.fees', r.fees, 'fee');
  html += `<p class="fx-hint">${escHtml(h.t('finance.perf.explain'))} ${escHtml(r.source === 'computed' ? h.t('finance.perf.computed') : h.t('finance.perf.provider'))}</p>`;
  (r.notes || []).forEach(n => { html += `<p class="fx-hint">${escHtml(n)}</p>`; });
  return html + '</section>';
}

function invLots(d, h) {
  if (!can(d.meta, 'lots')) return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.inv.tab.lots'))}</h2></div>${String(unavailable('finance.inv.tab.lots', h))}</section>`;
  const lots = d.lots || [];
  if (!lots.length) return `<section class="fx-card"><p class="fx-muted">${escHtml(h.t('finance.inv.nolots'))}</p></section>`;
  return `<section class="fx-card"><div class="fx-scroll"><table class="fx-tbl"><thead><tr><th scope="col">${escHtml(h.t('finance.col.date'))}</th><th scope="col">${escHtml(h.t('finance.col.position'))}</th><th scope="col">${escHtml(h.t('finance.col.qty'))}</th><th scope="col">${escHtml(h.t('finance.col.cost'))}</th></tr></thead><tbody>` +
    lots.map(l => `<tr><th scope="row">${escHtml(h.day(l.opened, 'medium'))}</th><td>${escHtml(l.symbol)}</td><td class="fx-num">${escHtml(fmtNum(l.quantity, { digits: 4 }, h.loc))}</td><td class="fx-num">${escHtml(h.money(l.unit_cost, { decimals: 2 }))}</td></tr>`).join('') + '</tbody></table></div></section>';
}

const MOVEMENT_TYPE = new Set(['buy', 'sell', 'dividend', 'deposit', 'withdrawal', 'fee', 'interest', 'tax', 'transfer']);

function invMovements(d, h) {
  const rows = d.movements || [];
  if (!rows.length) return `<section class="fx-card"><p class="fx-muted">${escHtml(h.t('finance.inv.nomovements'))}</p></section>`;
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.inv.tab.movements'))}</h2></div>` + rows.map(m => {
    const type = MOVEMENT_TYPE.has(String(m.type).toLowerCase()) ? h.t(`finance.movement.${String(m.type).toLowerCase()}`) : m.type;
    const what = [type, m.symbol].filter(Boolean).join(' · ') + (m.quantity ? ` · ${fmtNum(m.quantity, { digits: 4 }, h.loc)}` : '');
    return `<div class="fx-tx"><div class="fx-d">${escHtml(what)}<div class="fx-muted">${escHtml(h.day(m.date, 'medium'))}${m.fee ? ' · ' + escHtml(h.t('finance.movement.fee_note', { fee: h.money(m.fee, { decimals: 2 }) })) : ''}</div></div><div class="fx-num ${String(m.amount > 0 ? 'fx-up' : '')}">${escHtml(h.money(m.amount, { decimals: 2, signed: true }))}</div></div>`;
  }).join('') + '</section>';
}

function invDividends(d, h) {
  const rows = d.dividends || [];
  if (!rows.length) return `<section class="fx-card"><p class="fx-muted">${escHtml(h.t('finance.inv.nodividends'))}</p></section>`;
  const total = rows.reduce((s, r) => s + r.amount, 0);
  const mx = Math.max(...rows.map(r => r.amount), 1);
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.inv.tab.dividends'))}</h2><span class="fx-num fx-up">${escHtml(h.money(total, { decimals: 2 }))}</span></div>` +
    `<div class="fx-minibars" role="img" aria-label="${escHtml(h.t('finance.div.chart'))}">` + rows.map(r => `<span style="height:${Number(Math.max(4, Math.round(r.amount / mx * 100)))}%"></span>`).join('') + '</div>' +
    rows.map(r => `<div class="fx-row"><div class="fx-l"><span>${escHtml(r.symbol)}</span><span class="fx-muted">${escHtml(h.day(r.date, 'medium'))}</span></div><div class="fx-r fx-num fx-up">${escHtml(h.money(r.amount, { decimals: 2 }))}</div></div>`).join('') +
    `<p class="fx-hint">${escHtml(h.t('finance.div.note'))}</p></section>`;
}

/* ── the bank account ───────────────────────────────────────────────────────────────────────────── */

export function renderBank(d, st, h) {
  const q = st.bank || { q: '', dir: 'all', cat: '' };
  let html = `<button type="button" class="fx-back" data-fx-back>‹ ${escHtml(h.t('finance.back'))}</button>` +
    `<section class="fx-card"><div class="fx-dhead">${String(avatar(d.account_name, h))}<div><h2>${escHtml(d.account_name)}</h2><p class="fx-muted">${escHtml(h.t('finance.kind.bank'))}</p></div></div>` +
    `<p class="fx-big fx-num">${escHtml(typeof d.balance === 'number' ? h.money(d.balance) : DASH)}</p>${String(basisHtml(d.basis, h))}</section>`;
  html += `<section class="fx-card"><input class="fx-field" id="fx-q" type="search" value="${escHtml(q.q)}" placeholder="${escHtml(h.t('finance.bank.search'))}" aria-label="${escHtml(h.t('finance.bank.search'))}">` +
    `<div class="fx-fl">` + segment([{ value: 'all', label: h.t('finance.bank.all') }, { value: 'in', label: h.t('finance.bank.in') }, { value: 'out', label: h.t('finance.bank.out') }], q.dir, 'fx-dir', h.t('finance.bank.direction'), h) +
    `<select class="fx-field fx-select" id="fx-cat" aria-label="${escHtml(h.t('finance.bank.category'))}"><option value="">${escHtml(h.t('finance.bank.allcats'))}</option>` +
    (d.categories || []).map(c => `<option value="${escHtml(c)}"${q.cat === c ? ' selected' : ''}>${escHtml(c)}</option>`).join('') + '</select></div>' +
    `<div id="fx-txlist">${String(renderBankList(d, h))}</div></section>`;
  return html;
}

/** The part of the bank screen that changes while typing: the days and the movements (the page redraws only this). */
export function renderBankList(d, h) {
  if (!d.days || !d.days.length) return `<p class="fx-hint">${escHtml(h.t('finance.bank.nomatch'))}</p>`;
  return d.days.map(g => `<div class="fx-day"><span>${escHtml(h.day(g.date, 'long'))}</span><span class="fx-num">${escHtml(h.money(g.total, { decimals: 2, signed: true }))}</span></div>` +
    g.items.map(t => `<div class="fx-tx"><div class="fx-d">${escHtml(t.description)}<div class="fx-muted">${t.category ? escHtml(t.category) : escHtml(h.t('finance.bank.uncategorised'))}${t.joint ? ' · ' + escHtml(h.t('finance.bank.joint')) : ''}</div></div>` +
      `<div class="fx-num ${String(t.amount > 0 ? 'fx-up' : '')}">${escHtml(h.money(t.amount, { decimals: 2, signed: true }))}</div></div>`).join('')).join('') +
    `<p class="fx-hint">${escHtml(h.t('finance.bank.summary', { shown: d.matched, count: d.count, in: h.money(d.total_in, { decimals: 2 }), out: h.money(d.total_out, { decimals: 2 }) }))}</p>`;
}

/* ── the states around the data ─────────────────────────────────────────────────────────────────── */

/** The state of a screen that has no data: why, and what to do. `kind` is `classifyError()`'s answer or `empty`. */
export function renderState(kind, h, detail = '') {
  const k = ['disabled', 'not_linked', 'no_bank', 'unavailable', 'provider', 'timeout', 'not_found', 'empty'].includes(kind) ? kind : 'error';
  const retry = ['provider', 'timeout', 'error'].includes(k) ? `<button type="button" class="fx-btn" data-fx-retry>${escHtml(h.t('finance.state.retry'))}</button>` : '';
  const settings = ['not_linked', 'no_bank'].includes(k) ? `<button type="button" class="fx-btn" data-fx-settings>${escHtml(h.t('finance.state.settings'))}</button>` : '';
  return `<section class="fx-card fx-state" role="${String(['provider', 'timeout', 'error'].includes(k) ? 'alert' : 'status')}"><h2>${escHtml(h.t(`finance.state.${k}.title`))}</h2><p>${escHtml(h.t(`finance.state.${k}.body`))}</p>` +
    (detail ? `<p class="fx-muted">${escHtml(detail)}</p>` : '') + retry + settings + '</section>';
}


/* ── Budget ─────────────────────────────────────────────────────────────────────────────────────── */

const BUDGET_VIEWS = ['overview', 'categories', 'flows', 'recurring'];
const CADENCE = new Set(['weekly', 'monthly', 'quarterly', 'yearly']);
const STRUCTURAL = { hub: '', savings: 'finance.budget.savings', invested: 'finance.budget.invested', deficit: 'finance.budget.deficit' };

/** A category name is content, but the server's own «other» bucket is a structural id the client localises. */
function nodeName(n, h) {
  if (n.id === 'hub') return '';                      // the pool has no name of its own
  if (n.id === 'out:other_expenses') return h.t('finance.budget.other');
  return STRUCTURAL[n.id] ? h.t(STRUCTURAL[n.id]) : n.label;
}

/** A long name on a chart label: cut with an ellipsis (the full name is in the data table). */
function clip(text, max) {
  const chars = Array.from(String(text || ''));
  return chars.length > max ? chars.slice(0, max - 1).join('') + '\u2026' : chars.join('');
}

/** Spending going up is the bad direction: the colour is inverted (the sign and the arrow still say what happened). */
function spendTrend(ratio) { return ratio === null || ratio === undefined || ratio === 0 ? 'flat' : ratio > 0 ? 'dn' : 'up'; }

function monthBar(b, h) {
  const asOf = String(b.meta.as_of || '').slice(0, 7);
  const next = shiftMonth(b.month, 1);
  const canNext = next && asOf && next <= asOf;
  return `<div class="fx-monthbar"><button type="button" data-fx-month="prev" aria-label="${escHtml(h.t('finance.budget.prev'))}">\u2039</button>` +
    `<h2>${escHtml(monthLabel(b.month, h.loc))}</h2>` +
    `<button type="button" data-fx-month="next" aria-label="${escHtml(h.t('finance.budget.next'))}"${canNext ? '' : ' disabled aria-disabled="true"'}>\u203A</button></div>`;
}

export function renderBudget(d, st, h) {
  // SPEC 943: the plan's views exist only where the server declared their capability; with none declared this is today's screen, byte for byte
  const extra = planViews(st.caps);
  const views = extra.length ? BUDGET_VIEWS.concat(extra) : BUDGET_VIEWS;
  const view = views.includes(st.bd) ? st.bd : 'overview';
  const seg = segment(views.map(v => ({ value: v, label: h.t(`finance.budget.view.${v}`) })), view, 'fx-bd', h.t('finance.budget.region'), h);
  if (view === 'recurring') return `<section class="fx-card">${String(seg)}</section>` + renderRecurring(d.recurring, h);
  if (extra.includes(view)) {
    const month = MONTH_VIEWS.has(view) && d.budget ? monthBar(d.budget, h) : '';
    return `<section class="fx-card">${String(month)}${String(seg)}</section>` + renderPlanView(view, d.plan || {}, d.budget, st, h);
  }
  const b = d.budget;
  const head = `<section class="fx-card">${String(monthBar(b, h))}${String(seg)}</section>`;
  if (view === 'categories') return head + renderCategories(b, d.drill, st, h);
  if (view === 'flows') return head + renderFlows(d.sankey, h);
  return head + renderOverview(b, d.cashflow, h);
}

function renderOverview(b, cf, h) {
  const ratio = typeof b.savings_ratio === 'number' ? ` (${h.pct(b.savings_ratio, { digits: 0, signed: false })} ${h.t('finance.budget.ofincome')})` : '';
  let html = `<section class="fx-card"><div class="fx-two"><div><p class="fx-lbl">${escHtml(h.t('finance.budget.in'))}</p><p class="fx-score fx-num fx-up">${escHtml(h.money(b.money_in))}</p></div>` +
    `<div><p class="fx-lbl">${escHtml(h.t('finance.budget.out'))}</p><p class="fx-score fx-num">${escHtml(h.money(b.money_out))}</p></div></div>` +
    `<p class="fx-delta">${String(signed(b.savings, h))} <span class="fx-muted">${escHtml(h.t('finance.budget.saved') + ratio)}</span></p>`;
  if (b.recurring) html += `<p class="fx-muted">${escHtml(h.t('finance.budget.recurring.month', { amount: h.money(b.recurring) }))}</p>`;
  html += basisHtml(b.basis, h) + '</section>';
  if (cf && cf.months && cf.months.length) {
    const label = h.t('finance.budget.chart.flows');
    const months = cf.months.map(m => ({ label: monthShort(m.month, h.loc), income: m.income, expenses: m.expenses }));
    html += `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.budget.flows.title'))}</h2><span class="fx-muted">${escHtml(h.t('finance.budget.months', { n: cf.months.length }))}</span></div>` +
      bars(months, { fmt: v => h.money(v, { compact: true }), label }) +
      `<div class="fx-fl"><span class="fx-chip fx-chip-ok"><i class="fx-dot" style="background:var(--aqua);margin:0"></i> ${escHtml(h.t('finance.budget.in'))}</span><span class="fx-chip fx-chip-warn"><i class="fx-dot" style="background:var(--amber);margin:0"></i> ${escHtml(h.t('finance.budget.out'))}</span></div>` +
      (typeof cf.average_income === 'number' ? `<p class="fx-muted">${escHtml(h.t('finance.budget.average', { income: h.money(cf.average_income), expenses: h.money(cf.average_expenses) }))}</p>` : '') +
      dataTable({ caption: label, columns: [h.t('finance.col.month'), h.t('finance.budget.in'), h.t('finance.budget.out')], rows: cf.months.map(m => [monthLabel(m.month, h.loc), h.money(m.income), h.money(m.expenses)]) }) +
      basisHtml(cf.basis, h) + '</section>';
  }
  html += (b.envelopes && b.envelopes.length)
    ? `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.budget.envelopes'))}</h2></div>${b.envelopes.map(e => `<div class="fx-row"><div class="fx-l"><span>${escHtml(e.name || e.category || '')}</span></div></div>`).join('')}</section>`
    : `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.budget.envelopes'))}</h2></div>${String(unavailable('finance.budget.envelopes', h))}</section>`;
  return html;
}

function renderCategories(b, drill, st, h) {
  const cats = b.categories || [];
  if (!cats.length) return `<section class="fx-card"><p class="fx-muted">${escHtml(h.t('finance.budget.nocats'))}</p></section>`;
  const slices = cats.map((c, i) => ({ label: c.category, value: c.amount, color: colorAt(i), ratio: c.ratio }));
  const donutHtml = donut(slices, { center: [h.t('finance.budget.out'), h.money(b.money_out)], label: h.t('finance.budget.chart.cats'), selected: st.cat });
  let html = `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.budget.cats.title'))}</h2><span class="fx-muted">${escHtml(h.t('finance.budget.cats.hint'))}</span></div>` +
    `<div class="fx-donutwrap">${donutHtml}` +
    `<ul class="fx-legend">` + slices.map(s => `<li><button type="button" data-fx-cat="${escHtml(s.label)}" aria-pressed="${st.cat === s.label}"><span><i class="fx-dot" style="background:${escHtml(s.color)}"></i>${escHtml(s.label)}</span><span class="fx-num">${escHtml(h.pct(s.ratio, { digits: 0, signed: false }))} \u00b7 ${escHtml(h.money(s.value))}</span></button></li>`).join('') + '</ul></div>' +
    dataTable({ caption: h.t('finance.budget.chart.cats'), columns: [h.t('finance.col.name'), h.t('finance.col.share'), h.t('finance.col.value')], rows: slices.map(s => [s.label, h.pct(s.ratio, { digits: 0, signed: false }), h.money(s.value)]) }) +
    basisHtml(b.basis, h) + '</section>';
  if (st.cat) html += renderDrill(st.cat, drill, h);
  html += `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.budget.trend.title'))}</h2><span class="fx-muted">${escHtml(h.t('finance.budget.trend.hint'))}</span></div>` +
    cats.map(c => {
      const cls = spendTrend(c.change_ratio);
      const sparkHtml = sparkline(c.trend, { up: cls !== 'dn' });
      const change = c.change_ratio === null || c.change_ratio === undefined ? `<span class="fx-muted">${String(DASH)}</span>` : `<span class="fx-num fx-${escHtml(cls)}">${String(arrow(c.change_ratio) ? arrow(c.change_ratio) + ' ' : '')}${escHtml(h.pct(c.change_ratio, { digits: 0 }))}</span>`;
      return `<div class="fx-row"><div class="fx-l"><span>${escHtml(c.category)}</span><span class="fx-muted fx-num">${escHtml(h.money(c.amount))}</span></div>${sparkHtml}<div class="fx-r">${String(change)}</div></div>`;
    }).join('') + `<p class="fx-hint">${escHtml(h.t('finance.budget.trend.note'))}</p></section>`;
  return html;
}

/** The movements of the chosen category: `drill` is null while loading, an array (possibly empty) once read. */
function renderDrill(cat, drill, h) {
  let body;
  if (drill === null || drill === undefined) body = `<p class="fx-muted">${escHtml(h.t('finance.budget.drill.loading'))}</p>`;
  else if (!drill.length) body = `<p class="fx-hint">${escHtml(h.t('finance.budget.drill.none'))}</p>`;
  else body = drill.map(t => `<div class="fx-tx"><div class="fx-d">${escHtml(t.description)}<div class="fx-muted">${escHtml(h.day(t.date, 'medium'))}${t.account_name ? ' \u00b7 ' + escHtml(t.account_name) : ''}</div></div><div class="fx-num">${escHtml(h.money(t.amount, { decimals: 2, signed: true }))}</div></div>`).join('');
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(cat)}</h2><button type="button" class="fx-lnk" data-fx-cat="">${escHtml(h.t('finance.budget.drill.clear'))}</button></div>${String(body)}</section>`;
}

function renderFlows(sk, h) {
  if (!sk || !sk.links || !sk.links.length) return `<section class="fx-card"><p class="fx-muted">${escHtml(h.t('finance.budget.flows.none'))}</p></section>`;
  const label = h.t('finance.budget.chart.sankey');
  const rows = sk.links.map(l => {
    const a = sk.nodes.find(n => n.id === l.source), z = sk.nodes.find(n => n.id === l.target);
    return [`${nodeName(a, h) || h.t('finance.budget.pool')} \u2192 ${nodeName(z, h) || h.t('finance.budget.pool')}`, h.money(l.value)];
  });
  const deficit = sk.nodes.some(n => n.kind === 'deficit');
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.budget.flows.where'))}</h2></div>` +
    sankey(sk.nodes, sk.links, { label, labelOf: n => `${clip(nodeName(n, h), 15)} ${h.money(n.value, { compact: true })}` }) +
    (deficit ? `<p class="fx-hint">${escHtml(h.t('finance.budget.flows.deficit'))}</p>` : '') +
    dataTable({ caption: label, columns: [h.t('finance.col.flow'), h.t('finance.col.value')], rows }) +
    `<p class="fx-muted">${escHtml(h.t('finance.budget.flows.note'))}</p>${String(basisHtml(sk.basis, h))}</section>`;
}

function renderRecurring(rc, h) {
  const items = ((rc && rc.items) || []).filter(i => i.active !== false).sort((a, b) => b.yearly - a.yearly);
  if (!items.length) return `<section class="fx-card"><p class="fx-muted">${escHtml(h.t('finance.budget.recurring.none'))}</p></section>`;
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.budget.recurring.title'))}</h2><span class="fx-num">${escHtml(h.t('finance.budget.recurring.yearly', { amount: h.money(rc.yearly_active) }))}</span></div>` +
    items.map(i => {
      const cad = CADENCE.has(i.cadence) ? h.t(`finance.cadence.${i.cadence}`) : i.cadence;
      return `<div class="fx-row"><div class="fx-l"><span>${escHtml(i.merchant)}</span><span class="fx-muted">${escHtml([i.category, cad].filter(Boolean).join(' \u00b7 '))}${i.next ? ' \u00b7 ' + escHtml(h.t('finance.budget.recurring.next', { date: h.day(i.next, 'short') })) : ''}</span></div>` +
        `<div class="fx-r fx-num"><span>${escHtml(h.money(i.amount, { decimals: 2 }))}</span><span class="fx-muted">${escHtml(h.t('finance.budget.recurring.peryear', { amount: h.money(i.yearly) }))}</span></div></div>`;
    }).join('') + `<p class="fx-hint">${escHtml(h.t('finance.budget.recurring.note'))}</p></section>`;
}


/* ── Household (SPEC §911): totals each adult agreed to share, joint accounts once; never spending or categories ───────── */

const NW_ORDER = ['total', 'net', 'financial'];

export function renderHousehold(d, st, h) {
  const mine = d.members.find(m => m.is_me);
  const toggle = `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.hh.share.title'))}</h2></div>` +
    `<p class="fx-muted">${escHtml(h.t('finance.hh.share.body'))}</p>` +
    `<button type="button" class="fx-btn" data-fx-share="${d.my_sharing ? 'off' : 'on'}" aria-pressed="${String(d.my_sharing)}">${escHtml(h.t(d.my_sharing ? 'finance.hh.share.stop' : 'finance.hh.share.start'))}</button>` +
    (mine && mine.waiting ? `<p class="fx-hint" role="note">${escHtml(h.t('finance.hh.waiting'))}</p>` : '') + '</section>';
  const lines = NW_ORDER.map(v => d.totals.find(t => t.view === v)).filter(Boolean);
  const anyShared = d.members.some(m => m.shared && !m.waiting);
  const hero = `<section class="fx-card fx-hero"><p class="fx-lbl">${escHtml(h.t('finance.hh.total'))}</p>` +
    (anyShared
      ? lines.map(l => `<div class="fx-row"><div class="fx-l"><span>${escHtml(h.t(NW_LABEL[l.view]))}</span></div><span class="fx-num">${escHtml(h.money(l.value))}</span></div>`).join('') + (lines[0] ? String(basisHtml(lines[0].basis, h)) : '')
      : `<p class="fx-hint">${escHtml(h.t('finance.hh.none'))}</p>`) + '</section>';
  const members = `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.hh.members'))}</h2></div>` + d.members.map(m => {
    const name = escHtml(m.person) + (m.is_me ? ` <span class="fx-muted">(${escHtml(h.t('finance.hh.you'))})</span>` : '');
    if (!m.shared) return `<div class="fx-row"><div class="fx-l">${String(avatar(m.person, h, { small: true }))}<span>${String(name)}</span></div><span class="fx-chip">${escHtml(h.t('finance.hh.notshared'))}</span></div>`;
    if (m.waiting || m.total === null) return `<div class="fx-row"><div class="fx-l">${String(avatar(m.person, h, { small: true }))}<span>${String(name)}</span></div><span class="fx-muted">${escHtml(h.t('finance.hh.pending'))}</span></div>`;
    const age = m.stale_days >= 7 ? ` <span class="fx-chip fx-chip-warn">${escHtml(h.t('finance.hh.stale', { days: m.stale_days }))}</span>` : '';
    return `<div class="fx-row"><div class="fx-l">${String(avatar(m.person, h, { small: true }))}<span>${String(name)}</span>${String(age)}</div>` +
      `<div class="fx-r"><span class="fx-num">${escHtml(h.money(m.net))}</span><span class="fx-muted">${escHtml(h.t('finance.nwshort.net'))} · ${escHtml(h.day(m.as_of, 'medium'))}</span></div></div>`;
  }).join('') + '</section>';
  const joint = d.joint.length
    ? `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.hh.joint'))}</h2></div>` + d.joint.map(j =>
      `<div class="fx-row"><div class="fx-l"><span>${escHtml(j.name)}</span> <span class="fx-muted">${escHtml(j.holders.join(', '))}</span></div>` +
      `<div class="fx-r"><span class="fx-num">${escHtml(h.money(j.value))}</span>${j.counted ? `<span class="fx-chip fx-chip-ok">${escHtml(h.t('finance.hh.counted'))}</span>` : `<span class="fx-chip">${escHtml(h.t('finance.hh.notcounted'))}</span>`}</div></div>`).join('') + '</section>'
    : '';
  const privacy = `<p class="fx-basis">${escHtml(h.t('finance.hh.privacy'))}</p>`;
  return toggle + hero + members + joint + privacy;
}

/* ── Assets («Beni», SPEC 922 slice 1): one row per asset, then the liabilities. Read only. ───────────────────────────────── */

export function renderAssets(assets, liabilities, st, h) {
  const rows = (assets && assets.assets) || [];
  const debts = (liabilities && liabilities.liabilities) || [];
  const age = x => (x.stale ? `<span class="fx-chip fx-chip-warn">${escHtml(h.t('finance.as.stale'))}</span>` : '');
  const when = d => (d ? `<span class="fx-muted">${escHtml(h.t('finance.as.asof', { date: h.day(d, 'medium') }))}</span>` : `<span class="fx-muted">${escHtml(h.t('finance.as.novalue'))}</span>`);
  const assetRow = a => `<div class="fx-row"><div class="fx-l"><span>${escHtml(a.name)}</span><span class="fx-muted">${escHtml(h.t(`finance.as.cat.${a.category}`))}</span>${String(age(a))}</div>` +
    `<div class="fx-r"><span class="fx-num">${escHtml(a.value === null || a.value === undefined ? DASH : h.money(a.value, { currency: a.currency }))}</span>${String(when(a.value_as_of))}</div></div>`;
  let html = `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.as.title'))}</h2></div>`;
  html += rows.length ? rows.map(assetRow).join('') : `<p class="fx-hint">${escHtml(h.t('finance.as.empty'))}</p>`;
  if (assets && assets.totals) html += assets.totals.map(t => `<div class="fx-grp fx-grp-h"><h3>${escHtml(h.t('finance.as.total', { count: t.count }))}</h3><span class="fx-num">${escHtml(h.money(t.value, { currency: t.currency }))}</span></div>`).join('');
  if (assets && assets.basis) html += basisHtml(assets.basis, h);
  html += '</section>';
  if (debts.length) {
    html += `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.as.liabilities'))}</h2></div>` + debts.map(l =>
      `<div class="fx-row"><div class="fx-l"><span>${escHtml(l.name)}</span>${String(age(l))}</div><div class="fx-r"><span class="fx-num fx-dn">${escHtml(l.principal_residual === null || l.principal_residual === undefined ? DASH : h.money(-Math.abs(l.principal_residual), { currency: l.currency }))}</span>${String(when(l.residual_as_of))}</div></div>`).join('') +
      (liabilities.basis ? basisHtml(liabilities.basis, h) : '') + '</section>';
  }
  return html;
}
