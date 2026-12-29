// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), the Overview: net worth with a range selector and history chart, allocation (donut + table),
 * cash flow (bars + savings rate), returns, "what changed", accounts, goals. Wired to the routes that exist today:
 * `overview`, `net-worth`, `allocation`, `accounts`, `cashflow`, `categories`, `accounts/<id>/investment`, `household`.
 * Everything the server does not provide (benchmark, forecast, written insights) says so, in place.
 *
 * Only `overview` is required: any other part that fails shows its own quiet line and the rest of the page stays.
 * No value is ever put in a URL, a log or a storage key.
 */
import { escHtml } from '../finance/esc.js';
import { RANGES, RANGE_PERIOD } from './prefs.js';
import { axisLabel } from './fmt.js';
import { lineArea, donut, bars, legendHtml, tableHtml } from './chart.js';
import { attachCrosshair, attachDonutLinks } from './interact.js';
import { headline, allocationRows, cashflowModel, whatChanged, accountGroups, accountKind, lastMonthsRange, familyModel } from './model.js';
import { amtHtml, deltaHtml, segmentHtml, cardHtml, chartFigureHtml, basisHtml, barHtml, partMissingHtml, chartWidth } from './parts.js';
import { soonHtml } from './states.js';
import { routeHref } from './router.js';

const settled = async (p, kindOf) => { try { return { ok: await p }; } catch (e) { if (e && e.name === 'AbortError') throw e; return { error: kindOf(e) }; } };
const kindOf = e => (e && e.kind) || 'error';

export const overview = {
  async load({ client, prefs, signal }) {
    if (prefs.person === 'family') return { family: familyModel(await client.get('household', {}, { signal })) };
    const period = RANGE_PERIOD[prefs.range];
    const ov = await client.get('overview', { period }, { signal });
    const win = lastMonthsRange(ov.meta && ov.meta.as_of, 6);
    const dim = 'class';
    const [alloc, accounts, cash, cats] = await Promise.all([
      settled(client.get('allocation', { dimension: dim }, { signal }), kindOf),
      settled(client.get('accounts', {}, { signal }), kindOf),
      win ? settled(client.get('cashflow', { dal: win.dal, al: win.al }, { signal }), kindOf) : { error: 'error' },
      win ? settled(client.get('categories', { dal: win.month + '-01', al: win.al }, { signal }), kindOf) : { error: 'error' },
    ]);
    const invAccounts = accounts.ok ? (accounts.ok.accounts || []).filter(a => a.kind === 'investment' && a.active !== false) : [];
    const invs = await Promise.all(invAccounts.map(a => settled(client.get(`accounts/${encodeURIComponent(a.id)}/investment`, { period: 'ALL' }, { signal }), kindOf)));
    return { ov, alloc, accounts, cash, cats, invs, dim, view: 'total', period };
  },

  render(data, ctx) {
    const { h } = ctx;
    if (data.family) return familyHtml(data.family, h);
    return `<div class="fa-grid-ov">${String(heroHtml(data, ctx))}${String(changedHtml(data, h))}${String(allocHtml(data, h))}${String(cashHtml(data, ctx))}${String(returnsHtml(data, h))}${String(accountsHtml(data, h))}${String(goalsHtml(data, h))}${String(futureHtml(h))}</div>`;
  },

  after(el, data, ctx) {
    if (data.family) return;
    const { h } = ctx;
    const reload = async (patch) => {
      Object.assign(data, patch);
      ctx.rerender();
    };
    el.querySelectorAll('[data-nwview]').forEach(b => b.addEventListener('click', () => reload({ view: b.dataset.nwview })));
    el.querySelectorAll('[data-range]').forEach(b => b.addEventListener('click', async () => {
      const range = b.dataset.range;
      if (!RANGES.includes(range)) return;
      ctx.setPref('range', range, { render: false });
      try {
        const nw = await ctx.client.get('net-worth', { period: RANGE_PERIOD[range] }, { signal: ctx.signal });
        data.ov = { ...data.ov, net_worth: nw };
        data.period = RANGE_PERIOD[range];
      } catch (e) { if (e && e.name === 'AbortError') return; }
      ctx.rerender();
      const fig = ctx.main.querySelector('#fa-nw-chart'); if (fig) fig.focus({ preventScroll: true });
    }));
    el.querySelectorAll('[data-dim]').forEach(b => b.addEventListener('click', async () => {
      const dim = b.dataset.dim;
      const alloc = await settled(ctx.client.get('allocation', { dimension: dim }, { signal: ctx.signal }), kindOf);
      reload({ alloc, dim });
    }));
    const head = headline(data.ov.net_worth, data.view);
    if (head && head.points.length > 1) {
      const fig = el.querySelector('#fa-nw-chart');
      const built = nwChart(head, h, ctx, data.period);
      attachCrosshair(fig, built.geom, built.tips);
    }
    attachDonutLinks(el);
  },
};

/* ── hero: net worth ───────────────────────────────────────────────────────────────────────────── */

function nwChart(head, h, ctx, period) {
  const f = h.f;
  const label = h.t('finance.chart.history', { view: h.t(`finance.nw.${head.view}`) });
  const width = chartWidth(ctx, true);
  const built = lineArea(head.points, { width, height: width < 480 ? 200 : 260, label, gid: 'fa-g-nw', fmtY: v => axisLabel(f, v), fmtX: d => (period === 'ALL' || period === '1Y' ? f.monthYear(d) : f.day(d, 'short')) });
  const tips = head.points.map(p => (f.hidden ? f.day(p.date) : `${f.day(p.date)} · ${f.money(p.value)}`));
  return { ...built, tips, label };
}

function heroHtml(data, ctx) {
  const { h } = ctx;
  const nw = data.ov.net_worth;
  const head = headline(nw, data.view);
  if (!head) return cardHtml({ id: 'fa-nw', title: h.t('finance.nw.total'), bodyHtml: partMissingHtml(h, 'finance.app.ov.nonetworth'), cls: 'fa-span-2' });
  const views = ['total', 'net', 'financial'].filter(v => (nw.totals || []).some(l => l.view === v)).map(v => ({ value: v, label: h.t(`finance.nwshort.${v}`) }));
  const ranges = RANGES.map(r => ({ value: r, label: h.t(`finance.period.short.${r === 'ALL' ? 'ALL' : r}`) }));
  const periodMsg = `finance.period.${data.period}`;
  const built = nwChart(head, h, ctx, data.period);
  const chartHtml = built.html ? chartFigureHtml({ svgHtml: built.html, label: built.label, id: 'fa-nw-chart' }) : partMissingHtml(h, 'finance.chart.nodata');
  const tableBlockHtml = built.html ? tableHtml({
    summary: h.t('finance.app.table'), caption: built.label,
    columns: [h.t('finance.col.date'), h.t('finance.col.value')],
    rows: head.points.filter((_, i, a) => i === a.length - 1 || i % Math.max(1, Math.ceil(a.length / 24)) === 0).map(p => [h.f.day(p.date), h.f.money(p.value)]),
  }) : '';
  const changeHtml = head.change ? `<p class="fa-delta-line">${String(deltaHtml(h, { abs: head.change.abs, ratio: head.change.ratio }))} <span class="fa-muted">${escHtml(h.t('finance.app.ov.over', { period: h.t(periodMsg) }))}</span></p>` : '';
  const subHtml = head.view === 'net' || head.hasLiabilities
    ? `<p class="fa-muted">${escHtml(h.t('finance.app.ov.assets_debts', { assets: h.f.money(head.assets), debts: h.f.money(head.liabilities) }))}</p>` : '';
  const toolsHtml = `<div class="fa-tools-row">${String(segmentHtml(views, data.view, 'nwview', h.t('finance.nw.region')))}${String(segmentHtml(ranges, data.period === 'ALL' ? 'ALL' : data.period, 'range', h.t('finance.period.region')))}</div>`;
  const bodyHtml = `<div class="fa-hero"><div class="fa-big">${String(amtHtml(h, head.value, { cls: 'fa-big-n' }))}</div>${changeHtml}${subHtml}</div>${chartHtml}${tableBlockHtml}${String(basisHtml(h, head.basis))}`;
  return cardHtml({ id: 'fa-nw', title: h.t(`finance.nw.${head.view}`), toolsHtml, bodyHtml, cls: 'fa-span-2' });
}

/* ── what changed ──────────────────────────────────────────────────────────────────────────────── */

function changedSentence(c, h) {
  const f = h.f, n = c.nums;
  switch (c.key) {
    case 'networth': return { title: h.t('finance.app.chg.networth', { period: h.t(n.periodMsg) }), text: `${f.money(n.abs, { signed: true })} (${f.pct(n.ratio)})`, ev: `${f.day(n.from)} → ${f.day(n.to)}` };
    case 'saving': return { title: h.t('finance.app.chg.saving'), text: h.t('finance.app.chg.saving_text', { rate: f.pct(n.rate, { signed: false, digits: 0 }) }), ev: n.delta === null ? '' : h.t('finance.app.chg.saving_vs', { delta: f.pct(n.delta, { digits: 0 }) }) };
    case 'category': return { title: h.t('finance.app.chg.category', { category: n.category }), text: `${f.money(n.amount)} (${f.pct(n.ratio, { digits: 0 })})`, ev: h.t('finance.app.chg.category_ev', { previous: f.money(n.previous) }) };
    case 'best': return { title: h.t('finance.app.chg.best', { name: n.name }), text: f.pct(n.ratio), ev: n.abs === null ? '' : f.money(n.abs, { signed: true }) };
    case 'worst': return { title: h.t('finance.app.chg.worst', { name: n.name }), text: f.pct(n.ratio), ev: n.abs === null ? '' : f.money(n.abs, { signed: true }) };
    case 'stale': return { title: h.t('finance.app.chg.stale', { count: n.count }), text: h.t('finance.app.chg.stale_text', { days: n.maxDays }), ev: '' };
    default: return { title: n.title, text: n.detail, ev: '' };
  }
}

function changedHtml(data, h) {
  const head = headline(data.ov.net_worth, 'total');
  const cash = data.cash.ok ? cashflowModel(data.cash.ok) : null;
  const cards = whatChanged({
    head, cash, categories: data.cats.ok || null, movers: data.ov.movers || null, attention: data.ov.attention || [],
    periodMsg: `finance.period.${data.period}`,
  });
  const body = cards.length
    ? `<ul class="fa-changed">${cards.map(c => {
      const s = changedSentence(c, h);
      const evHtml = s.ev ? `<span class="fa-muted">${escHtml(s.ev)}</span>` : '';
      return `<li class="fa-chg fa-tone-${escHtml(c.tone)}"><strong>${escHtml(s.title)}</strong><span class="fa-num">${escHtml(s.text)}</span>${evHtml}</li>`;
    }).join('')}</ul>`
    : partMissingHtml(h, 'finance.app.ov.nochange');
  return cardHtml({ id: 'fa-changed', title: h.t('finance.app.ov.changed'), bodyHtml: body, cls: 'fa-span-2' });
}

/* ── allocation ────────────────────────────────────────────────────────────────────────────────── */

function allocHtml(data, h) {
  const title = h.t('finance.alloc.title');
  const dims = ['class', 'type', 'asset'].map(d => ({ value: d, label: h.t(`finance.alloc.dim.${d}`) }));
  const toolsHtml = segmentHtml(dims, data.dim, 'dim', h.t('finance.alloc.region'));
  if (data.alloc.error) return cardHtml({ id: 'fa-alloc', title, toolsHtml, bodyHtml: partMissingHtml(h, 'finance.app.ov.noalloc') });
  const a = allocationRows(data.alloc.ok, 5, h.t('finance.app.other'));
  if (!a || !a.rows.length) return cardHtml({ id: 'fa-alloc', title, toolsHtml, bodyHtml: partMissingHtml(h, 'finance.app.ov.noalloc') });
  const label = h.t('finance.alloc.chart', { dim: h.t(`finance.alloc.dim.${a.dimension || data.dim}`) });
  const svgHtml = donut(a.rows, { label, center: [h.t('finance.alloc.total'), h.f.money(a.total, { compact: true })] });
  const rowsHtml = a.rows.map((r, i) => `<tr data-slice="${escHtml(r.key)}" tabindex="0"><th scope="row"><span class="fa-sw fa-s${Number((i % 5) + 1)}" aria-hidden="true"></span>${escHtml(r.label)}</th><td>${String(amtHtml(h, r.value))}</td><td class="fa-num">${escHtml(h.f.pct(r.ratio, { signed: false, digits: 1 }))}</td></tr>`).join('');
  const covHtml = a.coverage !== null && a.coverage < 0.995 ? `<p class="fa-basis">${escHtml(h.t('finance.alloc.coverage', { pct: h.f.pct(a.coverage, { signed: false, digits: 0 }) }))}</p>` : '';
  const body = `<div class="fa-alloc">${svgHtml}<div class="fa-scroll"><table class="fa-table"><caption class="fa-sr">${escHtml(label)}</caption><thead><tr><th scope="col">${escHtml(h.t('finance.col.name'))}</th><th scope="col">${escHtml(h.t('finance.col.value'))}</th><th scope="col">${escHtml(h.t('finance.col.share'))}</th></tr></thead><tbody>${rowsHtml}</tbody></table></div></div>${covHtml}${String(basisHtml(h, data.alloc.ok.basis))}`;
  return cardHtml({ id: 'fa-alloc', title, toolsHtml, bodyHtml: body });
}

/* ── cash flow ─────────────────────────────────────────────────────────────────────────────────── */

function cashHtml(data, ctx) {
  const { h } = ctx;
  const title = h.t('finance.app.ov.cash');
  if (data.cash.error) return cardHtml({ id: 'fa-cash', title, bodyHtml: soonOrMissing(data.cash.error, h, 'finance.app.ov.nocash') });
  const m = cashflowModel(data.cash.ok, 6);
  if (!m) return cardHtml({ id: 'fa-cash', title, bodyHtml: partMissingHtml(h, 'finance.app.ov.nocash') });
  const groups = m.months.map(x => ({ label: monthShort(x.month, h.f.loc), values: [x.income, x.expenses] }));
  const series = [{ label: h.t('finance.app.ov.income') }, { label: h.t('finance.app.ov.expenses') }];
  const label = h.t('finance.app.ov.cash');
  const svgHtml = bars(groups, { width: chartWidth(ctx, false), height: 210, label, fmtY: v => axisLabel(h.f, v) });
  const tblHtml = tableHtml({
    summary: h.t('finance.app.table'), caption: label,
    columns: [h.t('finance.col.month'), series[0].label, series[1].label, h.t('finance.app.ov.rate')],
    rows: m.months.map(x => [monthShort(x.month, h.f.loc), h.f.money(x.income), h.f.money(x.expenses), h.f.pct(x.rate, { signed: false, digits: 0 })]),
  });
  const kpiHtml = m.last && m.last.rate !== null
    ? `<p class="fa-kpi"><span class="fa-muted">${escHtml(h.t('finance.app.ov.rate'))}</span> <strong class="fa-num">${escHtml(h.f.pct(m.last.rate, { signed: false, digits: 0 }))}</strong> <span class="fa-muted">${escHtml(h.t('finance.app.ov.rate_avg', { avg: m.averageRate === null ? '—' : h.f.pct(m.averageRate, { signed: false, digits: 0 }) }))}</span></p>` : '';
  return cardHtml({ id: 'fa-cash', title, toolsHtml: legendHtml(series, 'fa-b'), bodyHtml: `${kpiHtml}<div class="fa-chart-box">${svgHtml}</div>${tblHtml}${String(basisHtml(h, data.cash.ok.basis))}` });
}

function monthShort(ym, loc) {
  const m = /^(\d{4})-(\d{2})$/.exec(String(ym || ''));
  return m ? new Intl.DateTimeFormat(loc, { month: 'short' }).format(new Date(Number(m[1]), Number(m[2]) - 1, 1)) : '';
}

function soonOrMissing(kind, h, key) {
  return kind === 'unavailable' ? partMissingHtml(h, 'finance.app.err.unavailable.body') : partMissingHtml(h, key);
}

/* ── returns (from the investment accounts) and the benchmark that is not served yet ─────────────── */

function returnsHtml(data, h) {
  const title = h.t('finance.app.ov.returns');
  const ok = (data.invs || []).filter(x => x.ok && x.ok.returns).map(x => x.ok);
  if (!ok.length) return cardHtml({ id: 'fa-returns', title, bodyHtml: partMissingHtml(h, 'finance.app.ov.noreturns') + partMissingHtml(h, 'finance.app.ov.nobench') });
  const sum = k => ok.reduce((s, x) => s + (Number.isFinite(x.returns[k]) ? x.returns[k] : 0), 0);
  const rowsHtml = ok.map(x => `<tr><th scope="row"><a href="${escHtml(routeHref('accounts', x.account.id))}">${escHtml(x.account.name)}</a></th><td class="fa-num">${escHtml(h.f.pct(x.returns.twr_annualised, { digits: 1 }))}</td><td class="fa-num">${escHtml(h.f.pct(x.returns.mwr_annualised, { digits: 1 }))}</td></tr>`).join('');
  const kpisHtml = [['finance.inv.unrealised', sum('unrealised_gain')], ['finance.app.ov.realised', sum('realised_gain')], ['finance.app.ov.dividends', sum('dividends')], ['finance.app.ov.fees', sum('fees')]]
    .map(([k, v]) => `<div class="fa-kv"><dt>${escHtml(h.t(k))}</dt><dd>${String(amtHtml(h, v, { signed: k !== 'finance.app.ov.fees' && k !== 'finance.app.ov.dividends' }))}</dd></div>`).join('');
  const body = `<dl class="fa-kvs">${kpisHtml}</dl><div class="fa-scroll"><table class="fa-table"><thead><tr><th scope="col">${escHtml(h.t('finance.col.name'))}</th><th scope="col">${escHtml(h.t('finance.app.ov.twr'))}</th><th scope="col">${escHtml(h.t('finance.app.ov.mwr'))}</th></tr></thead><tbody>${rowsHtml}</tbody></table></div>${String(partMissingHtml(h, 'finance.app.ov.nobench'))}`;
  return cardHtml({ id: 'fa-returns', title, bodyHtml: body });
}

/* ── accounts and goals ────────────────────────────────────────────────────────────────────────── */

function accountsHtml(data, h) {
  const title = h.t('finance.app.nav.accounts');
  if (data.accounts.error) return cardHtml({ id: 'fa-accounts', title, bodyHtml: partMissingHtml(h, 'finance.app.ov.noaccounts') });
  const groups = accountGroups(data.accounts.ok);
  if (!groups.length) return cardHtml({ id: 'fa-accounts', title, bodyHtml: partMissingHtml(h, 'finance.app.ov.noaccounts') });
  const grand = groups.reduce((s, g) => s + g.total, 0) || 1;
  const body = groups.map(g => {
    const rowsHtml = g.accounts.map(a => {
      const kind = accountKind(a);
      const nameHtml = kind === 'other' ? escHtml(a.name) : `<a href="${escHtml(routeHref('accounts', a.id))}">${escHtml(a.name)}</a>`;
      const kindLabel = [h.t('finance.app.acc.kind.' + (['bank', 'savings', 'investment', 'loan'].includes(a.kind) ? a.kind : 'other')), ...(a.tags || []).filter(t => ['shared', 'card', 'rental'].includes(t)).map(t => h.t('finance.app.acc.tag.' + t))].join(' · ');
      return `<li><span>${nameHtml} <span class="fa-muted">${escHtml(kindLabel)}</span></span>${String(amtHtml(h, a.value))}</li>`;
    }).join('');
    return `<div class="fa-agroup"><div class="fa-agroup-h"><h3>${escHtml(g.group || h.t('finance.app.other'))}</h3>${String(amtHtml(h, g.total))}${String(barHtml(g.total / grand))}</div><ul class="fa-rows">${rowsHtml}</ul></div>`;
  }).join('');
  const link = `<a class="fa-link" href="${escHtml(routeHref('accounts'))}">${escHtml(h.t('finance.app.ov.all_accounts'))}</a>`;
  return cardHtml({ id: 'fa-accounts', title, toolsHtml: link, bodyHtml: body });
}

function goalsHtml(data, h) {
  const goals = data.ov.goals || [];
  const title = h.t('finance.goals.title');
  if (!goals.length) return cardHtml({ id: 'fa-goals', title, bodyHtml: partMissingHtml(h, 'finance.app.ov.nogoals') });
  const body = goals.map(g => {
    const status = g.achieved ? h.t('finance.goals.achieved') : g.on_track === false ? h.t('finance.goals.behind') : g.on_track ? h.t('finance.goals.on_track') : '';
    const statusHtml = status ? `<span class="fa-chip">${escHtml(status)}</span>` : '';
    return `<div class="fa-goal"><div class="fa-goal-h"><strong>${escHtml(g.name)}</strong>${statusHtml}</div>` +
      `<div class="fa-progress" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Number(Math.round((g.progress || 0) * 100))}" aria-label="${escHtml(g.name)}">${String(barHtml(g.progress))}</div>` +
      `<p class="fa-muted fa-num">${escHtml(h.t('finance.goals.of', { current: h.f.money(g.current), target: h.f.money(g.target) }))}${g.target_date ? ' · ' + escHtml(h.t('finance.goals.by', { date: h.f.day(g.target_date) })) : ''}</p></div>`;
  }).join('');
  return cardHtml({ id: 'fa-goals', title, bodyHtml: body });
}

function futureHtml(h) {
  return `<div class="fa-span-2 fa-future">${String(soonHtml(h, 'goals'))}</div>`;
}

/* ── family ────────────────────────────────────────────────────────────────────────────────────── */

function familyHtml(fam, h) {
  if (!fam) return soonHtml(h, 'goals');
  const linesHtml = ['total', 'net', 'financial'].map(v => {
    const l = fam.totals[v];
    return `<div class="fa-kv fa-kv-big"><dt>${escHtml(h.t(`finance.nw.${v}`))}</dt><dd>${String(amtHtml(h, l ? l.value : null))}</dd></div>`;
  }).join('');
  const membersHtml = fam.members.map(m => {
    const noteHtml = m.shared ? '' : `<p class="fa-muted">${escHtml(h.t('finance.app.fam.not_sharing'))}</p>`;
    const asOfHtml = m.asOf ? `<p class="fa-muted">${escHtml(h.t('finance.basis.as_of'))} ${escHtml(h.f.day(m.asOf))}</p>` : '';
    return `<li class="fa-member"><h3>${escHtml(m.person)}${m.isMe ? ` <span class="fa-chip">${escHtml(h.t('finance.app.person.me'))}</span>` : ''}</h3>` +
      `<dl class="fa-kvs"><div class="fa-kv"><dt>${escHtml(h.t('finance.nwshort.total'))}</dt><dd>${String(amtHtml(h, m.total))}</dd></div><div class="fa-kv"><dt>${escHtml(h.t('finance.nwshort.net'))}</dt><dd>${String(amtHtml(h, m.net))}</dd></div><div class="fa-kv"><dt>${escHtml(h.t('finance.nwshort.financial'))}</dt><dd>${String(amtHtml(h, m.financial))}</dd></div></dl>${asOfHtml}${noteHtml}</li>`;
  }).join('');
  const joint = fam.joint.length ? `<ul class="fa-rows">${fam.joint.map(j => `<li><span>${escHtml(j.name)}${j.counted ? '' : ` <span class="fa-muted">${escHtml(h.t('finance.app.fam.joint_wait'))}</span>`}</span><span>${String(amtHtml(h, j.value))}</span></li>`).join('')}</ul>` : '';
  const totalHtml = cardHtml({ id: 'fa-fam', title: h.t('finance.app.person.family'), bodyHtml: `<dl class="fa-kvs">${linesHtml}</dl><p class="fa-basis">${escHtml(h.t('finance.app.fam.privacy'))}</p>`, cls: 'fa-span-2' });
  const memHtml = cardHtml({ id: 'fa-members', title: h.t('finance.app.fam.members'), bodyHtml: `<ul class="fa-members">${membersHtml}</ul>`, cls: 'fa-span-2' });
  const jointCardHtml = joint ? cardHtml({ id: 'fa-joint', title: h.t('finance.app.fam.joint'), bodyHtml: joint, cls: 'fa-span-2' }) : '';
  return `<div class="fa-grid-ov">${totalHtml}${memHtml}${jointCardHtml}</div>`;
}
