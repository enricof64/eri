// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client): «Move to» for a selection (or the open conversation). The destinations are the folders (or Gmail labels) the
 * provider reports for ONE mailbox (`GET /v1/mail/mailboxes/{id}/folders`); choosing one sends the existing `move` write operation through
 * the same path, ledger and Undo as archive and trash. On a provider that has labels, each label also offers «add the label only» (`label_add`).
 * Nothing here deletes anything and nothing is created: the person picks among what exists.
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';

/** Roles that are views or states, not places a message can be put by hand. */
const SYSTEM = new Set(['inbox', 'sent', 'archive', 'spam', 'trash']);
const NOT_A_PLACE = new Set(['all', 'important', 'starred', 'drafts']);

/** The destinations offered for a list of containers: user-facing places only, the system ones first in a fixed order, then the rest by name. */
export function destinations(containers) {
  const ORDER = ['inbox', 'archive', 'spam', 'trash', 'sent'];
  const list = (containers || []).filter(c => c && typeof c.id === 'string' && c.id && !NOT_A_PLACE.has(c.role));
  const rank = c => { const i = ORDER.indexOf(c.role); return i < 0 ? ORDER.length : i; };
  return list.sort((a, b) => rank(a) - rank(b) || String(a.name || a.id).localeCompare(String(b.name || b.id)));
}

export const hasLabels = containers => (containers || []).some(c => c && c.kind === 'label');

/** `st = { rows (count), phase: 'loading'|'pick'|'error', items, labels, error }`. */
export function moveHtml(h, st) {
  const closeHtml = `<button type="button" class="ma-icon-btn" data-mv="close" aria-label="${escHtml(h.t('mail.app.close'))}">${icon('close')}</button>`;
  let bodyHtml;
  if (st.phase === 'loading') bodyHtml = `<p class="ma-muted" role="status">${escHtml(h.t('mail.app.move.loading'))}</p>`;
  else if (st.phase === 'error') bodyHtml = `<p class="ma-banner" role="alert">${icon('warning')}<span>${escHtml(h.t(`mail.app.move.err.${st.error === 'one_mailbox' ? 'one_mailbox' : 'generic'}`))}</span></p>`;
  else if (!st.items.length) bodyHtml = `<p class="ma-muted">${escHtml(h.t('mail.app.move.none'))}</p>`;
  else {
    const rowsHtml = st.items.map(c => {
      const name = SYSTEM.has(c.role) ? h.t(`mail.app.nav.${c.role}`) : (c.name || c.id);
      const onlyHtml = st.labels && c.kind === 'label' ? ` <button type="button" class="ma-btn ma-ghost" data-mv="label" data-id="${escHtml(c.id)}">${escHtml(h.t('mail.app.move.label_only'))}</button>` : '';
      return `<li><button type="button" class="ma-btn" data-mv="move" data-id="${escHtml(c.id)}">${icon('folder_open')}<span>${escHtml(name)}</span></button>${onlyHtml}</li>`;
    }).join('');
    bodyHtml = `<ul class="ma-mvlist">${rowsHtml}</ul>`;
  }
  return `<div class="ma-modal-box ma-movebox" role="dialog" aria-modal="true" aria-labelledby="ma-mv-t" tabindex="-1">` +
    `<div class="ma-modal-head"><h2 id="ma-mv-t">${escHtml(h.t('mail.app.move.title', { n: st.n || 1 }))}</h2>${closeHtml}</div>${bodyHtml}</div>`;
}

/**
 * `ctx`: `{ doc, root, source, h, toast, apply(action, rows, { target }) }`. `open(rows)` shows the picker for rows of ONE mailbox, asks the
 * provider's folders once per mailbox and calls `apply` on a choice. Returns `{ open, close, state }`.
 */
export function createMover(ctx) {
  const { doc, root, source, h } = ctx;
  const st = { phase: 'loading', items: [], labels: false, error: '', n: 0 };
  const cache = new Map();
  let host = null, rows = [], opener = null, seq = 0;
  const paint = () => { if (!host) return; host.innerHTML = moveHtml(h, st); const b = host.querySelector('[role=dialog]'); if (b && b.focus && !st.focused) { b.focus(); st.focused = true; } };
  function close() {
    if (!host) return false;
    seq++; host.remove(); host = null; st.focused = false;
    if (opener && opener.isConnected && opener.focus) opener.focus();
    return true;
  }
  async function open(list) {
    if (!source.folders || !list || !list.length) return false;
    close();
    const boxes = new Set(list.map(r => r.mailbox));
    rows = list; opener = doc.activeElement; st.n = list.length; st.focused = false; st.items = []; st.error = '';
    host = doc.createElement('div'); host.className = 'ma-modal'; host.id = 'ma-mover';
    host.addEventListener('click', e => {
      if (e.target === host) { close(); return; }
      const b = e.target.closest && e.target.closest('[data-mv]');
      if (!b) return;
      const k = b.dataset.mv;
      if (k === 'close') close();
      else if (k === 'move' || k === 'label') { const target = b.dataset.id, picked = rows; close(); ctx.apply(k, picked, { target }); }
    });
    host.addEventListener('keydown', e => { if (e.key === 'Escape') { e.preventDefault(); close(); } });
    root.appendChild(host);
    if (boxes.size > 1) { st.phase = 'error'; st.error = 'one_mailbox'; paint(); return true; }
    const mailbox = [...boxes][0], my = ++seq;
    st.phase = 'loading'; paint();
    try {
      if (!cache.has(mailbox)) cache.set(mailbox, await source.folders(mailbox));
      if (my !== seq) return true;
      const all = cache.get(mailbox);
      st.items = destinations(all); st.labels = hasLabels(all); st.phase = 'pick';
    } catch { if (my !== seq) return true; cache.delete(mailbox); st.phase = 'error'; st.error = 'generic'; }
    paint();
    return true;
  }
  return { open, close, state: st };
}
