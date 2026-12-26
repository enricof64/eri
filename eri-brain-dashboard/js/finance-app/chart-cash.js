// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), the charts of «Budget e cassa»: the projected cash with its p10-p90 band and the lowest-day marker, and the year strip of
 * the big expenses. Pure functions from data to SVG strings (no DOM, no globals), in the chart language of `chart.js`; the pointer and keyboard layer is
 * `interact.js` (`attachCrosshair`), which needs the `.fa-cross`, `.fa-dot-hover` elements and the `geom` returned here.
 *
 * Accessible by construction: `role="img"` with a text label, a legend with a swatch AND a word for each mark, the lowest day is a ring with a text
 * label (never a colour alone), and the same numbers are always offered as a table (`tableHtml` of chart.js) by the caller.
 * Colour is classes only (`fa-band`, `fa-line`, `fa-low`, `fa-zero`); amounts are formatted by the CALLER (`fmtY`), empty when amounts are hidden.
 */
import { escHtml } from '../finance/esc.js';
import { niceTicks, scale, r1, bars } from './chart.js';

const isNum = v => typeof v === 'number' && Number.isFinite(v);

/**
 * The band chart. `points`: [{ date, low, mid, high }] in the unit the axis shows (euros), one per day, ascending (at least two, else '').
 * `lowest`: { date, label } marks that day. Options: width, height, label, fmtY(v) ('' hides the axis), fmtX(date), `labels` { lowest }.
 * Returns `{ html, geom }` with `geom` = { xs, ys (the median), width, height, padL, padR, top, bottom, lowestIndex }.
 */
export function bandChart(points, { width = 640, height = 260, label = '', fmtY = () => '', fmtX = d => d, lowest = null, ticks = 4 } = {}) {
  const pts = (points || []).filter(p => p && isNum(p.low) && isNum(p.mid) && isNum(p.high));
  if (pts.length < 2) return { html: '', geom: null };
  const hideY = fmtY(pts[0].mid) === '';
  const padL = hideY ? 8 : 56, padR = 12, top = 14, bottom = 26;
  let mn = Math.min(...pts.map(p => p.low)), mx = Math.max(...pts.map(p => p.high));
  const pad = (mx - mn || Math.abs(mx) || 1) * 0.06;
  mn -= pad; mx += pad;
  const tk = niceTicks(mn, mx, ticks);
  if (tk.length) { mn = Math.min(mn, tk[0]); mx = Math.max(mx, tk[tk.length - 1]); }
  const sx = scale(0, pts.length - 1, padL, width - padR);
  const sy = scale(mn, mx, height - bottom, top);
  const xs = pts.map((_, i) => r1(sx(i)));
  const ys = pts.map(p => r1(sy(p.mid)));
  const up = pts.map((p, i) => (i ? 'L' : 'M') + xs[i] + ' ' + r1(sy(p.high))).join('');
  const down = pts.map((p, i) => 'L' + xs[pts.length - 1 - i] + ' ' + r1(sy(pts[pts.length - 1 - i].low))).join('');
  const line = xs.map((x, i) => (i ? 'L' : 'M') + x + ' ' + ys[i]).join('');
  const gridHtml = tk.map(v => {
    const y = r1(sy(v));
    return `<line class="fa-grid" x1="${Number(padL)}" x2="${Number(width - padR)}" y1="${Number(y)}" y2="${Number(y)}"/>` +
      (hideY ? '' : `<text class="fa-axis" x="${Number(padL - 8)}" y="${Number(y + 4)}" text-anchor="end">${escHtml(fmtY(v))}</text>`);
  }).join('');
  const zeroHtml = mn < 0 && mx > 0 ? `<line class="fa-zero" x1="${Number(padL)}" x2="${Number(width - padR)}" y1="${Number(r1(sy(0)))}" y2="${Number(r1(sy(0)))}"/>` : '';
  const xi = [0, Math.round((pts.length - 1) / 2), pts.length - 1];
  const axisX = xi.map((i, k) => `<text class="fa-axis" x="${Number(xs[i])}" y="${Number(height - 6)}" text-anchor="${k === 0 ? 'start' : k === 2 ? 'end' : 'middle'}">${escHtml(fmtX(pts[i].date))}</text>`).join('');
  let lowHtml = '';
  let lowestIndex = -1;
  if (lowest && lowest.date) {
    lowestIndex = pts.findIndex(p => p.date === lowest.date);
    if (lowestIndex >= 0) {
      const lx = xs[lowestIndex], ly = ys[lowestIndex];
      const right = lx > width * 0.62;                       // the label sits inside the plot: left of the marker near the right edge
      const below = ly < height * 0.55;                      // and under it when the marker is high
      const ty = below ? ly + 26 : ly - 16;
      lowHtml = `<line class="fa-low-stem" x1="${Number(lx)}" x2="${Number(lx)}" y1="${Number(below ? ly + 7 : ly - 7)}" y2="${Number(below ? ty - 12 : ty + 4)}"/>` +
        `<circle class="fa-low" cx="${Number(lx)}" cy="${Number(ly)}" r="6"/>` +
        `<text class="fa-low-t" x="${Number(right ? lx - 6 : lx + 6)}" y="${Number(ty)}" text-anchor="${right ? 'end' : 'start'}">${escHtml(lowest.label || '')}</text>`;
    }
  }
  const html = `<svg class="fa-svg fa-bandsvg" viewBox="0 0 ${Number(width)} ${Number(height)}" width="${Number(width)}" height="${Number(height)}" role="img" aria-label="${escHtml(label)}">` +
    gridHtml + zeroHtml + axisX +
    `<path class="fa-band" d="${escHtml(up + down + 'Z')}"/><path class="fa-line" d="${escHtml(line)}" fill="none"/>` + lowHtml +
    `<line class="fa-cross" x1="0" x2="0" y1="${Number(top)}" y2="${Number(height - bottom)}" hidden/>` +
    `<circle class="fa-dot fa-dot-hover" cx="0" cy="0" r="5" hidden/></svg>`;
  return { html, geom: { xs, ys, width, height, padL, padR, top, bottom, lowestIndex } };
}

/** The legend of the band chart: a swatch and a word for each mark (the dashed ring is the lowest day). */
export function bandLegendHtml(labels) {
  const items = [['fa-sw-line', labels.median], ['fa-sw-band', labels.band]].concat(labels.lowest ? [['fa-sw-ring', labels.lowest]] : []);
  return `<ul class="fa-legend">${items.map(([c, l]) => `<li><span class="fa-sw ${escHtml(c)}" aria-hidden="true"></span>${escHtml(l)}</li>`).join('')}</ul>`;
}

/**
 * The year strip: planned amounts of the next 12 months as bars (one value per month; a month with nothing draws no bar). `months`: [{ key: 'YYYY-MM', label, value }].
 * Reuses the grouped-bars chart, with a single series.
 */
export function yearBars(months, { width = 640, height = 200, label = '', fmtY = () => '' } = {}) {
  return bars((months || []).map(m => ({ label: m.label, values: [m.value > 0 ? m.value : 0] })), { width, height, label, fmtY, ticks: 3 });
}
