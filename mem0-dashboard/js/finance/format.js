// SPDX-License-Identifier: AGPL-3.0-only
/**
 * ERI Finance (web), formatting. A pure module with no imports and no DOM, so the node tests can pin it down.
 *
 * Amounts arrive in the base currency of `meta.currency`; ratios are fractions (0.052 = 5.2 %); dates are ISO days.
 * The locale is a parameter (the page passes the active language): this module never reads a global.
 *
 * A missing number is NEVER a zero. `fmtMoney(null)` is the em dash, the screens decide whether to show a hint
 * («not available with this provider») instead. Showing 0 € for «the provider cannot tell» is the worst lie a
 * money screen can tell.
 */

export const DASH = '—';

const isNum = v => typeof v === 'number' && Number.isFinite(v);

/** «1.234 €», «+1.234,50 €», «1,2 mln €» (compact). Null, NaN and non-numbers give the dash. */
export function fmtMoney(value, currency = 'EUR', { decimals, signed = false, compact = false } = {}, loc) {
  if (!isNum(value)) return DASH;
  const opts = { style: 'currency', currency: /^[A-Z]{3}$/.test(currency || '') ? currency : 'EUR' };
  if (compact) { opts.notation = 'compact'; opts.maximumFractionDigits = Math.abs(value) < 1000 ? 0 : 1; }
  else if (decimals !== undefined) { opts.minimumFractionDigits = decimals; opts.maximumFractionDigits = decimals; }
  else { opts.maximumFractionDigits = Math.abs(value) < 100 && value % 1 !== 0 ? 2 : 0; }
  if (signed) opts.signDisplay = 'exceptZero';
  return new Intl.NumberFormat(loc, opts).format(value);
}

/** A ratio as a percentage: 0.0536 → «+5,36 %» (signed) or «5,36 %». */
export function fmtPct(ratio, { digits = 2, signed = true } = {}, loc) {
  if (!isNum(ratio)) return DASH;
  const opts = { style: 'percent', minimumFractionDigits: digits, maximumFractionDigits: digits };
  if (signed) opts.signDisplay = 'exceptZero';
  return new Intl.NumberFormat(loc, opts).format(ratio);
}

/** A plain number (a quantity, a count). */
export function fmtNum(value, { digits = 0 } = {}, loc) {
  if (!isNum(value)) return DASH;
  return new Intl.NumberFormat(loc, { minimumFractionDigits: 0, maximumFractionDigits: digits }).format(value);
}

/**
 * «2026-12-11» → Date at LOCAL midnight. `new Date('2026-12-11')` is UTC midnight: west of Greenwich the same
 * string formats as the day before (the trap documented in js/tabs/finanza.js and mappa.js).
 */
export function localDay(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ''));
  if (!m) return null;
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  return Number.isNaN(d.getTime()) ? null : d;
}

/** A day in the active language. `style`: `short` (11 dic), `medium` (11 dic 2026), `long` (venerdì 11 dicembre). */
export function fmtDay(iso, style = 'medium', loc) {
  const d = localDay(iso);
  if (!d) return DASH;
  const o = style === 'short' ? { day: 'numeric', month: 'short' }
    : style === 'long' ? { weekday: 'long', day: 'numeric', month: 'long' }
      : { day: 'numeric', month: 'short', year: 'numeric' };
  return new Intl.DateTimeFormat(loc, o).format(d);
}

/** Whole days from `fromIso` to `toIso` (0 when either is missing). */
export function daysBetween(fromIso, toIso) {
  const a = localDay(fromIso), b = localDay(toIso);
  if (!a || !b) return 0;
  return Math.round((b - a) / 86400000);
}

/** `up` / `dn` / `flat`: the CLASS only; the sign and an arrow always travel as text next to the colour. */
export function trend(v) {
  if (!isNum(v) || v === 0) return 'flat';
  return v > 0 ? 'up' : 'dn';
}

/** A triangle for the direction, so the colour is never the only carrier of meaning. */
export function arrow(v) { return !isNum(v) || v === 0 ? '' : v > 0 ? '▲' : '▼'; }

/** Up to two initials of a name: «Conto titoli 1» → «CT». Never a brand logo: the logo hook is in the screen. */
export function initials(name) {
  const w = String(name || '').trim().split(/\s+/).filter(Boolean);
  if (!w.length) return '?';
  const first = Array.from(w[0])[0] || '?';
  const second = w[1] ? (Array.from(w[1])[0] || '') : '';
  return (first + second).toUpperCase();
}

/** A stable small integer from a string, to pick a colour for a name (same name, same colour, on every device). */
export function hashIndex(text, modulo) {
  let h = 7;
  for (const ch of String(text || '')) h = (Math.imul(h, 31) + ch.codePointAt(0)) >>> 0;
  return modulo > 0 ? h % modulo : h;
}

/** Clamp a ratio to 0..1 for a progress bar. */
export function clamp01(v) { return !isNum(v) ? 0 : Math.max(0, Math.min(1, v)); }

/* ── months ("2026-12") ────────────────────────────────────────────────────────────────────────── */

const MONTH = /^(\d{4})-(\d{2})$/;

/** «December 2026» / «dicembre 2026». The empty string for something that is not a month. */
export function monthLabel(ym, loc) {
  const m = MONTH.exec(String(ym || ''));
  if (!m || Number(m[2]) < 1 || Number(m[2]) > 12) return '';
  return new Intl.DateTimeFormat(loc, { month: 'long', year: 'numeric' }).format(new Date(Number(m[1]), Number(m[2]) - 1, 1));
}

/** «Dec» / «dic»: the short name for a chart axis. */
export function monthShort(ym, loc) {
  const m = MONTH.exec(String(ym || ''));
  if (!m || Number(m[2]) < 1 || Number(m[2]) > 12) return '';
  return new Intl.DateTimeFormat(loc, { month: 'short' }).format(new Date(Number(m[1]), Number(m[2]) - 1, 1));
}

/** The month `delta` months from `ym` ("2026-01", -1 → "2025-12"). Empty for a bad month. */
export function shiftMonth(ym, delta) {
  const m = MONTH.exec(String(ym || ''));
  if (!m || Number(m[2]) < 1 || Number(m[2]) > 12) return '';
  const i = Number(m[1]) * 12 + (Number(m[2]) - 1) + Math.trunc(delta);
  return `${Math.floor(i / 12)}-${String((i % 12) + 1).padStart(2, '0')}`;
}

/** First and last day of a month, as the contract's `dal` / `al` query values. */
export function monthRange(ym) {
  const m = MONTH.exec(String(ym || ''));
  if (!m || Number(m[2]) < 1 || Number(m[2]) > 12) return null;
  const last = new Date(Number(m[1]), Number(m[2]), 0).getDate();
  return { dal: `${m[1]}-${m[2]}-01`, al: `${m[1]}-${m[2]}-${String(last).padStart(2, '0')}` };
}
