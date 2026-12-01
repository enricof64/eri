// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Context-usage ring (like Claude Code's): a small circle that fills with the
 * share of the model's context window the conversation uses now, green →
 * amber → red, and a popover with the numbers and «Compatta ora».
 *
 * Reusable on purpose: ERI Code feeds it the runner's `context_usage`
 * (`{used, window, percent, threshold, estimated, compactions}`), ERI Chat's
 * condensation can feed it the same shape. Pure helpers + markup strings, no
 * DOM and no imports — unit-tested in node (tests/context-ring.test.mjs).
 * Markup helpers take the page's `escHtml` and `t` (they escape everything).
 */

/**
 * Thresholds of the colour (percent of the window). Same rules as the Android
 * ring (core/designsystem ContextRing.kt `ContextRingMath`): green below 50 %,
 * amber from 50 %, red from where the engine condenses/compacts by itself, or
 * from `RED_AT` when that is not known.
 */
export const AMBER_AT = 50;
export const RED_AT = 80;

const num = v => (v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v)) ? Number(v) : null);

/** 84000 → "84k", 1200000 → "1.2M", 950 → "950". */
export function fmtK(n) {
  const v = num(n);
  if (v === null) return '';
  if (v >= 1e6) return `${(v / 1e6).toFixed(v >= 1e7 ? 0 : 1).replace(/\.0$/, '')}M`;
  if (v >= 1000) return `${Math.round(v / 1000)}k`;
  return String(Math.round(v));
}

/** Where red starts: the engine's threshold in percent (0 < t <= 100), else `RED_AT`. */
export function redFrom(thresholdPct) {
  const t = num(thresholdPct);
  return t !== null && t > 0 && t <= 100 ? t : RED_AT;
}

/** A threshold in tokens (ERI Code's `threshold`) as a percent of `window`, or null. */
export function thresholdPct(thresholdTokens, window) {
  const t = num(thresholdTokens);
  const w = num(window);
  return t !== null && t > 0 && w !== null && w > 0 ? (t * 100) / w : null;
}

/** 'ok' (green) | 'warn' (amber) | 'high' (red); red from `redAt` (percent, sanitised). */
export function tone(pct, redAt = RED_AT) {
  const p = num(pct) || 0;
  return p >= redFrom(redAt) ? 'high' : p >= AMBER_AT ? 'warn' : 'ok';
}

/**
 * What the ring shows, or null when nothing is known yet (no ring at all).
 * `pct` is 0..100 (rounded for display, `exact` keeps one decimal). Red starts
 * at `cu.red_at` (percent) when given — ERI Chat's `condense_at` — else at the
 * engine's `threshold` in tokens (ERI Code's Pi), else at 80 %.
 */
export function ringView(cu) {
  if (!cu || typeof cu !== 'object') return null;
  const window = num(cu.window);
  const used = num(cu.used);
  if (!window || window <= 0) return null;
  const exact = used === null ? null : Math.min(100, Math.max(0, num(cu.percent) ?? (used * 100) / window));
  const pct = exact === null ? 0 : Math.round(exact);
  const redAt = redFrom(num(cu.red_at) ?? thresholdPct(cu.threshold, window));
  return {
    used, window, pct, exact, redAt, tone: tone(exact, redAt),
    threshold: num(cu.threshold), estimated: cu.estimated === true,
    compactions: num(cu.compactions) || 0,
    usedText: fmtK(used ?? 0), windowText: fmtK(window),
  };
}

const R = 8;
const CIRC = 2 * Math.PI * R;

/**
 * The ring button. `act` is the click hook: `data-…` attribute name/value
 * pairs of the page (e.g. `{ 'data-code-act': 'ctx-ring' }`).
 */
export function ringHtml(v, { escHtml, t, act = {}, open = false }) {
  if (!v) return '';
  const label = t('tab.chat.ctx.ring_label', { pct: v.pct });
  const dash = ((v.pct / 100) * CIRC).toFixed(2);
  const attrs = Object.entries(act).map(([k, val]) => ` ${escHtml(k)}="${escHtml(val)}"`).join('');
  return `<button type="button" class="ctx-ring ctx-ring--${escHtml(v.tone)}"` + attrs + ' aria-haspopup="dialog"'
    + ` aria-expanded="${escHtml(String(!!open))}" aria-label="${escHtml(label)}" title="${escHtml(label)}">`
    + '<svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" focusable="false">'
    + `<circle class="ctx-ring-track" cx="10" cy="10" r="${escHtml(String(R))}"/>`
    + `<circle class="ctx-ring-fill" cx="10" cy="10" r="${escHtml(String(R))}" stroke-dasharray="${escHtml(dash)} ${escHtml(CIRC.toFixed(2))}"`
    + ' transform="rotate(-90 10 10)"/></svg>'
    + `<span class="ctx-ring-pct">${escHtml(String(v.pct))}%</span></button>`;
}

/** The popover lines (translation key + params), testable without markup. */
export function popoverLines(v, engine = 'Pi') {
  if (!v) return [];
  const out = [];
  if (v.used === null) out.push({ key: 'tab.chat.ctx.unknown', params: { window: v.windowText } });
  else {
    out.push({ key: v.estimated ? 'tab.chat.ctx.used_estimated' : 'tab.chat.ctx.used',
      params: { used: v.usedText, window: v.windowText, pct: v.pct } });
  }
  out.push({ key: 'tab.chat.ctx.auto', params: { engine } });
  if (v.compactions) out.push({ key: 'tab.chat.ctx.compactions', params: { n: v.compactions } });
  return out;
}

/**
 * The popover. `compact` = `{act: {...data attrs}, disabled, busy}` or null
 * (no «Compatta ora» button).
 */
export function popoverHtml(v, { escHtml, t, engine = 'Pi', compact = null, spend = '' }) {
  if (!v) return '';
  const lines = popoverLines(v, engine).map((l, i) => `<p class="${i ? 'ctx-pop-hint' : 'ctx-pop-main'}">${escHtml(t(l.key, l.params))}</p>`).join('');
  const bar = `<span class="ctx-pop-bar ctx-pop-bar--${escHtml(v.tone)}" role="meter" aria-valuemin="0" aria-valuemax="100"`
    + ` aria-valuenow="${escHtml(String(v.pct))}" aria-label="${escHtml(t('tab.chat.ctx.title'))}"><span style="width:${escHtml(String(v.pct))}%"></span></span>`;
  let btn = '';
  if (compact) {
    const attrs = Object.entries(compact.act || {}).map(([k, val]) => ` ${escHtml(k)}="${escHtml(val)}"`).join('');
    btn = '<button type="button" class="btn ctx-pop-btn"' + attrs + (compact.disabled || compact.busy ? ' disabled' : '') + '>'
      + escHtml(t(compact.busy ? 'tab.chat.ctx.compacting' : 'tab.chat.ctx.compact_now')) + '</button>';
  }
  return `<div class="ctx-pop" role="dialog" aria-label="${escHtml(t('tab.chat.ctx.title'))}">`
    + `<strong class="ctx-pop-title">${escHtml(t('tab.chat.ctx.title'))}</strong>` + bar + lines
    + (spend ? '<p class="ctx-pop-spend">' + escHtml(spend) + '</p>' : '') + btn + '</div>';
}

/**
 * The transcript divider of a compaction step (`{reason, status, before,
 * after, error}`): translation key + params.
 */
export function compactionLine(step) {
  const s = step || {};
  if (s.status === 'running') return { key: 'tab.chat.ctx.div_running', params: {} };
  if (s.status === 'error') {
    return { key: 'tab.chat.ctx.div_failed', params: { why: String(s.error || '') } };
  }
  const auto = s.reason && s.reason !== 'manual';
  if (num(s.before) !== null && num(s.after) !== null) {
    return { key: auto ? 'tab.chat.ctx.div_auto' : 'tab.chat.ctx.div_manual',
      params: { before: fmtK(s.before), after: fmtK(s.after) } };
  }
  return { key: auto ? 'tab.chat.ctx.div_auto_plain' : 'tab.chat.ctx.div_manual_plain', params: {} };
}
