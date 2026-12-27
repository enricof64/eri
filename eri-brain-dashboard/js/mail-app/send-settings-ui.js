// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), settings «Signatures and sending»: per mailbox the signature, the extra addresses it may send as (aliases),
 * the undo window and the person's own «may send» switch. All four already exist on the server (`PATCH /v1/mail/mailboxes/{id}`, the
 * answer of `GET /v1/mail/mailboxes` carries them in `send`); nothing here sends mail, and the operator's own switches (writes, send mode)
 * still decide whether anything can leave. `st.send = { busy, error, saved }`.
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';

export const blankSend = () => ({ busy: '', error: '', saved: '' });
export const MAX_SIGNATURE = 1500;
export const MAX_ALIASES = 10;
export const UNDO_MIN = 5;
export const UNDO_MAX = 30;

/** The accounts this page can edit: a person's own mailboxes that report a `send` block (an agent's mailbox and an imported file have none to set). */
export const editable = accounts => (accounts || []).filter(a => a.owner_kind !== 'agent' && a.kind !== 'file' && a.send && typeof a.send === 'object');

/** Turn the form's raw text into the PATCH body; returns `{ ok, body }` or `{ ok: false, error }`. */
export function readSend(raw) {
  const aliases = String(raw.aliases || '').split(/[\n,;]+/).map(x => x.trim()).filter(Boolean);
  if (aliases.length > MAX_ALIASES) return { ok: false, error: 'alias_count' };
  if (aliases.some(x => !/^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$/.test(x))) return { ok: false, error: 'alias_bad' };
  const signature = String(raw.signature || '').replace(/\r\n/g, '\n').replace(/\u0000/g, '');
  if (signature.length > MAX_SIGNATURE) return { ok: false, error: 'signature_long' };
  const undo = Math.round(Number(raw.undo_s));
  if (!Number.isFinite(undo) || undo < UNDO_MIN || undo > UNDO_MAX) return { ok: false, error: 'undo_range' };
  return { ok: true, body: { signature, aliases: [...new Set(aliases.map(x => x.toLowerCase()))], undo_s: undo, send_enabled: raw.send_enabled === true } };
}

function cardHtml(h, a, ss, hidden) {
  const s = a.send;
  const busy = ss.busy === a.id;
  const state = s.available && s.enabled ? 'on' : (s.operator ? (s.enabled ? 'blocked' : 'off') : 'operator');
  return `<section class="ma-card" data-send-card="${escHtml(a.id)}"><h3>${escHtml(a.label)} <span class="ma-muted">${escHtml(hidden ? '••••••' : a.address)}</span></h3>` +
    `<p class="ma-muted" role="status">${escHtml(h.t(`mail.app.send.state.${state}`))}</p>` +
    `<form class="ma-sendform" data-send-form data-mailbox="${escHtml(a.id)}">` +
    `<label class="ma-field"><span>${escHtml(h.t('mail.app.send.signature'))}</span><textarea data-f="signature" rows="4" maxlength="${Number(MAX_SIGNATURE)}">${escHtml(s.signature || '')}</textarea></label>` +
    `<label class="ma-field"><span>${escHtml(h.t('mail.app.send.aliases'))}</span><textarea data-f="aliases" rows="3" spellcheck="false">${escHtml((s.aliases || []).join('\n'))}</textarea></label>` +
    `<p class="ma-muted">${escHtml(h.t('mail.app.send.aliases_hint', { max: MAX_ALIASES }))}</p>` +
    `<label class="ma-field"><span>${escHtml(h.t('mail.app.send.undo'))}</span><input type="number" data-f="undo_s" min="${Number(UNDO_MIN)}" max="${Number(UNDO_MAX)}" step="1" value="${escHtml(String(s.undo_s || 10))}"></label>` +
    `<label class="ma-switch"><input type="checkbox" data-f="send_enabled"${s.enabled ? ' checked' : ''}${s.operator ? '' : ' disabled'}> <span>${escHtml(h.t('mail.app.send.allow'))}</span></label>` +
    `<p class="ma-muted">${escHtml(h.t('mail.app.send.allow_hint'))}</p>` +
    `<p><button type="submit" class="ma-btn ma-primary"${busy ? ' disabled' : ''}>${icon('check_circle')}<span>${escHtml(h.t('mail.app.send.save'))}</span></button></p></form></section>`;
}

export function sendPageHtml(h, accounts, ss, { hidden = false } = {}) {
  const headHtml = `<div class="ma-set-head"><h2>${escHtml(h.t('mail.app.set.nav.signatures'))}</h2></div>`;
  const list = editable(accounts);
  const errHtml = ss.error ? `<p class="ma-banner" role="alert">${icon('warning')}<span>${escHtml(h.t(`mail.app.send.err.${['alias_count', 'alias_bad', 'signature_long', 'undo_range', 'file_readonly'].includes(ss.error) ? ss.error : 'generic'}`, { max: MAX_ALIASES }))}</span></p>` : '';
  const okHtml = ss.saved ? `<p class="ma-muted" role="status">${escHtml(h.t('mail.app.send.saved'))}</p>` : '';
  const bodyHtml = list.length ? list.map(a => cardHtml(h, a, ss, hidden)).join('') : `<p class="ma-muted">${escHtml(h.t('mail.app.send.none'))}</p>`;
  return `${headHtml}<p class="ma-muted">${escHtml(h.t('mail.app.send.intro'))}</p>${errHtml}${okHtml}${bodyHtml}`;
}

/** Wire the form: `submit(form)` validates, saves and reloads the accounts. */
export function createSendSettings({ st, source, paint, reloadAccounts }) {
  const code = e => String((e && (e.code || (e.data && e.data.error && e.data.error.code))) || '').replace(/^mail\./, '');
  async function submit(form) {
    const ss = st.send, id = form.dataset.mailbox;
    const g = n => form.querySelector(`[data-f="${n}"]`);
    const r = readSend({ signature: g('signature').value, aliases: g('aliases').value, undo_s: g('undo_s').value, send_enabled: g('send_enabled').checked });
    ss.saved = ''; ss.error = '';
    if (!r.ok) { ss.error = r.error; paint(); return; }
    if (!source.saveSend) { ss.error = 'generic'; paint(); return; }
    ss.busy = id; paint();
    try { await source.saveSend(id, r.body); await reloadAccounts(); ss.saved = id; }
    catch (e) { ss.error = code(e) === 'file_readonly' ? 'file_readonly' : 'generic'; }
    ss.busy = ''; paint();
  }
  return { submit };
}
