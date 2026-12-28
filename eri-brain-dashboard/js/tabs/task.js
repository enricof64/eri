// SPDX-License-Identifier: MPL-2.0
/**
 * Tab Task — the person's OWN task store (SPEC §36.11): CalDAV on their
 * Nextcloud by default, or their own Vikunja if they linked one (Profili →
 * Moduli collegati → Attività). The same lists as the ERI Task app. Full
 * CRUD: create (list/due/priority), edit, complete, delete.
 * Endpoints (eri-brain-api → brain-assist, `user_id` = the selected profile):
 *   GET /api/v1/tasks/lists, GET /api/v1/tasks/?done=false,
 *   POST /api/v1/tasks/, PATCH /api/v1/tasks/{ref}, DELETE /api/v1/tasks/{ref}
 * A task's `id` is its short ref; `due` is a day (YYYY-MM-DD) or an ISO
 * datetime with offset; priority 0 (none) to 3 (high).
 *
 * Grouping is by DUE DATE, no longer by project (design §Task). What you look for
 * when opening a task board is what is overdue and what is due today:
 * the project is an attribute of the single task, and stays as a chip in the meta
 * row. Grouping by project hid an overdue task at the bottom of the third
 * list.
 *
 * «Tasks + tickets» (the first entry of the lists column) is the same union as ERI Task's
 * «All» (brain-assist `GET /v1/items`, read only): a type chip on each row and filters by
 * type, project, date and assignee. A task opens the edit modal (where its project is set),
 * a ticket opens in the work area. The tasks themselves are never copied into the project.
 *
 * The section title is not here: the topbar already renders it from
 * `topbar.task.title`/`.subtitle` (app.js:269). The «TASK APERTI —
 * VIKUNJA» label that sat at the top of the tab was a duplicate.
 */
import { api, errMessage } from '../api.js';
import { escHtml, toast, spinner, empty, modal, icon } from '../ui.js';
import { skeleton, errorState, bindRetry } from '../states.js';
import * as TM from './task-model.js';
import { t, n, d } from '../i18n.js';
import { state } from '../app.js';
import { workSpaces } from '../space-state.js';
import * as W from '../work/api.js';
import { mountBoard } from '../kanban/ui.js';
import { openTicket, newTicket } from '../work/ticket-ui.js';

let root;
let taskLists = {};      // list_id -> name (writable lists only)
let defaultList = null;
let listFilter = 'all';   // 'all' or a list id (the lists column)
let allTasks = [];
let workProjects = [];   // SPEC §778.5: the work projects the person can open as a board [{sid, pid, name, space}]
let openProject = null;  // {sid, pid} while a project board is in the main pane
let itemsOn = false;     // «Tasks + tickets»: the union list (GET /api/v1/items) is in the main pane
let itemFilter = { type: '', project: '', due: '', who: '' };
let projectChoices = []; // GET /api/v1/items/projects: [{id, name, space_name, space_kind, capabilities}] — where a task can be filed

const who = () => encodeURIComponent(state.user || '');


/* Local date in ISO, not `toISOString().slice(0,10)`: the latter is UTC and
 * shifted the boundary of «today» by an hour or two depending on the timezone, i.e.
 * exactly on the data where the boundary matters. */
const isoDate = x => `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}-${String(x.getDate()).padStart(2, '0')}`;

/**
 * Scadenza reale di un task, o null. A due DAY (`YYYY-MM-DD`) is read as a
 * local date: `new Date('2026-10-20')` would be midnight UTC, i.e. the day
 * before for anyone west of Greenwich.
 */
function dueDateOf(task) {
  const raw = String(task?.due || '');
  if (!raw) return null;
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(raw);
  const dt = m ? new Date(+m[1], +m[2] - 1, +m[3]) : new Date(raw);
  return Number.isNaN(dt.getTime()) ? null : dt;
}

/* Redesign 2026-10 (DESIGN.md §4 «Task»): a lists column (200) with counts,
 * a quick add in plain words with live parse chips, and the groups IN
 * RITARDO · OGGI · PROSSIMI · SENZA DATA (js/tabs/task-model.js). Each row:
 * a round check, the text, the list's dot, the due date (rose when late). */

export async function init(el) {
  root = el;
  el.innerHTML = `
    <section class="tk-page" aria-label="${escHtml(t('tab.task.region'))}">
      <nav class="tk-lists" id="tk-lists" aria-label="${escHtml(t('tab.task.lists_label'))}"></nav>
      <div class="tk-main">
        <form class="tk-add" id="tk-add" autocomplete="off">
          <span class="tk-add-icon" aria-hidden="true">${icon('add_task', { size: 20 })}</span>
          <label class="visually-hidden" for="task-new-title">${escHtml(t('tab.task.new.title_label'))}</label>
          <input id="task-new-title" type="text" placeholder="${escHtml(t('tab.task.quick_placeholder'))}">
          <button type="submit" class="tk-add-go" id="task-create">${escHtml(t('tab.task.create'))}</button>
        </form>
        <div class="tk-parse" id="tk-parse" aria-live="polite"></div>
        <div id="tasks-list">${spinner()}</div>
      </div>
    </section>`;
  el.addEventListener('click', handleClick);
  el.addEventListener('change', e => {
    const f = e.target.closest('[data-if]');
    if (!f) return;
    itemFilter = { ...itemFilter, [f.dataset.if]: f.value };
    // a project that cannot hold tickets next to «Ticket» would be an empty list: the type gives way
    if (itemFilter.type === 'ticket' && !TM.ticketsPossible(projectChoices, itemFilter.project)) itemFilter.type = '';
    loadItems();
  });
  el.querySelector('#tk-add').addEventListener('submit', e => { e.preventDefault(); doCreate(); });
  el.querySelector('#task-new-title').addEventListener('input', renderParse);
  await load();
}

/** The chips of what the quick add understood (nothing is saved yet). */
function parsed() {
  const text = root.querySelector('#task-new-title')?.value || '';
  const lists = Object.entries(taskLists).map(([id, name]) => ({ id, name }));
  return TM.parseQuick(text, lists, new Date());
}

function renderParse() {
  const el = root.querySelector('#tk-parse');
  if (!el) return;
  const p = parsed();
  const chips = [];
  const chip = (ic, text, tone) => `<span class="tk-pchip"${tone ? ` data-tone="${escHtml(tone)}"` : ''}>${icon(ic, { size: 15 })}${escHtml(text)}</span>`;
  if (p.date) chips.push(chip('event', d(new Date(p.date + 'T12:00:00'), { weekday: 'short', day: 'numeric', month: 'short' }), 'aqua'));
  if (p.time) chips.push(chip('schedule', p.time, 'lilac'));
  if (p.listName) chips.push(chip('label', p.listName, 'amber'));
  if (p.priority) chips.push(chip('flag', t('tab.task.prio_level.3'), 'rose'));
  el.innerHTML = chips.join('');
}

export async function refresh() { await load(); }

/* Task store priority: 0 none, 1 low, 2 medium, 3 high (SPEC §36.2).
 * The label is given by i18n. */
function prioOptions(selected) {
  return [0, 1, 2, 3].map(p =>
    `<option value="${escHtml(String(p))}"${p === selected ? ' selected' : ''}>${escHtml(prioLabel(p))}</option>`).join('');
}
function prioLabel(p) {
  return p ? t(`tab.task.prio_level.${p}`) : t('tab.task.prio_none');
}
function listOptions(selected) {
  return Object.entries(taskLists).map(([id, name]) =>
    `<option value="${escHtml(id)}"${String(selected) === id ? ' selected' : ''}>${escHtml(name)}</option>`).join('');
}

// ── Data loading ──────────────────────────────────────────────────────────────
async function load() {
  const list = root.querySelector('#tasks-list');
  if (!list) return;
  list.innerHTML = skeleton(5);
  try {
    /* The lists are a separate best-effort fetch: if they fail, the tasks are
     * still shown with the list name each one carries. A board that is
     * empty because the list of lists failed would be a worse error. */
    try {
      const r = await api(`/v1/tasks/lists?user_id=${who()}`);
      taskLists = {};
      (r?.lists || []).filter(l => !l.readonly).forEach(l => { taskLists[l.id] = l.name; });
      defaultList = r?.default_list_id || null;
    } catch {}

    await loadProjects();
    loadProjectChoices();                      // best effort, not awaited: the project field of the modal
    const res = await api(`/v1/tasks/?done=false&user_id=${who()}`);
    if (res && res.configured === false) {
      list.innerHTML = empty(t('tab.task.not_linked'));
      renderLists([]);
      return;
    }
    allTasks = Array.isArray(res?.tasks) ? res.tasks : [];
    renderLists(allTasks);
    renderTasks();
    if (itemsOn) await loadItems();
  } catch (e) {
    if (e.code === 'tasks.not_configured') { list.innerHTML = empty(t('tab.task.not_linked')); return; }
    list.innerHTML = errorState(t('tab.task.error', { message: errMessage(e) }));
    bindRetry(list, load);
  }
}

/** SPEC §778.5: «Progetti» — work projects of the person's work spaces (eri-brain-api, as the person). Best effort. */
async function loadProjects() {
  const per = await Promise.all(workSpaces().map(sp =>
    W.projects(sp.id).catch(() => []).then(ps => ps.filter(p => p.status !== 'archived').map(p => ({ sid: sp.id, pid: p.id, name: p.name, space: sp.name || '' })))));
  workProjects = per.flat();
}

/** Where a task can be filed (best effort: the field is simply not offered when this fails). */
async function loadProjectChoices() {
  try {
    const r = await api(`/v1/items/projects?user_id=${who()}`);
    projectChoices = Array.isArray(r?.projects) ? r.projects : [];
  } catch { projectChoices = []; }
}

const projLabel = p => (p.space_kind === 'work' && p.space_name ? `${p.name} · ${p.space_name}` : p.name || '');

/** Show a project's board (editable by the person's rights) in the main pane, or the tasks again. */
async function showProject(sid, pid) {
  openProject = sid ? { sid, pid } : null;
  if (openProject) itemsOn = false;
  root.querySelector('#tk-add')?.toggleAttribute('hidden', !!openProject);
  root.querySelector('#tk-parse')?.toggleAttribute('hidden', !!openProject);
  renderLists(allTasks);
  const host = root.querySelector('#tasks-list');
  if (!openProject) return renderTasks();
  host.innerHTML = '';
  const members = await W.members(sid).catch(() => []);
  const ok = await mountBoard(host, { sid, pid, members,
    onOpen: c => openTicket({ sid, ref: c.id, members, projects: [], onChange: () => showProject(sid, pid) }),
    onNew: () => newTicket({ sid, projects: workProjects.filter(x => x.sid === sid).map(x => ({ id: x.pid, name: x.name })),
      projectId: pid, members, onCreated: () => showProject(sid, pid) }) });
  if (!ok) host.innerHTML = empty(t('kanban.err'));
}

/* The lists column: «Tutti» and every writable list, with its open count. */
function renderLists(tasks) {
  const el = root.querySelector('#tk-lists');
  if (!el) return;
  const counts = TM.countByList(tasks);
  const row = (id, ic, name, count) => {
    const on = listFilter === id;
    return `<button type="button" class="tk-list${on ? ' active' : ''}" data-list="${escHtml(id)}" aria-pressed="${on ? 'true' : 'false'}">
      ${icon(ic, { size: 18 })}<span class="tk-list-name">${escHtml(name)}</span><span class="tk-list-n">${escHtml(n(count))}</span></button>`;
  };
  if (listFilter !== 'all' && !taskLists[listFilter]) listFilter = 'all';
  const proj = workProjects.length
    ? `<div class="tk-list-sep">${escHtml(t('kanban.projects.title'))}</div>` + workProjects.map(p => {
      const on = openProject && openProject.pid === p.pid;
      return `<button type="button" class="tk-list${on ? ' active' : ''}" data-proj="${escHtml(p.sid)}|${escHtml(p.pid)}" aria-pressed="${on ? 'true' : 'false'}"
        title="${escHtml(p.space)}">${icon('view_kanban', { size: 18 })}<span class="tk-list-name">${escHtml(p.name || '')}</span></button>`;
    }).join('') : '';
  const unionRow = `<button type="button" class="tk-list${itemsOn ? ' active' : ''}" data-items="1" aria-pressed="${itemsOn ? 'true' : 'false'}">
      ${icon('view_kanban', { size: 18 })}<span class="tk-list-name">${escHtml(t('tab.task.items_all'))}</span></button>`;
  const rowOn = (id, ic, name, count) => row(id, ic, name, count).replace(' active"', itemsOn ? '"' : ' active"');
  el.innerHTML = unionRow + rowOn('all', 'inbox', t('tab.task.all_lists'), tasks.length)
    + Object.entries(taskLists).map(([id, name]) => rowOn(id, 'label', name, counts[id] || 0)).join('') + proj;
}

function renderTasks() {
  const list = root.querySelector('#tasks-list');
  if (!list) return;
  if (itemsOn) return;                         // the union has its own render
  const arr = allTasks.filter(tk => listFilter === 'all' || String(tk.list_id) === listFilter);
  if (!arr.length) { list.innerHTML = empty(t('tab.task.empty')); return; }
  const todayIso = isoDate(new Date());
  const groups = Object.fromEntries(TM.GROUPS.map(g => [g, []]));
  for (const task of arr) {
    const due = dueDateOf(task);
    groups[TM.groupOf(due ? isoDate(due) : '', todayIso)].push({ task, due });
  }
  let html = '';
  for (const g of TM.GROUPS) {
    const items = groups[g];
    if (!items.length) continue;   // an empty group is noise, not information
    // nearest due first, then the highest priority
    items.sort((a, b) =>
      (a.due?.getTime() ?? 0) - (b.due?.getTime() ?? 0) ||
      (b.task.priority || 0) - (a.task.priority || 0));
    html += columnHtml(g, items, todayIso);
  }
  list.innerHTML = '<div class="tk-groups">' + html + '</div>';
}

/* ── «Tasks + tickets» ───────────────────────────────────────────────────────── */
const PRIO = { none: 0, low: 1, medium: 2, high: 3, urgent: 3 };

async function showItems(on = true) {
  itemsOn = on;
  if (on) openProject = null;
  root.querySelector('#tk-add')?.toggleAttribute('hidden', on);
  root.querySelector('#tk-parse')?.toggleAttribute('hidden', on);
  renderLists(allTasks);
  if (!on) return renderTasks();
  if (!projectChoices.length) await loadProjectChoices();
  await loadItems();
}

async function loadItems() {
  const host = root.querySelector('#tasks-list');
  if (!host) return;
  host.innerHTML = spinner();
  try {
    const r = await api(`/v1/items?${TM.itemsQuery(itemFilter, state.user)}`);
    host.innerHTML = itemsFilterHtml() + itemsHtml(r);
  } catch (e) {
    host.innerHTML = itemsFilterHtml() + empty(e.code === 'tasks.not_configured'
      ? t('tab.task.not_linked') : t('tab.task.items.error', { message: errMessage(e) }));
  }
}

function itemsFilterHtml() {
  const opt = (v, label, cur) => `<option value="${escHtml(v)}"${v === cur ? ' selected' : ''}>${escHtml(label)}</option>`;
  const sel = (key, label, optionsHtml) => `<label class="tk-if"><span class="visually-hidden">${escHtml(label)}</span>
      <select data-if="${escHtml(key)}" aria-label="${escHtml(label)}">${optionsHtml}</select></label>`;
  const any = t('tab.task.items.any');
  const noTickets = !TM.ticketsPossible(projectChoices, itemFilter.project);
  return `<div class="tk-items-filters" role="group" aria-label="${escHtml(t('tab.task.items.label'))}">`
    + sel('type', t('tab.task.items.f_type'), opt('', any, itemFilter.type) + opt('task', t('tab.task.items.type_task'), itemFilter.type)
      + (noTickets ? '' : opt('ticket', t('tab.task.items.type_ticket'), itemFilter.type)))
    + sel('project', t('tab.task.items.f_project'), opt('', any, itemFilter.project)
      + projectChoices.map(p => opt(p.id, projLabel(p), itemFilter.project)).join(''))
    + sel('due', t('tab.task.items.f_due'), opt('', any, itemFilter.due)
      + TM.ITEM_DUES.map(k => opt(k, t(`tab.task.items.due_${k}`), itemFilter.due)).join(''))
    + sel('who', t('tab.task.items.f_who'), opt('', any, itemFilter.who)
      + opt('me', t('tab.task.items.who_me'), itemFilter.who) + opt('none', t('tab.task.items.who_none'), itemFilter.who))
    + '</div>';
}

function itemsHtml(r) {
  const items = Array.isArray(r?.items) ? r.items : [];
  const todayIso = isoDate(new Date());
  const notes = [];
  if ((r?.partial || []).length) notes.push(t('tab.task.items.partial'));
  if (r?.truncated) notes.push(t('tab.task.items.truncated', { n: items.length }));
  const note = notes.map(x => `<p class="tk-items-note" role="status">${escHtml(x)}</p>`).join('');
  if (!items.length) return note + empty(t('tab.task.items.empty'));
  return note + '<div class="tk-card">' + items.map(it => itemRowHtml(it, todayIso)).join('') + '</div>';
}

function itemRowHtml(it, todayIso) {
  const target = TM.itemTarget(it);
  const ticket = it.type === 'ticket';
  const due = dueDateOf(it);
  const late = !!due && isoDate(due) < todayIso && it.status?.category !== 'done';
  const dueLabel = due ? d(due, isoDate(due).slice(0, 4) === todayIso.slice(0, 4) ? { day: 'numeric', month: 'short' }
    : { day: 'numeric', month: 'short', year: 'numeric' }) : '';
  const meta = [it.key, it.project?.name].filter(Boolean).join(' · ');
  const chipHtml = `<span class="tk-pchip tk-type" data-tone="${ticket ? 'lilac' : 'aqua'}">${escHtml(t(ticket ? 'tab.task.items.type_ticket' : 'tab.task.items.type_task'))}</span>`;
  const attrsHtml = target ? ` data-item="${escHtml(JSON.stringify({ target, it: ticket ? null : {
    id: target.ref, title: it.title || '', notes: it.description || '', list_id: it.list_id, due: it.due || '',
    due_day: due ? isoDate(due) : '', priority: PRIO[it.priority] || 0, project_id: it.project?.id || '' } }))}"` : ' disabled';
  return `<div class="tk-row"><button type="button" class="tk-row-body" data-action="item-open"${attrsHtml}
      ${ticket ? `aria-label="${escHtml(t('tab.task.items.open_ticket', { title: it.title || '' }))}"` : ''}>
      ${chipHtml}<span class="tk-row-title">${escHtml(it.title || '')}</span>
      ${meta ? `<span class="tk-row-list">${escHtml(meta)}</span>` : ''}
      ${due ? `<span class="tk-row-due${late ? ' is-late' : ''}">${escHtml(dueLabel)}</span>` : ''}
    </button></div>`;
}

async function openItem(raw) {
  let p;
  try { p = JSON.parse(raw); } catch { return; }
  if (p.target?.kind === 'task' && p.it) return openEditModal(p.it);
  if (p.target?.kind === 'ticket') {
    const { sid, ref } = p.target;
    const members = await W.members(sid).catch(() => []);
    openTicket({ sid, ref, members, projects: [], onChange: () => loadItems() });
  }
}

function columnHtml(col, items, todayIso) {
  // The count on screen is a bare number; the sentence with the plural is in
  // the aria-label, for whoever does not see the group.
  const aria = t('tab.task.col.aria', { name: t(`tab.task.col.${col}`), count: items.length });
  return `<section class="tk-group tk-group--${escHtml(col)}" aria-label="${escHtml(aria)}">
      <h2 class="tk-group-head"><span>${escHtml(t(`tab.task.col.${col}`))}</span><span class="tk-group-n">${escHtml(n(items.length))}</span></h2>
      <div class="tk-card">` + items.map(it => cardHtml(it, todayIso)).join('') + '</div></section>';
}

function cardHtml({ task, due }, todayIso) {
  const dueIso = due ? isoDate(due) : '';
  /* Date in the active language; the year only when it is not this one. A
   * due «at a time» shows its time. */
  const hasTime = /T\d{2}:\d{2}/.test(String(task.due || ''));
  const dueLabel = due
    ? d(due, Object.assign(dueIso.slice(0, 4) === todayIso.slice(0, 4) ? { day: 'numeric', month: 'short' }
        : { day: 'numeric', month: 'short', year: 'numeric' }, hasTime ? { hour: '2-digit', minute: '2-digit' } : {}))
    : '';
  const late = !!due && dueIso < todayIso;
  const project = task.list || taskLists[task.list_id] || '';
  /* The modal's payload: only the editable fields — re-sending the whole
   * task would rewrite fields the person did not touch. */
  const payload = JSON.stringify({
    id: task.id, title: task.title || '', notes: task.notes || '',
    list_id: task.list_id, due: task.due || '', due_day: dueIso, priority: task.priority || 0,
    project_id: task.project_id || '',
  });
  return `<div class="tk-row">
      <input type="checkbox" class="tk-check" data-action="complete" data-id="${escHtml(String(task.id))}"
             aria-label="${escHtml(t('tab.task.complete_named', { title: task.title || '' }))}">
      <button type="button" class="tk-row-body" data-action="edit" data-task="${escHtml(payload)}">
        <span class="tk-row-title">${escHtml(task.title || '')}</span>
        ${task.priority >= 3 ? `<span class="tk-flag" aria-label="${escHtml(t('tab.task.prio_level.3'))}">${icon('flag', { size: 15, fill: true })}</span>` : ''}
        ${project ? `<span class="tk-row-list"><span class="tdot" data-tone="${escHtml(listTone(task.list_id))}" aria-hidden="true"></span>${escHtml(project)}</span>` : ''}
        ${due ? `<span class="tk-row-due${late ? ' is-late' : ''}">${escHtml(dueLabel)}</span>` : ''}
      </button>
    </div>`;
}

/* A list's dot: a stable tone from its id (the store has no colours). */
function listTone(id) {
  let h = 0;
  for (const ch of String(id || '')) h = (Math.imul(h, 31) + ch.codePointAt(0)) | 0;
  return ['amber', 'lilac', 'aqua', 'rose', ''][Math.abs(h % 5)];
}

// ── Actions ───────────────────────────────────────────────────────────────────
async function doCreate() {
  const input = root.querySelector('#task-new-title');
  const p = parsed();
  if (!p.title) return;
  const body = { title: p.title, user_id: state.user, priority: p.priority || 0 };
  const listId = p.listId || (listFilter !== 'all' ? listFilter : defaultList);
  if (listId) body.list_id = listId;
  // A DAY, or a local time with its offset: the task store keeps «all day»
  // and «at a time» apart (SPEC §36.2).
  const due = TM.dueValue(p.date, p.time, new Date().getTimezoneOffset());
  if (due) body.due = due;
  try {
    await api('/v1/tasks/', { body });
    input.value = '';
    renderParse();
    toast(t('tab.task.toast.created'));
    await load();
  } catch (e) { toast(t('tab.task.error', { message: errMessage(e) })); }
}

async function doComplete(id) {
  try {
    await api(`/v1/tasks/${encodeURIComponent(id)}`,
              { method: 'PATCH', body: { done: true, user_id: state.user } });
    toast(t('tab.task.toast.completed'));
    await load();
  } catch (e) { toast(t('tab.task.error', { message: errMessage(e) })); }
}

function openEditModal(task) {
  const bk = modal(`
    <h2 id="task-edit-title" class="task-modal-h">${escHtml(t('tab.task.edit.title'))}</h2>
    <div class="task-form">
      <input id="te-title" type="text" value="${escHtml(task.title)}"
             aria-label="${escHtml(t('tab.task.new.title_label'))}">
      <textarea id="te-desc" rows="2" placeholder="${escHtml(t('tab.task.field.description'))}"
                aria-label="${escHtml(t('tab.task.field.description'))}">${escHtml(task.notes)}</textarea>
      <div class="task-form-row">
        <select id="te-proj" class="task-bar-grow" aria-label="${escHtml(t('tab.task.field.project'))}"></select>
        <input id="te-due" type="date" value="${escHtml(task.due_day)}" aria-label="${escHtml(t('tab.task.field.due'))}">
        <select id="te-prio" aria-label="${escHtml(t('tab.task.field.priority'))}"></select>
      </div>
      ${projectChoices.length || task.project_id ? `<div class="task-form-row">
        <select id="te-pj" class="task-bar-grow" aria-label="${escHtml(t('tab.task.field_project'))}"></select>
      </div>` : ''}
      <div class="task-form-actions">
        <button class="btn btn--danger task-del" data-action="te-delete">${escHtml(t('tab.task.delete'))}</button>
        <button class="btn" data-action="te-cancel">${escHtml(t('common.cancel'))}</button>
        <button class="btn btn--primary" data-action="te-save">${escHtml(t('common.save'))}</button>
      </div>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'task-edit-title');
  bk.querySelector('#te-proj').innerHTML = listOptions(task.list_id);
  bk.querySelector('#te-prio').innerHTML = prioOptions(task.priority);
  const pj = bk.querySelector('#te-pj');
  if (pj) {
    // a project the person no longer sees stays selectable as-is: saving without touching it changes nothing
    const known = projectChoices.some(p => p.id === task.project_id);
    pj.innerHTML = `<option value="">${escHtml(t('tab.task.no_project'))}</option>`
      + (task.project_id && !known ? `<option value="${escHtml(task.project_id)}" selected>${escHtml(task.project_id)}</option>` : '')
      + projectChoices.map(p => `<option value="${escHtml(p.id)}"${p.id === task.project_id ? ' selected' : ''}>${escHtml(projLabel(p))}</option>`).join('');
  }
  // Focus enters the modal, otherwise it stays on the card behind the backdrop and
  // whoever navigates by keyboard tabs inside a window they can't see.
  setTimeout(() => bk.querySelector('#te-title')?.focus(), 50);
  bk.addEventListener('click', async e => {
    const act = e.target.dataset.action;
    if (act === 'te-cancel') { bk.remove(); return; }
    if (act === 'te-delete') {
      if (!confirm(t('tab.task.confirm_delete'))) return;
      try {
        await api(`/v1/tasks/${encodeURIComponent(task.id)}?user_id=${who()}`, { method: 'DELETE' });
        bk.remove(); toast(t('tab.task.toast.deleted')); await load();
      } catch (err) { toast(t('tab.task.error', { message: errMessage(err) })); }
      return;
    }
    if (act !== 'te-save') return;
    const title = bk.querySelector('#te-title').value.trim();
    if (!title) { toast(t('tab.task.required_title')); return; }
    const due = bk.querySelector('#te-due').value;
    const body = { title, user_id: state.user,
      notes: bk.querySelector('#te-desc').value.trim(),
      priority: parseInt(bk.querySelector('#te-prio').value, 10) };
    // The due changes only if the day was touched: a task due «at 18:00» keeps
    // its time when only its title is edited. An emptied field CLEARS it.
    if (due !== task.due_day) body.due = due || null;
    const listId = bk.querySelector('#te-proj').value;
    if (listId && listId !== task.list_id) body.list_id = listId;
    // the project is sent only when changed; an emptied choice CLEARS it (null)
    const pjVal = bk.querySelector('#te-pj')?.value;
    if (pjVal !== undefined && pjVal !== (task.project_id || '')) body.project_id = pjVal || null;
    try {
      await api(`/v1/tasks/${encodeURIComponent(task.id)}`, { method: 'PATCH', body });
      bk.remove(); toast(t('tab.task.toast.updated')); await (itemsOn ? Promise.all([load(), loadItems()]) : load());
    } catch (err) { toast(t('tab.task.error', { message: errMessage(err) })); }
  });
}

// ── Event delegation ──────────────────────────────────────────────────────────
function handleClick(e) {
  if (e.target.closest('[data-items]')) { showItems(true); return; }
  const io = e.target.closest('[data-action="item-open"]');
  if (io) { openItem(io.dataset.item); return; }
  const pj = e.target.closest('[data-proj]');
  if (pj) { const [sid, pid] = pj.dataset.proj.split('|'); showProject(sid, pid); return; }
  const l = e.target.closest('[data-list]');
  if (l) { listFilter = l.dataset.list; if (itemsOn) itemsOn = false; if (openProject) { showProject('', ''); return; } root.querySelector('#tk-add')?.removeAttribute('hidden'); root.querySelector('#tk-parse')?.removeAttribute('hidden'); renderLists(allTasks); renderTasks(); return; }
  const cb = e.target.closest('[data-action="complete"]');
  if (cb) { doComplete(cb.dataset.id); return; }
  const edit = e.target.closest('[data-action="edit"]');
  if (edit) {
    try { openEditModal(JSON.parse(edit.dataset.task)); } catch {}
  }
}
