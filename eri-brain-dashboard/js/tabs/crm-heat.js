// SPDX-License-Identifier: MPL-2.0
/**
 * Heatmap (year grid) and micro calendar (month mini-grid) on the person page.
 * Data: GET /v1/pim/people/{id}/heatmap?year=&kind= (CRM C2): counts per day and
 * kind, nothing else. The whole block stays hidden unless that call answers:
 * the flag `pim.interactions` off (404), a work space (403) or a gateway that
 * does not route /v1/pim yet all leave the card exactly as it was.
 *
 * Nothing the person did is written to the console: errors are swallowed here
 * on purpose (they are «not available», not a fault to report with content).
 */
import { api } from '../api.js';
import { escHtml } from '../ui.js';
import { t, d, n } from '../i18n.js';
import * as M from './crm-heat-model.js';

const KIND_LABEL = (k) => t(`tab.crm.heat_kind_${k}`, null, k);
const fmt = (iso, opts) => d(M.parseIso(iso), { timeZone: 'UTC', ...opts });

/**
 * Mount the block in `host` for person `id`. `detail` is the contact card (for
 * the birthday and reminders), `isCurrent` tells whether the card is still the
 * one on screen when an answer arrives.
 */
export async function mountHeat(host, { id, detail, user, isCurrent = () => true, today = new Date(), load: loadOverride = null }) {
  const now = new Date(Date.UTC(today.getFullYear(), today.getMonth(), today.getDate()));
  const st = {
    year: now.getUTCFullYear(), month: now.getUTCMonth(),
    kinds: new Set(), data: null, focus: null, picked: null,
    todayIso: M.isoOf(now),
  };

  async function load() {
    if (loadOverride) return loadOverride(st.year, st.kinds);
    const q = new URLSearchParams({ year: String(st.year), user_id: user || '' });
    const kq = M.kindQuery(st.kinds);
    if (kq) q.set('kind', kq);
    return api(`/v1/pim/people/${encodeURIComponent(id)}/heatmap?${q}`);
  }

  async function refresh(first) {
    let res;
    try { res = await load(); } catch { if (first) host.hidden = true; return; }
    if (!isCurrent() || !res || !Array.isArray(res.days)) { if (first) host.hidden = true; return; }
    st.data = res;
    host.hidden = false;
    if (!st.focus || !st.focus.startsWith(`${st.year}-`)) st.focus = M.startDay(st.year, res.days, st.todayIso);
    draw();
  }

  function legendHtml() {
    return `<div class="cr-heat-legend" aria-hidden="true">
      <span>${escHtml(t('tab.crm.heat_less'))}</span>
      ${M.LEVELS.map((l) => `<span class="cr-heat-c" data-l="${l}"></span>`).join('')}
      <span>${escHtml(t('tab.crm.heat_more'))}</span></div>`;
  }

  function cellLabel(c) {
    if (!c.total) return t('tab.crm.heat_cell_none', { date: fmt(c.day, { dateStyle: 'long' }) });
    const parts = M.countList(c.counts).map((x) => `${n(x.n)} ${KIND_LABEL(x.kind)}`).join(', ');
    return t('tab.crm.heat_cell', { date: fmt(c.day, { dateStyle: 'long' }), counts: parts });
  }

  function summaryHtml(sm) {
    if (!sm || !sm.total) return `<p class="cr-hint">${escHtml(t('tab.crm.heat_empty'))}</p>`;
    const bits = [];
    if (sm.last_contact) {
      bits.push(t('tab.crm.heat_last', { date: fmt(sm.last_contact, { dateStyle: 'medium' }), count: Number(sm.days_since) || 0 }));
    }
    bits.push(t('tab.crm.heat_streak', { count: Number(sm.current_streak) || 0 }));
    bits.push(t('tab.crm.heat_days', { count: Number(sm.days_with_contact) || 0 }));
    return `<p class="cr-hint">${escHtml(bits.join(' · '))}</p>`;
  }

  function yearHtml() {
    const g = M.yearGrid(st.year, st.data.days);
    const monthHtml = g.months.map((m) => `<span class="cr-heat-month" style="grid-column:${String(m.week + 1)}">${
      escHtml(fmt(`${st.year}-${String(m.month + 1).padStart(2, '0')}-01`, { month: 'short' }))}</span>`).join('');
    const colsHtml = g.weeks.map((col) => `<div class="cr-heat-col" role="row">${col.map((c) => {
      if (!c) return '<span class="cr-heat-gap"></span>';
      const on = c.day === st.focus;
      return `<button type="button" class="cr-heat-c" role="gridcell" data-l="${c.level}" data-day="${escHtml(c.day)}"
        tabindex="${on ? 0 : -1}" aria-label="${escHtml(cellLabel(c))}"></button>`;
    }).join('')}</div>`).join('');
    return `<div class="cr-heat-scroll">
      <div class="cr-heat-months" style="grid-template-columns:repeat(${String(g.weeks.length)},14px)" aria-hidden="true">${monthHtml}</div>
      <div class="cr-heat-grid" role="grid" aria-label="${escHtml(t('tab.crm.heat_grid', { year: st.year }))}">${colsHtml}</div></div>`;
  }

  function filterHtml() {
    return `<div class="cr-heat-kinds" role="group" aria-label="${escHtml(t('tab.crm.heat_filter'))}">${M.KINDS.map((k) =>
      `<button type="button" class="cr-tag cr-heat-kind" data-kind="${k}" aria-pressed="${st.kinds.has(k)}">${escHtml(KIND_LABEL(k))}</button>`).join('')}</div>`;
  }

  function calendarHtml() {
    const sp = M.specialDates(detail, st.year);
    const dayHtml = dayListHtml(sp);
    const rows = M.monthGrid(st.year, st.month, st.data.days, sp);
    const wkHtml = [0, 1, 2, 3, 4, 5, 6].map((i) =>
      `<span class="cr-mc-wd" aria-hidden="true">${escHtml(fmt(`2024-01-0${i + 1}`, { weekday: 'narrow' }))}</span>`).join('');
    const bodyHtml = rows.flat().map((c) => {
      if (!c.inMonth) return '<span class="cr-mc-c cr-mc-out"></span>';
      const dots = [c.dots.event && 'event', c.dots.interaction && 'interaction', c.dots.special && 'special'].filter(Boolean);
      const lbl = fmt(c.day, { dateStyle: 'long' }) + (dots.length
        ? ` (${dots.map((x) => t(`tab.crm.heat_dot_${x}`)).join(', ')})` : '');
      return `<button type="button" class="cr-mc-c${c.day === st.todayIso ? ' is-today' : ''}${c.day === st.picked ? ' is-picked' : ''}"
        data-mday="${escHtml(c.day)}" aria-pressed="${c.day === st.picked}" aria-label="${escHtml(lbl)}">
        <span>${String(c.date)}</span><span class="cr-mc-dots" aria-hidden="true">${dots.map((x) => `<i class="cr-mc-dot cr-mc-dot--${x}"></i>`).join('')}</span></button>`;
    }).join('');
    const title = fmt(`${st.year}-${String(st.month + 1).padStart(2, '0')}-01`, { month: 'long', year: 'numeric' });
    return `<div class="cr-mc">
      <div class="cr-mc-head">
        <button type="button" class="icon-btn" data-heat="prev" aria-label="${escHtml(t('tab.crm.heat_prev'))}">‹</button>
        <strong class="cr-mc-title" aria-live="polite">${escHtml(title)}</strong>
        <button type="button" class="icon-btn" data-heat="next" aria-label="${escHtml(t('tab.crm.heat_next'))}">›</button>
      </div>
      <div class="cr-mc-grid">${wkHtml}${bodyHtml}</div>
      <div class="cr-mc-key" aria-hidden="true">
        ${['event', 'interaction', 'special'].map((x) => `<span><i class="cr-mc-dot cr-mc-dot--${x}"></i>${escHtml(t(`tab.crm.heat_dot_${x}`))}</span>`).join('')}</div>
      <div class="cr-mc-day" role="status">${dayHtml}</div></div>`;
  }

  function dayListHtml(sp) {
    if (!st.picked) return `<span class="cr-hint">${escHtml(t('tab.crm.heat_pick'))}</span>`;
    const e = M.dayEntries(st.picked, st.data.days, sp);
    const items = e.counts.map((x) => `<li>${escHtml(`${n(x.n)} ${KIND_LABEL(x.kind)}`)}</li>`)
      .concat(e.specials.map((s) => `<li>${escHtml(s.type === 'birthday' ? t('tab.crm.heat_birthday') : (s.label || t('tab.crm.heat_reminder')))}</li>`));
    return `<strong>${escHtml(fmt(e.day, { dateStyle: 'full' }))}</strong>${
      items.length ? `<ul>${items.join('')}</ul>` : `<div class="cr-hint">${escHtml(t('tab.crm.heat_day_none'))}</div>`}`;
  }

  function draw() {
    const sumHtml = summaryHtml(st.data.summary);
    const keep = host.querySelector('[data-day]:focus') ? st.focus : null;
    host.innerHTML = `<div class="cr-heat-head">
        <h3 class="cr-label" id="cr-heat-h">${escHtml(t('tab.crm.sec_heat'))}</h3>
        <div class="cr-heat-year">
          <button type="button" class="icon-btn" data-heat="py" aria-label="${escHtml(t('tab.crm.heat_prev_year'))}">‹</button>
          <strong>${String(st.year)}</strong>
          <button type="button" class="icon-btn" data-heat="ny" aria-label="${escHtml(t('tab.crm.heat_next_year'))}">›</button>
        </div></div>
      ${sumHtml}
      ${filterHtml()}
      ${yearHtml()}
      <div class="cr-heat-foot">${legendHtml()}<span class="cr-heat-tip" role="status" aria-live="polite"></span></div>
      <h4 class="cr-label cr-mc-h">${escHtml(t('tab.crm.sec_calendar'))}</h4>
      ${calendarHtml()}`;
    if (keep) host.querySelector(`[data-day="${keep}"]`)?.focus();
  }

  const tip = (txt) => { const el = host.querySelector('.cr-heat-tip'); if (el) el.textContent = txt; };
  const cellAt = (iso) => host.querySelector(`[data-day="${iso}"]`);

  host.addEventListener('click', (e) => {
    const b = e.target.closest('button');
    if (!b || !st.data) return;
    if (b.dataset.kind) {
      if (st.kinds.has(b.dataset.kind)) st.kinds.delete(b.dataset.kind); else st.kinds.add(b.dataset.kind);
      refresh(false);
    } else if (b.dataset.heat === 'py' || b.dataset.heat === 'ny') {
      st.year += b.dataset.heat === 'py' ? -1 : 1;
      st.month = Math.min(st.month, 11); st.focus = null; st.picked = null;
      refresh(false);
    } else if (b.dataset.heat === 'prev' || b.dataset.heat === 'next') {
      const m = M.shiftMonth(st.year, st.month, b.dataset.heat === 'prev' ? -1 : 1);
      st.month = m.month; st.picked = null;
      if (m.year !== st.year) { st.year = m.year; st.focus = null; refresh(false); } else draw();
    } else if (b.dataset.mday) {
      st.picked = st.picked === b.dataset.mday ? null : b.dataset.mday;
      draw();
      host.querySelector(`[data-mday="${b.dataset.mday}"]`)?.focus();
    } else if (b.dataset.day) {
      st.focus = b.dataset.day;
      st.picked = b.dataset.day;
      st.month = M.parseIso(b.dataset.day).getUTCMonth();
      draw();
      cellAt(st.focus)?.focus();
    }
  });
  host.addEventListener('keydown', (e) => {
    const c = e.target.closest && e.target.closest('[data-day]');
    if (!c || !st.data) return;
    if (['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) {
      e.preventDefault();
      const next = M.moveFocus(c.dataset.day, e.key, st.year);
      c.tabIndex = -1;
      const nc = cellAt(next);
      if (nc) { nc.tabIndex = 0; nc.focus(); st.focus = next; tip(nc.getAttribute('aria-label')); }
    }
  });
  // tooltip: hover and keyboard focus write the same line under the grid
  host.addEventListener('mouseover', (e) => {
    const c = e.target.closest && e.target.closest('[data-day]');
    if (c) tip(c.getAttribute('aria-label'));
  });
  host.addEventListener('focusin', (e) => {
    const c = e.target.closest && e.target.closest('[data-day]');
    if (c) tip(c.getAttribute('aria-label'));
  });
  host.addEventListener('mouseleave', () => tip(''));

  await refresh(true);
}
