// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Settings > Models > «Sampling» of ONE model (SPEC §842): pure helpers, unit-tested in tests/sampling-model.test.mjs.
 * The record is the server's: `{vendor_recommended: {thinking, nothink}|null, default_thinking, default_nothink, min, max,
 * adjustable, adjustable_thinking, stored}`. The page edits it; it never decides a value.
 */

/** GET row `sampling` → what the section draws (tolerant of a missing record: no section). */
export function normalizeSampling(raw) {
  if (!raw || typeof raw !== 'object' || typeof raw.default_thinking !== 'number') return null;
  const v = raw.vendor_recommended && typeof raw.vendor_recommended === 'object' ? raw.vendor_recommended : null;
  return {
    vendor: v && typeof v.thinking === 'number' && typeof v.nothink === 'number' ? { thinking: v.thinking, nothink: v.nothink } : null,
    defaultThinking: raw.default_thinking, defaultNothink: Number(raw.default_nothink),
    min: Number(raw.min), max: Number(raw.max),
    adjustable: raw.adjustable === true, adjustableThinking: raw.adjustable_thinking === true, stored: raw.stored === true,
  };
}

/** One number input's text → a number, or null (empty = leave as it is), or NaN (not a number). */
export function parseTemp(text) {
  const s = String(text ?? '').trim().replace(',', '.');
  if (s === '') return null;
  const n = Number(s);
  return Number.isFinite(n) ? n : NaN;
}

/**
 * The PATCH fields from the inputs (`{default_thinking, default_nothink, min, max}` texts and `adjustable` bool).
 * `withRange` false (an API model: the provider owns the range) leaves min/max out. Throws Error(fieldName) on junk.
 */
export function samplingBody(values, { withRange = true } = {}) {
  const out = {};
  for (const k of withRange ? ['default_thinking', 'default_nothink', 'min', 'max'] : ['default_thinking', 'default_nothink']) {
    const n = parseTemp(values[k]);
    if (Number.isNaN(n)) throw new Error(k);
    if (n !== null) out[k] = n;
  }
  if (typeof values.adjustable === 'boolean') out.adjustable = values.adjustable;
  return out;
}

/** The vendor's figures as one line, «1.0 / 0.7», or '' when it recommends none. */
export function vendorLine(rec) {
  return rec && rec.vendor ? `${rec.vendor.thinking} / ${rec.vendor.nothink}` : '';
}
