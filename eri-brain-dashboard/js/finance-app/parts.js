// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), the small shared parts of the screens: amounts, deltas, segments, cards, the chart figure.
 * Pure markup builders over the page helper `h` = `{ t, href, f }` (`f` = the privacy-aware formatters of fmt.js).
 * Every interpolation is escaped or is itself markup built here (names ending in `Html`).
 */
import { escHtml } from '../finance/esc.js';
import { trend, arrow } from '../finance/format.js';

/** An amount in a tabular-figure span; `fa-amt` is the blur hook when amounts are hidden (the text is already the mask). */
export function amtHtml(h, value, opts = {}) {
  const cls = opts.cls ? ' ' + opts.cls : '';
  const text = h.f.money(value, opts);
  // hidden: the mask is for the eyes only; a screen reader gets one plain phrase instead of «bullet bullet bullet»
  if (h.f.hidden && Number.isFinite(value)) return `<span class="fa-num fa-amt${escHtml(cls)}"><span aria-hidden="true">${escHtml(text)}</span><span class="fa-sr">${escHtml(h.t('finance.app.amount_hidden'))}</span></span>`;
  return `<span class="fa-num fa-amt${escHtml(cls)}">${escHtml(text)}</span>`;
}

/** The sign of a change as words for assistive tech, next to an arrow and a number (colour is never alone). */
export function deltaHtml(h, { abs = null, ratio = null, withAbs = true } = {}) {
  const dir = trend(isFinite(abs) && abs !== null ? abs : ratio);
  const word = dir === 'up' ? h.t('finance.app.up') : dir === 'dn' ? h.t('finance.app.down') : h.t('finance.app.flat');
  const absHtml = withAbs && abs !== null ? amtHtml(h, abs, { signed: true }) + ' ' : '';
  const pctHtml = ratio !== null && ratio !== undefined ? `<span class="fa-num">${escHtml(h.f.pct(ratio))}</span>` : '';
  const arrowHtml = arrow(abs !== null ? abs : ratio);
  return `<span class="fa-delta fa-${escHtml(dir)}"><span aria-hidden="true">${escHtml(arrowHtml)}</span><span class="fa-sr">${escHtml(word)}</span> ${absHtml}${pctHtml}</span>`;
}

/** A segmented control: `items` = [{ value, label }], `attr` = the data attribute that carries the value. */
export function segmentHtml(items, current, attr, label) {
  const btnsHtml = items.map(i => `<button type="button" data-${escHtml(attr)}="${escHtml(i.value)}" aria-pressed="${i.value === current}">${escHtml(i.label)}</button>`).join('');
  return `<div class="fa-seg fa-seg-s" role="group" aria-label="${escHtml(label)}">${btnsHtml}</div>`;
}

/** A card with a heading and optional tools (right side). `bodyHtml` is markup. */
export function cardHtml({ id = '', title, toolsHtml = '', bodyHtml, cls = '' }) {
  const idAttrHtml = id ? ` id="${escHtml(id)}"` : '';
  const hid = id ? `${id}-h` : '';
  return `<section class="fa-card ${escHtml(cls)}"${idAttrHtml}${hid ? ` aria-labelledby="${escHtml(hid)}"` : ''}><header class="fa-card-h"><h2${hid ? ` id="${escHtml(hid)}"` : ''}>${escHtml(title)}</h2>${toolsHtml}</header>${bodyHtml}</section>`;
}

/** A line chart inside its figure: focusable (arrow keys move the crosshair), with a tooltip and a polite live region. */
export function chartFigureHtml({ svgHtml, label, id }) {
  return `<figure class="fa-chart" id="${escHtml(id)}" tabindex="0" aria-label="${escHtml(label)}"><div class="fa-chart-box">${svgHtml}<div class="fa-tip" hidden></div></div><span class="fa-live fa-sr" aria-live="polite"></span></figure>`;
}

/** «Includes … Leaves out … Source … as of …» of a contract `basis`: every figure says what it is made of. */
export function basisHtml(h, basis) {
  if (!basis) return '';
  const inc = (basis.includes || []).join(', ');
  const exc = (basis.excludes || []).join(', ');
  const bits = [];
  if (inc) bits.push(`<b>${escHtml(h.t('finance.basis.includes'))}</b> ${escHtml(inc)}`);
  if (exc) bits.push(`<b>${escHtml(h.t('finance.basis.excludes'))}</b> ${escHtml(exc)}`);
  if (basis.source) bits.push(`<b>${escHtml(h.t('finance.basis.source'))}</b> ${escHtml(basis.source)}${basis.as_of ? ` ${escHtml(h.t('finance.basis.as_of'))} ${escHtml(h.f.day(basis.as_of))}` : ''}`);
  return bits.length ? `<p class="fa-basis">${String(bits.join(' · '))}</p>` : '';
}

/** A horizontal bar for a ratio 0..1 (a weight, a goal's progress). Decorative: the number is always next to it. */
export function barHtml(ratio, cls = '') {
  const w = Math.max(0, Math.min(1, Number.isFinite(ratio) ? ratio : 0)) * 100;
  return `<span class="fa-bar-track ${escHtml(cls)}" aria-hidden="true"><span class="fa-bar-fill" style="width:${Number(w.toFixed(1))}%"></span></span>`;
}

/** The inline "not available" line for one part of a screen (a failed sub-request or a missing route). */
export function partMissingHtml(h, key) {
  return `<p class="fa-missing">${escHtml(h.t(key))}</p>`;
}

/** The width (px) a chart should be drawn at: the card's inner width. Two columns from 900px of content, `full` = a card that spans both. */
export function chartWidth(ctx, full = false) {
  const W = ctx.width || 800;
  const col = W >= 900 && !full ? (W - 16) / 2 : W;
  return Math.round(Math.max(260, Math.min(1100, col - 34)));
}

const KIND_KEY = { bank: 'finance.app.acc.kind.bank', savings: 'finance.app.acc.kind.savings', investment: 'finance.app.acc.kind.investment', loan: 'finance.app.acc.kind.loan', other: 'finance.app.acc.kind.other' };
const TAG_KEY = { shared: 'finance.app.acc.tag.shared', card: 'finance.app.acc.tag.card', rental: 'finance.app.acc.tag.rental' };

/** The type of an account and its badges (shared, card, rental) as short words, in the language of the screen. */
export function accountTypeWords(h, a) {
  return [h.t(KIND_KEY[a.kind] || KIND_KEY.other), ...(a.tags || []).filter(t => TAG_KEY[t]).map(t => h.t(TAG_KEY[t]))];
}
