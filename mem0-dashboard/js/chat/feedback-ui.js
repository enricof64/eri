// SPDX-License-Identifier: AGPL-3.0-only
/**
 * «Non va» dialog (SPEC §152): the optional note, then the automatic
 * diagnosis of that answer (polled while the dialog is open) and its ticket.
 * Pure logic in js/chat/feedback.js; every server string is escaped.
 */
import { t } from '../i18n.js';
import { escHtml, toast, modal } from '../ui.js';
import { feedbackPath, feedbackBody, feedbackView, pending } from './feedback.js';

const POLL_MS = 4000;
const POLL_MAX = 90;          // ~6 minutes with the dialog open; the push arrives anyway

export function openFeedback({ conv, message, assist, errorText }) {
  const path = feedbackPath(conv.id, message.id);
  const bk = modal(`
    <h2 id="chat-fb-h">${escHtml(t('tab.chat.feedback.title'))}</h2>
    <div class="chat-fb-body"><p class="chat-auto-dim">${escHtml(t('tab.chat.feedback.loading'))}</p></div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'chat-fb-h');
  const body = bk.querySelector('.chat-fb-body');
  let polls = 0;
  let timer = null;
  const alive = () => document.body.contains(bk);
  const close = () => { clearTimeout(timer); bk.remove(); };
  bk.addEventListener('keydown', e => { if (e.key === 'Escape') { e.preventDefault(); close(); } });

  const actions = inner => '<div class="chat-form-actions">' + inner + '</div>';
  const closeBtn = `<button type="button" class="btn" data-close>${escHtml(t('common.close'))}</button>`;

  function form(note = '') {
    body.innerHTML = `<form class="chat-form" data-form="feedback">
        <label class="chat-auto-dim" for="chat-fb-note">${escHtml(t('tab.chat.feedback.note_label'))}</label>
        <input id="chat-fb-note" name="note" maxlength="300" value="${escHtml(note)}"
          placeholder="${escHtml(t('tab.chat.feedback.note_placeholder'))}">
        <p class="chat-auto-dim">${escHtml(t('tab.chat.feedback.intro'))}</p>`
      + actions(`<button type="button" class="btn" data-close>${escHtml(t('common.cancel'))}</button>
          <button class="btn btn--primary">${escHtml(t('tab.chat.feedback.send'))}</button>`) + '</form>';
    const input = body.querySelector('input');
    input.focus();
    body.querySelector('form').onsubmit = async e => {
      e.preventDefault();
      try { show(feedbackView(await assist(path, { method: 'POST', body: feedbackBody(input.value) }))); }
      catch (err) { toast(errorText(err)); }
    };
    wire();
  }

  function verdictHtml(v) {
    const row = (k, val) => val ? `<dt>${escHtml(t(`tab.chat.feedback.${k}`))}</dt><dd>${escHtml(val)}</dd>` : '';
    return '<dl class="chat-fb-verdict">'
      + row('what', v.whatWentWrong) + row('cause', v.cause)
      + (v.evidence.length ? `<dt>${escHtml(t('tab.chat.feedback.evidence'))}</dt><dd><ul>`
        + v.evidence.map(x => `<li>${escHtml(x)}</li>`).join('') + '</ul></dd>' : '')
      + row('fix', v.fix)
      + `<dt>${escHtml(t('tab.chat.feedback.kind'))}</dt><dd>${escHtml(t(`tab.chat.feedback.category.${v.category}`))}`
      + ` · ${escHtml(t('tab.chat.feedback.severity_label', { level: t(`tab.chat.feedback.level.${v.severity}`) }))}`
      + ` · ${escHtml(t('tab.chat.feedback.confidence_label', { level: t(`tab.chat.feedback.level.${v.confidence}`) }))}</dd>`
      + '</dl>';
  }

  function show(view) {
    clearTimeout(timer);
    if (!alive()) return;
    if (view.state === 'none') { form(); return; }
    if (pending(view)) {
      body.innerHTML = `<p>${escHtml(t('tab.chat.feedback.pending'))}</p>`
        + (view.note ? `<p class="chat-auto-dim">«${escHtml(view.note)}»</p>` : '') + actions(closeBtn);
      wire();
      if (polls++ < POLL_MAX) timer = setTimeout(load, POLL_MS);
      return;
    }
    if (view.state === 'failed') {
      body.innerHTML = `<p>${escHtml(t('tab.chat.feedback.failed'))}</p>`
        + actions(closeBtn + `<button type="button" class="btn btn--primary" data-retry>${escHtml(t('tab.chat.feedback.retry'))}</button>`);
      body.querySelector('[data-retry]').onclick = () => form(view.note);
      wire();
      return;
    }
    const ticket = view.ticket
      ? t('tab.chat.feedback.ticket', { key: view.ticket.key })
      : view.ticketSkipped === 'no_project' ? t('tab.chat.feedback.no_project') : t('tab.chat.feedback.no_ticket');
    body.innerHTML = (view.verdict ? verdictHtml(view.verdict) : '')
      + `<p class="chat-auto-dim">${escHtml(ticket)}</p>` + actions(closeBtn);
    wire();
  }

  function wire() {
    body.querySelectorAll('[data-close]').forEach(b => { b.onclick = close; });
  }

  async function load() {
    try { show(feedbackView(await assist(path))); }
    catch (e) { if (alive()) { toast(errorText(e)); close(); } }
  }
  load();
}
