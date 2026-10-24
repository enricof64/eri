/**
 * Ticket — every ticket of the work space the person can read (SPEC §58.3):
 * «Miei» (assigned to me), «Tutti» (one project or all), «Board» (by status
 * category across projects, since each project may have its own workflow).
 * A row opens the ticket's drawer (js/work/ticket-ui.js); «Nuovo ticket» asks
 * for the project.
 */
import { escHtml, icon } from '../ui.js';
import { t } from '../i18n.js';
import { workSpace } from '../space-state.js';
import * as M from '../work/model.js';
import * as W from '../work/api.js';
import { empty, loading, failed, ticketRow, chips, note, dot, who } from '../work/ui.js';
import { openTicket, newTicket } from '../work/ticket-ui.js';

const KEY = 'sb-work-tickets';
let root = null;
let S = { sid: '', view: 'mine', scope: 'open', project: '', q: '', projects: [], members: [] };

function load() { try { return JSON.parse(localStorage.getItem(KEY) || '{}'); } catch { return {}; } }
function save() { try { localStorage.setItem(KEY, JSON.stringify({ view: S.view, scope: S.scope, project: S.project })); } catch { /* ok */ } }

export async function init(el) {
  root = el;
  const saved = load();
  S.view = ['mine', 'all', 'board'].includes(saved.view) ? saved.view : 'mine';
  S.scope = saved.scope === 'all' ? 'all' : 'open';
  S.project = saved.project || '';
  root.onclick = onClick;
  root.onchange = e => { if (e.target.name === 'tproject') { S.project = e.target.value; save(); list(); } };
  root.oninput = e => { if (e.target.name === 'tq') { S.q = e.target.value; clearTimeout(root._qt); root._qt = setTimeout(list, 300); } };
  await refresh();
}

export async function refresh() {
  const ws = workSpace();
  if (!root || !ws) return;
  S.sid = ws.id;
  root.innerHTML = `<div class="wk-page">${loading()}</div>`;
  const [projects, members] = await Promise.all([W.projects(S.sid).catch(() => []), W.members(S.sid).catch(() => [])]);
  if (!root.isConnected) return;
  S.projects = projects; S.members = members;
  if (S.project && !projects.some(p => p.id === S.project)) S.project = '';
  root.innerHTML = `<div class="wk-page">
    <header class="wk-hero wk-hero--row">
      <div><div class="wk-kicker">${escHtml(t('tab.ticket.kicker'))}</div><h1 class="wk-hero-title">${escHtml(t('tab.ticket.title'))}</h1></div>
      <button type="button" class="wk-btn wk-btn--primary" data-act="new">${icon('add', { size: 18 })} ${escHtml(t('work.ticket.new'))}</button>
    </header>
    <div class="wk-toolbar" data-toolbar></div>
    <div data-list>${loading()}</div>
  </div>`;
  toolbar();
  await list();
}

function toolbar() {
  const el = root.querySelector('[data-toolbar]');
  if (!el) return;
  const views = [['mine', t('tab.ticket.mine')], ['all', t('tab.ticket.all')], ['board', t('work.view.board')]];
  const projOptsHtml = [`<option value="">${escHtml(t('tab.ticket.all_projects'))}</option>`]
    .concat(S.projects.filter(p => p.status !== 'archived').map(p =>
      `<option value="${escHtml(p.id)}"${p.id === S.project ? ' selected' : ''}>${escHtml(p.name)}</option>`)).join('');
  el.innerHTML = `<div class="wk-seg" role="tablist" aria-label="${escHtml(t('work.view.label'))}">` + views.map(([v, l]) =>
      `<button type="button" role="tab" class="wk-seg-item${v === S.view ? ' active' : ''}" data-tview="${escHtml(v)}" aria-selected="${v === S.view}">${escHtml(l)}</button>`).join('') + '</div>'
    + (S.view === 'board' ? '' : chips('tscope', [['open', t('tab.progetti.tickets_open')], ['all', t('tab.progetti.tickets_all')]], S.scope, t('tab.progetti.tickets_scope')))
    + `<label class="wk-select"><span class="visually-hidden">${escHtml(t('work.ticket.project'))}</span><select name="tproject">${projOptsHtml}</select></label>`
    + `<label class="wk-search">${icon('search', { size: 17 })}<span class="visually-hidden">${escHtml(t('tab.ticket.search'))}</span>
        <input name="tq" type="search" value="${escHtml(S.q)}" placeholder="${escHtml(t('tab.ticket.search'))}"></label>`;
}

async function list() {
  const el = root && root.querySelector('[data-list]');
  if (!el) return;
  const params = { limit: 200 };
  if (S.view === 'mine') params.assignee = 'me';
  if (S.view === 'board' || S.scope === 'open') params.open = 'true';
  if (S.project) params.project = S.project;
  if (S.q.trim()) params.q = S.q.trim();
  let d;
  try { d = await W.tickets(S.sid, params); } catch (e) { el.innerHTML = failed(e, t('tab.ticket.title')); return; }
  if (!root.isConnected) return;
  const rows = d.tickets || [];
  const pname = id => (S.projects.find(p => p.id === id) || {}).name || '';
  if (!rows.length) {
    el.innerHTML = empty(t(S.view === 'mine' ? 'tab.ticket.none_mine' : 'tab.ticket.none'))
      + (S.view === 'mine' ? note(t('tab.ticket.task_hint')) : '');
    return;
  }
  if (S.view === 'board') {
    // Across projects: one column per category (each project may name its
    // statuses differently).
    const cols = M.OPEN_CATEGORIES.map(c => ({ id: c, category: c, items: rows.filter(x => x.status_category === c) }));
    el.innerHTML = '<div class="wk-board">' + cols.map(c => `<section class="wk-col-board" aria-label="${escHtml(t(`work.cat.${c.id}`))}">
        <header class="wk-col-head">${dot(M.categoryTone(c.category))}<h3>${escHtml(t(`work.cat.${c.id}`))}</h3><span class="wk-meta">${escHtml(String(c.items.length))}</span></header>
        ${c.items.map(x => `<button type="button" class="wk-bcard" data-ticket="${escHtml(x.id)}">
          <span class="wk-mono wk-meta">${escHtml(x.key)} · ${escHtml(pname(x.project_id))}</span>
          <span class="wk-bcard-title">${escHtml(x.title || '')}</span>
          ${x.assignee ? `<span class="wk-meta">${escHtml(who(x.assignee, S.members))}</span>` : ''}</button>`).join('')
          || `<div class="wk-empty wk-empty--small">${escHtml(t('work.board.empty'))}</div>`}</section>`).join('') + '</div>';
  } else {
    const sorted = S.view === 'mine' ? M.sortTickets(rows) : rows;
    el.innerHTML = '<div class="wk-card wk-card--list"><div class="wk-list">'
      + sorted.map(x => ticketRow(x, { project: pname(x.project_id), showProject: !S.project })).join('') + '</div></div>'
      + (d.next_cursor ? note(t('tab.progetti.tickets_more')) : '')
      + (S.view === 'mine' ? note(t('tab.ticket.task_hint')) : '');
  }
}

function onClick(e) {
  const v = e.target.closest('[data-tview]');
  if (v) { S.view = v.dataset.tview; save(); toolbar(); return list(); }
  const sc = e.target.closest('[data-tscope]');
  if (sc) { S.scope = sc.dataset.tscope; save(); toolbar(); return list(); }
  const tk = e.target.closest('[data-ticket]');
  if (tk) return openTicket({ sid: S.sid, ref: tk.dataset.ticket, members: S.members, projects: S.projects, onChange: list });
  if (e.target.closest('[data-act="new"]'))
    return newTicket({ sid: S.sid, projects: S.projects, projectId: S.project, members: S.members, onCreated: list });
}
