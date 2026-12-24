// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail M9, slice 4: the unsubscribe assistant in the reading pane. It SHOWS what the message's own headers offer (the host a
 * one-click would call, or the address a message would go to; never a full link, which may carry a token) and does nothing until the
 * person clicks ONE named method for ONE message. «mailto» only prepares a draft that the person reads and sends like any answer.
 * Per message: `state[mid] = { phase: 'loading'|'offer'|'working'|'done'|'review'|'sending'|'sent'|'error', offer, result, card, error }`.
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';

const KNOWN = ['unsubscribe_unavailable', 'unsubscribe_blocked', 'unsubscribe_bad_url', 'unsubscribe_disabled', 'reply_not_enabled', 'send_off', 'rate'];

export function failText(h, code) {
  const k = String(code || '').replace(/^mail\./, '');
  return h.t(KNOWN.includes(k) ? `mail.app.unsub.err.${k}` : 'mail.app.unsub.err.generic');
}

export function unsubHtml(h, m, ctx) {
  if (!ctx.unsubOn || !m.unsubscribe) return '';
  const a = ctx.unsubs && ctx.unsubs[m.id];
  const midHtml = escHtml(m.id);
  if (!a) return `<p class="ma-unsub"><button type="button" class="ma-btn" data-unsub="open" data-mid="${midHtml}">${icon('unsubscribe')}<span>${escHtml(h.t('mail.app.unsub.open'))}</span></button></p>`;
  const closeHtml = `<button type="button" class="ma-btn" data-unsub="close" data-mid="${midHtml}">${escHtml(h.t('mail.app.unsub.close'))}</button>`;
  let bodyHtml;
  if (a.phase === 'loading' || a.phase === 'working') bodyHtml = `<p class="ma-muted" role="status">${escHtml(h.t('mail.app.unsub.working'))}</p>`;
  else if (a.phase === 'error') bodyHtml = `<p class="ma-banner" role="alert">${icon('warning')}<span>${escHtml(failText(h, a.error))}</span></p><p>${closeHtml}</p>`;
  else if (a.phase === 'done') bodyHtml = `<p role="status">${escHtml(h.t(`mail.app.unsub.result_${['done', 'redirect', 'refused'].includes(a.result.status) ? a.result.status : 'error'}`, { host: a.result.host || '' }))}</p><p>${closeHtml}</p>`;
  else if (a.phase === 'review' || a.phase === 'sending') {
    const c = a.card || {};
    const busyHtml = a.phase === 'sending' ? ' aria-disabled="true"' : '';
    bodyHtml = `<p class="ma-muted">${escHtml(h.t('mail.app.unsub.draft_to', { to: (c.to || []).join(', ') }))}</p>` +
      `<p><button type="button" class="ma-btn ma-primary" data-unsub="send" data-mid="${midHtml}"${busyHtml}>${escHtml(h.t('mail.app.unsub.send'))}</button> ` +
      `<button type="button" class="ma-btn" data-unsub="cancel" data-mid="${midHtml}"${busyHtml}>${escHtml(h.t('mail.app.unsub.cancel'))}</button></p>`;
  } else if (a.phase === 'sent') {
    bodyHtml = `<p role="status">${escHtml(h.t('mail.app.unsub.sent', { to: ((a.card || {}).to || []).join(', ') }))} <button type="button" class="ma-btn" data-unsub="undo" data-mid="${midHtml}">${escHtml(h.t('mail.app.unsub.undo'))}</button> ${closeHtml}</p>`;
  } else {
    const o = a.offer || { methods: [] };
    const rowsHtml = o.methods.map(x => x.method === 'one_click'
      ? `<li><button type="button" class="ma-btn" data-unsub="one_click" data-mid="${midHtml}">${escHtml(h.t('mail.app.unsub.do_one_click', { host: x.host }))}</button><span class="ma-muted"> ${escHtml(h.t('mail.app.unsub.one_click_note'))}</span></li>`
      : `<li><button type="button" class="ma-btn" data-unsub="mailto" data-mid="${midHtml}">${escHtml(h.t('mail.app.unsub.do_mailto', { to: x.to }))}</button><span class="ma-muted"> ${escHtml(h.t('mail.app.unsub.mailto_note'))}</span></li>`).join('');
    const onlyHtml = !o.methods.length ? `<p class="ma-muted">${escHtml(h.t(o.link_only ? 'mail.app.unsub.link_only' : 'mail.app.unsub.none', { host: o.host || '' }))}</p>` : '';
    bodyHtml = `<ul class="ma-unsub-list">${rowsHtml}</ul>${onlyHtml}<p>${closeHtml}</p>`;
  }
  return `<section class="ma-unsub-panel" data-unsub-panel aria-label="${escHtml(h.t('mail.app.unsub.open'))}">${bodyHtml}</section>`;
}

export function createUnsubs({ source, repaint, toast, t }) {
  const state = {};
  const set = (mid, v) => { state[mid] = v; repaint(); };
  const code = e => (e && (e.code || (e.data && e.data.error && e.data.error.code))) || '';
  const api = () => source.unsubscribe;

  async function open(box, mid) {
    set(mid, { phase: 'loading', box });
    try { set(mid, { phase: 'offer', box, offer: await api().offer(box, mid) }); }
    catch (e) { set(mid, { phase: 'error', box, error: code(e) }); }
  }
  async function run(mid, method) {
    const cur = state[mid];
    if (!cur) return;
    set(mid, { ...cur, phase: 'working' });
    try {
      const d = await api().run(cur.box, mid, method);
      if (method === 'mailto') set(mid, { ...cur, phase: 'review', card: { ...(d.card || {}), id: d.card_id || (d.card && d.card.id), nonce: d.nonce } });
      else set(mid, { ...cur, phase: 'done', result: { status: d.status, host: d.host } });
    } catch (e) { set(mid, { ...cur, phase: 'error', error: code(e) }); }
  }
  async function send(mid) {
    const cur = state[mid];
    if (!cur || cur.phase !== 'review') return;
    set(mid, { ...cur, phase: 'sending' });
    try { await api().send(cur.card); set(mid, { ...cur, phase: 'sent' }); }
    catch (e) { set(mid, { ...cur, phase: 'error', error: code(e) }); }
  }
  async function undo(mid) {
    const cur = state[mid];
    if (!cur || cur.phase !== 'sent') return;
    try { await api().undo(cur.card); toast(t('mail.app.unsub.undone')); delete state[mid]; repaint(); } catch { toast(t('mail.app.unsub.undo_late')); }
  }
  async function cancel(mid) {
    const cur = state[mid];
    delete state[mid]; repaint();
    if (cur && cur.card && cur.card.id && cur.phase === 'review') { try { await api().discard(cur.card); } catch { /* it expires by itself */ } }
  }

  /** A click on one of the controls; true when it was one. */
  function click(el, th) {
    const a = el && el.dataset && el.dataset.unsub;
    if (!a) return false;
    const mid = el.dataset.mid;
    if (!api()) return true;
    if (a === 'open') open((th && th.mailbox) || '', mid);
    else if (a === 'one_click' || a === 'mailto') run(mid, a);
    else if (a === 'send') send(mid);
    else if (a === 'undo') undo(mid);
    else if (a === 'cancel') cancel(mid);
    else if (a === 'close') { delete state[mid]; repaint(); }
    return true;
  }
  return { state, click };
}
