// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Impostazioni → Aspetto → «Oggi»: which widgets Today shows and in what order (SPEC §835).
 * A checklist with ↑ ↓ buttons (no drag), stored per person in the chat/app prefs as `today_widgets`.
 * The apps only read the pref; settings are made here (web-first).
 */
import { assist } from '../chat/client.js';
import { errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import { checklistRows, isDefault, moveWidget, resolveWidgets, toggleWidget } from '../tabs/today-widgets-model.js';
import { sect } from './core.js';

const prefs = opts => assist('/v1/app/chat/prefs', opts);

function rowHtml(r, i, enabledCount) {
  const name = t(`tab.sistema.today.widget.${r.id}`);
  const btn = (act, glyph, label, disabled) => `<button type="button" class="chat-pin-btn" data-today-act="${escHtml(act)}"`
    + ` data-id="${escHtml(r.id)}" aria-label="${escHtml(label)}" title="${escHtml(label)}"${disabled ? ' disabled' : ''}>${glyph}</button>`;
  const moves = r.on
    ? btn('up', '↑', t('tab.sistema.today.up', { name }), i === 0)
      + btn('down', '↓', t('tab.sistema.today.down', { name }), i === enabledCount - 1) : '';
  return '<li class="chat-pin-row"><span class="chat-pin-name">' + escHtml(name) + '</span>' + moves
    + btn('toggle', r.on ? '★' : '☆', t(r.on ? 'tab.sistema.today.hide' : 'tab.sistema.today.show', { name }), false) + '</li>';
}

/** Draw the section into `el`. */
export async function renderTodayWidgets(el) {
  let enabled;
  try {
    enabled = resolveWidgets((await prefs()).today_widgets);
  } catch (e) {
    el.innerHTML = sect(t('tab.sistema.today.title'),
      `<div class="empty settings-err">${escHtml(t('tab.sistema.today.error', { message: errMessage(e) }))}</div>`);
    return;
  }
  const rows = checklistRows(enabled);
  const listHtml = '<ul class="chat-pin-list" data-today-list>' + rows.map((r, i) => rowHtml(r, i, enabled.length)).join('') + '</ul>';
  const resetHtml = isDefault(enabled) ? ''
    : `<div class="settings-row"><button type="button" class="btn" data-today-act="reset">${escHtml(t('tab.sistema.today.reset'))}</button></div>`;
  el.innerHTML = sect(t('tab.sistema.today.title'),
    `<div class="settings-note">${escHtml(t('tab.sistema.today.intro'))}</div>` + listHtml + resetHtml);

  el.querySelectorAll('[data-today-act]').forEach(b => b.addEventListener('click', async () => {
    const a = b.dataset.todayAct;
    const id = b.dataset.id;
    // «Back to the default set» removes the pref, so a widget added to the default later reaches this person too
    const body = a === 'reset' ? { reset_today_widgets: true }
      : { today_widgets: a === 'up' ? moveWidget(enabled, id, -1) : a === 'down' ? moveWidget(enabled, id, 1) : toggleWidget(enabled, id) };
    try {
      await prefs({ method: 'PUT', body });
      toast(t('tab.sistema.today.saved'));
    } catch (e) {
      toast(errMessage(e));
    }
    renderTodayWidgets(el);
  }));
}
