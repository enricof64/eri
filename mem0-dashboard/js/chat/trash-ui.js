// SPDX-License-Identifier: AGPL-3.0-only
/**
 * «Cestino» (SPEC §74): the chats deleted in the last TRASH_RETENTION_DAYS
 * and, for a chat view in a work space (`space`, SPEC §131: the space of the
 * conversations on screen), that space's tickets and comments the person may restore.
 * Restore, delete forever, «Svuota cestino». Chats through brain-assist
 * (js/chat/client.js), tickets through mem0-api (js/api.js, the space in the
 * path). Pure logic in js/chat/trash.js. Every server string is escaped.
 */
import { t } from '../i18n.js';
import { escHtml, toast, modal } from '../ui.js';
import { api } from '../api.js';
import { assist } from './client.js';
import { chatRows, ticketRows, routes, daysLeft } from './trash.js';

export function openTrashPanel({ errorText, onChange, space = null }) {
  const bk = modal(`
    <div class="chat-auto">
      <div class="chat-auto-head">
        <h2 id="chat-trash-h">${escHtml(t('tab.chat.trash.title'))}</h2>
        <button type="button" class="chat-icon" data-close aria-label="${escHtml(t('common.close'))}"
          title="${escHtml(t('common.close'))}">✕</button>
      </div>
      <div class="chat-auto-body"></div>
    </div>`);
  const m = bk.querySelector('.modal');
  m.setAttribute('aria-labelledby', 'chat-trash-h');
  m.classList.add('modal--wide');
  bk.querySelector('[data-close]').onclick = () => bk.remove();
  bk.addEventListener('keydown', e => { if (e.key === 'Escape') { e.preventDefault(); bk.remove(); } });
  bk.querySelector('[data-close]').focus();
  const body = bk.querySelector('.chat-auto-body');
  const ws = space && space.id ? space : null;
  // The chat bin of the view's space: named on each call, never borrowed.
  const chat = (path, o = {}) => assist(path, ws ? { ...o, spaceId: ws.id } : o);
  const st = { chats: [], tickets: [], days: 30, loaded: false };
  const fail = e => toast(errorText(e));

  async function load() {
    try {
      const d = await chat('/v1/history/trash');
      st.chats = chatRows(d);
      st.days = Number(d.retention_days) || 30;
    } catch (e) { fail(e); st.chats = []; }
    if (ws) {
      try { st.tickets = ticketRows(await api(`/v1/spaces/${encodeURIComponent(ws.id)}/trash`, { space: false })); }
      catch (e) { st.tickets = []; if (e && e.status !== 503) fail(e); }
    }
    st.loaded = true;
    render();
  }

  const left = r => {
    const n = daysLeft(r.purgeAfter);
    return n === null ? '' : t('tab.chat.trash.days_left', { count: n });
  };
  const row = r => `<li class="chat-auto-item">
      <div class="chat-auto-row"><strong>${escHtml(r.title || t('tab.chat.untitled'))}</strong></div>
      <div class="chat-auto-dim">${escHtml(t(`tab.chat.trash.kind.${r.kind}`))} · ${escHtml(left(r))}</div>
      <div class="chat-form-actions chat-auto-actions">
        <button type="button" class="btn" data-a="restore" data-k="${escHtml(r.kind)}" data-id="${escHtml(r.id)}">${escHtml(t('tab.chat.trash.restore'))}</button>
        <button type="button" class="btn btn--danger" data-a="purge" data-k="${escHtml(r.kind)}" data-id="${escHtml(r.id)}">${escHtml(t('tab.chat.trash.purge'))}</button>
      </div></li>`;

  function render() {
    if (!bk.isConnected) return;
    const rows = [...st.chats, ...st.tickets];
    let html = `<p class="chat-auto-dim">${escHtml(t('tab.chat.trash.note', { n: st.days }))}</p>`;
    if (!st.loaded) html += `<p class="chat-auto-empty">${escHtml(t('tab.chat.loading'))}</p>`;
    else if (!rows.length) html += `<p class="chat-auto-empty">${escHtml(t('tab.chat.trash.empty'))}</p>`;
    else {
      html += '<ul class="chat-auto-list">' + rows.map(row).join('') + '</ul>';
      html += `<div class="chat-form-actions"><button type="button" class="btn btn--danger" data-a="empty">${escHtml(t('tab.chat.trash.empty_all'))}</button></div>`;
    }
    body.innerHTML = html;
  }

  async function call(kind, path, method) {
    return kind === 'chat' ? chat(path, { method }) : api(path, { method, space: false });
  }

  body.addEventListener('click', async e => {
    const b = e.target.closest('button[data-a]');
    if (!b) return;
    const a = b.dataset.a;
    try {
      if (a === 'empty') {
        if (!confirm(t('tab.chat.trash.empty_confirm'))) return;
        await chat('/v1/history/trash', { method: 'DELETE' });
        if (ws && st.tickets.length) await api(`/v1/spaces/${encodeURIComponent(ws.id)}/trash`, { method: 'DELETE', space: false });
        toast(t('tab.chat.trash.emptied'));
      } else {
        const r = [...st.chats, ...st.tickets].find(x => x.id === b.dataset.id && x.kind === b.dataset.k);
        if (!r) return;
        const p = routes(r, ws && ws.id);
        if (a === 'restore') {
          await call(r.kind, p.restore, 'POST');
          toast(t('tab.chat.trash.restored'));
        } else {
          if (!confirm(t('tab.chat.trash.purge_confirm', { title: r.title || t('tab.chat.untitled') }))) return;
          await call(r.kind, p.purge, 'DELETE');
          toast(t('tab.chat.trash.purged'));
        }
      }
      if (onChange) onChange();
      load();
    } catch (err) { fail(err); }
  });

  render();
  load();
}
