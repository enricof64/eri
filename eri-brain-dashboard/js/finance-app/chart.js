// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), the chart module: line+area with a crosshair, donut, grouped bars, sparkline, and the
 * table fallback every chart carries. Pure functions from data to SVG strings (no DOM, no imports but the escaper), so
 * the node tests read the markup; the pointer/keyboard layer is `interact.js`.
 *
 * One chart language (design notes 22/12): area with a 28% to 0 gradient under the line, barely visible grid, the
 * end point highlighted, bars with a 4px rounded top, a legend whenever there is more than one series.
 *
 * Colour is NEVER in the markup as a literal: every series is a class (`fa-line`, `fa-s1`..`fa-s5`, `fa-up`/`fa-dn`)
 * backed by the tokens of finance-app.css, so light, dark and high contrast are CSS only.
 * Accessibility: each chart is `role="img"` with a text label and is followed by a data table (`tableHtml`, in a
 * `<details>`), so the numbers are reachable by keyboard and by screen reader; motion is none.
 * Privacy: amounts are formatted by the CALLER (`fmtY`, `tip`): with hide-amounts on the caller passes empty labels
 * and amount-free tooltips, and nothing here ever formats a number itself.
 */
import { escHtml } from '../finance/esc.js';

const isNum = v => typeof v === 'number' && Number.isFinite(v);
export const r1 = v => Math.round(v * 10) / 10;

/** Up to `count`+1 round tick values covering [min, max] (1, 2, 5 times a power of ten). */
export function niceTicks(min, max, count = 4) {
  if (!isNum(min) || !isNum(max)) return [];
  if (min === max) { const d = Math.abs(min) || 1; min -= d * 0.05; max += d * 0.05; }
  const raw = (max - min) / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= raw) || mag * 10;
  const out = [];
  for (let v = Math.ceil(min / step) * step; v <= max + step * 1e-9; v += step) out.push(Math.round(v / step) * step);
  return out;
}

/** A linear scale from a domain to a range. A flat domain maps to the middle of the range. */
export function scale(d0, d1, r0, r1_) {
  const span = d1 - d0;
  return v => (span === 0 ? (r0 + r1_) / 2 : r0 + ((v - d0) / span) * (r1_ - r0));
}

/** The index of the point nearest to x (xs ascending). -1 for no points. */
export function nearest(xs, x) {
  if (!xs.length) return -1;
  let lo = 0, hi = xs.length - 1;
  while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (xs[mid] <= x) lo = mid; else hi = mid; }
  return Math.abs(xs[lo] - x) <= Math.abs(xs[hi] - x) ? lo : hi;
}

/**
 * Area + line of a value over time. `points`: [{date, value}] (at least two, otherwise '' - no chart beats a dot).
 * Options: width, height, `label` (aria), `gid` (unique gradient id), `fmtY(v)` (axis label; '' hides it), `fmtX(date)`.
 * Returns `{ html, geom }`; `geom` = `{ xs, ys, width, height, padL, padR, top, bottom }` for the crosshair.
 */
export function lineArea(points, { width = 640, height = 240, label = '', gid = 'fa-g', fmtY = () => '', fmtX = d => d, ticks = 4 } = {}) {
  const pts = (points || []).filter(p => p && isNum(p.value));
  if (pts.length < 2) return { html: '', geom: null };
  const hideY = fmtY(pts[0].value) === '';
  const padL = hideY ? 8 : 52, padR = 12, top = 12, bottom = 26;
  const vals = pts.map(p => p.value);
  let mn = Math.min(...vals), mx = Math.max(...vals);
  const pad = (mx - mn || Math.abs(mx) || 1) * 0.08;
  mn -= pad; mx += pad;
  const tk = niceTicks(mn, mx, ticks);
  if (tk.length) { mn = Math.min(mn, tk[0]); mx = Math.max(mx, tk[tk.length - 1]); }
  const sx = scale(0, pts.length - 1, padL, width - padR);
  const sy = scale(mn, mx, height - bottom, top);
  const xs = pts.map((_, i) => r1(sx(i)));
  const ys = pts.map(p => r1(sy(p.value)));
  const line = xs.map((x, i) => (i ? 'L' : 'M') + x + ' ' + ys[i]).join('');
  const area = line + 'L' + xs[xs.length - 1] + ' ' + (height - bottom) + 'L' + xs[0] + ' ' + (height - bottom) + 'Z';
  const gridHtml = tk.map(v => {
    const y = r1(sy(v));
    return `<line class="fa-grid" x1="${Number(padL)}" x2="${Number(width - padR)}" y1="${Number(y)}" y2="${Number(y)}"/>` +
      (hideY ? '' : `<text class="fa-axis" x="${Number(padL - 8)}" y="${Number(y + 4)}" text-anchor="end">${escHtml(fmtY(v))}</text>`);
  }).join('');
  const xi = [0, Math.round((pts.length - 1) / 2), pts.length - 1];
  const axisX = xi.map((i, k) => `<text class="fa-axis" x="${Number(xs[i])}" y="${Number(height - 6)}" text-anchor="${k === 0 ? 'start' : k === 2 ? 'end' : 'middle'}">${escHtml(fmtX(pts[i].date))}</text>`).join('');
  const html = `<svg class="fa-svg" viewBox="0 0 ${Number(width)} ${Number(height)}" width="${Number(width)}" height="${Number(height)}" role="img" aria-label="${escHtml(label)}">` +
    `<defs><linearGradient id="${escHtml(gid)}" x1="0" y1="0" x2="0" y2="1"><stop class="fa-g0" offset="0"/><stop class="fa-g1" offset="1"/></linearGradient></defs>` +
    gridHtml + axisX +
    `<path d="${escHtml(area)}" fill="url(#${escHtml(gid)})"/><path class="fa-line" d="${escHtml(line)}" fill="none"/>` +
    `<line class="fa-cross" x1="0" x2="0" y1="${Number(top)}" y2="${Number(height - bottom)}" hidden/>` +
    `<circle class="fa-dot fa-dot-end" cx="${Number(xs[xs.length - 1])}" cy="${Number(ys[ys.length - 1])}" r="4.5"/>` +
    `<circle class="fa-dot fa-dot-hover" cx="0" cy="0" r="5" hidden/></svg>`;
  return { html, geom: { xs, ys, width, height, padL, padR, top, bottom } };
}

/** A small trend line with no axes. `dir`: 'up' | 'dn' | '' picks the class; the sign is always written next to it by the caller. */
export function sparkline(values, { width = 96, height = 28, dir = '' } = {}) {
  const v = (values || []).filter(isNum);
  if (v.length < 2) return '';
  const sx = scale(0, v.length - 1, 2, width - 2);
  const sy = scale(Math.min(...v), Math.max(...v), height - 3, 3);
  const d = v.map((x, i) => (i ? 'L' : 'M') + r1(sx(i)) + ' ' + r1(sy(x))).join('');
  const cls = dir === 'up' ? 'fa-spark fa-spark-up' : dir === 'dn' ? 'fa-spark fa-spark-dn' : 'fa-spark';
  return `<svg class="${escHtml(cls)}" viewBox="0 0 ${Number(width)} ${Number(height)}" width="${Number(width)}" height="${Number(height)}" aria-hidden="true" focusable="false"><path d="${escHtml(d)}" fill="none"/></svg>`;
}

function arc(cx, cy, r0, r1_, a0, a1) {
  const p = (r, a) => [r1(cx + r * Math.cos(a)), r1(cy + r * Math.sin(a))];
  const large = a1 - a0 > Math.PI ? 1 : 0;
  const [x0, y0] = p(r1_, a0), [x1, y1] = p(r1_, a1), [x2, y2] = p(r0, a1), [x3, y3] = p(r0, a0);
  return `M${x0} ${y0}A${r1_} ${r1_} 0 ${large} 1 ${x1} ${y1}L${x2} ${y2}A${r0} ${r0} 0 ${large} 0 ${x3} ${y3}Z`;
}

/**
 * Donut of `slices` [{key, label, value}] (non-positive dropped). Slice i has class `fa-s{1..5}` (the fifth is the neutral
 * "other"); more than five are folded into "other" by the caller (`foldSlices`). `center` = [caption, value] in the hole.
 */
export function donut(slices, { size = 168, label = '', center = ['', ''] } = {}) {
  const items = (slices || []).filter(s => s && isNum(s.value) && s.value > 0);
  const total = items.reduce((a, s) => a + s.value, 0);
  if (!total) return '';
  const cx = 100, cy = 100, R = 92, r = 60;
  let a = -Math.PI / 2;
  const gap = items.length > 1 ? 0.018 : 0;
  const pathsHtml = items.map((s, i) => {
    const span = (s.value / total) * Math.PI * 2;
    let d;
    if (items.length === 1) d = arc(cx, cy, r, R, a, a + Math.PI) + arc(cx, cy, r, R, a + Math.PI, a + Math.PI * 2 - 0.0001);
    else d = arc(cx, cy, r, R, a + gap / 2, a + span - gap / 2);
    a += span;
    return `<path class="fa-slice fa-s${Number((i % 5) + 1)}" data-key="${escHtml(s.key)}" d="${escHtml(d)}"/>`;
  }).join('');
  return `<svg class="fa-svg fa-donut" viewBox="0 0 200 200" width="${Number(size)}" height="${Number(size)}" role="img" aria-label="${escHtml(label)}">${pathsHtml}` +
    `<text class="fa-axis" x="100" y="94" text-anchor="middle">${escHtml(center[0])}</text><text class="fa-center" x="100" y="116" text-anchor="middle">${escHtml(center[1])}</text></svg>`;
}

/** Keeps the `keep` largest slices and folds the rest into one `other` slice (never loses value). */
export function foldSlices(slices, keep, otherLabel) {
  const s = (slices || []).filter(x => isNum(x.value) && x.value > 0).sort((p, q) => q.value - p.value);
  if (s.length <= keep) return s;
  const head = s.slice(0, keep - 1);
  const rest = s.slice(keep - 1);
  return [...head, { key: 'other', label: otherLabel, value: rest.reduce((a, x) => a + x.value, 0), ratio: rest.reduce((a, x) => a + (x.ratio || 0), 0) }];
}

function topRounded(x, y, w, h, rad) {
  const rr = Math.max(0, Math.min(rad, w / 2, h));
  if (h <= 0) return '';
  return `M${r1(x)} ${r1(y + h)}V${r1(y + rr)}Q${r1(x)} ${r1(y)} ${r1(x + rr)} ${r1(y)}H${r1(x + w - rr)}Q${r1(x + w)} ${r1(y)} ${r1(x + w)} ${r1(y + rr)}V${r1(y + h)}Z`;
}

/**
 * Grouped bars. `groups`: [{label, values: [v1, v2…]}], one value per series; `series`: [{key, label}] (classes `fa-b1`, `fa-b2`).
 * Zero and missing values draw nothing (never a fake bar). `fmtY(v)` writes the axis ('' hides it).
 */
export function bars(groups, { width = 520, height = 220, label = '', fmtY = () => '', ticks = 3 } = {}) {
  const gs = (groups || []).filter(g => g && Array.isArray(g.values));
  const mx = Math.max(0, ...gs.flatMap(g => g.values.filter(isNum)));
  if (!gs.length || !(mx > 0)) return '';
  const hideY = fmtY(mx) === '';
  const padL = hideY ? 8 : 52, padR = 8, top = 10, bottom = 26;
  const tk = niceTicks(0, mx, ticks);
  const maxY = Math.max(mx, tk[tk.length - 1] || mx);
  const sy = scale(0, maxY, height - bottom, top);
  const slot = (width - padL - padR) / gs.length;
  const k = gs[0].values.length;
  const bw = Math.min(22, (slot * 0.7) / k);
  const gridHtml = tk.map(v => `<line class="fa-grid" x1="${Number(padL)}" x2="${Number(width - padR)}" y1="${Number(r1(sy(v)))}" y2="${Number(r1(sy(v)))}"/>` +
    (hideY ? '' : `<text class="fa-axis" x="${Number(padL - 8)}" y="${Number(r1(sy(v)) + 4)}" text-anchor="end">${escHtml(fmtY(v))}</text>`)).join('');
  const barsHtml = gs.map((g, gi) => {
    const cx = padL + slot * gi + slot / 2;
    const rects = g.values.map((v, si) => {
      if (!isNum(v) || v <= 0) return '';
      const y = sy(v), x = cx - (bw * k) / 2 + bw * si + (si ? 1 : 0);
      return `<path class="fa-bar fa-b${Number(si + 1)}" d="${escHtml(topRounded(x, y, bw - 1, height - bottom - y, 4))}"/>`;
    }).join('');
    return rects + `<text class="fa-axis" x="${Number(r1(cx))}" y="${Number(height - 8)}" text-anchor="middle">${escHtml(g.label)}</text>`;
  }).join('');
  return `<svg class="fa-svg" viewBox="0 0 ${Number(width)} ${Number(height)}" width="${Number(width)}" height="${Number(height)}" role="img" aria-label="${escHtml(label)}">${gridHtml}${barsHtml}</svg>`;
}

/** The legend of a multi-series chart: swatch class + label. `cls` is `fa-b` (bars) or `fa-s` (slices). */
export function legendHtml(items, cls = 'fa-b') {
  return `<ul class="fa-legend">${items.map((it, i) => `<li><span class="fa-sw ${escHtml(cls)}${Number(i + 1)}" aria-hidden="true"></span>${escHtml(it.label)}</li>`).join('')}</ul>`;
}

/**
 * The same numbers as a table, in a `<details>`: reachable by keyboard and by screen reader, and by anyone who
 * prefers digits. `columns`: [string]; `rows`: [[cell...]] (all escaped here; amounts are already masked by the caller).
 */
export function tableHtml({ summary, caption, columns, rows }) {
  const headHtml = columns.map(c => `<th scope="col">${escHtml(c)}</th>`).join('');
  const bodyHtml = rows.map(r => `<tr>${r.map((c, i) => (i === 0 ? `<th scope="row">${escHtml(c)}</th>` : `<td class="fa-num">${escHtml(c)}</td>`)).join('')}</tr>`).join('');
  return `<details class="fa-tbl"><summary>${escHtml(summary)}</summary><div class="fa-scroll"><table><caption class="fa-sr">${escHtml(caption)}</caption><thead><tr>${headHtml}</tr></thead><tbody>${bodyHtml}</tbody></table></div></details>`;
}
