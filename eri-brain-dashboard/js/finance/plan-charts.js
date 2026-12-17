// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (web), the charts of the plan layer (SPEC 943.14): budget-vs-actual bars with a pace marker, the calendar heatmap of
 * daily spend, the month waterfall (also used for the affordability steps) and the price-change timeline.
 *
 * Same rules as `charts.js`: a pure module, SVG or HTML strings, no DOM, no library. Every function takes numbers the SERVER computed and
 * formats them through a caller-supplied `fmt` (no locale here); the caller writes the same numbers in a table under the chart.
 * Direction is never colour alone: every delta is written with a sign and an arrow by the caller, and the shapes carry texture
 * (an overspent bar is hatched, an empty day is outlined) so they read without colour.
 */
import { escHtml } from './esc.js';

const isNum = v => typeof v === 'number' && Number.isFinite(v);
const r1 = v => Math.round(v * 10) / 10;

/** The share of the month that has elapsed, from the server's own date (`asOf`): past month = 1, future month = 0. */
export function elapsedShare(month, asOf) {
  const m = /^(\d{4})-(\d{2})$/.exec(String(month || ''));
  const a = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(asOf || ''));
  if (!m || !a) return null;
  const cur = `${a[1]}-${a[2]}`;
  if (month < cur) return 1;
  if (month > cur) return 0;
  const days = new Date(Date.UTC(Number(m[1]), Number(m[2]), 0)).getUTCDate();
  return Math.min(1, Math.max(0, Number(a[3]) / days));
}

/**
 * One envelope as a horizontal bar. `e`: {target, carried_in, spent}. The track is `carried_in + target` (the carried part lighter), the
 * bar is `spent`, the tick marks the end of the limit, the vertical marker is `elapsed` of the capacity (so «ahead of pace» is the bar
 * passing the marker). An overspent bar runs past the tick, hatched. Returns '' when there is nothing to draw (no limit and nothing spent).
 */
export function paceBar(e, elapsed, { width = 320, label = '', gid = 'pb' } = {}) {
  const target = isNum(e.target) ? Math.max(0, e.target) : 0;
  const carried = isNum(e.carried_in) ? e.carried_in : 0;
  const spent = isNum(e.spent) ? Math.max(0, e.spent) : 0;
  const cap = Math.max(0, target + carried);
  const top = Math.max(cap, spent);
  if (!top) return '';
  const h = 16, pad = 2;
  const x = v => r1(pad + (width - 2 * pad) * v / (top * 1.04));
  const over = spent > cap;
  const carriedW = carried > 0 ? x(Math.min(carried, cap)) - pad : 0;
  let s = `<svg class="fx-chart fx-pace" viewBox="0 0 ${Number(width)} ${Number(h + 8)}" width="100%" role="img" aria-label="${escHtml(label)}">` +
    `<defs><pattern id="${escHtml(gid)}" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="3" height="6" fill="var(--rose)"/></pattern></defs>` +
    `<rect x="${Number(pad)}" y="4" width="${Number(r1(x(cap) - pad))}" height="${Number(h)}" rx="4" class="fx-track"/>`;
  if (carriedW > 0) s += `<rect x="${Number(pad)}" y="4" width="${Number(r1(carriedW))}" height="${Number(h)}" rx="4" class="fx-carried"/>`;
  if (spent > 0) {
    const w = Math.max(2, x(Math.min(spent, cap)) - pad);
    s += `<rect x="${Number(pad)}" y="7" width="${Number(r1(w))}" height="${Number(h - 6)}" rx="3" fill="${over ? 'var(--rose)' : 'var(--amber)'}"/>`;
    if (over) s += `<rect x="${Number(r1(x(cap)))}" y="7" width="${Number(r1(x(spent) - x(cap)))}" height="${Number(h - 6)}" rx="3" fill="url(#${escHtml(gid)})" stroke="var(--rose)" stroke-width="1"/>`;
  }
  s += `<line x1="${Number(x(cap))}" x2="${Number(x(cap))}" y1="1" y2="${Number(h + 7)}" class="fx-tick"/>`;
  if (isNum(elapsed) && cap > 0) s += `<line x1="${Number(x(cap * elapsed))}" x2="${Number(x(cap * elapsed))}" y1="0" y2="${Number(h + 8)}" class="fx-marker"/>`;
  return s + '</svg>';
}

/** Five levels of intensity for a day's spend against the month's maximum (0 = nothing spent; levels 1..4 by quartile of the max). */
export function heatLevel(spent, max) {
  if (!isNum(spent) || !isNum(max) || spent <= 0 || max <= 0) return 0;
  return Math.min(4, Math.max(1, Math.ceil(4 * spent / max)));
}

/**
 * The calendar heatmap as a grid of buttons (HTML, so each day is focusable and says its own value). `days`: the server's list
 * {day, spent, count, weekday}; `first_column` = the weekday column of day 1; `weekdays`: seven localised short names in column order.
 * `cell(day)` returns {text, aria} for a day (the caller formats money). Tap = `data-fx-day`.
 */
export function heatmap(d, { weekdays = [], cell, selected = '' } = {}) {
  const days = (d && d.days) || [];
  if (!days.length) return '';
  const head = weekdays.slice(0, 7).map(w => `<span class="fx-hm-wd" aria-hidden="true">${escHtml(w)}</span>`).join('');
  const lead = Array.from({ length: Number(d.first_column) || 0 }, () => '<span class="fx-hm-gap" aria-hidden="true"></span>').join('');
  const cells = days.map(x => {
    const lv = heatLevel(x.spent, d.max);
    const c = cell(x, lv);
    return `<button type="button" class="fx-hm-d fx-hm-${Number(lv)}" data-fx-day="${escHtml(x.day)}" aria-pressed="${selected === x.day}" aria-label="${escHtml(c.aria)}">` +
      `<span class="fx-hm-n">${Number(Number(x.day.slice(8, 10)))}</span><span class="fx-hm-v">${escHtml(c.text)}</span></button>`;
  }).join('');
  return `<div class="fx-hm" role="group">${String(head)}${String(lead)}${String(cells)}</div>`;
}

/** The legend of the heatmap: five swatches, each with its range written (never colour alone). `ranges`: five strings. */
export function heatLegend(ranges) {
  return `<ul class="fx-hm-legend">` + ranges.map((r, i) => `<li><i class="fx-hm-sw fx-hm-${Number(i)}"></i><span>${escHtml(r)}</span></li>`).join('') + '</ul>';
}

/**
 * A running-total step chart (the month waterfall and the affordability steps). `steps`: [{id, label, value, kind}] where kind is
 * `total` (a bar from 0 to value: the start, an intermediate sum or the end) or `delta` (floats from the running level by `value`, which is
 * negative for a cost). `line`: {value, label} draws a dashed horizontal line (the buffer). `valueText(step)` is the label under each bar
 * (it carries the arrow and the sign). Returns '' for no steps.
 */
export function stepChart(steps, { width = 420, height = 190, label = '', line = null, valueText = s => String(s.value), nameOf = s => s.label } = {}) {
  const st = (steps || []).filter(s => s && isNum(s.value));
  if (!st.length) return '';
  let run = 0;
  const rects = st.map(s => {
    if (s.kind === 'total') { const r = { lo: Math.min(0, s.value), hi: Math.max(0, s.value), end: s.value, s }; run = s.value; return r; }
    const a = run, b = run + s.value; run = b;
    return { lo: Math.min(a, b), hi: Math.max(a, b), end: b, s };
  });
  const levels = rects.flatMap(r => [r.lo, r.hi]).concat(line && isNum(line.value) ? [line.value] : [], [0]);
  const mx = Math.max(...levels), mn = Math.min(...levels), span = (mx - mn) || 1;
  const top = 8, bottom = 58, plot = height - top - bottom;
  const y = v => r1(top + plot * (mx - v) / span);
  const slot = width / st.length, bw = Math.min(40, slot * 0.62);
  let out = `<line x1="0" x2="${Number(width)}" y1="${Number(y(0))}" y2="${Number(y(0))}" class="fx-grid"/>`;
  rects.forEach((r, i) => {
    const cx = slot * i + slot / 2;
    const up = r.s.kind === 'total' ? r.s.value >= 0 : r.s.value >= 0;
    const fill = r.s.kind === 'total' ? (r.s.value >= 0 ? 'var(--aqua)' : 'var(--rose)') : (up ? 'var(--aqua)' : 'var(--amber)');
    const hgt = Math.max(2, y(r.lo) - y(r.hi));
    out += `<rect x="${Number(r1(cx - bw / 2))}" y="${Number(y(r.hi))}" width="${Number(r1(bw))}" height="${Number(r1(hgt))}" rx="3" fill="${String(fill)}"${r.s.kind === 'total' ? '' : ' fill-opacity=".85"'}/>`;
    if (i < rects.length - 1) out += `<line x1="${Number(r1(cx + bw / 2))}" x2="${Number(r1(slot * (i + 1) + slot / 2 - bw / 2))}" y1="${Number(y(r.end))}" y2="${Number(y(r.end))}" class="fx-grid"/>`;
    const name = String(nameOf(r.s)), val = String(valueText(r.s));
    out += `<text x="${Number(r1(cx))}" y="${Number(height - 40)}" text-anchor="middle" class="fx-axis">${escHtml(name.length > 11 ? name.slice(0, 10) + '…' : name)}</text>` +
      `<text x="${Number(r1(cx))}" y="${Number(height - 26)}" text-anchor="middle" class="fx-slab">${escHtml(val)}</text>`;
  });
  if (line && isNum(line.value)) {
    out += `<line x1="0" x2="${Number(width)}" y1="${Number(y(line.value))}" y2="${Number(y(line.value))}" class="fx-buffer"/>` +
      `<text x="${Number(width - 2)}" y="${Number(y(line.value) - 3)}" text-anchor="end" class="fx-axis">${escHtml(line.label || '')}</text>`;
  }
  return `<svg class="fx-chart fx-steps" viewBox="0 0 ${Number(width)} ${Number(height)}" width="100%" role="img" aria-label="${escHtml(label)}">${String(out)}</svg>`;
}

/**
 * Price-change markers on a small timeline: `history` [[date, amount], …] oldest first. A dot per charge; where the amount differs from the
 * previous one the dot is larger and the caller's `mark(i, from, to)` text (arrow, sign) is written above it. `label` = aria-label.
 */
export function priceTimeline(history, { width = 220, height = 44, label = '', mark = () => '' } = {}) {
  const pts = (history || []).filter(p => Array.isArray(p) && isNum(p[1]));
  if (pts.length < 2) return '';
  const vals = pts.map(p => p[1]);
  const mn = Math.min(...vals), mx = Math.max(...vals), span = (mx - mn) || 1;
  const xy = pts.map((p, i) => [8 + (width - 16) * i / (pts.length - 1), height - 12 - (height - 28) * (p[1] - mn) / span]);
  const line = xy.map((p, i) => (i ? 'L' : 'M') + r1(p[0]) + ' ' + r1(p[1])).join('');
  let s = `<svg class="fx-chart fx-ptl" viewBox="0 0 ${Number(width)} ${Number(height)}" width="100%" role="img" aria-label="${escHtml(label)}">` +
    `<path d="${escHtml(line)}" fill="none" stroke="var(--t3)" stroke-width="1.5"/>`;
  xy.forEach((p, i) => {
    const changed = i > 0 && Math.abs(pts[i][1] - pts[i - 1][1]) > 0.005;
    s += `<circle cx="${Number(r1(p[0]))}" cy="${Number(r1(p[1]))}" r="${changed ? 4.5 : 2.5}" fill="${changed ? 'var(--amber)' : 'var(--t3)'}"/>`;
    if (changed) s += `<text x="${Number(r1(Math.min(width - 4, Math.max(4, p[0]))))}" y="9" text-anchor="middle" class="fx-axis">${escHtml(mark(i, pts[i - 1][1], pts[i][1]))}</text>`;
  });
  return s + '</svg>';
}

/**
 * The rollover / sinking-fund picture of one limit: a stacked bar of what is available (`carried_in` then this month's `target`) and, under it,
 * the `spent` bar on the same scale. A NEGATIVE carried-in (last month's overspend) is drawn hatched over the start of the target: it is
 * already used. The tick marks the end of what is available. Returns '' when there is nothing to draw.
 */
export function stackBar(e, { width = 320, label = '', gid = 'sb' } = {}) {
  const target = isNum(e.target) ? Math.max(0, e.target) : 0;
  const carried = isNum(e.carried_in) ? e.carried_in : 0;
  const spent = isNum(e.spent) ? Math.max(0, e.spent) : 0;
  const cap = Math.max(0, target + carried);
  const total = Math.max(target + Math.max(0, carried), spent);
  if (!total) return '';
  const pad = 2, x = v => r1(pad + (width - 2 * pad) * v / (total * 1.04));
  const pos = Math.max(0, carried);
  let s = `<svg class="fx-chart fx-stack" viewBox="0 0 ${Number(width)} 40" width="100%" role="img" aria-label="${escHtml(label)}">` +
    `<defs><pattern id="${escHtml(gid)}" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="3" height="6" fill="var(--rose)"/></pattern></defs>`;
  if (pos > 0) s += `<rect x="${Number(pad)}" y="3" width="${Number(r1(x(pos) - pad))}" height="14" rx="3" class="fx-carried"/>`;
  s += `<rect x="${Number(x(pos))}" y="3" width="${Number(r1(Math.max(0, x(pos + target) - x(pos))))}" height="14" rx="3" class="fx-track"/>`;
  if (carried < 0 && target > 0) s += `<rect x="${Number(x(0))}" y="3" width="${Number(r1(Math.max(0, x(Math.min(-carried, target)) - x(0))))}" height="14" rx="3" fill="url(#${escHtml(gid)})" stroke="var(--rose)" stroke-width="1"/>`;
  if (spent > 0) s += `<rect x="${Number(pad)}" y="22" width="${Number(r1(Math.max(2, x(spent) - pad)))}" height="12" rx="3" fill="${String(spent > cap ? 'var(--rose)' : 'var(--amber)')}"/>`;
  s += `<line x1="${Number(x(pos + target + (carried < 0 ? carried : 0)))}" x2="${Number(x(pos + target + (carried < 0 ? carried : 0)))}" y1="0" y2="38" class="fx-tick"/>`;
  return s + '</svg>';
}
