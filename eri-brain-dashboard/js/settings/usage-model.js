// SPDX-License-Identifier: MPL-2.0
/**
 * Usage page (Settings → My models → Usage): the pure part. No DOM, no i18n import: the caller passes `t`.
 * Data: GET /v1/usage (brain-assist, SPEC §1007). Tests: tests/usage.test.mjs.
 *
 * Two rules that matter to the reader:
 * - a number nobody measured is «not measured», never 0 (`measured` / `unmeasured` come with every row);
 * - the chart always has a table behind it with the same numbers.
 */

export const GROUPS = ['day', 'model', 'agent'];
export const PERIODS = [7, 30, 90];
export const METRICS = ['tokens', 'answers'];

const num = v => (typeof v === 'number' && Number.isFinite(v) ? v : 0);

/** Tokens of a row: local (measured ones) plus paid. */
export const tokensOf = r => num(r.local_in) + num(r.local_out) + num(r.paid_in) + num(r.paid_out);

/** The value a chart or a list draws for a row. */
export const valueOf = (r, metric) => (metric === 'answers' ? num(r.messages) : tokensOf(r));

/** Any token count at all in the answer (else the page opens on «answers» and says why). */
export const hasTokens = total => !!total && (num(total.measured) > 0 || num(total.paid_in) + num(total.paid_out) > 0);

/** Share of the local answers whose tokens were counted, 0..1 (1 when there are none: nothing is missing). */
export function coverage(total) {
  const m = num(total && total.measured), u = num(total && total.unmeasured);
  return m + u === 0 ? 1 : m / (m + u);
}

/** «12k», «1.3M»: short numbers for tiles and labels (the table keeps the exact value). */
export function compact(v, lang = 'en') {
  const x = num(v);
  try { return new Intl.NumberFormat(lang, { notation: 'compact', maximumFractionDigits: 1 }).format(x); } catch { return String(x); }
}

/** `{USD: 1.2, EUR: 0.5}` → «1.20 USD · 0.50 EUR»; '' when nothing was spent. */
export function costText(cost, lang = 'en') {
  const parts = Object.entries(cost || {}).filter(([, a]) => num(a) > 0)
    .map(([c, a]) => { let s; try { s = new Intl.NumberFormat(lang, { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(a); } catch { s = a.toFixed(2); } return `${s} ${c}`; });
  return parts.join(' · ');
}

/** `YYYY-MM-DD` of «now» in the zone the server used (`tz_offset_s`), so the last bar is today. */
export function todayKey(nowS, offsetS) {
  return new Date((nowS + offsetS) * 1000).toISOString().slice(0, 10);
}

/** The day rows of the last `days` days, oldest first, with the empty days filled in (a gap is information). */
export function fillDays(rows, days, nowS, offsetS) {
  const by = new Map((rows || []).map(r => [r.key, r]));
  const end = Date.parse(`${todayKey(nowS, offsetS)}T00:00:00Z`);
  const out = [];
  for (let i = days - 1; i >= 0; i--) {
    const key = new Date(end - i * 86400000).toISOString().slice(0, 10);
    out.push(by.get(key) || { key, label: key, messages: 0, local_in: 0, local_out: 0, paid_in: 0, paid_out: 0, measured: 0, unmeasured: 0, paid_cost: {} });
  }
  return out;
}

/**
 * Bars of the day chart: `{x, w, h, y, value, key, peak}` in a `width` x `height` box. Always at least 2px for a non-zero value
 * (a small day must not vanish) and none for zero.
 */
export function bars(rows, metric, width = 600, height = 140) {
  const vals = rows.map(r => valueOf(r, metric));
  const max = Math.max(1, ...vals);
  const slot = width / Math.max(1, rows.length);
  const w = Math.max(2, Math.min(28, slot * 0.7));
  return rows.map((r, i) => {
    const v = vals[i];
    const h = v > 0 ? Math.max(2, Math.round((v / max) * height)) : 0;
    return { key: r.key, value: v, h, y: height - h, w, x: Math.round(i * slot + (slot - w) / 2), peak: v === max && v > 0 };
  });
}

/** Rows of the model / agent lists with their bar width in percent of the biggest, biggest first, empty ones dropped. */
export function listRows(rows, metric) {
  const used = (rows || []).filter(r => valueOf(r, metric) > 0 || num(r.messages) > 0);
  const max = Math.max(1, ...used.map(r => valueOf(r, metric)));
  return used.map(r => ({ ...r, value: valueOf(r, metric), pct: Math.round((valueOf(r, metric) / max) * 100) }));
}

/** Plain name of an agent key: the assistant itself, a source of paid spend, or the agent's own name. */
export function agentName(r, t) {
  if (r.key === 'eri') return t('usage.agent.eri');
  if (typeof r.key === 'string' && r.key.startsWith('source:')) {
    const s = r.key.slice(7);
    return t(`usage.source.${s}`, null, s);
  }
  return r.label && r.label !== r.key ? r.label : r.key;
}

/** The one sentence on top: what happened in the period. Key + params for `t()`. */
export function summary(data) {
  const tot = (data && data.total) || {};
  const days = data && data.days;
  if (!num(tot.messages) && !num(tot.paid_calls)) return { key: 'usage.sum.none', params: { days } };
  const cost = costText(tot.paid_cost);
  if (hasTokens(tot)) return { key: cost ? 'usage.sum.tokens_paid' : 'usage.sum.tokens', params: { days, answers: num(tot.messages), tokens: tokensOf(tot), cost } };
  return { key: 'usage.sum.answers', params: { days, answers: num(tot.messages) } };
}
