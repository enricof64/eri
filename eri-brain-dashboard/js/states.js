// SPDX-License-Identifier: MPL-2.0
// Shared loading and error states: a skeleton instead of a spinner in the main lists, and one error block
// with «Try again». Both are plain HTML strings (like ui.js empty()/spinner()), so a list can swap them in
// with innerHTML. The skeleton is static under prefers-reduced-motion (css/base.css).
import { t } from './i18n.js';

const escHtml = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/** Widths of the placeholder lines, cycling so a list does not look like a barcode. */
export const SKELETON_WIDTHS = [92, 78, 86, 64];

/** `rows` placeholder rows. Announced once as «Loading» to a screen reader. */
export function skeleton(rows = 4) {
  const n = Math.max(1, Math.min(12, Math.floor(rows) || 4));
  let lines = '';
  for (let i = 0; i < n; i++) lines += '<span class="sk-line" style="width:' + Number(SKELETON_WIDTHS[i % SKELETON_WIDTHS.length]) + '%"></span>';
  return '<div class="skeleton" role="status" aria-busy="true" aria-label="' + escHtml(t('common.loading')) + '">' + lines + '</div>';
}

/** An error block with a retry button (`data-retry`; wire it with [[bindRetry]]). `message` is shown as text. */
export function errorState(message, { retry = true } = {}) {
  const btn = retry ? '<button type="button" class="btn btn--secondary err-retry" data-retry>' + escHtml(t('common.retry')) + '</button>' : '';
  return '<div class="err-state" role="alert"><p class="err-msg">' + escHtml(message || t('common.error_generic')) + '</p>' + btn + '</div>';
}

/** Make the retry button inside `host` call `fn` (once per click). */
export function bindRetry(host, fn) {
  const b = host?.querySelector?.('[data-retry]');
  if (b) b.addEventListener('click', () => fn(), { once: true });
}
