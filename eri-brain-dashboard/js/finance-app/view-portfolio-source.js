// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), Settings: where YOUR investments are read from, your portfolio app (the default) or ERI's own portfolio.
 * Separate from the bank-data source. The change is a card on the phone: this screen only asks for it (`POST /v1/finance/portfolio/source`),
 * nothing happens until «Approve». Nothing is copied, moved or deleted either way, and going back is the same action.
 * When the comparison is not finished the person may switch anyway with a written reason (at least ten characters): the card says so loudly
 * and the server records it. The server's own switch of the feature is never overridable, so then the screen only says it is off.
 * The card shows only when the server offers the portfolio (`native/portfolio/status` answers `enabled`); every sentence is worded here.
 */
import { escHtml } from '../finance/esc.js';
import { cardHtml } from './parts.js';
import { field } from './cash-parts.js';

export const MIN_REASON = 10;

/** What the screen needs from a `native/portfolio/status` read, or null when the server does not offer the native portfolio. */
export function sourceModel(st) {
  if (!st || typeof st !== 'object' || st.enabled !== true) return null;
  const can = (st.can_switch && st.can_switch.native) || {};
  const pr = can.probation_days || {};
  return {
    source: st.source === 'native' ? 'native' : 'wrapper',
    override: st.override === true,
    ready: can.ok === true,
    overridable: can.overridable === true,
    streak: Number(pr.streak) || 0,
    required: Number(pr.required) || 30,
  };
}

/** The body of the request for what the form says, or null when it must not be sent (too short a reason, nothing to switch to). */
export function sourceBody(m, reason) {
  if (!m) return null;
  if (m.source === 'native') return { source: 'wrapper' };
  if (m.ready) return { source: 'native' };
  const r = String(reason || '').trim();
  if (!m.overridable || r.length < MIN_REASON) return null;
  return { source: 'native', override_reason: r.slice(0, 200) };
}

/** A stable word for a failed request. */
export function sourceFailure(e) {
  const status = Number(e && e.status) || 0;
  if (status === 409) return 'notready';
  if (status === 422) return 'invalid';
  if (status === 403) return 'cards';
  if (status === 404) return 'off';
  return 'error';
}

export function sourceCardHtml(h, m, msg) {
  if (!m) return '';
  const live = `<p class="fa-live-msg" id="fa-src-msg" role="status" aria-live="polite"${msg ? ` data-kind="${escHtml(msg.kind)}"` : ''}>${msg ? escHtml(h.t(msg.key)) : ''}</p>`;
  let body;
  if (m.source === 'native') {
    body = `<p>${escHtml(h.t(m.override ? 'finance.src.now.native_override' : 'finance.src.now.native'))}</p>` +
      `<form class="fa-form" data-src-form="back"><div class="fa-fields"><button type="submit" class="fa-btn">${escHtml(h.t('finance.src.back'))}</button></div></form>`;
  } else if (m.ready) {
    body = `<p>${escHtml(h.t('finance.src.now.wrapper'))}</p><p class="fa-muted">${escHtml(h.t('finance.src.ready'))}</p>` +
      `<form class="fa-form" data-src-form="go"><div class="fa-fields"><button type="submit" class="fa-btn fa-btn-primary">${escHtml(h.t('finance.src.go'))}</button></div></form>`;
  } else if (m.overridable) {
    const days = escHtml(h.t('finance.src.progress', { streak: m.streak, required: m.required }));
    body = `<p>${escHtml(h.t('finance.src.now.wrapper'))}</p><p class="fa-muted">${String(days)}</p>` +
      `<form class="fa-form" data-src-form="override"><div class="fa-fields"><label>${escHtml(h.t('finance.src.reason.label'))}` +
      `<textarea name="reason" rows="2" maxlength="200" minlength="${String(MIN_REASON)}" aria-describedby="fa-src-hint"></textarea></label></div>` +
      `<p class="fa-muted" id="fa-src-hint">${escHtml(h.t('finance.src.reason.hint', { min: MIN_REASON }))}</p>` +
      `<div class="fa-fields"><button type="submit" class="fa-btn">${escHtml(h.t('finance.src.override'))}</button></div></form>`;
  } else {
    body = `<p>${escHtml(h.t('finance.src.now.wrapper'))}</p><p class="fa-muted">${escHtml(h.t('finance.src.na'))}</p>`;
  }
  return cardHtml({ id: 'fa-src', title: h.t('finance.src.title'), bodyHtml: `${String(body)}<p class="fa-note">${escHtml(h.t('finance.src.note'))}</p>${String(live)}` });
}

/** Wire the forms of the card. `deps`: { client, say(kind, key), reload() }. */
export function wireSource(card, m, deps) {
  const form = card.querySelector ? card.querySelector('[data-src-form]') : null;
  if (!form || !m) return;
  form.addEventListener('submit', async e => {
    e.preventDefault();
    const body = sourceBody(m, field(form, 'reason'));
    if (!body) { deps.say('error', 'finance.src.msg.reason'); deps.reload(); return; }
    form.querySelectorAll('button').forEach(b => { b.disabled = true; });
    try {
      const r = await deps.client.portfolioSource(body);
      deps.say('ok', r && r.status === 'no_change' ? 'finance.src.msg.nochange' : 'finance.src.msg.pending');
    } catch (err) {
      if (err && err.name === 'AbortError') throw err;
      deps.say('error', `finance.src.msg.fail.${sourceFailure(err)}`);
    }
    deps.reload();
  });
}
