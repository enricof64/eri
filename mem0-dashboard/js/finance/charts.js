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

/* ── Sankey ───────────────────────────────────────────────────────────────────────────────────────
 * The contract's flow (income → hub → expenses / invested / savings / deficit) is a small layered graph, so the layout is a few dozen lines
 * here and not a library: columns by depth, nodes stacked in the order the server gave, every link as a filled ribbon whose width is its value.
 * Conservation is visible by construction: a node is as tall as the larger of what enters and what leaves it. */

const KIND_COLOR = { income: 'var(--aqua)', hub: 'var(--t3)', invested: 'var(--lilac)', savings: 'var(--aqua)', deficit: 'var(--rose)' };

/**
 * `nodes`: [{id, label, kind}], `links`: [{source, target, value}]. Returns `{nodes, links, depth}` with geometry:
 * node {id,label,kind,col,x,y,h,w,value}, link {source,target,value,w,d} (d = the ribbon's path).
 * Links with a non-positive value or an unknown end are dropped; nodes with no link are dropped (nothing to show).
 */
export function sankeyLayout(nodes, links, { width = 440, height = 250, nodeWidth = 8, pad = 10, left = 128, right = 116 } = {}) {
  const byId = new Map((nodes || []).map(n => [n.id, { ...n, in: 0, out: 0, col: 0 }]));
  const ls = (links || []).filter(l => isNum(l.value) && l.value > 0 && byId.has(l.source) && byId.has(l.target) && l.source !== l.target);
  ls.forEach(l => { byId.get(l.source).out += l.value; byId.get(l.target).in += l.value; });
  const used = [...byId.values()].filter(n => n.in > 0 || n.out > 0);
  if (!used.length) return { nodes: [], links: [], depth: 0 };
  // depth = the longest path from a source (a node nothing enters); bounded so a cycle in bad data cannot loop
  for (let pass = 0; pass < used.length; pass++) {
    let moved = false;
    for (const l of ls) { const a = byId.get(l.source), b = byId.get(l.target); if (b.col < a.col + 1) { b.col = a.col + 1; moved = true; } }
    if (!moved) break;
  }
  const depth = Math.max(...used.map(n => n.col));
  used.forEach(n => { n.value = Math.max(n.in, n.out); });
  const cols = Array.from({ length: depth + 1 }, (_, c) => used.filter(n => n.col === c));
  const usable = height - 2 * pad;
  const k = Math.min(...cols.map(c => (usable - pad * (c.length - 1)) / (c.reduce((s, n) => s + n.value, 0) || 1)));
  const plotW = width - left - right - nodeWidth;
  cols.forEach((c, ci) => {
    const total = c.reduce((s, n) => s + Math.max(n.value * k, 2), 0) + pad * (c.length - 1);
    let y = pad + Math.max(0, (usable - total) / 2);
    c.forEach(n => { n.h = Math.max(n.value * k, 2); n.w = nodeWidth; n.x = left + (depth ? plotW * ci / depth : 0); n.y = y; y += n.h + pad; n.oy = 0; n.iy = 0; });
  });
  const out = ls.map(l => ({ ...l, w: l.value * k })).sort((a, b) => byId.get(a.target).y - byId.get(b.target).y);
  const placed = out.map(l => {
    const a = byId.get(l.source), b = byId.get(l.target);
    const y0 = a.y + a.oy, y1 = b.y + b.iy; a.oy += l.w; b.iy += l.w;
    const x0 = a.x + a.w, x1 = b.x, mx = (x0 + x1) / 2;
    return { source: l.source, target: l.target, value: l.value, w: l.w,
      d: `M${r1(x0)} ${r1(y0)}C${r1(mx)} ${r1(y0)} ${r1(mx)} ${r1(y1)} ${r1(x1)} ${r1(y1)}L${r1(x1)} ${r1(y1 + l.w)}C${r1(mx)} ${r1(y1 + l.w)} ${r1(mx)} ${r1(y0 + l.w)} ${r1(x0)} ${r1(y0 + l.w)}Z` };
  });
  const bottom = Math.max(...used.map(n => n.y + n.h)) + pad;
  return { nodes: used.map(n => ({ id: n.id, label: n.label, kind: n.kind, col: n.col, x: n.x, y: n.y, h: n.h, w: n.w, value: n.value })), links: placed, depth, height: Math.max(bottom, 40) };
}

/**
 * The Sankey as an SVG: ribbons coloured by their target, nodes by kind, labels at the two outer columns (`labelOf(node)` writes them,
 * already localised and with the amount). The hub has no label of its own: the ribbons say what it is.
 */
export function sankey(nodes, links, { width = 440, height = 250, label = '', labelOf = n => n.label } = {}) {
  const g = sankeyLayout(nodes, links, { width, height });
  if (!g.nodes.length) return '';
  const colorOf = (n, i) => KIND_COLOR[n.kind] || colorAt(i);
  const idx = new Map(g.nodes.map((n, i) => [n.id, i]));
  const ribbonsHtml = g.links.map(l => `<path d="${escHtml(l.d)}" fill="${escHtml(colorOf(g.nodes[idx.get(l.target)], idx.get(l.target)))}" opacity=".35"/>`).join('');
  // labels of one column never overlap: each sits at its node's middle or one line below the previous label
  const labelY = new Map();
  for (const side of [0, g.depth]) {
    let prev = -99;
    g.nodes.filter(n => n.col === side).sort((p, q) => p.y - q.y).forEach(n => { const y = Math.max(n.y + n.h / 2 + 3, prev + 13); labelY.set(n.id, y); prev = y; });
  }
  const rectsHtml = g.nodes.map((n, i) => {
    const first = n.col === 0, last = n.col === g.depth && g.depth > 0;
    const ty = Number(r1(labelY.get(n.id) || 0));
    const textHtml = first ? `<text x="${Number(r1(n.x - 6))}" y="${Number(ty)}" text-anchor="end" class="fx-slab">${escHtml(labelOf(n))}</text>`
      : last ? `<text x="${Number(r1(n.x + n.w + 6))}" y="${Number(ty)}" class="fx-slab">${escHtml(labelOf(n))}</text>` : '';
    return `<rect x="${Number(r1(n.x))}" y="${Number(r1(n.y))}" width="${Number(n.w)}" height="${Number(r1(n.h))}" rx="3" fill="${escHtml(colorOf(n, i))}"/>${textHtml}`;
  }).join('');
  return `<svg class="fx-chart" viewBox="0 0 ${Number(width)} ${Number(r1(g.height))}" width="100%" role="img" aria-label="${escHtml(label)}">${ribbonsHtml}${rectsHtml}</svg>`;
}
