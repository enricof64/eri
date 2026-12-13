// SPDX-License-Identifier: AGPL-3.0-only
/**
 * ERI Finance (web), charts as SVG strings. A pure module with no DOM and no imports: the node tests read the markup.
 *
 * Why strings and not D3 calls: the line, the donut and the bars are twenty lines of geometry each, the output is
 * tested without a browser, and the page needs no library for them. D3 (vendored, `vendor/d3/`) is reserved for what
 * is really a layout algorithm: the Sankey of the Budget screen (the next step, with `d3-sankey`).
 *
 * Every chart carries `role="img"` and an `aria-label`, and `dataTable()` renders the same numbers as a table that a
 * screen reader (or a person who prefers numbers) can read: a picture is never the only carrier of the data.
 * Colours are CSS variables of the dashboard (`--amber`, `--aqua`, …): both themes with no second palette.
 * Amounts are formatted by the CALLER (`fmt`), so this module knows no locale and no currency.
 */

import { escHtml } from './esc.js';

export const PALETTE = ['var(--amber)', 'var(--lilac)', 'var(--aqua)', 'var(--rose)', '#E0C48A', '#8AB4F8', 'var(--t3)'];

const r1 = v => Math.round(v * 10) / 10;
const isNum = v => typeof v === 'number' && Number.isFinite(v);

export function colorAt(i) { return PALETTE[((i % PALETTE.length) + PALETTE.length) % PALETTE.length]; }

/**
 * Area + line of a value over time. `points`: [{date, value}] (at least two, else an empty string: no chart is
 * better than a dot). `fmt(value)` writes the two axis labels (maximum, minimum). `label` is the aria-label.
 */
export function lineArea(points, { width = 400, height = 150, fmt = v => String(v), label = '', gid = 'fxg' } = {}) {
  const pts = (points || []).filter(p => isNum(p.value));
  if (pts.length < 2) return '';
  const pad = 6, top = 16, bottom = 8;
  const vals = pts.map(p => p.value);
  const mn = Math.min(...vals), mx = Math.max(...vals), span = (mx - mn) || 1;
  const xy = pts.map((p, i) => [pad + (width - 2 * pad) * i / (pts.length - 1), height - bottom - (height - top - bottom - 8) * (p.value - mn) / span]);
  const line = xy.map((p, i) => (i ? 'L' : 'M') + r1(p[0]) + ' ' + r1(p[1])).join('');
  const area = line + 'L' + r1(xy[xy.length - 1][0]) + ' ' + (height - bottom) + 'L' + r1(xy[0][0]) + ' ' + (height - bottom) + 'Z';
  const last = xy[xy.length - 1];
  const gridHtml = [0.25, 0.5, 0.75].map(f => {
    const y = r1(top + (height - top - bottom - 8) * f);
    return `<line x1="0" x2="${Number(width)}" y1="${Number(y)}" y2="${Number(y)}" class="fx-grid"/>`;
  }).join('');
  return `<svg class="fx-chart" viewBox="0 0 ${Number(width)} ${Number(height)}" width="100%" role="img" aria-label="${escHtml(label)}">` +
    `<defs><linearGradient id="${escHtml(gid)}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="var(--amber)" stop-opacity=".35"/><stop offset="1" stop-color="var(--amber)" stop-opacity="0"/></linearGradient></defs>` +
    gridHtml + `<path d="${escHtml(area)}" fill="url(#${escHtml(gid)})"/><path d="${escHtml(line)}" class="fx-line" fill="none" stroke="var(--amber)" stroke-width="2" stroke-linejoin="round"/>` +
    `<circle cx="${Number(r1(last[0]))}" cy="${Number(r1(last[1]))}" r="4" fill="var(--amber)"/>` +
    `<text x="${Number(pad)}" y="12" class="fx-axis">${escHtml(fmt(mx))}</text><text x="${Number(pad)}" y="${Number(height - 1)}" class="fx-axis">${escHtml(fmt(mn))}</text></svg>`;
}

/** A small trend line with no axes (a row of movers, a category's six months). `up` colours it; the sign is written next to it. */
export function sparkline(values, { up = true, width = 90, height = 30 } = {}) {
  const v = (values || []).filter(isNum);
  if (v.length < 2) return '';
  const mn = Math.min(...v), mx = Math.max(...v), span = (mx - mn) || 1;
  const d = v.map((x, i) => (i ? 'L' : 'M') + r1(width * i / (v.length - 1)) + ' ' + r1(height - 3 - (height - 6) * (x - mn) / span)).join('');
  return `<svg class="fx-spark" viewBox="0 0 ${Number(width)} ${Number(height)}" width="${Number(width)}" height="${Number(height)}" aria-hidden="true"><path d="${escHtml(d)}" fill="none" stroke="${up ? 'var(--aqua)' : 'var(--rose)'}" stroke-width="1.8" stroke-linejoin="round"/></svg>`;
}

/**
 * A donut. `slices`: [{label, value, color?}] (non-positive values are dropped). `center`: [caption, value] written inside.
 * The legend is the caller's (a list of buttons or rows), because it carries the amounts and the interaction.
 */
export function donut(slices, { size = 140, center = ['', ''], label = '', selected = '' } = {}) {
  const items = (slices || []).filter(s => isNum(s.value) && s.value > 0);
  const total = items.reduce((a, s) => a + s.value, 0);
  if (!total) return '';
  const r = 54, c = 2 * Math.PI * r;
  let off = 0;
  const arcsHtml = items.map((s, i) => {
    const len = c * s.value / total;
    const color = s.color || colorAt(i);
    const on = selected && selected === s.label;
    const opacity = selected && !on ? 0.35 : 1;
    const seg = `<circle r="${Number(r)}" cx="70" cy="70" fill="none" stroke="${escHtml(color)}" stroke-width="${on ? 24 : 18}" stroke-dasharray="${Number(len.toFixed(2))} ${Number((c - len).toFixed(2))}" stroke-dashoffset="${Number((-off).toFixed(2))}" transform="rotate(-90 70 70)" opacity="${Number(opacity)}"/>`;
    off += len;
    return seg;
  }).join('');
  return `<svg class="fx-donut" viewBox="0 0 140 140" width="${Number(size)}" height="${Number(size)}" role="img" aria-label="${escHtml(label)}"><g>${arcsHtml}</g>` +
    `<text x="70" y="68" text-anchor="middle" class="fx-axis">${escHtml(center[0])}</text>` +
    `<text x="70" y="84" text-anchor="middle" class="fx-center">${escHtml(center[1])}</text></svg>`;
}

/**
 * Grouped bars per month: income (aqua) next to expenses (amber). `months`: [{label, income, expenses}].
 * `fmt` writes the maximum on the axis. Month labels are the caller's (already localised).
 */
export function bars(months, { width = 400, height = 170, fmt = v => String(v), label = '' } = {}) {
  const m = (months || []).filter(x => x && isNum(x.income) && isNum(x.expenses));
  if (!m.length) return '';
  const mx = Math.max(...m.map(x => Math.max(x.income, x.expenses)), 1);
  const bw = Math.min(18, (width / m.length) / 2.6), slot = width / m.length, plot = height - 46;
  let svgHtml = [0.5, 1].map(f => `<line x1="0" x2="${Number(width)}" y1="${Number(r1(height - 26 - plot * f))}" y2="${Number(r1(height - 26 - plot * f))}" class="fx-grid"/>`).join('');
  m.forEach((x, i) => {
    const cx = slot * i + slot / 2;
    const hi = plot * x.income / mx, ho = plot * x.expenses / mx;
    svgHtml += `<rect x="${Number(r1(cx - bw - 1))}" y="${Number(r1(height - 26 - hi))}" width="${Number(r1(bw))}" height="${Number(r1(hi))}" rx="4" fill="var(--aqua)"/>` +
      `<rect x="${Number(r1(cx + 1))}" y="${Number(r1(height - 26 - ho))}" width="${Number(r1(bw))}" height="${Number(r1(ho))}" rx="4" fill="var(--amber)"/>` +
      `<text x="${Number(r1(cx))}" y="${Number(height - 10)}" text-anchor="middle" class="fx-axis">${escHtml(x.label)}</text>`;
  });
  return `<svg class="fx-chart" viewBox="0 0 ${Number(width)} ${Number(height)}" width="100%" role="img" aria-label="${escHtml(label)}">` +
    `<text x="0" y="10" class="fx-axis">${escHtml(fmt(mx))}</text>${svgHtml}</svg>`;
}

/**
 * The same numbers as a table, for assistive technology and for whoever wants the digits. Visually hidden by
 * default (`.fx-sr`), shown on request by the screens that have a «table» toggle.
 * `columns`: [string]; `rows`: [[cell, …]] (cells are escaped here).
 */
export function dataTable({ caption = '', columns = [], rows = [] } = {}) {
  const headHtml = columns.map(c => `<th scope="col">${escHtml(c)}</th>`).join('');
  const bodyHtml = rows.map(r => `<tr>${r.map((c, i) => (i === 0 ? `<th scope="row">${escHtml(c)}</th>` : `<td>${escHtml(c)}</td>`)).join('')}</tr>`).join('');
  return `<table class="fx-sr">${caption ? `<caption>${escHtml(caption)}</caption>` : ''}<thead><tr>${headHtml}</tr></thead><tbody>${bodyHtml}</tbody></table>`;
}
