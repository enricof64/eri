// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), «Questo mese»: the two cards of the cash-flow slices CF8 and CF9 (docs/dev/eri-finance-cashflow.md 12, 17).
 *  - «Ripartizione del mese» (CF8): the one editor of the month's envelope targets, against the spendable month. It replaces the read-only split
 *    card while `cashflow/allocation` answers; when that read is off (404) the screen keeps the old card.
 *  - «Resoconto mensile» (CF9): month by month, what came in, the recurring bills, the other spending, what was kept, the best month, where the money went.
 * Pure markup builders and one `wireAlloc` for the DOM. Every number is a whole number of cents from the server; nothing is derived here but the live
 * sum of what the person is typing. Nothing is written without a click, and the click is the approval.
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';
import { allocationModel, allocationLive, allocationTargets, suggestedFill, centsToText, reportModel } from './cash-model.js';
import { amtHtml, cardHtml, barHtml, partMissingHtml, segmentHtml, chartWidth } from './parts.js';
import { missingHtml, field } from './cash-parts.js';
import { planWrite } from './cash-write.js';
import { bars, donut, foldSlices, legendHtml, tableHtml } from './chart.js';
import { axisLabel } from './fmt.js';

export const REPORT_WINDOWS = [6, 12, 24];
const money = (h, c) => h.f.money(c === null || c === undefined ? null : c / 100);
const monthLabel = (h, m) => h.f.monthYear(`${m}-01`);

/* ═════════ CF8 ═════════ */

function bannerHtml(h, m) {
  if (!m.over) return '';
  const plan = m.reduce;
  const rowsHtml = plan ? plan.preview.map(p => `<li><span>${escHtml(p.name)}</span><span class="fa-num">${escHtml(money(h, p.target))} <span aria-hidden="true">→</span><span class="fa-sr">${escHtml(h.t('finance.cash.alloc.becomes'))}</span> ${escHtml(money(h, p.next))}</span></li>`).join('') : '';
  const unfitHtml = plan && !plan.fits ? `<p class="fa-note">${escHtml(h.t('finance.cash.alloc.unfit', { amount: money(h, plan.unfitHtml) }))}</p>` : '';
  return `<div class="fa-banner fa-banner-warn" role="status">${icon('warning')}<div class="fa-alloc-banner"><p><b>${escHtml(h.t('finance.cash.alloc.over', { amount: money(h, m.over) }))}</b> ${escHtml(h.t('finance.cash.alloc.over_note'))}</p>` +
    (plan && rowsHtml ? `<p class="fa-muted">${escHtml(h.t('finance.cash.alloc.reduce_preview'))}</p><ul class="fa-alloc-plan">${rowsHtml}</ul>${unfitHtml}` : '') +
    `<div class="fa-alloc-actions">${plan && plan.preview.length ? `<button type="button" class="fa-btn fa-btn-s fa-btn-primary" data-alloc="reduce">${escHtml(h.t('finance.cash.alloc.reduce'))}</button>` : ''}` +
    `<button type="button" class="fa-btn fa-btn-s" data-alloc="hand">${escHtml(h.t('finance.cash.alloc.hand'))}</button></div></div></div>`;
}

/** The editor. `allocPart` is the settled read (`{ ok }` or `{ error }`). With a failed or missing read the caller keeps the read-only split card. */
export function allocationCardHtml(h, m, allocPart, derived = []) {
  const title = h.t('finance.cash.alloc.title');
  if (!allocPart || !allocPart.ok) return cardHtml({ id: 'fa-cash-alloc', title, bodyHtml: allocPart ? missingHtml(h, allocPart) : '' });
  if (!m || !m.rows.length) return cardHtml({ id: 'fa-cash-alloc', title, bodyHtml: partMissingHtml(h, 'finance.cash.alloc.empty') });
  const live = allocationLive(m, null);
  const statusHtml = !live ? '' : live.over ? `<span class="fa-chip fa-chip-warn">${icon('warning')}${escHtml(h.t('finance.cash.split.over', { amount: money(h, live.over) }))}</span>`
    : `<span class="fa-chip">${escHtml(h.t('finance.cash.split.under', { amount: money(h, live.remainder) }))}</span>`;
  const head = m.pool === null
    ? `<p class="fa-muted">${escHtml(h.t(m.current ? 'finance.cash.alloc.no_pool' : 'finance.cash.alloc.other_month'))}</p>`
    : `<div class="fa-split-h"><span class="fa-muted">${escHtml(h.t('finance.cash.alloc.pool', { pool: money(h, m.pool), assigned: money(h, m.allocated) }))}</span><span id="fa-alloc-statusHtml">${statusHtml}</span></div>`;
  const hidden = h.f.hidden;
  // the derived part of the month: what the person's own recurring costs, reserves, goals and debts already take out of the income. Read only, never an estimate to edit.
  const locked = (derived || []).filter(l => l.cents > 0);
  const derivedHtml = locked.length ? `<div class="fa-alloc-derived"><h3 class="fa-h3">${escHtml(h.t('finance.cash.alloc.derived'))}</h3><p class="fa-muted">${escHtml(h.t('finance.cash.alloc.derived_note'))}</p>` +
    `<ul class="fa-lines">${locked.map(l => `<li class="fa-line fa-locked"><span>${icon('lock')}${escHtml(h.t(`finance.cash.month.line.${l.key}`))}</span><span>${String(amtHtml(h, -l.cents / 100))}</span></li>`).join('')}</ul></div>` : '';
  const rows = m.rows.map(r => {
    const ratio = r.target > 0 && r.spent !== null ? Math.max(0, r.spent / r.target) : null;
    const over = ratio !== null && ratio > 1;
    const input = m.editable
      ? `<input name="t-${escHtml(r.id)}" data-env="${escHtml(r.id)}" inputmode="decimal" autocomplete="off" pattern="[0-9]+([.,][0-9]{1,2})?" ${hidden ? `placeholder="${escHtml(h.f.money(r.target === null ? null : r.target / 100))}"` : `value="${escHtml(centsToText(r.target))}"`} aria-label="${escHtml(h.t('finance.cash.alloc.target_for', { name: r.name }))}">`
      : `<span class="fa-num">${String(amtHtml(h, r.target === null ? null : r.target / 100))}</span>`;
    return `<li class="fa-alloc-row"><span class="fa-env-n">${escHtml(r.name)}</span><span class="fa-alloc-in">${String(input)}</span>${String(barHtml(ratio === null ? 0 : Math.min(1, ratio), over ? 'fa-bar-over' : ''))}` +
      `<span class="fa-env-v fa-num">${String(amtHtml(h, r.spent === null ? null : r.spent / 100))} <span class="fa-muted">${escHtml(h.t('finance.cash.alloc.spent'))}</span>${over ? ` <span class="fa-chip fa-chip-warn">${escHtml(h.t('finance.cash.split.over_limit'))}</span>` : ''}</span></li>`;
  }).join('');
  const table = tableHtml({ summary: h.t('finance.cash.split.table'), caption: h.t('finance.cash.split.caption'),
    columns: [h.t('finance.cash.split.col.env'), h.t('finance.cash.split.col.limit'), h.t('finance.cash.split.col.spent'), h.t('finance.cash.split.col.left')],
    rows: m.rows.map(r => [r.name, money(h, r.target), money(h, r.spent), money(h, r.available)]) });
  const tools = m.editable
    ? `<div class="fa-alloc-actions"><button type="submit" class="fa-btn fa-btn-s fa-btn-primary">${escHtml(h.t('finance.cash.alloc.save'))}</button>` +
      (m.hasSuggestion ? `<button type="button" class="fa-btn fa-btn-s" data-alloc="suggest"${hidden ? ' disabled' : ''}>${escHtml(h.t('finance.cash.alloc.suggest'))}</button>` : '') + '</div>' +
      (m.hasSuggestion ? `<p class="fa-note">${escHtml(h.t(m.suggestionScaled ? 'finance.cash.alloc.suggest_note_scaled' : 'finance.cash.alloc.suggest_note'))}</p>` : '')
    : `<p class="fa-note">${escHtml(h.t('finance.cash.alloc.read_only'))}</p>`;
  const bodyHtml = `${String(derivedHtml)}${String(head)}${m.editable ? bannerHtml(h, m) : ''}<h3 class="fa-h3">${escHtml(h.t('finance.cash.alloc.free'))}</h3><form class="fa-form" data-cash-form="alloc"><ul class="fa-envs fa-alloc">${String(rows)}</ul>` +
    `<p class="fa-live-msg" id="fa-alloc-live" role="status" aria-live="polite"></p>${String(tools)}</form>${String(table)}` +
    `<p class="fa-note">${escHtml(h.t('finance.cash.alloc.note'))}</p>`;
  return cardHtml({ id: 'fa-cash-alloc', title, toolsHtml: `<span class="fa-chip fa-chip-dim">${escHtml(h.t('finance.cash.estimate'))}</span>`, bodyHtml });
}

/** The typed values of the form: `{ envelopeId: text }`. */
function typedOf(form, m) { const t = {}; for (const r of m.rows) t[r.id] = field(form, `t-${r.id}`); return t; }

/**
 * Wires the Allocation card: the live sum while typing, the suggestion (fills the fields, writes nothing), «edit by hand» (focuses the first field),
 * one-tap reduce and the save. `reload()` reads the part again; `say(msg)` shows the result of the write.
 */
export function wireAlloc(el, data, ctx, { reload, say }) {
  const m = data.alloc && data.alloc.ok ? allocationModel(data.alloc.ok) : null;
  const form = el.querySelector('[data-cash-form="alloc"]');
  if (!m || !form || !m.editable) return;
  const { h } = ctx;
  const liveLine = () => {
    const live = allocationLive(m, typedOf(form, m));
    const box = el.querySelector('#fa-alloc-status');
    if (!live || !box) return;
    box.innerHTML = live.over ? `<span class="fa-chip fa-chip-warn">${icon('warning')}${escHtml(h.t('finance.cash.split.over', { amount: money(h, live.over) }))}</span>`
      : `<span class="fa-chip">${escHtml(h.t('finance.cash.split.under', { amount: money(h, live.remainder) }))}</span>`;
  };
  form.addEventListener('input', liveLine);
  const busy = on => el.querySelectorAll('#fa-cash-alloc button').forEach(b => { b.disabled = on; });
  const run = async (operation, args) => {
    busy(true);
    const live = el.querySelector('#fa-alloc-live'); if (live) live.textContent = h.t('finance.cash.msg.working');
    const res = await planWrite(ctx.client, operation, args);
    await reload({ kind: res.ok ? 'ok' : 'error', key: res.ok ? 'finance.cash.msg.done' : `finance.cash.msg.fail.${res.failure}` });
  };
  el.querySelectorAll('[data-alloc]').forEach(b => b.addEventListener('click', async () => {
    const what = b.dataset.alloc;
    if (what === 'hand') { const first = form.querySelector('input'); if (first) first.focus(); return; }
    if (what === 'suggest') {
      const fill = suggestedFill(m);
      for (const r of m.rows) { const input = form.querySelector(`[name="t-${r.id}"]`); if (input && fill[r.id] !== undefined) input.value = fill[r.id]; }
      liveLine();
      const live = el.querySelector('#fa-alloc-live'); if (live) live.textContent = h.t('finance.cash.alloc.suggest_filled');
      return;
    }
    if (what === 'reduce') await run('allocation_reduce', {});
  }));
  form.addEventListener('submit', async e => {
    e.preventDefault();
    const targets = allocationTargets(m, typedOf(form, m));
    const live = el.querySelector('#fa-alloc-live');
    if (targets === null) { if (live) live.textContent = h.t('finance.cash.msg.fail.invalid'); return; }
    if (!targets.length) { if (live) live.textContent = h.t('finance.cash.alloc.nothing'); return; }
    await run('allocation_set', { targets });
  });
}

/* ═════════ CF9 ═════════ */

/** «Resoconto mensile»: the best month, the months side by side (in against what went out), where the money went, and the same numbers as tables. */
export function reportCardHtml(h, rep, part, ctx, windowMonths) {
  const title = h.t('finance.cash.report.title');
  if (!part || !part.ok) return cardHtml({ id: 'fa-cash-report', title, bodyHtml: part ? missingHtml(h, part) : '' });
  if (!rep || !rep.hasData) return cardHtml({ id: 'fa-cash-report', title, bodyHtml: partMissingHtml(h, 'finance.cash.report.empty') });
  const seg = segmentHtml(REPORT_WINDOWS.map(n => ({ value: String(n), label: h.t('finance.cash.report.window', { n }) })), String(windowMonths), 'report-months', h.t('finance.cash.report.window_label'));
  const best = rep.best
    ? `<p class="fa-report-best"><span class="fa-chip">${icon('check_circle')}${escHtml(h.t('finance.cash.report.best'))}</span> <b>${escHtml(monthLabel(h, rep.best.month))}</b> ${escHtml(h.t('finance.cash.report.best_kept', { amount: money(h, rep.best.kept) }))}</p>`
    : `<p class="fa-muted">${escHtml(h.t('finance.cash.report.no_best'))}</p>`;
  const groups = rep.months.map(m => ({ label: h.f.monthYear(`${m.month}-01`).slice(0, 3), values: [m.income / 100, (m.bills + m.spending) / 100] }));   // the model is in cents, the chart and its axis in currency units
  const svg = bars(groups, { width: chartWidth(ctx, true), height: 210, label: h.t('finance.cash.report.chart'), fmtY: v => axisLabel(h.f, v), ticks: 3 });
  const legend = legendHtml([{ label: h.t('finance.cash.report.col.in') }, { label: h.t('finance.cash.report.out') }], 'fa-b');
  const flag = m => (m.current ? h.t('finance.cash.report.current') : !m.full ? h.t('finance.cash.report.partial') : '');
  const table = tableHtml({ summary: h.t('finance.cash.report.table'), caption: h.t('finance.cash.report.caption'),
    columns: [h.t('finance.cash.report.col.month'), h.t('finance.cash.report.col.in'), h.t('finance.cash.report.col.bills'), h.t('finance.cash.report.col.spending'), h.t('finance.cash.report.col.kept'), h.t('finance.cash.report.col.share')],
    rows: rep.months.map(m => [monthLabel(h, m.month) + (flag(m) ? ` (${flag(m)})` : '') + (rep.best && rep.best.month === m.month ? ` · ${h.t('finance.cash.report.best')}` : ''),
      money(h, m.income), money(h, m.bills), money(h, m.spending), money(h, m.kept), m.shareBp === null ? h.f.money(null) : h.f.pct(m.shareBp / 10000, { digits: 0, signed: false })]) });
  const slices = foldSlices(rep.donut.parts.map(p => ({ key: p.id, label: p.id === '_uncategorised' ? h.t('finance.cash.report.uncategorised') : p.name, value: p.cents, ratio: p.shareBp === null ? 0 : p.shareBp / 10000 })), 5, h.t('finance.cash.report.other'));
  const ring = donut(slices, { label: h.t('finance.cash.report.donut'), center: [h.t('finance.cash.report.donut_center'), h.f.money(rep.donut.total / 100, { compact: true })] });
  const whereTable = tableHtml({ summary: h.t('finance.cash.report.donut_table'), caption: h.t('finance.cash.report.donut'),
    columns: [h.t('finance.cash.split.col.env'), h.t('finance.cash.report.col.amount'), h.t('finance.cash.report.col.part')],
    rows: rep.donut.parts.map(p => [p.id === '_uncategorised' ? h.t('finance.cash.report.uncategorised') : p.name, money(h, p.cents), p.shareBp === null ? h.f.money(null) : h.f.pct(p.shareBp / 10000, { digits: 0, signed: false })]) });
  const where = slices.length ? `<div class="fa-report-where"><div class="fa-chart-box">${String(ring)}</div><ul class="fa-legend fa-legend-v">${slices.map((s, i) => `<li><span class="fa-sw fa-s${i % 5 + 1}" aria-hidden="true"></span>${escHtml(s.label)} <span class="fa-num">${String(amtHtml(h, s.value / 100))}</span> <span class="fa-muted">${escHtml(h.f.pct(s.ratio, { digits: 0, signed: false }))}</span></li>`).join('')}</ul></div>${whereTable}` : '';
  const aside = rep.months.find(m => m.current && m.setAside !== null && m.setAside > 0);
  const asideHtml = aside ? `<p class="fa-note">${escHtml(h.t('finance.cash.report.set_aside', { amount: money(h, aside.setAside) }))}</p>` : '';
  const partial = rep.months.some(m => !m.full) ? `<p class="fa-note">${escHtml(h.t('finance.cash.report.partial_note'))}</p>` : '';
  const basis = part.ok && part.ok.basis ? `<p class="fa-basis">${escHtml(part.ok.basis)}</p>` : '';
  const bodyHtml = `${String(best)}<div class="fa-chart-box">${String(svg)}</div>${String(legend)}${String(table)}<h3 class="fa-h3">${escHtml(h.t('finance.cash.report.where'))}</h3>${String(where)}${String(asideHtml)}${String(partial)}<p class="fa-note">${escHtml(h.t('finance.cash.report.note'))}</p>${String(basis)}`;
  return cardHtml({ id: 'fa-cash-report', title, toolsHtml: seg, bodyHtml, cls: 'fa-span-2' });
}

export { allocationModel, reportModel };
