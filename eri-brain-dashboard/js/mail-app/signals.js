// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail M9, slice 6: the safety signals panel under a message header. The server returns facts with stable codes (a host, a name);
 * the words are here, in plain language, in both languages. Nothing blocks or moves a message, and no signal is not a guarantee.
 * Asked once per opened message, only when the server has it on; a failure just means no panel.
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';

export const CODES = ['name_has_other_address', 'reply_to_differs', 'auth_failed', 'auth_absent', 'link_punycode', 'link_mixed_script', 'link_lookalike',
  'link_text_differs', 'link_ip_host', 'attachment_runs', 'attachment_double_extension'];

export function signalsHtml(h, found) {
  const list = (found || []).filter(s => s && CODES.includes(s.code));
  if (!list.length) return '';
  const rowsHtml = list.map(s => `<li class="${s.level === 'warn' ? 'ma-sig-warn' : 'ma-muted'}">${escHtml(h.t(`mail.app.sig.${s.code}`, { detail: String(s.detail || '') }))}</li>`).join('');
  const top = list.some(s => s.level === 'warn');
  return `<aside class="ma-signals${top ? ' ma-signals-warn' : ''}" data-signals aria-label="${escHtml(h.t('mail.app.sig.title'))}">` +
    `<p>${icon(top ? 'warning' : 'info')}<b>${escHtml(h.t(top ? 'mail.app.sig.title_warn' : 'mail.app.sig.title'))}</b></p><ul>${rowsHtml}</ul>` +
    `<p class="ma-muted">${escHtml(h.t('mail.app.sig.note'))}</p></aside>`;
}

export function createSignals({ source, repaint }) {
  const found = {};
  const asked = new Set();
  return {
    found,
    load(th, enabled) {
      if (!enabled || !source.signals) return;
      for (const m of th.messages || []) {
        const key = `${m.mailbox || th.mailbox}/${m.id}`;
        if (asked.has(key) || !m.id) continue;
        asked.add(key);
        Promise.resolve(source.signals(m.mailbox || th.mailbox, m.id)).then(s => { found[m.id] = s || []; repaint(); }).catch(() => { asked.delete(key); });
      }
    },
  };
}
