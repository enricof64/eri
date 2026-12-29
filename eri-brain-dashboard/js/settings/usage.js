// SPDX-License-Identifier: MPL-2.0
/**
 * Impostazioni → Uso: what the assistant used, per day, per model, per agent (SPEC §1007, GET /v1/usage).
 *
 * Calm on purpose (dyslexia / ADHD): one sentence first, three big numbers, ONE view at a time chosen with large buttons,
 * no motion, colour never the only signal (every bar has its number), the chart is followed by the same data as a table.
 * An administrator also gets «whole server». The numbers are the chats of this assistant, and the page says so.
 */
import { escHtml } from '../ui.js';
import { t, n, lang as uiLang } from '../i18n.js';
import { assist } from '../chat/client.js';
import { GROUPS, PERIODS, tokensOf, hasTokens, coverage, compact, costText, fillDays, bars, listRows, agentName, summary } from './usage-model.js';

const ui = { group: 'day', days: 30, scope: 'me', metric: null };
try {
  const s = JSON.parse(localStorage.getItem('sb-usage') || '{}');
  if (GROUPS.includes(s.group)) ui.group = s.group;
  if (PERIODS.includes(s.days)) ui.days = s.days;
} catch { /* storage blocked: defaults */ }
const save = () => { try { localStorage.setItem('sb-usage', JSON.stringify({ group: ui.group, days: ui.days })); } catch { /* optional */ } };
const lang = () => uiLang || 'en';

const seg = (attr, value, on, label) =>
  `<button type="button" class="usg-seg${on ? ' on' : ''}" data-usg="${escHtml(attr)}" data-v="${escHtml(String(value))}" aria-pressed="${on ? 'true' : 'false'}">${escHtml(label)}</button>`;

/** One row of big buttons: the group's aria label and its choices (value, label). */
const barHtml = (aria, attr, choices, current) => {
  const buttonsHtml = choices.map(([v, l]) => seg(attr, v, v === current, l)).join('');
  return `<div class="usg-bar" role="group" aria-label="${escHtml(aria)}">${buttonsHtml}</div>`;
};

export async function renderUsage(el) {
  if (!el) return;
  let d;
  try {
    d = await assist(`/v1/usage?days=${ui.days}&group=${ui.group}&scope=${ui.scope}&tz=${encodeURIComponent(Intl.DateTimeFormat().resolvedOptions().timeZone || '')}`, { space: false });
  } catch (e) {
    const off = e && (e.code === 'usage.off' || e.status === 404);
    el.innerHTML = `<div class="settings-section"><div class="settings-title">${escHtml(t('usage.title'))}</div>
      <p class="settings-note">${escHtml(off ? t('usage.off') : t('usage.error'))}</p></div>`;
    return;
  }
  const tot = d.total || {};
  const metric = ui.metric || (hasTokens(tot) ? 'tokens' : 'answers');
  const s = summary(d);
  const tile = (value, label) => `<div class="kpi"><div class="kpi-num">${escHtml(value)}</div><div class="kpi-lbl">${escHtml(label)}</div></div>`;
  const cost = costText(tot.paid_cost, lang());
  const tokensTile = hasTokens(tot) ? compact(tokensOf(tot), lang()) : t('usage.not_measured');
  const periodHtml = barHtml(t('usage.aria.period'), 'days', PERIODS.map(p => [p, t('usage.period', { days: p })]), ui.days);
  const viewHtml = barHtml(t('usage.aria.view'), 'group', GROUPS.map(g => [g, t(`usage.view.${g}`)]), ui.group);
  const scopeHtml = d.can_system ? barHtml(t('usage.aria.scope'), 'scope', ['me', 'system'].map(x => [x, t(`usage.scope.${x}`)]), ui.scope) : '';
  const metricHtml = hasTokens(tot) ? barHtml(t('usage.aria.metric'), 'metric', ['tokens', 'answers'].map(m => [m, t(`usage.metric.${m}`)]), metric) : '';
  const bodyHtml = d.group === 'day' ? chartHtml(d, metric) : listHtml(d, metric);
  const partialText = coverage(tot) < 1 ? t('usage.partial', { measured: n(tot.measured || 0), total: n((tot.measured || 0) + (tot.unmeasured || 0)) }) : '';
  const tilesHtml = tile(n(tot.messages || 0), t('usage.kpi.answers')) + tile(tokensTile, t('usage.kpi.tokens')) + tile(cost || '0', t('usage.kpi.paid'));
  el.innerHTML = `
    <div class="settings-section usg">
      <div class="settings-title">${escHtml(t('usage.title'))}</div>
      <p class="usg-sum">${escHtml(t(s.key, { ...s.params, answers: n(s.params.answers || 0), tokens: compact(s.params.tokens || 0, lang()) }))}</p>
      <div class="kpi-strip">${tilesHtml}</div>
      ${periodHtml}
      ${viewHtml}
      ${scopeHtml}
      ${metricHtml}
      ${bodyHtml}
      ${partialText ? `<p class="settings-note">${escHtml(partialText)}</p>` : ''}
      <p class="settings-note">${escHtml(d.scope === 'system' ? t('usage.note.system') : t('usage.note.me'))}</p>
    </div>`;
  el.onclick = e => {
    const b = e.target.closest('[data-usg]');
    if (!b) return;
    const v = b.dataset.v;
    if (b.dataset.usg === 'days') ui.days = Number(v);
    if (b.dataset.usg === 'group') ui.group = v;
    if (b.dataset.usg === 'scope') ui.scope = v;
    if (b.dataset.usg === 'metric') ui.metric = v;
    save();
    renderUsage(el);
  };
}

function chartHtml(d, metric) {
  const rows = fillDays(d.rows, d.days, d.generated_at, d.tz_offset_s || 0);
  const W = 600, H = 140;
  const bs = bars(rows, metric, W, H);
  const label = t('usage.chart.label', { what: t(`usage.metric.${metric}`), days: d.days });
  const rectsHtml = bs.map(b => b.h
    ? `<rect class="usg-rect${b.peak ? ' peak' : ''}" x="${Number(b.x)}" y="${Number(b.y)}" width="${Number(b.w)}" height="${Number(b.h)}" rx="3"><title>${escHtml(`${b.key}: ${n(b.value)}`)}</title></rect>` : '').join('');
  const peak = bs.find(b => b.peak);
  const first = rows[0] && rows[0].key, last = rows[rows.length - 1] && rows[rows.length - 1].key;
  const tableHtml = rows.slice().reverse().map(r => `<tr><td>${escHtml(r.key)}</td><td>${escHtml(n(r.messages || 0))}</td>
      <td>${escHtml(r.measured || r.paid_in || r.paid_out ? n(tokensOf(r)) : '–')}</td><td>${escHtml(costText(r.paid_cost, lang()) || '–')}</td></tr>`).join('');
  return `<figure class="usg-fig">
    <svg class="usg-chart" viewBox="0 0 ${Number(W)} ${Number(H)}" role="img" aria-label="${escHtml(label)}" preserveAspectRatio="none">${rectsHtml}</svg>
    <figcaption class="usg-cap"><span>${escHtml(first || '')}</span>${peak ? `<span class="usg-peak">${escHtml(t('usage.chart.peak', { day: peak.key, value: compact(peak.value, lang()) }))}</span>` : ''}<span>${escHtml(last || '')}</span></figcaption>
  </figure>
  <details class="usg-table"><summary>${escHtml(t('usage.table.show'))}</summary>
    <table><thead><tr><th>${escHtml(t('usage.col.day'))}</th><th>${escHtml(t('usage.kpi.answers'))}</th><th>${escHtml(t('usage.kpi.tokens'))}</th><th>${escHtml(t('usage.kpi.paid'))}</th></tr></thead><tbody>${tableHtml}</tbody></table>
  </details>`;
}

function listHtml(d, metric) {
  const rows = listRows(d.rows, metric);
  if (!rows.length) return `<p class="settings-note">${escHtml(t('usage.empty'))}</p>`;
  const nameOf = r => (d.group === 'agent' ? agentName(r, t) : (r.key === 'default' ? t('usage.model.default') : r.label));
  return `<ul class="usg-list">${rows.map(r => {
    const meta = [
      `${n(r.messages || 0)} ${t('usage.kpi.answers').toLowerCase()}`,
      r.measured || r.paid_in || r.paid_out ? `${compact(tokensOf(r), lang())} ${t('usage.kpi.tokens').toLowerCase()}` : t('usage.not_measured'),
      costText(r.paid_cost, lang()),
      d.group === 'agent' && r.month_tokens ? t('usage.agent.month', { tokens: compact(r.month_tokens, lang()) }) : '',
    ].filter(Boolean).join(' · ');
    return `<li class="usg-item"><div class="usg-name">${escHtml(nameOf(r))}</div>
      <div class="usg-track" aria-hidden="true"><span style="width:${Number(r.pct)}%"></span></div>
      <div class="usg-meta">${escHtml(meta)}</div></li>`;
  }).join('')}</ul>`;
}

