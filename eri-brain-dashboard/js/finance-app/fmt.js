// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), formatting with the privacy switch built in. A pure module (it imports only the pure
 * `finance/format.js`), so the node tests drive it.
 *
 * HIDE AMOUNTS is enforced HERE, at the one place every amount passes through, and not with a CSS blur over real
 * text: when `hidden` is on, `money()` and `qty()` return the mask, so no value is in the DOM text, in an
 * `aria-label`, in a tooltip, in a chart axis or in a table fallback. The blur class on top is only the look.
 * Percentages and dates stay visible: they say how things moved, not how much money there is.
 */
import { fmtMoney, fmtPct, fmtNum, fmtDay, DASH } from '../finance/format.js';

export const MASK = '••••';
const isNum = v => typeof v === 'number' && Number.isFinite(v);

/** `makeFmt({ loc, currency, hidden })` → the formatters of one render. A new object per render: `hidden` never changes under a chart. */
export function makeFmt({ loc, currency = 'EUR', hidden = false } = {}) {
  return {
    hidden: !!hidden,
    loc,
    currency,
    /** An amount, or the mask when hidden, or the dash when the provider has no number (never a zero). */
    money(v, o = {}) {
      if (!isNum(v)) return DASH;
      return hidden ? MASK : fmtMoney(v, o.currency || currency, o, loc);
    },
    /** A quantity of units (shares): it reveals the holding, so it is masked like an amount. */
    qty(v, o = {}) {
      if (!isNum(v)) return DASH;
      return hidden ? MASK : fmtNum(v, { digits: o.digits ?? 4 }, loc);
    },
    pct: (r, o = {}) => fmtPct(r, o, loc),
    num: (v, o = {}) => fmtNum(v, o, loc),
    day: (iso, style) => fmtDay(iso, style, loc),
    /** «Dec 25»: month and two-digit year, for the axis of a long range where two «Dec 11» would look the same. */
    monthYear(iso) {
      const m = /^(\d{4})-(\d{2})/.exec(String(iso || ''));
      return m ? new Intl.DateTimeFormat(loc, { month: 'short', year: '2-digit' }).format(new Date(Number(m[1]), Number(m[2]) - 1, 1)) : DASH;
    },
  };
}

/** The label of a chart axis: empty when hidden (an axis with no numbers is still a shape). */
export function axisLabel(f, v) { return f.hidden ? '' : f.money(v, { compact: true }); }
