// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), «Budget e cassa», second tab «Cassa e anno» (docs/dev/eri-finance-cashflow.md 6, 7, 8, 9): will I have the cash when the big
 * expense arrives? Projected cash with p10/p50/p90 bands and the lowest day, the coming payments with their states, the reserves and earmarks, the review of
 * the recurring costs, the year of big expenses, and the person's switches for the trend alerts.
 *
 * Every figure is the server's (an estimate, labelled so). The page only reads, and writes what the person asks for through `cash-write.js` (prepare, then
 * write): an approved action changes how the person's own numbers read their accounts and never moves money. After a write the tab is read again.
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';
import { forecastModel, tableRows, occurrencesModel, reservesModel, reviewModel, yearModel, alertsModel, isHHMM } from './cash-model.js';
import { settled, missingHtml } from './cash-parts.js';
import { amtHtml, cardHtml, chartFigureHtml, partMissingHtml, segmentHtml, chartWidth } from './parts.js';
import { bandChart, bandLegendHtml, yearBars } from './chart-cash.js';
import { attachCrosshair } from './interact.js';
import { tableHtml } from './chart.js';
import { axisLabel } from './fmt.js';
import { planWrite, settingWrite } from './cash-write.js';
import { messageHtml } from './states.js';

export const DAYS = [30, 60, 90];
/** The words of each warning level (a key may not end in a plural category such as `_zero`). */
const LEVEL_KEY = { below_zero: 'negative', below_buffer: 'under', may_dip: 'dip' };
const eur = c => (c === null || c === undefined ? null : c / 100);

/** Reads the tab. `prev.days` keeps the horizon the person chose across a reload. */
export async function loadCash({ client, signal }, prev = {}) {
  const days = DAYS.includes(prev.days) ? prev.days : 60;
  const [forecast, occurrences, reserves, recurring, roles, setting] = await Promise.all([
    settled(client.get('cashflow/forecast', { days }, { signal })),
    settled(client.get('cashflow/occurrences', {}, { signal })),
    settled(client.get('cashflow/reserves', {}, { signal })),
    settled(client.get('cashflow/recurring', {}, { signal })),
    settled(client.get('cashflow/roles', {}, { signal })),
    settled(client.get('native/plan/setting', {}, { signal })),
  ]);
  const parts = [forecast, occurrences, reserves, recurring];
  const off = parts.every(p => p.error === 'disabled' || p.error === 'not_found');
  return { off, days, forecast, occurrences, reserves, recurring, roles, setting, asOf: forecast.ok ? forecast.ok.as_of : '', msg: null };
}

/* ═════════ projected cash ═════════ */

function lowestWords(h, m) {
  if (!m.lowest) return '';
  const day = h.f.day(m.lowest.date);
  const base = h.t('finance.cash.fc.lowest', { date: day, amount: h.f.money(eur(m.lowest.mid)) });
  const p10 = m.bands && m.lowest.low !== null ? ' ' + h.t('finance.cash.fc.lowest_p10', { amount: h.f.money(eur(m.lowest.low)) }) : '';
  return base + p10;
}

export function forecastCardHtml(h, part, days, ctx) {
  const title = h.t('finance.cash.fc.title');
  const tools = `<span class="fa-chip fa-chip-dim">${escHtml(h.t('finance.cash.estimate'))}</span>` +
    segmentHtml(DAYS.map(d => ({ value: String(d), label: h.t('finance.cash.fc.days', { count: d }) })), String(days), 'days', h.t('finance.cash.fc.horizon'));
  if (!part || !part.ok) return cardHtml({ id: 'fa-cash-fc', title, toolsHtml: part && !part.error ? '' : tools, bodyHtml: part ? missingHtml(h, part) : '', cls: 'fa-span-2' });
  const m = forecastModel(part.ok);
  if (!m || m.empty) return cardHtml({ id: 'fa-cash-fc', title, toolsHtml: tools, bodyHtml: partMissingHtml(h, 'finance.cash.fc.empty'), cls: 'fa-span-2' });
  const width = chartWidth(ctx, true);
  const lowLabel = m.lowest ? h.t('finance.cash.fc.lowest_mark', { date: h.f.day(m.lowest.date) }) : '';
  const chart = bandChart(m.rows.map(r => ({ date: r.date, low: r.low / 100, mid: r.mid / 100, high: r.high / 100 })), {
    width, height: 260, label: h.t('finance.cash.fc.chart', { days, lowest: lowestWords(h, m) }), fmtY: v => axisLabel(h.f, v), fmtX: d => h.f.day(d, 'short'),
    lowest: m.lowest ? { date: m.lowest.date, label: lowLabel } : null,
  });
  const figure = chart.html ? chartFigureHtml({ svgHtml: chart.html, label: h.t('finance.cash.fc.chart_nav'), id: 'fa-cash-fc-chart' }) : '';
  const warn = m.level === 'none' ? '' : `<p class="fa-banner fa-banner-warn" role="status">${icon('warning')}<span><b>${escHtml(h.t(`finance.cash.fc.level.${LEVEL_KEY[m.level]}`, { date: h.f.day(m.lowest ? m.lowest.date : '') }))}</b></span></p>`;
  const first = m.firstBelow ? `<p class="fa-muted">${escHtml(h.t('finance.cash.fc.first_below', { date: h.f.day(m.firstBelow.date), pct: m.firstBelow.probabilityBp === null ? '—' : h.f.pct(m.firstBelow.probabilityBp / 10000, { digits: 0, signed: false }) }))}</p>` : '';
  const lowSentence = m.lowest ? `<p class="fa-lowline">${icon('event')}<span>${escHtml(lowestWords(h, m))}</span></p>` : '';
  const a = m.assumptions;
  const assume = `<p class="fa-note"><b>${escHtml(h.t('finance.cash.fc.assumptions'))}</b> ${escHtml(h.t('finance.cash.fc.assume_income'))} · ${escHtml(h.t('finance.cash.fc.assume_variable', { days: a.historyDays === null ? '—' : a.historyDays }))} · ` +
    `${escHtml(m.bands && a.paths ? h.t('finance.cash.fc.assume_paths', { count: a.paths }) : h.t('finance.cash.fc.assume_line'))} · ${escHtml(h.t('finance.cash.fc.assume_reserves'))} · ${escHtml(h.t('finance.cash.fc.assume_promise'))}</p>`;
  const gaps = [...m.notes, ...m.gaps.map(String), ...m.stale.map(s => h.t('finance.cash.stale', { what: String(s) }))];
  const gapsHtml = gaps.length ? `<ul class="fa-notes">${gaps.map(g => `<li>${escHtml(String(g))}</li>`).join('')}</ul>` : '';
  const table = tableHtml({ summary: h.t('finance.cash.fc.table'), caption: h.t('finance.cash.fc.table_caption'),
    columns: [h.t('finance.cash.fc.col.date'), h.t('finance.cash.fc.col.low'), h.t('finance.cash.fc.col.mid'), h.t('finance.cash.fc.col.high')],
    rows: tableRows(m).map(r => [h.f.day(r.date), h.f.money(eur(r.low)), h.f.money(eur(r.mid)), h.f.money(eur(r.high))]) });
  const cal = calendarHtml(h, m);
  const bodyHtml = `${warn}${lowSentence}${first}${figure}${bandLegendHtml({ median: h.t('finance.cash.fc.median'), band: m.bands ? h.t('finance.cash.fc.band') : h.t('finance.cash.fc.band_none'), lowest: m.lowest ? h.t('finance.cash.fc.lowest_legend') : '' })}${table}${cal}${assume}${gapsHtml}`;
  return cardHtml({ id: 'fa-cash-fc', title, toolsHtml: tools, bodyHtml, cls: 'fa-span-2' });
}

function calendarHtml(h, m) {
  if (!m.weeks.length) return '';
  const weeks = m.weeks.map(w => `<li><b>${escHtml(h.t('finance.cash.fc.week', { date: h.f.day(w.start) }))}</b>` +
    `<ul class="fa-lines">${w.items.map(i => `<li class="fa-line"><span>${escHtml(h.f.day(i.date, 'short'))} · ${escHtml(i.label)}${i.probabilityBp !== null && i.probabilityBp < 10000 ? ` <span class="fa-muted">${escHtml(h.t('finance.cash.fc.probable', { pct: h.f.pct(i.probabilityBp / 10000, { digits: 0, signed: false }) }))}</span>` : ''}</span>` +
      `<span>${String(amtHtml(h, eur(i.kind === 'income' ? i.expected : -i.expected), { signed: true }))}</span></li>`).join('')}</ul>` +
    (w.balanceAfter !== null ? `<p class="fa-muted">${escHtml(h.t('finance.cash.fc.week_end', { amount: h.f.money(eur(w.balanceAfter)) }))}</p>` : '') + `</li>`).join('');
  return `<details class="fa-tbl"><summary>${escHtml(h.t('finance.cash.fc.calendar'))}</summary><ul class="fa-weeks">${String(weeks)}</ul></details>`;
}

/* ═════════ coming payments ═════════ */

const OCC_ICON = { expected: 'schedule', paid: 'check_circle', changed: 'info', early: 'check_circle', late: 'warning', missing: 'warning', duplicate: 'info', skipped: 'close', manual_paid: 'check', suggested: 'info', review: 'info' };

export function occurrencesCardHtml(h, part) {
  const title = h.t('finance.cash.occ.title');
  if (!part || !part.ok) return cardHtml({ id: 'fa-cash-occ', title, bodyHtml: part ? missingHtml(h, part) : '' });
  const m = occurrencesModel(part.ok, { days: 30 });
  if (!m || !m.rows.length) return cardHtml({ id: 'fa-cash-occ', title, bodyHtml: partMissingHtml(h, 'finance.cash.occ.empty') });
  const rows = m.rows.map(r => {
    const range = r.low !== null && r.high !== null && (r.low !== r.expected || r.high !== r.expected) ? ` (${h.f.money(eur(r.low))} – ${h.f.money(eur(r.high))})` : '';
    const late = r.state === 'late' && r.daysLate ? ` · ${h.t('finance.cash.occ.days_late', { count: r.daysLate })}` : '';
    const manual = r.state === 'manual_paid' ? ` · ${h.t('finance.cash.occ.manual_note')}` : '';
    const btns = r.actions.map(a => `<button type="button" class="fa-btn fa-btn-s${a === 'confirm' || a === 'mark_paid' ? '' : ''}" data-cash-act="occ" data-op="${escHtml(a)}" data-sid="${escHtml(r.sid)}" data-due="${escHtml(r.due)}"${r.tx ? ` data-tx="${escHtml(r.tx)}"` : ''}>${escHtml(h.t(`finance.cash.occ.act.${a}`))}</button>`).join('');
    return `<li class="fa-occ"><div class="fa-occ-main"><span class="${r.direction === 'in' ? 'fa-up' : ''}">${escHtml(r.label || h.t('finance.cash.reg.unnamed'))}</span>` +
      `<span class="fa-muted">${escHtml(h.f.day(r.due, 'short'))} · ${String(amtHtml(h, eur(r.expected)))}${escHtml(range)}${escHtml(late)}${escHtml(manual)}</span></div>` +
      `<div class="fa-occ-side"><span class="fa-chip fa-chip-${r.state === 'late' || r.state === 'missing' ? 'warn' : r.state === 'paid' || r.state === 'manual_paid' || r.state === 'early' ? 'ok' : 'plain'}">${icon(OCC_ICON[r.state] || 'info')}${escHtml(h.t(`finance.cash.occ.state.${r.state}`))}</span>` +
      (btns ? `<span class="fa-actions">${String(btns)}</span>` : '') + `</div></li>`;
  }).join('');
  const bodyHtml = `<ul class="fa-list fa-occs">${String(rows)}</ul><p class="fa-note">${escHtml(h.t('finance.cash.occ.note'))}</p>`;
  return cardHtml({ id: 'fa-cash-occ', title, toolsHtml: `<span class="fa-muted">${escHtml(h.t('finance.cash.occ.window'))}</span>`, bodyHtml });
}

/* ═════════ reserves and earmarks ═════════ */

function savingsAccounts(rolesPart) {
  const r = rolesPart && rolesPart.ok && Array.isArray(rolesPart.ok.roles) ? rolesPart.ok.roles : [];
  return r.filter(x => Array.isArray(x.roles) && x.roles.includes('savings')).map(x => ({ id: x.account, name: x.name || x.account }));
}

export function reservesCardHtml(h, part, rolesPart) {
  const title = h.t('finance.cash.res.title');
  if (!part || !part.ok) return cardHtml({ id: 'fa-cash-res', title, bodyHtml: part ? missingHtml(h, part) : '' });
  const m = reservesModel(part.ok);
  if (!m || (!m.rows.length && !m.buckets.length)) return cardHtml({ id: 'fa-cash-res', title, bodyHtml: partMissingHtml(h, 'finance.cash.res.empty') });
  const ST = { ahead: ['check_circle', 'ok'], on_track: ['check', 'plain'], behind: ['warning', 'warn'] };
  const rowsHtml = m.rows.map(r => {
    const [ic, tone] = ST[r.status];
    return `<tr><th scope="row">${escHtml(r.label || h.t('finance.cash.reg.unnamed'))}<span class="fa-muted">${escHtml(h.f.day(r.due, 'short'))}</span></th>` +
      `<td class="fa-num">${String(amtHtml(h, eur(r.planned)))}</td><td class="fa-num">${String(amtHtml(h, eur(r.earmarked)))}</td><td class="fa-num">${String(amtHtml(h, eur(r.thisPayday)))}</td>` +
      `<td><span class="fa-chip fa-chip-${String(tone)}">${icon(ic)}${escHtml(h.t(`finance.cash.res.status.${r.status}`))}</span>${r.catchUp ? ` <span class="fa-chip fa-chip-warn">${escHtml(h.t('finance.cash.res.catch_up'))}</span>` : ''}</td>` +
      `<td><button type="button" class="fa-btn fa-btn-s" data-cash-act="res-clear" data-sid="${escHtml(r.sid)}" aria-label="${escHtml(h.t('finance.cash.res.remove_for', { name: r.label }))}">${escHtml(h.t('finance.cash.res.remove'))}</button></td></tr>`;
  }).join('');
  const table = m.rows.length ? `<div class="fa-scroll"><table class="fa-table fa-restable"><caption class="fa-sr">${escHtml(h.t('finance.cash.res.caption'))}</caption><thead><tr>` +
    ['res.col.name', 'res.col.planned', 'res.col.earmarked', 'res.col.payday', 'res.col.status'].map(k => `<th scope="col">${escHtml(h.t(`finance.cash.${k}`))}</th>`).join('') + `<th scope="col"><span class="fa-sr">${escHtml(h.t('finance.cash.res.col.actions'))}</span></th></tr></thead><tbody>${rowsHtml}</tbody>` +
    `<tfoot><tr><th scope="row">${escHtml(h.t('finance.cash.res.total'))}</th><td></td><td class="fa-num">${String(amtHtml(h, eur(m.totals.earmarked)))}</td><td class="fa-num">${String(amtHtml(h, eur(m.totals.thisPayday)))}</td><td></td><td></td></tr></tfoot></table></div>` : '';
  const buckets = m.buckets.length ? `<div><h3 class="fa-h3">${escHtml(h.t('finance.cash.res.irregular'))}</h3><ul class="fa-lines">${m.buckets.map(b => `<li class="fa-line"><span>${escHtml(b.label)}</span><span>${escHtml(h.t('finance.cash.res.per_month', { amount: h.f.money(eur(b.perMonth)) }))}</span></li>`).join('')}</ul>` +
    `<p class="fa-muted">${escHtml(m.totals.cap === null ? '' : h.t(m.totals.overCap ? 'finance.cash.res.cap_over' : 'finance.cash.res.cap', { total: h.f.money(eur(m.totals.irregularPerMonth)), cap: h.f.money(eur(m.totals.cap)) }))}</p></div>` : '';
  const sav = savingsAccounts(rolesPart);
  const earmark = m.rows.length && sav.length ? earmarkFormHtml(h, m.rows, sav) : '';
  const bodyHtml = `<p class="fa-muted">${escHtml(h.t('finance.cash.res.sub'))}</p>${String(table)}<p class="fa-note"><b>${escHtml(h.t('finance.cash.res.two.q'))}</b> ${escHtml(h.t('finance.cash.res.two.a'))}</p>${String(buckets)}${String(earmark)}`;
  return cardHtml({ id: 'fa-cash-res', title, toolsHtml: `<span class="fa-chip fa-chip-dim">${escHtml(h.t('finance.cash.estimate'))}</span>`, bodyHtml, cls: 'fa-span-2' });
}

function earmarkFormHtml(h, rows, accounts) {
  const opt = list => list.map(x => `<option value="${escHtml(x.id || x.sid)}">${escHtml(x.name || x.label)}</option>`).join('');
  return `<form class="fa-form" data-cash-form="earmark"><h3 class="fa-h3">${escHtml(h.t('finance.cash.earmark.title'))}</h3><p class="fa-muted">${escHtml(h.t('finance.cash.earmark.sub'))}</p>` +
    `<div class="fa-fields"><label>${escHtml(h.t('finance.cash.earmark.reserve'))}<select name="sid">${String(opt(rows))}</select></label>` +
    `<label>${escHtml(h.t('finance.cash.earmark.account'))}<select name="account">${String(opt(accounts))}</select></label>` +
    `<label>${escHtml(h.t('finance.cash.earmark.amount'))}<input name="amount" inputmode="decimal" autocomplete="off" pattern="[0-9]+([.,][0-9]{1,2})?" required></label>` +
    `<button type="submit" class="fa-btn fa-btn-primary">${escHtml(h.t('finance.cash.earmark.save'))}</button></div></form>`;
}

/* ═════════ recurring review ═════════ */

export function reviewCardHtml(h, part, resPart) {
  const title = h.t('finance.cash.rev.title');
  if (!part || !part.ok) return cardHtml({ id: 'fa-cash-rev', title, bodyHtml: part ? missingHtml(h, part) : '' });
  const rm = resPart && resPart.ok ? reservesModel(resPart.ok) : null;
  const m = reviewModel(part.ok, rm);
  if (!m || (!m.waiting.length && !m.accepted.length)) return cardHtml({ id: 'fa-cash-rev', title, bodyHtml: partMissingHtml(h, 'finance.cash.rev.empty') });
  const line = c => {
    const bits = [h.t(`finance.cash.rev.cadence.${c.cadence}`)];
    if (c.cadence === 'irregular') { if (c.annualised) bits.push(h.t('finance.cash.rev.per_year', { amount: h.f.money(eur(c.annualised)) })); }
    else {
      if (c.expected) bits.push(c.low !== null && c.high !== null && c.low !== c.high ? `${h.f.money(eur(c.low))} – ${h.f.money(eur(c.high))}` : h.f.money(eur(c.expected)));
      if (c.month) bits.push(h.t('finance.cash.rev.season', { month: new Intl.DateTimeFormat(h.f.loc, { month: 'long' }).format(new Date(2000, c.month - 1, 1)) }));
      if (c.driftBp) bits.push(h.t('finance.cash.rev.drift', { pct: h.f.pct(c.driftBp / 10000, { digits: 1 }) }));
    }
    bits.push(h.t('finance.cash.rev.seen', { count: c.seen }));
    return bits.join(' · ');
  };
  const waiting = m.waiting.map(c => `<li class="fa-occ"><div class="fa-occ-main"><span>${escHtml(c.label)}</span><span class="fa-muted">${escHtml(line(c))}</span></div><div class="fa-occ-side"><span class="fa-actions">` +
    `<button type="button" class="fa-btn fa-btn-s fa-btn-primary" data-cash-act="rec" data-op="accept" data-sid="${escHtml(c.sid)}" aria-label="${escHtml(h.t('finance.cash.rev.accept_for', { name: c.label }))}">${escHtml(h.t('finance.cash.rev.accept'))}</button>` +
    `<button type="button" class="fa-btn fa-btn-s" data-cash-act="rec" data-op="ignore" data-sid="${escHtml(c.sid)}" aria-label="${escHtml(h.t('finance.cash.rev.ignore_for', { name: c.label }))}">${escHtml(h.t('finance.cash.rev.ignore'))}</button></span></div></li>`).join('');
  const accepted = m.accepted.map(c => `<li class="fa-occ"><div class="fa-occ-main"><span>${escHtml(c.label)}</span><span class="fa-muted">${escHtml(line(c))}</span></div><div class="fa-occ-side">` +
    (c.hasReserve ? `<span class="fa-chip fa-chip-ok">${icon('check')}${escHtml(h.t('finance.cash.rev.has_reserve'))}</span>` :
      `<button type="button" class="fa-btn fa-btn-s" data-cash-act="res-set" data-sid="${escHtml(c.sid)}" aria-label="${escHtml(h.t('finance.cash.rev.reserve_for', { name: c.label }))}">${escHtml(h.t('finance.cash.rev.reserve'))}</button>`) + `</div></li>`).join('');
  const bodyHtml = `<p class="fa-muted">${escHtml(h.t('finance.cash.rev.sub'))}</p>` +
    (waiting ? `<h3 class="fa-h3">${escHtml(h.t('finance.cash.rev.waiting'))}</h3><ul class="fa-list fa-occs">${String(waiting)}</ul>` : '') +
    (accepted ? `<h3 class="fa-h3">${escHtml(h.t('finance.cash.rev.accepted'))}</h3><ul class="fa-list fa-occs">${String(accepted)}</ul>` : '') +
    `<p class="fa-note">${escHtml(h.t('finance.cash.rev.note'))}</p>`;
  return cardHtml({ id: 'fa-cash-rev', title, bodyHtml });
}

/* ═════════ the year ═════════ */

export function yearCardHtml(h, resPart, recPart, ctx, asOf) {
  const title = h.t('finance.cash.year.title');
  if (!resPart || !resPart.ok) return cardHtml({ id: 'fa-cash-year', title, bodyHtml: resPart ? missingHtml(h, resPart) : '' });
  const rm = reservesModel(resPart.ok);
  const rv = recPart && recPart.ok ? reviewModel(recPart.ok, rm) : null;
  const y = yearModel(rm, rv, asOf);
  if (!y || !y.items.length) return cardHtml({ id: 'fa-cash-year', title, bodyHtml: partMissingHtml(h, 'finance.cash.year.empty') });
  const months = y.months.map(mo => ({ key: mo.key, label: new Intl.DateTimeFormat(h.f.loc, { month: 'short' }).format(new Date(Number(mo.key.slice(0, 4)), Number(mo.key.slice(5, 7)) - 1, 1)), value: mo.value / 100 }));
  const svg = yearBars(months, { width: chartWidth(ctx), height: 200, label: h.t('finance.cash.year.chart'), fmtY: v => axisLabel(h.f, v) });
  const table = tableHtml({ summary: h.t('finance.cash.year.table'), caption: h.t('finance.cash.year.caption'), columns: [h.t('finance.cash.year.col.date'), h.t('finance.cash.year.col.name'), h.t('finance.cash.year.col.amount')],
    rows: y.items.map(i => [h.f.day(i.date), i.label, h.f.money(eur(i.value))]) });
  const bodyHtml = `<p class="fa-muted">${escHtml(h.t('finance.cash.year.sub', { amount: h.f.money(eur(y.total)) }))}</p><figure class="fa-chart">${String(svg)}</figure>${String(table)}`;
  return cardHtml({ id: 'fa-cash-year', title, bodyHtml });
}

/* ═════════ trend alerts ═════════ */

export function alertsCardHtml(h, part) {
  const title = h.t('finance.cash.alert.title');
  if (!part || !part.ok) return cardHtml({ id: 'fa-cash-alert', title, bodyHtml: part ? missingHtml(h, part) : '' });
  const a = alertsModel(part.ok);
  if (!a) return cardHtml({ id: 'fa-cash-alert', title, bodyHtml: partMissingHtml(h, 'finance.cash.part_off') });
  const bodyHtml = `<p class="fa-muted">${escHtml(h.t('finance.cash.alert.sub'))}</p>` +
    `<form class="fa-form" data-cash-form="alerts"><label class="fa-check"><input type="checkbox" name="on"${a.on ? ' checked' : ''}> ${escHtml(h.t('finance.cash.alert.on'))}</label>` +
    `<div class="fa-fields"><label>${escHtml(h.t('finance.cash.alert.quiet_from'))}<input type="time" name="from" value="${escHtml(a.from)}" required></label>` +
    `<label>${escHtml(h.t('finance.cash.alert.quiet_to'))}<input type="time" name="to" value="${escHtml(a.to)}" required></label>` +
    `<button type="submit" class="fa-btn fa-btn-primary">${escHtml(h.t('finance.cash.alert.save'))}</button></div></form>` +
    `<p class="fa-note">${escHtml(h.t('finance.cash.alert.note'))}</p>`;
  return cardHtml({ id: 'fa-cash-alert', title, bodyHtml });
}

/* ═════════ the tab ═════════ */

const msgHtml = (h, msg) => `<p class="fa-live-msg" id="fa-cash-msg" role="status" aria-live="polite"${msg ? ` data-kind="${escHtml(msg.kind)}"` : ''}>${msg ? escHtml(h.t(msg.key)) : ''}</p>`;

export function cashHtml(data, ctx) {
  const { h } = ctx;
  if (data.off) return messageHtml(h, { kind: 'empty', title: h.t('finance.cash.off.title'), body: h.t('finance.cash.off.body'), action: { href: h.href('legacy'), label: h.t('finance.app.open_legacy') } });
  return `${String(msgHtml(h, data.msg))}<div class="fa-grid-ov">${String(forecastCardHtml(h, data.forecast, data.days, ctx))}${String(occurrencesCardHtml(h, data.occurrences))}${String(reviewCardHtml(h, data.recurring, data.reserves))}` +
    `${reservesCardHtml(h, data.reserves, data.roles)}${yearCardHtml(h, data.reserves, data.recurring, ctx, data.asOf)}${alertsCardHtml(h, data.setting)}</div>`;
}

const toCents = text => {
  const m = /^(\d{1,7})(?:[.,](\d{1,2}))?$/.exec(String(text || '').trim());
  return m ? Number(m[1]) * 100 + Number((m[2] || '').padEnd(2, '0') || 0) : null;
};

/** Wires the controls of the tab. Every write reads the tab again and says the result in the live line; focus returns to the card that was acted on. */
export function cashAfter(el, data, ctx) {
  if (data.off) return;
  const { h } = ctx;
  const fig = el.querySelector('#fa-cash-fc-chart');
  if (fig && data.forecast.ok) {
    const m = forecastModel(data.forecast.ok);
    if (m && !m.empty) {
      const built = bandChart(m.rows.map(r => ({ date: r.date, low: r.low / 100, mid: r.mid / 100, high: r.high / 100 })), { width: chartWidth(ctx, true), height: 260, fmtY: v => axisLabel(h.f, v), fmtX: d => h.f.day(d, 'short') });
      const tips = m.rows.map(r => h.t('finance.cash.fc.tip', { date: h.f.day(r.date), mid: h.f.money(eur(r.mid)), low: h.f.money(eur(r.low)), high: h.f.money(eur(r.high)) }));
      attachCrosshair(fig, built.geom, tips);
    }
  }
  const finish = async (res, cardId, okKey) => {
    data.msg = res.ok ? { kind: 'ok', key: okKey } : { kind: 'error', key: `finance.cash.msg.fail.${res.failure}` };
    Object.assign(data, { ...(await loadCash(ctx, data)), msg: data.msg });
    ctx.rerender();
    const head = ctx.main.querySelector(`#${cardId}-h`);
    if (head) { head.setAttribute('tabindex', '-1'); head.focus({ preventScroll: true }); }
  };
  const busy = btn => { el.querySelectorAll('button').forEach(b => { b.disabled = true; }); const live = el.querySelector('#fa-cash-msg'); if (live) live.textContent = h.t('finance.cash.msg.working'); return btn; };

  el.querySelectorAll('[data-days]').forEach(b => b.addEventListener('click', async () => {
    const days = Number(b.dataset.days);
    if (!DAYS.includes(days) || days === data.days) return;
    data.days = days;
    data.forecast = await settled(ctx.client.get('cashflow/forecast', { days }, { signal: ctx.signal }));
    ctx.rerender();
    const f = ctx.main.querySelector('#fa-cash-fc-h'); if (f) { f.setAttribute('tabindex', '-1'); f.focus({ preventScroll: true }); }
  }));
  el.querySelectorAll('[data-cash-act="occ"]').forEach(b => b.addEventListener('click', async () => {
    busy(b);
    const args = { sid: b.dataset.sid, due: b.dataset.due, action: b.dataset.op };
    if (b.dataset.tx && (b.dataset.op === 'confirm' || b.dataset.op === 'reject')) args.tx = b.dataset.tx;
    await finish(await planWrite(ctx.client, 'occurrence_set', args), 'fa-cash-occ', 'finance.cash.msg.done');
  }));
  el.querySelectorAll('[data-cash-act="rec"]').forEach(b => b.addEventListener('click', async () => {
    busy(b);
    await finish(await planWrite(ctx.client, 'recurring_set', { sid: b.dataset.sid, action: b.dataset.op }), 'fa-cash-rev', 'finance.cash.msg.done');
  }));
  el.querySelectorAll('[data-cash-act="res-set"], [data-cash-act="res-clear"]').forEach(b => b.addEventListener('click', async () => {
    busy(b);
    await finish(await planWrite(ctx.client, 'reserve_set', { sid: b.dataset.sid, action: b.dataset.cashAct === 'res-set' ? 'set' : 'clear' }), b.dataset.cashAct === 'res-set' ? 'fa-cash-rev' : 'fa-cash-res', 'finance.cash.msg.done');
  }));
  const earmark = el.querySelector('[data-cash-form="earmark"]');
  if (earmark) earmark.addEventListener('submit', async e => {
    e.preventDefault();
    const f = new FormData(earmark);
    const c = toCents(f.get('amount'));
    if (c === null) { data.msg = { kind: 'error', key: 'finance.cash.msg.fail.invalid' }; ctx.rerender(); return; }
    busy();
    await finish(await planWrite(ctx.client, 'earmark_set', { sid: String(f.get('sid')), account: String(f.get('account')), amount_cents: c }), 'fa-cash-res', 'finance.cash.msg.done');
  });
  const alerts = el.querySelector('[data-cash-form="alerts"]');
  if (alerts) alerts.addEventListener('submit', async e => {
    e.preventDefault();
    const f = new FormData(alerts);
    const from = String(f.get('from')), to = String(f.get('to'));
    if (!isHHMM(from) || !isHHMM(to)) { data.msg = { kind: 'error', key: 'finance.cash.msg.fail.invalid' }; ctx.rerender(); return; }
    busy();
    await finish(await settingWrite(ctx.client, { notify_trend: f.get('on') === 'on', quiet_from: from, quiet_to: to }), 'fa-cash-alert', 'finance.cash.msg.saved');
  });
}
