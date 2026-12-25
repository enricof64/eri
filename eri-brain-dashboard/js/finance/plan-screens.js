// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (web), the screens of the plan layer (SPEC 943.14, slice B6): category limits (budget vs actual with a pace marker),
 * transfers between the person's own accounts, subscriptions, the month's heatmap and waterfall, and the «can I afford it?» card.
 *
 * Pure functions like `screens.js`: server data + the screen's state + the helper object `h` in, an HTML string out. Every chart is
 * fed with numbers the server computed and has the same numbers in a table under it (`dataTable`); every section has its own
 * loading, empty and error state (`section()`); a missing number is a dash, never a zero; direction is written with an arrow and a sign
 * (never colour alone); no logos. Names that come from the person's own data (account, category, merchant) are content: escaped, not translated.
 * Everything here is reached only when the server declared the matching capability (`transfer_links`, `envelopes`, `subscriptions`,
 * `affordability`, `daily_spend`): with those off `screens.js` draws exactly what it drew before.
 */
import { escHtml } from './esc.js';
import { arrow, DASH, monthLabel } from './format.js';
import { dataTable } from './charts.js';
import { paceBar, stackBar, elapsedShare, heatmap, heatLegend, heatLevel, stepChart, priceTimeline } from './plan-charts.js';

/** The budget views the plan adds, each behind its own capability. */
export const PLAN_VIEWS = [
  { id: 'limits', cap: 'envelopes' },
  { id: 'month', cap: 'daily_spend' },
  { id: 'transfers', cap: 'transfer_links' },
  { id: 'subscriptions', cap: 'subscriptions' },
  { id: 'afford', cap: 'affordability' },
];
/** The views of the month (they need the month bar). */
export const MONTH_VIEWS = new Set(['limits', 'month']);

export function planViews(caps) {
  return PLAN_VIEWS.filter(v => caps && caps[v.cap] === true).map(v => v.id);
}

const num = v => typeof v === 'number' && Number.isFinite(v);
const cents = c => (num(c) ? c / 100 : null);
const money = (h, v, o = {}) => (num(v) ? h.money(v, { decimals: 2, ...o }) : DASH);
/** A signed amount with an arrow: direction is never colour alone. */
const sgn = (h, v) => (num(v) ? `${arrow(v) ? arrow(v) + ' ' : ''}${h.money(v, { decimals: 2, signed: true })}` : DASH);
/** The same, short, for a label on a chart (the exact number is in the table). */
const sgnShort = (h, v) => (num(v) ? `${arrow(v) ? arrow(v) + ' ' : ''}${h.money(v, { signed: true, compact: true })}` : DASH);

/** A card with a title that shows its own state: `data` undefined = loading, `{__error}` = error with a retry, else `body(data)`. */
export function section(title, data, h, body, { id = '' } = {}) {
  const head = `<div class="fx-grp"><h2>${escHtml(title)}</h2></div>`;
  const idAttr = id ? ` id="${escHtml(id)}"` : '';
  if (data === undefined || data === null) return `<section class="fx-card"${String(idAttr)} aria-busy="true">${String(head)}<p class="fx-muted" role="status">${escHtml(h.t('finance.plan.loading'))}</p></section>`;
  if (data.__error) {
    const k = ['disabled', 'unavailable', 'timeout', 'provider'].includes(data.__error) ? data.__error : 'error';
    return `<section class="fx-card"${String(idAttr)}>${String(head)}<p role="alert">${escHtml(h.t(`finance.state.${k}.body`))}</p>` +
      `<button type="button" class="fx-btn" data-fx-retry>${escHtml(h.t('finance.state.retry'))}</button></section>`;
  }
  return `<section class="fx-card"${String(idAttr)}>${String(head)}${String(body(data))}</section>`;
}

const empty = (h, key) => `<p class="fx-hint" role="note">${escHtml(h.t(key))}</p>`;
const basisLine = (basis, h) => {
  const t = (Array.isArray(basis) ? basis : [basis]).filter(Boolean).join(' · ');
  return t ? `<p class="fx-basis">${escHtml(t)}</p>` : '';
};
const noLinks = h => `<p class="fx-hint">${escHtml(h.t('finance.plan.excludes_links'))}</p>`;

function statusLine(st, h) {
  return st.planMsg ? `<p class="fx-hint" role="status" aria-live="polite">${escHtml(st.planMsg.error ? h.t('finance.plan.write_failed') : h.t('finance.plan.write_done'))}${st.planMsg.text ? ' ' + escHtml(st.planMsg.text) : ''}</p>` : '<p class="fx-hint" role="status" aria-live="polite"></p>';
}

/* ── limits ─────────────────────────────────────────────────────────────────────────────────────── */

const KINDS = new Set(['fixed', 'flexible', 'system']);
const ROLLOVER = new Set(['none', 'carry', 'cap']);

function paceText(e, h) {
  if (!num(e.pace)) return h.t('finance.plan.pace.none');
  const pts = Math.round(Math.abs(e.pace) * 100);
  if (pts === 0) return h.t('finance.plan.pace.on');
  return e.pace > 0 ? `▲ ${h.t('finance.plan.pace.ahead', { n: pts })}` : `▼ ${h.t('finance.plan.pace.behind', { n: pts })}`;
}

export function renderLimits(env, budget, st, h) {
  const elapsed = elapsedShare(env && env.month, budget && budget.meta && budget.meta.as_of);
  const body = e => {
    const rows = e.envelopes || [];
    let html = '';
    if (!rows.length) html += empty(h, 'finance.plan.limits.none');
    else {
      html += `<p class="fx-muted">${escHtml(h.t('finance.plan.limits.hint'))}</p>` + rows.map((r, i) => {
        const left = num(r.available) ? r.available : null;
        const leftText = left === null ? DASH : left >= 0 ? `▲ ${h.t('finance.plan.left', { amount: h.money(left, { decimals: 2 }) })}` : `▼ ${h.t('finance.plan.over', { amount: h.money(-left, { decimals: 2 }) })}`;
        const kind = KINDS.has(r.kind) ? h.t(`finance.plan.kind.${r.kind}`) : '';
        const roll = ROLLOVER.has(r.rollover) && r.rollover !== 'none' ? ` · ${h.t(`finance.plan.rollover.${r.rollover}`)}` : '';
        const label = h.t('finance.plan.bar.label', { name: r.name, spent: money(h, r.spent), target: money(h, r.target) });
        return `<div class="fx-env"><div class="fx-grp"><span>${escHtml(r.name)}</span><span class="fx-muted">${escHtml(kind + roll)}</span></div>` +
          paceBar(r, elapsed, { label, gid: `pb${i}` }) +
          `<div class="fx-grp"><span class="fx-num">${escHtml(money(h, r.spent))} / ${escHtml(money(h, num(r.target) && num(r.carried_in) ? r.target + r.carried_in : r.target))}</span><span class="fx-num">${escHtml(leftText)}</span></div>` +
          `<p class="fx-muted">${escHtml(paceText(r, h))} · ${escHtml(h.t('finance.plan.projected', { amount: money(h, r.projected) }))}</p>` +
          (r.kind !== 'system' && r.id && !st.allocReadonly ? `<div class="fx-af"><label>${escHtml(h.t('finance.plan.edit.label', { name: r.name }))} <input id="fx-lim-${escHtml(r.id)}" inputmode="decimal" autocomplete="off" value="${escHtml(num(r.target) ? String(r.target) : '')}"></label>` +
            `<button type="button" class="fx-btn" data-fx-plan="limit_set" data-fx-envid="${escHtml(r.id)}">${escHtml(h.t('finance.plan.edit.save'))}</button></div>` : '') + '</div>';
      }).join('');
      html += `<p class="fx-legendline"><i class="fx-lg fx-lg-carried"></i>${escHtml(h.t('finance.plan.legend.carried'))} <i class="fx-lg fx-lg-tick"></i>${escHtml(h.t('finance.plan.legend.limit'))} <i class="fx-lg fx-lg-marker"></i>${escHtml(h.t('finance.plan.legend.elapsed'))}</p>`;
      html += dataTable({
        caption: h.t('finance.plan.chart.limits'),
        columns: [h.t('finance.col.name'), h.t('finance.plan.col.target'), h.t('finance.plan.col.carried'), h.t('finance.plan.col.spent'), h.t('finance.plan.col.available'), h.t('finance.plan.col.pace'), h.t('finance.plan.col.projected')],
        rows: rows.map(r => [r.name, money(h, r.target), money(h, r.carried_in), money(h, r.spent), sgn(h, r.available), paceText(r, h), money(h, r.projected)]),
      });
    }
    // CF8: while the Allocation answers for this month it is the one editor of the month's amounts: here they are read only, with a way there
    if (st.allocReadonly && rows.length) html += `<p class="fx-hint" role="note">${escHtml(h.t('finance.plan.limits.in_allocation'))} <a href="#/flows/month">${escHtml(h.t('finance.plan.limits.open_allocation'))}</a></p>`;
    const sug = st.allocReadonly ? [] : (e.suggested || []).filter(s => num(s.suggested));
    if (sug.length) {
      html += `<h3>${escHtml(h.t('finance.plan.suggested.title'))}</h3>` + sug.map(s =>
        `<div class="fx-row"><div class="fx-l"><span>${escHtml(s.category)}</span><span class="fx-muted">${escHtml(h.t('finance.plan.suggested.row', { current: money(h, s.current), suggested: money(h, s.suggested) }))}</span></div>` +
        `<div class="fx-r"><button type="button" class="fx-btn" data-fx-plan="limits_apply_suggested" data-fx-sugcat="${escHtml(s.category)}" data-fx-sugtarget="${escHtml(String(s.suggested))}">${escHtml(h.t('finance.plan.suggested.set', { amount: money(h, s.suggested) }))}</button></div></div>`).join('');
    }
    return html + statusLine(st, h) + noLinks(h) + basisLine(e.basis, h);
  };
  return section(h.t('finance.plan.limits.title'), env, h, body) + renderRollover(env, h);
}

/** The rollover / sinking-fund picture (SPEC 943.14): for the limits that carry over, carried-in + this month's limit stacked, and spent under it. */
export function renderRollover(env, h) {
  const body = e => {
    const rows = (e.envelopes || []).filter(r => ROLLOVER.has(r.rollover) && r.rollover !== 'none');
    if (!rows.length) return empty(h, 'finance.plan.roll.none');
    const label = h.t('finance.plan.chart.roll');
    return `<p class="fx-muted">${escHtml(h.t('finance.plan.roll.hint'))}</p>` + rows.map((r, i) => {
      const lab = h.t('finance.plan.roll.label', { name: r.name, carried: money(h, r.carried_in), target: money(h, r.target), spent: money(h, r.spent) });
      return `<div class="fx-env"><div class="fx-grp"><span>${escHtml(r.name)}</span><span class="fx-muted">${escHtml(h.t(`finance.plan.rollover.${r.rollover}`))}</span></div>${stackBar(r, { label: lab, gid: `sb${i}` })}` +
        `<p class="fx-muted fx-num">${escHtml(sgn(h, r.carried_in))} ${escHtml(h.t('finance.plan.roll.carried'))} \u00b7 ${escHtml(money(h, r.target))} ${escHtml(h.t('finance.plan.roll.target'))} \u00b7 ${escHtml(money(h, r.spent))} ${escHtml(h.t('finance.plan.col.spent').toLowerCase())}</p></div>`;
    }).join('') + dataTable({ caption: label, columns: [h.t('finance.col.name'), h.t('finance.plan.col.carried'), h.t('finance.plan.col.target'), h.t('finance.plan.col.spent'), h.t('finance.plan.col.available')],
      rows: rows.map(r => [r.name, sgn(h, r.carried_in), money(h, r.target), money(h, r.spent), sgn(h, r.available)]) });
  };
  return section(h.t('finance.plan.roll.title'), env, h, body);
}

/* ── the month: heatmap and waterfall ───────────────────────────────────────────────────────────── */

const WF_FIXED = new Set(['income', 'fixed', 'recurring', 'invested', 'remaining', 'deficit']);

export function waterfallSteps(wf, h) {
  return ((wf && wf.steps) || []).map(s => {
    const label = WF_FIXED.has(s.id) ? h.t(`finance.plan.wf.${s.id}`)
      : s.label === 'other' ? h.t('finance.budget.other') : s.label === 'uncategorised' ? h.t('finance.plan.uncategorised') : (s.label || h.t('finance.plan.wf.variable'));
    return { id: s.id, label, value: cents(s.cents), kind: s.id === 'income' || s.id === 'remaining' || s.id === 'deficit' ? 'total' : 'delta' };
  });
}

export function renderHeatmap(d, st, h, mov) {
  const body = x => {
    if (!x.days || !x.days.length || !x.total) return empty(h, 'finance.plan.heat.none') + noLinks(h);
    const wdBase = [1, 2, 3, 4, 5, 6, 7];   // Monday .. Sunday; the column order follows the server's week start
    const names = wdBase.map(n => weekdayName(n, h));
    const cols = x.week_start === 1 ? names : [names[6], ...names.slice(0, 6)];
    const cell = (day, lv) => {
      const v = cents(day.spent);
      return { text: day.count ? h.money(v, { compact: true }) : '', aria: day.count ? h.t('finance.plan.heat.cell', { day: h.day(day.day, 'medium'), amount: h.money(v, { decimals: 2 }), n: day.count }) : h.t('finance.plan.heat.cell0', { day: h.day(day.day, 'medium') }) };
    };
    const max = cents(x.max);
    const ranges = [h.t('finance.plan.heat.l0')].concat([1, 2, 3, 4].map(i => `≤ ${h.money(max * i / 4, { compact: true })}`));
    const sel = st.day && x.days.find(y => y.day === st.day);
    const detail = sel ? `<p class="fx-hint" role="status">${escHtml(sel.count ? h.t('finance.plan.heat.cell', { day: h.day(sel.day, 'medium'), amount: h.money(cents(sel.spent), { decimals: 2 }), n: sel.count }) : h.t('finance.plan.heat.cell0', { day: h.day(sel.day, 'medium') }))}</p>` : `<p class="fx-hint">${escHtml(h.t('finance.plan.heat.hint'))}</p>`;
    return heatmap(x, { weekdays: cols, cell, selected: st.day || '' }) + heatLegend(ranges) + detail + (sel ? dayMovements(mov, sel.day, h) : '') +
      `<p class="fx-muted fx-num">${escHtml(h.t('finance.plan.heat.total', { amount: h.money(cents(x.total), { decimals: 2 }), n: x.days.length - (x.empty_days || 0) }))}</p>` +
      dataTable({ caption: h.t('finance.plan.chart.heat'), columns: [h.t('finance.col.date'), h.t('finance.plan.col.spent'), h.t('finance.plan.col.payments'), h.t('finance.plan.col.level')],
        rows: x.days.map(y => [h.day(y.day, 'medium'), h.money(cents(y.spent), { decimals: 2 }), String(y.count), String(heatLevel(y.spent, x.max))]) }) +
      noLinks(h) + basisLine(x.basis, h);
  };
  return section(h.t('finance.plan.heat.title'), d, h, body);
}

/** The outflows behind the chosen day (`daily-spend/day`): undefined = loading, `{__error}` = error, otherwise a list with its own table. */
export function dayMovements(m, day, h) {
  const title = `<h3>${escHtml(h.t('finance.plan.day.title', { day: h.day(day, 'medium') }))}</h3>`;
  if (m === undefined || m === null) return `${String(title)}<p class="fx-muted" role="status" aria-busy="true">${escHtml(h.t('finance.plan.loading'))}</p>`;
  if (m.__error) return `${String(title)}<p role="alert">${escHtml(h.t('finance.state.error.body'))}</p><button type="button" class="fx-btn" data-fx-retry>${escHtml(h.t('finance.state.retry'))}</button>`;
  if (!m.items || !m.items.length) return `${String(title)}${empty(h, 'finance.plan.day.none')}`;
  const more = m.count > m.items.length ? `<p class="fx-hint">${escHtml(h.t('finance.plan.day.more', { n: m.count - m.items.length }))}</p>` : '';
  return title + m.items.map(i => `<div class="fx-tx"><div class="fx-d">${escHtml(i.description)}<div class="fx-muted">${escHtml([i.account, i.category].filter(Boolean).join(' \u00b7 '))}</div></div><div class="fx-num">${escHtml(sgn(h, -cents(i.amount_cents)))}</div></div>`).join('') + more +
    dataTable({ caption: h.t('finance.plan.day.title', { day: h.day(day, 'medium') }), columns: [h.t('finance.col.name'), h.t('finance.plan.col.amount')], rows: m.items.map(i => [i.description, sgn(h, -cents(i.amount_cents))]) });
}

function weekdayName(n, h) {
  // 2024-01-01 is a Monday: a fixed anchor, localised by the browser's Intl, never by a hard-coded list
  try { return new Intl.DateTimeFormat(h.loc, { weekday: 'short', timeZone: 'UTC' }).format(new Date(Date.UTC(2024, 0, n))); } catch { return String(n); }
}

export function renderWaterfall(d, st, h) {
  const body = x => {
    const steps = waterfallSteps(x, h);
    if (!steps.length || !num(cents(x.income)) || (x.income === 0 && steps.every(s => !s.value))) return empty(h, 'finance.plan.wf.none') + noLinks(h);
    const label = h.t('finance.plan.chart.wf');
    return stepChart(steps, { label, valueText: s => sgnShort(h, s.value), nameOf: s => s.label }) +
      `<p class="fx-delta fx-num">${escHtml(h.t('finance.plan.wf.left'))}: ${escHtml(sgn(h, cents(x.remaining)))}</p>` +
      dataTable({ caption: label, columns: [h.t('finance.col.flow'), h.t('finance.col.value')], rows: steps.map(s => [s.label, sgn(h, s.value)]) }) +
      noLinks(h) + basisLine(x.basis, h);
  };
  return section(h.t('finance.plan.wf.title'), d, h, body);
}

/* ── transfers ──────────────────────────────────────────────────────────────────────────────────── */

function leg(l, h) {
  return `<div class="fx-leg"><span class="fx-muted">${escHtml(h.day(l.day, 'short'))} · ${escHtml(l.account)}</span><span class="fx-num">${escHtml(sgn(h, Number(l.amount)))}</span><span class="fx-muted fx-clip">${escHtml(l.description || '')}</span></div>`;
}

function pairHtml(p, h, { actions = true } = {}) {
  const score = num(p.score) ? `<span class="fx-chip">${escHtml(h.t('finance.plan.tr.score', { n: Math.round(p.score * 100) }))}</span>` : '';
  const fee = p.fee ? `<span class="fx-chip">${escHtml(h.t('finance.plan.tr.fee', { amount: money(h, Number(p.fee)) }))}</span>` : '';
  return `<div class="fx-pair"><div class="fx-legs">${String(leg(p.out, h))}<span class="fx-to" aria-hidden="true">→</span>${String(leg(p.in, h))}</div>${String(score)}${String(fee)}` +
    (actions ? `<div class="fx-acts"><button type="button" class="fx-btn" data-fx-plan="transfer_link" data-fx-out="${escHtml(p.out.id)}" data-fx-in="${escHtml(p.in.id)}">${escHtml(h.t('finance.plan.tr.link'))}</button>` +
      `<button type="button" class="fx-btn" data-fx-plan="transfer_reject" data-fx-out="${escHtml(p.out.id)}" data-fx-in="${escHtml(p.in.id)}">${escHtml(h.t('finance.plan.tr.reject'))}</button></div>` : '') + '</div>';
}

export function renderTransfers(d, st, h) {
  const body = x => {
    let html = `<p class="fx-muted">${escHtml(h.t('finance.plan.tr.hint'))}</p>` +
      `<div class="fx-grp"><span>${escHtml(h.t('finance.plan.tr.auto.title'))}</span><button type="button" class="fx-btn" data-fx-autolink="${x.auto_link ? 'off' : 'on'}" aria-pressed="${x.auto_link === true}">${escHtml(x.auto_link ? h.t('finance.plan.tr.auto.on') : h.t('finance.plan.tr.auto.off'))}</button></div>` +
      `<p class="fx-hint">${escHtml(h.t('finance.plan.tr.auto.hint'))}${x.offer_auto_link && !x.auto_link ? ' ' + escHtml(h.t('finance.plan.tr.auto.offer')) : ''}</p>`;
    const q = x.queue || [];
    html += `<h3>${escHtml(h.t('finance.plan.tr.queue.title', { n: q.length }))}</h3>`;
    html += q.length ? q.map(c => `<div class="fx-card-in"><p class="fx-muted">${escHtml(c.why === 'review' || !c.why ? h.t('finance.plan.tr.why.review') : c.why)}</p>` +
      (c.options || []).map((opt, i) => `${(c.options || []).length > 1 ? `<p class="fx-hint">${escHtml(h.t('finance.plan.tr.option', { n: i + 1 }))}</p>` : ''}${opt.map(p => pairHtml(p, h)).join('')}`).join('') + '</div>').join('')
      : empty(h, 'finance.plan.tr.queue.none');
    const linked = x.linked || [];
    html += `<h3>${escHtml(h.t('finance.plan.tr.linked.title', { n: (x.counts && x.counts.linked) || linked.length }))}</h3>`;
    html += linked.length ? linked.map(l => `<div class="fx-row"><div class="fx-l"><span>${escHtml(l.out_account)} → ${escHtml(l.in_account || h.t('finance.plan.tr.external'))}</span>` +
      `<span class="fx-muted">${escHtml([l.out_day && h.day(l.out_day, 'short'), l.in_day && h.day(l.in_day, 'short'), l.decided_by === 'engine' ? h.t('finance.plan.tr.by_engine') : h.t('finance.plan.tr.by_you')].filter(Boolean).join(' · '))}</span></div>` +
      `<div class="fx-r"><span class="fx-num">${escHtml(money(h, Number(l.amount)))}</span><button type="button" class="fx-btn" data-fx-plan="transfer_unlink" data-fx-link="${escHtml(String(l.id))}">${escHtml(h.t('finance.plan.tr.undo'))}</button></div></div>`).join('')
      : empty(h, 'finance.plan.tr.linked.none');
    const rules = x.rules || [];
    html += `<h3>${escHtml(h.t('finance.plan.tr.rules.title', { n: rules.length }))}</h3>`;
    html += rules.length ? rules.map(r => `<div class="fx-row"><div class="fx-l"><span>${escHtml(r.from)} → ${escHtml(r.to)}</span><span class="fx-muted">${escHtml([r.text, r.amount && money(h, Number(r.amount)), r.cadence, r.review_only ? h.t('finance.plan.tr.review_only') : ''].filter(Boolean).join(' · '))}</span></div>` +
      `<div class="fx-r"><button type="button" class="fx-btn" data-fx-plan="transfer_rule_set" data-fx-rule="${escHtml(String(r.id))}">${escHtml(h.t('finance.plan.tr.rule_delete'))}</button></div></div>`).join('')
      : empty(h, 'finance.plan.tr.rules.none');
    const un = x.unallocated_card_settlements || [];
    if (un.length) html += `<h3>${escHtml(h.t('finance.plan.tr.unallocated', { n: un.length }))}</h3>` + un.map(l => leg(l, h)).join('');
    html += dataTable({ caption: h.t('finance.plan.chart.transfers'), columns: [h.t('finance.plan.col.from'), h.t('finance.plan.col.to'), h.t('finance.plan.col.amount'), h.t('finance.plan.col.status')],
      rows: linked.map(l => [l.out_account, l.in_account || h.t('finance.plan.tr.external'), money(h, Number(l.amount)), h.t('finance.plan.tr.status.linked')])
        .concat(q.flatMap(c => (c.options || []).flatMap(opt => opt.map(p => [p.out.account, p.in.account, money(h, Math.abs(Number(p.out.amount))), h.t('finance.plan.tr.status.review')])))) });
    return html + statusLine(st, h) + basisLine(x.basis, h);
  };
  return section(h.t('finance.plan.tr.title'), d, h, body);
}

/* ── subscriptions ──────────────────────────────────────────────────────────────────────────────── */

const SUB_CAD = new Set(['weekly', 'biweekly', 'monthly', 'quarterly', 'semiannual', 'annual']);
const EVENT = new Set(['price_up', 'price_down', 'late', 'ended_candidate', 'renewal', 'trial_to_paid', 'overlap']);
const cad = (c, h) => (SUB_CAD.has(c) ? h.t(`finance.plan.sub.cad.${c}`) : String(c || ''));

export function renderSubscriptions(d, st, h) {
  const body = x => {
    const items = (x.items || []).slice();
    const maybe = x.maybe || [];
    if (!items.length && !maybe.length) return empty(h, 'finance.plan.sub.none') + basisLine(x.basis, h);
    let html = `<p class="fx-score fx-num">${escHtml(h.t('finance.plan.sub.yearly', { amount: money(h, x.yearly_total) }))}</p>`;
    // bills calendar: the next due dates, in order, grouped by day
    const dated = items.filter(i => i.next_due).sort((a, b) => (a.next_due < b.next_due ? -1 : a.next_due > b.next_due ? 1 : 0));
    html += `<h3>${escHtml(h.t('finance.plan.sub.calendar.title'))}</h3>`;
    if (!dated.length) html += empty(h, 'finance.plan.sub.calendar.none');
    else {
      const days = [...new Set(dated.map(i => i.next_due))];
      html += `<ol class="fx-bills" aria-label="${escHtml(h.t('finance.plan.sub.calendar.title'))}">` + days.map(day =>
        `<li><span class="fx-bill-d">${escHtml(h.day(day, 'medium'))}</span>` + dated.filter(i => i.next_due === day).map(i =>
          `<span class="fx-bill"><span>${escHtml(i.name)}</span><span class="fx-num">${escHtml(sgn(h, -Math.abs(i.amount)))}</span></span>`).join('') + '</li>').join('') + '</ol>';
    }
    // annual cost ranking
    const ranked = items.slice().sort((a, b) => b.yearly - a.yearly);
    const top = ranked.length ? Math.max(...ranked.map(i => i.yearly)) || 1 : 1;
    html += `<h3>${escHtml(h.t('finance.plan.sub.ranking'))}</h3><ul class="fx-rank" role="list">` + ranked.map(i =>
      `<li><div class="fx-grp"><span>${escHtml(i.name)}</span><span class="fx-num">${escHtml(money(h, i.yearly))}</span></div>` +
      `<div class="fx-meter" aria-hidden="true"><i style="width:${Number(Math.max(2, Math.round(100 * i.yearly / top)))}%"></i></div>` +
      `<span class="fx-muted">${escHtml([money(h, i.amount) + ' ' + cad(i.cadence, h), i.kind, i.state !== 'active' ? h.t(`finance.plan.sub.state.${['paused', 'ended'].includes(i.state) ? i.state : 'maybe'}`) : ''].filter(Boolean).join(' · '))}</span></li>`).join('') + '</ul>';
    // price changes: a small timeline for every subscription whose amount moved
    const moved = items.filter(i => (i.price_history || []).length >= 2 && new Set(i.price_history.map(p => p[1])).size > 1);
    html += `<h3>${escHtml(h.t('finance.plan.sub.price.title'))}</h3>`;
    html += moved.length ? moved.map(i => {
      const first = i.price_history[0][1], last = i.price_history[i.price_history.length - 1][1];
      const label = h.t('finance.plan.sub.price.label', { name: i.name, from: money(h, first), to: money(h, last) });
      return `<div class="fx-ptl-row"><div class="fx-grp"><span>${escHtml(i.name)}</span><span class="fx-num">${escHtml(`${arrow(last - first)} ${h.money(last - first, { decimals: 2, signed: true })}`)}</span></div>` +
        priceTimeline(i.price_history, { label, mark: (_, a, b) => `${arrow(b - a)} ${h.money(b - a, { decimals: 2, signed: true })}` }) + '</div>';
    }).join('') : empty(h, 'finance.plan.sub.price.none');
    // events (facts, never actions)
    const ev = (x.events || []).filter(e => EVENT.has(e.kind));
    if (ev.length) html += `<h3>${escHtml(h.t('finance.plan.sub.events'))}</h3><ul class="fx-evs">` + ev.map(e =>
      `<li><b>${escHtml(h.t(`finance.plan.sub.ev.${e.kind}`))}</b> <span class="fx-muted">${escHtml(e.basis || '')}</span></li>`).join('') + '</ul>';
    if (maybe.length) html += `<h3>${escHtml(h.t('finance.plan.sub.maybe', { n: maybe.length }))}</h3>` + maybe.map(i =>
      `<div class="fx-row"><div class="fx-l"><span>${escHtml(i.name)}</span><span class="fx-muted">${escHtml(money(h, i.amount) + ' ' + cad(i.cadence, h))}</span></div></div>`).join('');
    html += dataTable({ caption: h.t('finance.plan.chart.subs'), columns: [h.t('finance.col.name'), h.t('finance.plan.col.amount'), h.t('finance.plan.col.cadence'), h.t('finance.plan.col.yearly'), h.t('finance.plan.col.next')],
      rows: ranked.map(i => [i.name, money(h, i.amount), cad(i.cadence, h), money(h, i.yearly), i.next_due ? h.day(i.next_due, 'medium') : DASH]) });
    return html + `<p class="fx-hint">${escHtml(h.t('finance.plan.sub.note'))}</p>` + noLinks(h) + basisLine(x.basis, h);
  };
  return section(h.t('finance.plan.sub.title'), d, h, body);
}

/* ── can I afford it? ───────────────────────────────────────────────────────────────────────────── */

const VERDICT = new Set(['room', 'tight', 'buffer', 'no', 'unknown']);
const VERDICT_MARK = { room: '▲', tight: '▲', buffer: '▼', no: '▼', unknown: '?' };
const TERMS = new Set(['L', 'I', 'B', 'R', 'E', 'V', 'C', 'safe', 'X', 'after']);

/** The steps of the affordability answer as chart steps: liquidity down to «after», the buffer apart as a line. */
export function affordSteps(a, h) {
  const steps = a.steps || [];
  const buf = steps.find(s => s.term === 'B');
  const B = buf ? -buf.cents : 0;
  const out = [];
  for (const s of steps) {
    if (!TERMS.has(s.term) || s.term === 'B' || s.term === 'safe') continue;
    if (s.term === 'after') out.push({ id: 'after', label: h.t('finance.plan.af.term.after'), value: cents(s.cents + B), kind: 'total', raw: s.cents });
    else out.push({ id: s.term, label: h.t(`finance.plan.af.term.${s.term}`), value: cents(s.cents), kind: s.term === 'L' ? 'total' : 'delta' });
  }
  return { steps: out, buffer: cents(B) };
}

export function renderAfford(d, st, h) {
  const form = `<form class="fx-af" data-fx-af-form><label>${escHtml(h.t('finance.plan.af.amount'))} <input id="fx-af-amount" inputmode="decimal" autocomplete="off" value="${escHtml(st.afAmount || '')}"></label>` +
    `<label>${escHtml(h.t('finance.plan.af.date'))} <input id="fx-af-date" type="date" value="${escHtml(st.afDate || '')}"></label>` +
    `<button type="submit" class="fx-btn" data-fx-af-go>${escHtml(h.t('finance.plan.af.go'))}</button></form>`;
  const body = a => {
    if (!a) return empty(h, 'finance.plan.af.ask');
    const v = VERDICT.has(a.verdict) ? a.verdict : 'unknown';
    let html = `<p class="fx-score" role="status"><span aria-hidden="true">${String(VERDICT_MARK[v])}</span> ${escHtml(h.t(`finance.plan.af.verdict.${v}`))}</p>`;
    if (num(a.after)) html += `<p class="fx-num">${escHtml(h.t('finance.plan.af.after', { amount: sgn(h, cents(a.after)), date: a.horizon ? h.day(a.horizon, 'medium') : DASH }))}</p>`;
    const { steps, buffer } = affordSteps(a, h);
    if (steps.length) {
      const label = h.t('finance.plan.chart.afford');
      html += stepChart(steps, { label, line: { value: buffer, label: h.t('finance.plan.af.buffer') }, valueText: s => sgnShort(h, s.value), nameOf: s => s.label }) +
        dataTable({ caption: label, columns: [h.t('finance.col.flow'), h.t('finance.col.value')],
          rows: (a.steps || []).filter(s => TERMS.has(s.term)).map(s => [h.t(`finance.plan.af.term.${s.term}`), sgn(h, cents(s.cents))]) });
    }
    const notes = [].concat(a.notices || [], a.missing || []);
    if (notes.length) html += `<ul class="fx-evs">` + notes.map(n => `<li>${escHtml(n)}</li>`).join('') + '</ul>';
    return html + `<p class="fx-hint">${escHtml(h.t('finance.plan.af.note'))}</p>`;
  };
  const data = st.afBusy ? undefined : (d && d.__error ? d : { ok: true });
  return `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.plan.af.question'))}</h2></div>${String(form)}</section>` +
    section(h.t('finance.plan.af.title'), data, h, () => body(d && !d.__error ? d : null));
}

/** The month bar of the plan's month views (same markup as the Budget's, from the month the server named). */
export function planMonthTitle(month, h) { return monthLabel(month, h.loc); }

/** What a plan view draws: `plan` = the loaded data (`envelopes`, `daily`, `waterfall`, `transfers`, `subs`, `afford`). */
export function renderPlanView(view, plan, budget, st, h) {
  switch (view) {
    case 'limits': return renderLimits(plan.envelopes, budget, st, h);
    case 'month': return renderHeatmap(plan.daily, st, h, plan.dayMov) + renderWaterfall(plan.waterfall, st, h);
    case 'transfers': return renderTransfers(plan.transfers, st, h);
    case 'subscriptions': return renderSubscriptions(plan.subs, st, h);
    case 'afford': return renderAfford(plan.afford, st, h);
    default: return '';
  }
}
