// SPDX-License-Identifier: AGPL-3.0-only
/**
 * ERI Chat context usage (SPEC §34): the server's `context` object
 * (`{used_tokens, window_tokens, percent, condense_at, condensed, auto,
 * condensations, upto_id, estimated}`) adapted to the reusable ring of
 * `context-ring.js`, the popover lines and the «Conversazione condensata»
 * divider. Pure helpers, no DOM — unit-tested in node
 * (tests/chat-context.test.mjs). Markup helpers take the page's `escHtml`/`t`.
 */
import { ringView, ringHtml } from './context-ring.js';

/** The server's default `condense_at` (same as Android's ChatContext.DEFAULT_CONDENSE_AT). */
export const DEFAULT_CONDENSE_AT = 0.75;

const num = v => (v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v)) ? Number(v) : null);

/** The server's context -> the ring's shape (`null` = no ring). */
export function chatUsage(ctx) {
  if (!ctx || typeof ctx !== 'object') return null;
  const at = num(ctx.condense_at);
  // red from where the server condenses (75 % when it sends nothing usable), like Android
  const redAt = (at !== null && at > 0 && at <= 1 ? at : DEFAULT_CONDENSE_AT) * 100;
  return {
    used: num(ctx.used_tokens), window: num(ctx.window_tokens), percent: num(ctx.percent),
    threshold: at === null ? null : Math.round(at * 100), red_at: redAt, estimated: ctx.estimated === true,
    compactions: num(ctx.condensations) || 0,
  };
}

/** The ring's view of a server context, or null. */
export function chatRing(ctx) {
  return ringView(chatUsage(ctx));
}

/** 12400 -> "12,4k" (it) / "12.4k" (en); 32768 -> "33k"; 950 -> "950". */
export function fmtTokens(n, lang = 'it') {
  const v = num(n);
  if (v === null) return '';
  if (v < 1000) return String(Math.round(v));
  const k = v / 1000;
  const digits = k < 10 || (k < 100 && Math.round(k * 10) % 10 !== 0) ? 1 : 0;
  try {
    return new Intl.NumberFormat(lang, { maximumFractionDigits: digits }).format(k) + 'k';
  } catch {
    return (Math.round(k * 10 ** digits) / 10 ** digits) + 'k';
  }
}

/** The popover lines (translation key + params), testable without markup. */
export function chatPopoverLines(ctx, lang = 'it') {
  const v = chatRing(ctx);
  if (!v) return [];
  const out = [{ key: ctx.estimated ? 'tab.chat.context.used_estimated' : 'tab.chat.context.used',
    params: { used: fmtTokens(v.used ?? 0, lang), window: fmtTokens(v.window, lang), pct: v.pct } }];
  if (ctx.auto === false) out.push({ key: 'tab.chat.context.auto_off', params: {} });
  else if (v.threshold !== null) out.push({ key: 'tab.chat.context.auto_at', params: { pct: v.threshold } });
  if (v.compactions) out.push({ key: 'tab.chat.context.condensed_n', params: { n: v.compactions } });
  return out;
}

/** The ring button of the composer (`data-act="ctx"`). */
export function chatRingHtml(ctx, { escHtml, t, open = false }) {
  const v = chatRing(ctx);
  return v ? ringHtml(v, { escHtml, t, act: { 'data-act': 'ctx' }, open }) : '';
}

/** The popover: numbers, threshold and «Condensa ora» (`data-act="ctx-condense"`). */
export function chatPopoverHtml(ctx, { escHtml, t, lang = 'it', busy = false, disabled = false, spend = '' }) {
  const v = chatRing(ctx);
  if (!v) return '';
  const lines = chatPopoverLines(ctx, lang).map((l, i) =>
    `<p class="${i ? 'ctx-pop-hint' : 'ctx-pop-main'}">${escHtml(t(l.key, l.params))}</p>`).join('');
  const bar = `<span class="ctx-pop-bar ctx-pop-bar--${escHtml(v.tone)}" role="meter" aria-valuemin="0"`
    + ` aria-valuemax="100" aria-valuenow="${escHtml(String(v.pct))}" aria-label="${escHtml(t('tab.chat.context.title'))}">`
    + `<span style="width:${escHtml(String(v.pct))}%"></span></span>`;
  const btn = `<button type="button" class="btn ctx-pop-btn" data-act="ctx-condense"${busy || disabled ? ' disabled' : ''}>`
    + escHtml(t(busy ? 'tab.chat.context.condensing' : 'tab.chat.context.condense_now')) + '</button>';
  return `<div class="ctx-pop ctx-pop--up" role="dialog" aria-label="${escHtml(t('tab.chat.context.title'))}">`
    + `<strong class="ctx-pop-title">${escHtml(t('tab.chat.context.title'))}</strong>` + bar + lines
    + (spend ? '<p class="ctx-pop-spend">' + escHtml(spend) + '</p>' : '') + btn + '</div>';
}

/**
 * Where the divider goes: after the message `upto_id` when it is loaded, or
 * after the live turn's question when the server condensed during it.
 */
export function dividerAfter(messages, ctx) {
  const id = ctx && ctx.condensed ? ctx.upto_id : null;
  if (!id || !Array.isArray(messages)) return null;
  return messages.some(m => m && m.id === id) ? id : null;
}

/** The divider's markup. */
export function dividerHtml({ escHtml, t }) {
  const label = t('tab.chat.context.divider');
  return `<div class="chat-step chat-step--compaction chat-ctx-divider" role="separator" aria-label="${escHtml(label)}">`
    + `<span class="chat-step-label">${escHtml(label)}</span></div>`;
}

/** Translation key of a failed «Condensa ora». */
export function condenseErrorKey(code) {
  switch (code) {
    case 'context.nothing_to_condense': return 'tab.chat.context.err_nothing';
    case 'context.busy': return 'tab.chat.context.err_busy';
    case 'history.read_only': return 'tab.chat.read_only';
    default: return 'tab.chat.context.err_failed';
  }
}
