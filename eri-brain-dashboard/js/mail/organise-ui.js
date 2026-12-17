// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail, organising and writing from the client (SPEC §941.7, §941.5E): the toolbar of a message (archive, trash, spam, star,
 * read, Reply, Reply all, Forward), the toast with Undo, the composer (a card of the card store: its own routes check and send,
 * with their 10 second undo window) and the writing assistant (proposals the person accepts, never a send).
 *
 * The toolbar exists only when the server says this mailbox can be organised (all three conditions); otherwise the page says why in
 * a sentence. Permanent delete is not offered anywhere: «trash» is the most. Everything the assistant returns goes in as text.
 */
import * as O from './organise-model.js';

export function createOrganise({ h, t, client, win, getBox, getMailbox, afterAction = () => {}, cards = null, redraw = () => {} }) {
  const { el, icon } = h;
  const st = { toast: null, busy: false, composer: null, threadAssist: false, assist: { open: false, task: 'draft', busy: false, out: null, error: '' }, error: '' };
  let toastTimer = null;
  const errCode = e => String((e && e.code) || '').replace('mail.', '').replace('too_many', 'toomany');   // `_many` would read as a plural form
  const known = e => (['write_disabled', 'write_off', 'write_unsupported', 'scope_needed', 'reply_not_enabled', 'unsupported', 'rate', 'undo_done', 'undo_missing', 'ai_cloud_off', 'needs_index', 'toomany', 'idempotency_mismatch'].includes(errCode(e)) ? errCode(e) : 'generic');
  const errText = (e, assist = false) => (assist ? t(`tab.posta.assist.error.${known(e)}`) : t(`tab.posta.org.error.${known(e)}`));

  async function run(action, item) {
    if (st.busy) return;
    st.busy = true; st.error = ''; redraw();
    try {
      const key = `${action}-${item.id}-${Date.now().toString(36)}`;
      const ans = await client.actions(getMailbox(), O.opsFor(action, item), key);
      const f = O.toastFacts(O.opFor(action, item), ans);
      st.toast = f;
      win.clearTimeout(toastTimer);
      toastTimer = win.setTimeout(() => { st.toast = null; redraw(); }, 12000);
      afterAction(action, item, ans);
    } catch (e) { st.error = errText(e); }
    st.busy = false; redraw();
  }
  async function undo() {
    if (!st.toast || !st.toast.undo) return;
    const id = st.toast.undo;
    st.toast = null; st.busy = true; redraw();
    try { await client.undo(getMailbox(), id); afterAction('undo', null, null); } catch (e) { st.error = errText(e); }
    st.busy = false; redraw();
  }

  async function openCompose(mode, messageId, prefill = {}) {
    st.error = '';
    try {
      const r = await client.compose(getMailbox(), { mode, message_id: messageId || undefined, body: prefill.body || undefined, subject: prefill.subject || undefined });
      st.composer = { id: r.card_id, nonce: r.nonce, mode, messageId: messageId || '' };
      st.assist.out = null;
    } catch (e) { st.composer = null; st.error = errText(e); }
    redraw();
  }

  function toolbar(item) {
    const box = getBox();
    const bar = el('div', { class: 'pm-toolbar', role: 'toolbar', 'aria-label': t('tab.posta.org.toolbar') });
    const compose = (mode, key, ic) => el('button', { type: 'button', class: 'btn', disabled: st.busy ? '' : null, onclick: () => openCompose(mode, item.id), title: t(`tab.posta.org.${key}`) }, icon(ic), t(`tab.posta.org.${key}`));
    bar.appendChild(compose('reply', 'reply', 'mail'));
    bar.appendChild(compose('reply_all', 'reply_all', 'mail'));
    bar.appendChild(compose('forward', 'forward', 'open_in_new'));
    bar.appendChild(el('button', { type: 'button', class: 'btn', 'aria-expanded': st.threadAssist ? 'true' : 'false', onclick: () => { st.threadAssist = !st.threadAssist; redraw(); } }, icon('auto_awesome'), t('tab.posta.assist.toggle')));
    if (O.canOrganise(box)) {
      for (const a of O.ACTIONS) {
        const op = O.opFor(a.id, item);
        bar.appendChild(el('button', { type: 'button', class: 'btn pm-iconbtn', disabled: st.busy ? '' : null, title: t(`tab.posta.org.op.${op}`), 'aria-label': t(`tab.posta.org.op.${op}`), onclick: () => run(a.id, item) }, icon(a.icon)));
      }
    } else {
      const why = O.organiseWhy(box);
      if (why) bar.appendChild(el('span', { class: 'pm-note', text: t(`tab.posta.org.why.${why}`) }));
    }
    return bar;
  }

  function notice() {
    const out = [];
    if (st.error) out.push(el('div', { class: 'pm-error', role: 'alert', text: st.error }));
    if (st.toast) {
      const f = st.toast;
      out.push(el('div', { class: 'pm-toast', role: 'status' }, t('tab.posta.org.done', { op: t(`tab.posta.org.op.${f.op}`), n: f.applied }) + (f.failed ? ' ' + t('tab.posta.org.failed', { n: f.failed }) : ''),
        f.undo ? el('button', { type: 'button', class: 'btn', onclick: undo, text: t('tab.posta.org.undo') }) : null));
    }
    return out;
  }

  // ── the composer: the card of the card store, mounted by its own UI ──────────
  function composer() {
    const c = st.composer;
    if (!c) return null;
    const slot = el('div', { class: 'mail-card-slot', 'data-mail-card': c.id, 'data-nonce': c.nonce });
    const wrap = el('section', { class: 'pm-composer', 'aria-label': t('tab.posta.org.composer') },
      el('div', { class: 'pm-actions' }, el('button', { type: 'button', class: 'btn', onclick: () => { st.assist.open = !st.assist.open; redraw(); }, 'aria-expanded': st.assist.open ? 'true' : 'false', text: t('tab.posta.assist.toggle') }),
        el('button', { type: 'button', class: 'btn', onclick: () => { st.composer = null; redraw(); }, text: t('tab.posta.org.close') })), slot);
    if (st.assist.open) wrap.appendChild(assistPanel());
    if (cards && cards.mount) win.setTimeout(() => cards.mount(wrap, cards.deps), 0);
    return wrap;
  }

  // ── the assistant ─────────────────────────────────────────────────────────
  async function ask(task, instruction, draft, ctx) {
    const a = st.assist;
    a.busy = true; a.error = ''; a.out = null; redraw();
    try {
      a.out = O.proposalFacts(await client.assist(getMailbox(), { task, message_id: ctx.messageId || undefined, thread_id: ctx.threadId || undefined, draft: draft || '', instruction: instruction || '' }));
    } catch (e) { a.error = errText(e, true); }
    a.busy = false; redraw();
  }
  function assistPanel(ctxIn) {
    const ctx = ctxIn || { messageId: st.composer ? st.composer.messageId : '', threadId: '' };
    const a = st.assist;
    const instr = el('input', { class: 'input', type: 'text', maxlength: '400', 'aria-label': t('tab.posta.assist.instruction'), placeholder: t('tab.posta.assist.instruction') });
    const draft = el('textarea', { class: 'input', rows: '4', maxlength: '8000', 'aria-label': t('tab.posta.assist.draft'), placeholder: t('tab.posta.assist.draft_hint') });
    const sel = el('select', { class: 'input', 'aria-label': t('tab.posta.assist.task'), onchange: e => { a.task = e.target.value; redraw(); } },
      O.ASSIST_TASKS.map(k => el('option', { value: k, selected: a.task === k ? '' : null, text: t(`tab.posta.assist.t.${k}`) })));
    const panel = el('div', { class: 'pm-assist', role: 'region', 'aria-label': t('tab.posta.assist.title') }, el('h4', { text: t('tab.posta.assist.title') }), el('p', { class: 'pm-note', text: t('tab.posta.assist.hint') }), sel,
      O.needsDraft(a.task) ? draft : null, a.task === 'translate' || a.task === 'draft' || a.task === 'lengthen' ? instr : null,
      el('button', { type: 'button', class: 'btn btn-primary', disabled: a.busy ? '' : null, onclick: () => ask(a.task, instr.value, draft.value, ctx), text: t('tab.posta.assist.go') }));
    if (a.busy) panel.appendChild(el('div', { class: 'empty', role: 'status' }, el('div', { class: 'spinner' })));
    if (a.error) panel.appendChild(el('div', { class: 'pm-error', role: 'alert', text: a.error }));
    if (a.out) {
      if (a.out.model) panel.appendChild(el('p', { class: 'pm-note', text: t(a.out.model.local ? 'tab.posta.assist.model_local' : 'tab.posta.assist.model_cloud', { name: a.out.model.name }) }));
      if (!a.out.items.length) panel.appendChild(el('div', { class: 'empty', text: t('tab.posta.assist.none') }));
      for (const p of a.out.items) {
        panel.appendChild(el('article', { class: 'pm-proposal' }, p.label ? el('h5', { text: p.label }) : null, el('div', { class: 'pm-text', text: p.kind === 'owed' ? `${(p.from && (p.from.name || p.from.addr)) || ''} · ${p.date.slice(0, 10)}` : p.text }),
          p.kind === 'owed' ? el('div', { class: 'pm-note', text: p.subject || '' })
            : el('div', { class: 'pm-actions' }, p.kind === 'summary' ? null : el('button', { type: 'button', class: 'btn', onclick: () => openCompose(st.composer ? st.composer.mode : 'new', st.composer ? st.composer.messageId : '', { body: p.text + '\n\n', subject: p.subject }), text: t('tab.posta.assist.use') }),
              el('button', { type: 'button', class: 'btn', onclick: () => { try { win.navigator.clipboard.writeText(p.text); } catch { /* the text stays on screen */ } }, text: t('tab.posta.assist.copy') }))));
      }
    }
    return panel;
  }

  /** The assistant under the toolbar, about the open conversation (summary, reply options, who owes me an answer). */
  const threadAssist = item => (st.threadAssist ? assistPanel({ messageId: item.id, threadId: item.thread_id || '' }) : null);

  return { toolbar, notice, composer, assistPanel, threadAssist, openCompose, run, undo, state: st };
}
