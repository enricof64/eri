// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The «Tasks» card of a project page: the person's own open tasks filed under the project, a tick to finish one and a
 * field to file a new one here. The same routes as the Task tab (`GET /v1/items?type=task&project=`, `POST /v1/tasks/`,
 * `PATCH /v1/tasks/{ref}`); the tasks stay personal even in a shared work project (the server reads only the caller's store).
 */
import { api, errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import { listQuery, refOf, dueDay, tasksOnly } from './project-tasks-model.js';

const enc = encodeURIComponent;

/** The rows of the card; `items` are `GET /v1/items` task rows. Pure. */
export function rowsHtml(items) {
  if (!items.length) return `<div class="wk-empty">${escHtml(t('tab.progetti.tasks_empty'))}</div>`;
  return '<div class="wk-list">' + items.map(i => {
    const ref = refOf(i);
    const due = dueDay(i) ? `<span class="wk-row-meta">${escHtml(dueDay(i))}</span>` : '';
    return `<div class="wk-row wk-row--static"><input type="checkbox" data-ptask-done="${escHtml(ref)}" aria-label="${escHtml(t('tab.progetti.tasks_done', { title: i.title || '' }))}">`
      + `<span class="wk-row-main"><span class="wk-row-title">${escHtml(i.title || '')}</span>` + due + '</span></div>';
  }).join('') + '</div>';
}

export function formHtml() {
  return `<form class="wk-ptasks-add" data-ptask-form><input type="text" data-ptask-input maxlength="500" placeholder="${escHtml(t('tab.progetti.tasks_add_hint'))}" aria-label="${escHtml(t('tab.progetti.tasks_add_hint'))}">`
    + `<button type="submit" class="wk-btn">${escHtml(t('tab.progetti.tasks_add'))}</button></form>`;
}

/** Fills `el` (a card body) and keeps it alive: load, add, tick. `onCount(n)` tells the card header how many are open. */
export async function mount(el, pid, user, onCount = () => {}) {
  if (!el) return;
  const load = async () => {
    let body;
    try {
      const d = await api(`/v1/items?${listQuery(pid, user)}`, { space: false });
      const items = tasksOnly(d.items);
      onCount(items.length);
      body = rowsHtml(items);
    } catch (e) {
      body = `<div class="wk-empty">${escHtml(t('tab.progetti.tasks_error', { message: errMessage(e) }))}</div>`;
    }
    if (!el.isConnected) return;
    el.innerHTML = `<p class="wk-meta">${escHtml(t('tab.progetti.tasks_personal'))}</p>` + '<div data-ptask-rows>' + body + '</div>' + formHtml();
  };
  el.onchange = async e => {
    const box = e.target.closest && e.target.closest('[data-ptask-done]');
    if (!box) return;
    box.disabled = true;
    try { await api(`/v1/tasks/${enc(box.dataset.ptaskDone)}`, { method: 'PATCH', body: { done: true, user_id: user }, space: false }); }
    catch (err) { toast(t('tab.progetti.tasks_error', { message: errMessage(err) })); }
    await load();
  };
  el.onsubmit = async e => {
    const form = e.target.closest && e.target.closest('[data-ptask-form]');
    if (!form) return;
    e.preventDefault();
    const input = form.querySelector('[data-ptask-input]');
    const title = (input.value || '').trim();
    if (!title) return;
    input.disabled = true;
    try { await api('/v1/tasks/', { body: { title, user_id: user, project_id: pid }, space: false }); }
    catch (err) { toast(t('tab.progetti.tasks_error', { message: errMessage(err) })); }
    await load();
  };
  await load();
}
