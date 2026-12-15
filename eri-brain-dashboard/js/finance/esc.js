// SPDX-License-Identifier: MPL-2.0
/** HTML escape for text and attribute values. The same function as `escHtml` of js/ui.js, kept here so the pure finance modules import nothing from the app. */
export function escHtml(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
