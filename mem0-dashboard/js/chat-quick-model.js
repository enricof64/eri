// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Pure helpers of the quick bar (SPEC §560): which state the orb shows and how tall the window should be.
 * No DOM here; js/chat-quick.js measures and calls these, tests/chat-quick.test.mjs pins them.
 */
export const BAR_MIN_H = 60;     // the field alone (the shell clamps to the same range)
export const BAR_MAX_H = 480;    // the most the bar grows to; a longer answer scrolls inside
const LOG_PAD = 24;              // the log's own vertical padding in the bar (css/chat-quick.css)

/** `quick=bar` in a query string. */
export function isBar(search) {
  return /(?:^|[?&])quick=bar(?:&|$)/.test(String(search || ''));
}

/**
 * What the little orb does: it listens while the microphone is on, thinks while an answer is running and has not
 * started to show, «speaks» (the orb's lively motion) while the text streams in, turns rose after a failed answer.
 */
export function orbMode({ answering = false, dictating = false, streaming = false, failed = false } = {}) {
  if (dictating) return 'listening';
  if (answering) return streaming ? 'speaking' : 'thinking';
  return failed ? 'error' : 'idle';
}

/** The locale key that says the orb's state for a screen reader; '' = nothing to say (idle, and speaking: the log is a live region). */
export function stateKey(mode) {
  return { listening: 'chatpage.quick_state_listening', thinking: 'chatpage.quick_state_thinking', error: 'chatpage.quick_state_error' }[mode] || '';
}

/**
 * Inner height the window should have: the field row, plus the answer when there is one (its content height, not
 * the height of its scroll box, which would never shrink), clamped. `logContent` is 0 / absent without messages.
 */
export function barHeight({ composer = 0, logContent = 0, hasMessages = false, border = 2 } = {}) {
  const c = Math.max(0, Math.ceil(Number(composer) || 0));
  const l = hasMessages ? Math.max(0, Math.ceil(Number(logContent) || 0)) + LOG_PAD : 0;
  return Math.min(BAR_MAX_H, Math.max(BAR_MIN_H, c + l + border));
}

/** Only report a change worth a window resize (the shell is told through the title, one hint at a time). */
export function heightChanged(prev, next) {
  return !Number.isFinite(prev) || Math.abs(next - prev) >= 2;
}

/** A conversation id the shell may put in a URL (the same shape chat.js accepts for `?c=`). */
export function safeConvId(id) {
  return /^[A-Za-z0-9_-]{1,64}$/.test(String(id || '')) ? String(id) : '';
}
