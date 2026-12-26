// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail M9, slice 1b: answering a calendar invitation from the reading pane. Three steps, and only the last one is the person's
 * click that sends: the answer button makes a DRAFT card on the server (nothing leaves), the person reads who it goes to and what it
 * says, and «Send answer» is the same send as any message (the server gives it the usual undo window). Cancel throws the draft away.
 * Per message: `state[mid] = { phase: 'making'|'review'|'sending'|'sent'|'error', response, card, error }`.
 */

export const PHASES = ['making', 'review', 'sending', 'sent', 'error'];

/** The words of a refusal the server gives with a stable code; anything else is the general sentence. */
export function failText(h, code) {
  const known = ['invite_cancelled', 'invite_not_invited', 'invite_organizer_differs', 'invite_occurrence', 'invite_not_request', 'invite_no_organizer', 'invite_none', 'reply_not_enabled', 'invites_disabled', 'send_off', 'rate'];
  const k = String(code || '').replace(/^mail\./, '');
  return h.t(known.includes(k) ? `mail.app.invite.err.${k}` : 'mail.app.invite.err.generic');
}

export function createAnswers({ source, repaint, toast, t, win }) {
  const state = {};
  const errCode = e => (e && (e.code || (e.data && e.data.error && e.data.error.code))) || '';
  const set = (mid, v) => { state[mid] = v; repaint(); };

  async function prepare(box, mid, response) {
    set(mid, { phase: 'making', response });
    try {
      const d = await source.inviteAnswer.prepare(box, mid, response);
      set(mid, { phase: 'review', response, card: { ...(d.card || {}), id: d.card_id || (d.card && d.card.id), nonce: d.nonce } });
    } catch (e) { set(mid, { phase: 'error', response, error: errCode(e) }); }
  }

  async function send(mid) {
    const cur = state[mid];
    if (!cur || cur.phase !== 'review') return;
    set(mid, { ...cur, phase: 'sending' });
    try {
      const d = await source.inviteAnswer.send(cur.card);
      const c = (d && d.card) || {};
      set(mid, { ...cur, phase: 'sent', card: { ...cur.card, state: c.state, window_s: c.window_s || cur.card.window_s || 0 } });
    } catch (e) { set(mid, { ...cur, phase: 'error', error: errCode(e) }); }
  }

  async function undo(mid) {
    const cur = state[mid];
    if (!cur || cur.phase !== 'sent') return;
    try { await source.inviteAnswer.undo(cur.card); toast(t('mail.app.invite.undone')); delete state[mid]; repaint(); }
    catch { toast(t('mail.app.invite.undo_late')); }
  }

  async function cancel(mid) {
    const cur = state[mid];
    delete state[mid];
    repaint();
    if (cur && cur.card && cur.card.id && cur.phase === 'review') { try { await source.inviteAnswer.discard(cur.card); } catch { /* it expires by itself */ } }
  }

  /** Handle a click on one of the answer controls; true when it was one. `th` is the open thread (its mailbox). */
  function click(el, th) {
    const a = el && el.dataset && el.dataset.inv;
    if (!a) return false;
    const mid = el.dataset.mid;
    if (a === 'answer') { if (source.inviteAnswer && el.dataset.resp) prepare((th && th.mailbox) || el.dataset.mailbox || '', mid, el.dataset.resp); }
    else if (a === 'send') send(mid);
    else if (a === 'undo') undo(mid);
    else if (a === 'cancel' || a === 'dismiss') cancel(mid);
    return true;
  }

  return { state, click, prepare, send, undo, cancel };
}
