// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client): write a message. The server pre-fills a card of the card store (`POST /v1/mail/mailboxes/{id}/compose`:
 * recipients, subject, quote, signature, the identity the mail was addressed to) and the card's own UI (js/chat/mail-card-ui.js, the
 * same one the chat and the classic Posta use) does the rest: check, «Help me write», Send with its undo window, Save to drafts. This
 * module only opens a dialog, asks for the card and mounts it. It never sends anything itself, and a card only ever sends on the
 * person's own click.
 *
 * Offered only when the page has a way to mount cards (`deps.cards`) AND the person has at least one mailbox that may send (their own
 * switch on, the operator's released, the provider allowing it): otherwise the buttons keep saying «coming soon».
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';

export const MODES = ['new', 'reply', 'reply_all', 'forward'];

/** A mailbox of the person's that can write right now. */
export const canWrite = a => !!(a && a.owner_kind !== 'agent' && a.kind !== 'file' && a.send && a.send.available && a.send.enabled);
export const writable = accounts => (accounts || []).filter(canWrite);

/** Which mailbox a new message starts from: the one being looked at when it can write, else the only one that can; `null` when none or several (the person picks). */
export function pickMailbox(accounts, preferred = '') {
  const w = writable(accounts);
  if (preferred && w.some(a => a.id === preferred)) return preferred;
  return w.length === 1 ? w[0].id : null;
}

const ERRORS = ['reply_not_enabled', 'unsupported', 'file_readonly', 'write_off', 'write_disabled', 'not_found', 'bad_ids', 'rate'];
export const errorKey = e => {
  const c = String((e && (e.code || (e.data && e.data.error && e.data.error.code))) || '').replace(/^mail\./, '');
  return ERRORS.includes(c) ? c : 'generic';
};

export function composerHtml(h, st) {
  const title = h.t(`mail.app.write.title.${MODES.includes(st.mode) ? st.mode : 'new'}`);
  const closeHtml = `<button type="button" class="ma-icon-btn" data-cmp="close" aria-label="${escHtml(h.t('mail.app.close'))}">${icon('close')}</button>`;
  let bodyHtml;
  if (st.phase === 'pick') {
    const btnsHtml = st.choices.map(a => `<button type="button" class="ma-btn" data-cmp="from" data-id="${escHtml(a.id)}">${escHtml(a.label)} <span class="ma-muted">${escHtml(st.hidden ? '••••••' : a.address)}</span></button>`).join(' ');
    bodyHtml = `<p class="ma-muted">${escHtml(h.t('mail.app.write.pick'))}</p><p>${btnsHtml}</p>`;
  } else if (st.phase === 'loading') bodyHtml = `<p class="ma-muted" role="status">${escHtml(h.t('mail.app.write.loading'))}</p>`;
  else if (st.phase === 'error') bodyHtml = `<p class="ma-banner" role="alert">${icon('warning')}<span>${escHtml(h.t(`mail.app.write.err.${errorKey({ code: st.error })}`))}</span></p>`;
  else bodyHtml = `<div class="mail-card-slot" data-mail-card="${escHtml(st.card.id)}" data-nonce="${escHtml(st.card.nonce)}"></div>`;
  return `<div class="ma-modal-box ma-composer" role="dialog" aria-modal="true" aria-labelledby="ma-cmp-t" tabindex="-1">` +
    `<div class="ma-modal-head"><h2 id="ma-cmp-t">${escHtml(title)}</h2>${closeHtml}</div>${bodyHtml}</div>`;
}

/**
 * `ctx`: `{ doc, root, source, h, toast, loadCards(), accounts(), current(), hidden() }`. `loadCards()` resolves to `{ mount, deps }` (the card UI)
 * or rejects. Returns `{ open({mode, mailbox, messageId}), close(), state }`.
 */
export function createComposer(ctx) {
  const { doc, root, source, h } = ctx;
  const st = { open: false, phase: 'loading', mode: 'new', error: '', choices: [], card: null, hidden: false };
  let host = null, opener = null, seq = 0;
  const paint = () => {
    if (!host) return;
    st.hidden = !!(ctx.hidden && ctx.hidden());
    host.innerHTML = composerHtml(h, st);
    if (st.phase === 'card' && st.cards) st.cards.mount(host, st.cards.deps);
    const box = host.querySelector('[role=dialog]');
    if (box && box.focus && !st.focused) { box.focus(); st.focused = true; }
  };
  function close() {
    if (!host) return false;
    const card = host.querySelector && host.querySelector('.mail-card');
    // a message inside its undo window keeps its dialog: closing would hide the Undo button
    if (card && card.dataset && (card.dataset.state === 'sending' || card.dataset.state === 'dispatching')) { if (ctx.toast) ctx.toast(h.t('mail.app.write.busy')); return false; }
    seq++; host.remove(); host = null; st.open = false; st.card = null; st.cards = null; st.focused = false;
    if (opener && opener.isConnected && opener.focus) opener.focus();
    return true;
  }
  async function start(mode, mailbox, messageId) {
    const my = ++seq;
    st.phase = 'loading'; st.error = ''; paint();
    try {
      const cards = await ctx.loadCards();
      const r = await source.compose(mailbox, { mode, message_id: messageId || undefined });
      if (my !== seq) return;
      if (!r || !r.card_id || !r.nonce) throw Object.assign(new Error('compose'), { code: 'generic' });
      st.cards = cards; st.card = { id: r.card_id, nonce: r.nonce }; st.phase = 'card';
    } catch (e) {
      if (my !== seq) return;
      st.phase = 'error'; st.error = errorKey(e);
    }
    paint();
  }
  function open({ mode = 'new', mailbox = '', messageId = '' } = {}) {
    if (!source.compose || !ctx.loadCards || !MODES.includes(mode)) return false;
    close();
    opener = doc.activeElement;
    const accounts = ctx.accounts();
    st.mode = mode; st.open = true; st.focused = false; st.choices = []; st.card = null;
    host = doc.createElement('div'); host.className = 'ma-modal'; host.id = 'ma-composer';
    host.addEventListener('click', e => {
      if (e.target === host) { close(); return; }
      const b = e.target.closest && e.target.closest('[data-cmp]');
      if (!b) return;
      if (b.dataset.cmp === 'close') close();
      else if (b.dataset.cmp === 'from') start(st.mode, b.dataset.id, '');
    });
    host.addEventListener('keydown', e => { if (e.key === 'Escape') { e.preventDefault(); close(); } });
    root.appendChild(host);
    if (mode === 'new') {
      const from = pickMailbox(accounts, mailbox);
      if (from) start('new', from, '');
      else { st.choices = writable(accounts); st.phase = st.choices.length ? 'pick' : 'error'; st.error = st.choices.length ? '' : 'reply_not_enabled'; paint(); }
    } else start(mode, mailbox, messageId);
    return true;
  }
  return { open, close, state: st };
}
