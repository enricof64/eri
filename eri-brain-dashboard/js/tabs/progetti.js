// SPDX-License-Identifier: MPL-2.0
/**
 * Progetti — the work space's projects, and the project page with its tabs
 * (approved Lavoro shell; design work-phase2 §9; SPEC §61–§63, §68).
 *
 *   Panoramica · Ticket · Codice · Mappe · File · Architettura · Note · Documenti · Chat · Membri
 *
 * «Mappe» (SPEC §181): the project's code maps (Floorplan), made by ERI Code's
 * sandbox on the local model, shown in a sandboxed frame.
 *
 * «File» (SPEC §147): the project's local folder, read-only (code-files-ui.js).
 *
 * The page reads the project hub (GET /v1/app/spaces/{sid}/projects/{pid}/hub,
 * one call, each section failing alone) and, per tab, what the hub does not
 * carry: the tickets with their workflow, the tracker, the folderHtml checks, the
 * project's members. The open project and tab are kept per browser.
 *
 * No active space (SPEC §131): every call names the project's own space
 * (`S.sid`, the `_sid` of the project opened, or the deep link's), and the
 * list reads every work space of the person.
 */
import { escHtml, icon, toast } from '../ui.js';
import { t, lang, d as fmtDate } from '../i18n.js';
import { spaces, spaceById, personalSpace, setPageSpace } from '../space-state.js';
import { showTab, state as appState } from '../app.js';
import * as M from '../work/model.js';
import * as W from '../work/api.js';
import * as FM from '../work/faces-model.js';
import {
  card, empty, note, loading, failed, ticketRow, badge, dot, ago, errText, tabs, chips, who,
} from '../work/ui.js';
import { openTicket, newTicket } from '../work/ticket-ui.js';
import { openMoveDialog } from '../project-move-ui.js';
import * as PT from '../work/project-tasks.js';
import { assetRefs, mountProjectAssets } from '../finance/project-assets.js';
import { mountBoard } from '../kanban/ui.js';
import * as F from '../chat/forks.js';
import * as FG from '../chat/fork-graph.js';
import { sourceOf } from '../chat/code-files.js';
import { mountCodeFiles } from '../chat/code-files-ui.js';

const KEY = 'sb-work-project';
const TABS = ['panoramica', 'ticket', 'codice', 'mappe', 'file', 'architettura', 'note', 'documenti', 'chat', 'membri'];

// SPEC §806.4a: the project's Wiki tab, only where WIKI_ENABLED is on (probed once in init()).
let WIKI_ON = false;
// The tabs follow the project's links (the server derives `capabilities` once, brain_core project_capabilities):
// no linked code base, no Tickets / Code / Maps / Architecture. Unknown (old server) = every tab.
const tabKeys = p => (WIKI_ON ? [...TABS, 'wiki'] : TABS).filter(k => M.tabOffered(k, p && p.capabilities));
let wikiView = null;

let root = null;
let S = { sid: '', projects: [], members: [], open: {}, filter: 'active', pid: '', tab: 'panoramica',
  hub: null, ticketView: (typeof matchMedia === 'function' && matchMedia('(min-width: 900px)').matches) ? 'board' : 'list', ticketScope: 'open', forks: null, forkView: 'list', graph: null, archLevel: 'services',
  archTrail: [], archSel: null, archVersion: null,
  all: [], multi: false, faces: null };

let archRefreshTimer = null;
let mapsTimer = null;
let archMessageListenerInstalled = false;
let currentArchIframe = null;
let archExportTimer = null;

const store = {
  get() { try { return JSON.parse(localStorage.getItem(KEY) || '{}'); } catch { return {}; } },
  set(v) { try { localStorage.setItem(KEY, JSON.stringify(v)); } catch { /* private mode */ } },
};

/** A space this page can show: one of the person's work spaces, or their
 * personal space (SPEC §130: personal projects are listed and open in place). */
const knownSpace = sid => spaceById(sid) || (M.isPersonalSid(sid) && personalSpace()?.id === sid ? personalSpace() : null);
/** The space of the open project (or the last one opened), or null. */
const openSpace = () => knownSpace(S.sid);
const manages = sp => !!sp && (sp.role === 'owner' || sp.role === 'admin');
const managesAny = () => spaces().some(s => s && s.kind === 'work' && manages(s));

export async function init(el) {
  root = el;
  root.onclick = onClick;
  root.onchange = e => { const sel = e.target.closest && e.target.closest('[data-psel]'); if (sel) gotoTab(sel.value); };
  root.oninput = onInput;
  root.onchange = onChange;
  // The open project and ITS space (a deep link writes them too): that is
  // where the project page's calls go, nothing else is «entered».
  const saved = store.get();
  const sid = knownSpace(saved.sid) ? saved.sid : '';
  S = { ...S, sid, pid: sid ? saved.pid || '' : '',
    tab: TABS.includes(saved.tab) ? saved.tab : 'panoramica' };
  try { await (await import('../wiki/host.js')).api.status(); WIKI_ON = true; } catch { WIKI_ON = false; }
  if (WIKI_ON && saved.tab === 'wiki' && S.sid) S.tab = 'wiki';
  await refresh();
}

export async function refresh() {
  if (!root) return;
  const personal = personalSpace();
  if (S.sid && !openSpace()) { S.sid = ''; S.pid = ''; }
  root.innerHTML = `<div class="wk-page">${loading()}</div>`;
  // SPEC §95.7/§130: one project list — every work space's projects, plus the
  // person's own personal-space projects (a project is the unit, the space is
  // its property). Tickets are work-only (422 tickets.work_only): never
  // asked for the personal space. Inside a space its members and projects
  // for the project page.
  const work = spaces().filter(s => s && s.kind === 'work');
  const [lists, members] = await Promise.all([
    Promise.all([
      ...work.map(s => Promise.all([
        W.projects(s.id).catch(e => ({ error: e })),
        W.tickets(s.id, { open: 'true', limit: 200 }).catch(() => null),
      ]).then(([projects, open]) => ({ space: s, projects, open }))),
      ...(personal ? [W.projects(personal.id).catch(e => ({ error: e }))
        .then(projects => ({ space: personal, projects, open: null }))] : []),
    ]),
    S.sid ? W.members(S.sid).catch(() => []) : Promise.resolve([]),
  ]);
  if (!root.isConnected) return;
  const ok = lists.filter(x => !x.projects.error);
  const mine = S.sid ? lists.find(x => x.space.id === S.sid) : null;
  if (mine && mine.projects.error) { root.innerHTML = `<div class="wk-page">${failed(mine.projects.error, t('tab.progetti.title'))}</div>`; return; }
  if (!ok.length && lists.length) { root.innerHTML = `<div class="wk-page">${failed(lists[0].projects.error, t('tab.progetti.title'))}</div>`; return; }
  S.all = M.mergeProjects(ok);
  S.multi = M.showSpaceLabel(ok);
  S.open = Object.assign({}, ...ok.map(x => (x.open ? M.openByProject(x.open.tickets) : {})));
  S.projects = mine ? mine.projects : [];
  S.members = members;
  if (S.pid && !S.projects.some(p => p.id === S.pid)) S.pid = '';
  if (S.pid) await renderProject(); else renderList();
}

function save() { store.set({ sid: S.sid, pid: S.pid, tab: S.tab }); }

// ── the list ────────────────────────────────────────────────────────────────
function renderList() {
  setPageSpace('');                // the list shows every space
  import('../dock.js').then(m => m.followSpace()).catch(() => {});
  const list = S.all;
  const counts = { active: 0, paused: 0, archived: 0 };
  for (const p of list) counts[p.status] = (counts[p.status] || 0) + 1;
  const shown = list.filter(p => p.status === S.filter)
    .sort((a, b) => String(b.updated_at || '').localeCompare(String(a.updated_at || '')));
  const manage = managesAny();
  root.innerHTML = `<div class="wk-page">
    <header class="wk-hero wk-hero--row">
      <div><div class="wk-kicker">${escHtml(t('tab.progetti.kicker', { count: list.length }))}</div>
        <h1 class="wk-hero-title">${escHtml(t('tab.progetti.title'))}</h1></div>
      ${manage ? `<button type="button" class="wk-btn wk-btn--primary" data-act="new-project">${icon('add', { size: 18 })} ${escHtml(t('tab.progetti.new'))}</button>` : ''}
    </header>
    ${chips('pfilter', ['active', 'paused', 'archived'].map(k => [k, t(`tab.progetti.status.${k}`), counts[k] || 0]), S.filter, t('tab.progetti.filter'))}
    ${shown.length ? `<div class="wk-cards">${shown.map(projectCard).join('')}</div>` : empty(t('tab.progetti.none'))}
  </div>`;
}

function projectCard(p) {
  const r = M.repos(p);
  const repo = r.primary ? `${M.repoLabel(r.primary.ref)}${r.mirrors.length ? ` ${t('tab.progetti.plus_mirror', { count: r.mirrors.length })}` : ''}`
    : t('tab.progetti.no_repo');
  const open = S.open ? S.open[p.id] || 0 : null;
  const col = M.projectColor(p);
  const colStyleHtml = col ? ` style="--wk-pcolor: ${escHtml(col)}"` : '';
  return `<button type="button" class="wk-pcard" data-project="${escHtml(p.id)}" data-sid="${escHtml(p._sid || '')}">
      <span class="wk-pcard-top"><span class="wk-pbadge"${colStyleHtml} aria-hidden="true">${escHtml(M.badge(p))}</span>
        <span class="wk-pcard-id"><span class="wk-pcard-name">${escHtml(p.name || p.slug)}</span>
          <span class="wk-row-meta">${escHtml(repo)}</span></span>
        ${icon('chevron_right', { size: 18, cls: 'wk-pcard-go' })}</span>
      <span class="wk-pcard-chips">
        ${S.multi && p._space ? `<span class="wk-mini">${escHtml(M.isPersonalSid(p._sid) ? t('app.space.personal') : p._space)}</span>` : ''}
        ${open !== null ? `<span class="wk-mini">${escHtml(t('tab.progetti.open_tickets', { count: open }))}</span>` : ''}
        ${M.trackers(p).length ? `<span class="wk-mini">${escHtml(t('tab.progetti.tracker'))}</span>` : ''}
        ${p.updated_at ? `<span class="wk-mini">${escHtml(ago(p.updated_at))}</span>` : ''}
      </span></button>`;
}

// ── the project page ────────────────────────────────────────────────────────
function project() {
  return S.projects.find(p => p.id === S.pid)
    // A personal project opened straight from the one list (SPEC §130): its
    // sid is set before the next refresh() re-fetches S.projects for it.
    || S.all.find(p => p.id === S.pid && p._sid === S.sid) || null;
}

async function renderProject() {
  const p = project();
  if (!p) { S.pid = ''; save(); renderList(); return; }
  setPageSpace(S.sid);             // the dock and the voice follow this project
  import('../dock.js').then(m => m.followSpace()).catch(() => {});
  if (!M.tabOffered(S.tab, p.capabilities)) S.tab = 'panoramica';
  const manage = manages(openSpace());
  const col = M.projectColor(p);
  const colStyleHtml = col ? ` style="--wk-pcolor: ${escHtml(col)}"` : '';
  const colorHtml = manage ? colorControlHtml(col) : '';
  const secBarHtml = sectionBarHtml(p);
  root.innerHTML = `<div class="wk-page" data-ptab-cur="${escHtml(S.tab)}">
    <header class="wk-phead">
      <button type="button" class="icon-btn" data-act="back" aria-label="${escHtml(t('tab.progetti.back'))}">${icon('arrow_back', { size: 18 })}</button>
      <span class="wk-pbadge"${colStyleHtml} aria-hidden="true">${escHtml(M.badge(p))}</span>
      <div class="wk-phead-id"><div class="wk-kicker">${escHtml(t('tab.progetti.project'))}${p.key ? ` · ${escHtml(p.key)}` : ''}</div>
        <h1 class="wk-hero-title">${escHtml(p.name || p.slug)}</h1></div>
      ${colorHtml}
      ${p.status !== 'active' ? badge(t(`tab.progetti.pstatus.${p.status}`), 'amber') : ''}
    </header>
    <div data-hub-rows></div>
    ${tabs('ptab', tabKeys(p).map(k => [k, t(`tab.progetti.tab.${k}`)]), S.tab, t('tab.progetti.tabs'))}
    ${secBarHtml}
    <div class="wk-tabpanel" role="tabpanel" aria-labelledby="wk-ptab-${escHtml(S.tab)}" data-panel>${loading()}</div>
  </div>`;
  import('../wiki/hub-rows.js').then(m => m.mountRows(root && root.querySelector('[data-hub-rows]'), S.pid)).catch(() => {});
  S.hub = null;
  S.archTrail = [];
  S.archSel = null;
  S.archVersion = null;
  archStopRefresh();
  await renderTab();
}

// Phone: the pill row is replaced by the project HOME (big section cards in Panoramica) and, inside a section, this fixed bar:
// back to the home + a select with every section. CSS shows it only on narrow screens (the pill row stays on desktop).
function sectionBarHtml(p) {
  const keys = tabKeys(p);
  const optionsHtml = keys.map(k =>
    `<option value="${escHtml(k)}"${k === S.tab ? ' selected' : ''}>${escHtml(t(`tab.progetti.tab.${k}`))}</option>`).join('');
  const arrowHtml = icon('arrow_back', { size: 16 });
  return `<div class="wk-sectionbar">
    <button type="button" class="wk-btn" data-ptab="panoramica">${arrowHtml} ${escHtml(t('tab.progetti.home'))}</button>
    <select class="wk-psel" data-psel aria-label="${escHtml(t('tab.progetti.sections'))}">${optionsHtml}</select>
  </div>`;
}

// The home's section cards (phone: the way into every section; one tap).
function sectionGridHtml(p, h) {
  const tk = h.sections.tickets;
  const forge = h.sections.code && h.sections.code.forge;
  const fig = {
    ticket: tk ? String(tk.more ? `${tk.open}+` : tk.open) : '',
    codice: forge && forge.available && forge.pulls ? String(forge.pulls.length) : '',
    chat: h.sections.chats ? String((h.sections.chats.conversations || []).length) : '',
    membri: String(S.members.length || ''),
  };
  const cardsHtml = M.homeSections(tabKeys(p)).map(k => {
    const figureHtml = fig[k] ? `<span class="wk-sectioncard-fig">${escHtml(fig[k])}</span>` : '';
    return `<button type="button" class="wk-sectioncard" data-ptab="${escHtml(k)}"><span class="wk-sectioncard-name">${escHtml(t(`tab.progetti.tab.${k}`))}</span>${figureHtml}</button>`;
  }).join('');
  return `<div class="wk-sectiongrid">${cardsHtml}</div>`;
}

async function hub() {
  if (S.hub && S.hub.project && S.hub.project.id === S.pid) return S.hub;
  if (M.isPersonalSid(S.sid)) {
    // SPEC §130: the hub is a work-space route (404 space.not_found
    // otherwise) — a personal project's page uses only what it already has.
    S.hub = { project: project(), sections: {}, errors: {} };
    return S.hub;
  }
  S.hub = await W.hub(S.sid, S.pid);
  return S.hub;
}

function panel(contentHtml) {
  const el = root && root.querySelector('[data-panel]');
  if (el) el.innerHTML = contentHtml;
}

async function renderTab() {
  const tab = S.tab;
  const pid = S.pid;
  archStopRefresh();
  mapsStop();
  let contentHtml;
  try {
    contentHtml = await ({
      panoramica: tabOverview, ticket: tabTickets, codice: tabCode, mappe: tabMaps, file: tabFiles, architettura: tabArchitecture, note: tabNotes,
      documenti: tabDocs, chat: tabChats, membri: tabMembers, wiki: async () => '<div data-wiki-host></div>',
    }[tab])();
  } catch (e) { contentHtml = failed(e, t(`tab.progetti.tab.${tab}`)); }
  if (S.tab === tab && S.pid === pid) {
    panel(contentHtml);
    if (tab === 'ticket' && S.ticketView === 'board' && !M.isPersonalSid(S.sid)) {
      const host = root.querySelector('[data-kb-host]');
      const ok = host && await mountBoard(host, { sid: S.sid, pid, members: S.members,
        onOpen: c => openTicket({ sid: S.sid, ref: c.id, members: S.members, projects: S.projects, onChange: () => renderTab() }),
        onNew: () => newTicket({ sid: S.sid, projects: S.projects, projectId: S.pid, members: S.members, onCreated: () => renderTab() }) });
      if (host && ok === false) {                              // an older server: the read-only grouping, as before
        const [d, wf] = await Promise.all([W.tickets(S.sid, { project: pid, limit: 200 }), W.workflow(S.sid, pid).catch(() => null)]);
        host.innerHTML = M.board(d.tickets || [], wf, { withClosed: false }).length ? boardHtml(M.board(d.tickets || [], wf, { withClosed: false }), wf) : empty(t('tab.progetti.tickets_none'));
      }
    }
    if (tab === 'wiki') {
      const host = root.querySelector('[data-wiki-host]');
      if (wikiView) wikiView.destroy();
      const { mountWiki } = await import('../wiki/view.js');
      if (host) wikiView = mountWiki(host, { project: pid, space: M.isPersonalSid(S.sid) ? '' : S.sid });
    }
    if (tab === 'file') {
      const p = project();
      mountCodeFiles(root.querySelector('[data-cf-host]'), sourceOf({ project: pid, space: S.sid }),
        { rootName: p ? p.name || p.slug : '' });
    }
    if (tab === 'architettura') {
      // Setup iframe and panel rendering
      setTimeout(() => {
        if (root && root.isConnected && S.tab === 'architettura' && S.pid === pid) {
          currentArchIframe = root.querySelector('.wk-arch-frame');
          if (!archMessageListenerInstalled) {
            window.addEventListener('message', archOnMessage);
            archMessageListenerInstalled = true;
          }
          archRenderPanel();
        }
      }, 0);
    }
  }
}

function sectionError(h, name) {
  const code = h && h.errors && h.errors[name];
  return code ? `<div class="wk-empty wk-failed">${escHtml(t('tab.progetti.section_failed', { code }))}</div>` : '';
}

// Panoramica: status, counts, decisions, activity
async function tabOverview() {
  const h = await hub();
  const p = h.project || project();
  const tk = h.sections.tickets;
  const by = (tk && tk.by_category) || {};
  const stat = (n, label) => `<div class="wk-stat"><div class="wk-stat-n">${escHtml(String(n))}</div><div class="wk-stat-l">${escHtml(label)}</div></div>`;
  const forge = h.sections.code && h.sections.code.forge;
  const statsHtml = [
    tk ? stat(tk.more ? `${tk.open}+` : tk.open, t('tab.progetti.stat.open')) : '',
    tk ? stat(by.started || 0, t('work.cat.started')) : '',
    tk ? stat(by.review || 0, t('work.cat.review')) : '',
    forge && forge.available && forge.pulls ? stat(forge.pulls.length, t('tab.progetti.stat.prs')) : '',
  ].join('');
  const statusHtml = card('info', t('tab.progetti.status_title'), t(`tab.progetti.pstatus.${p.status}`, null, p.status),
    (p.description ? `<p class="wk-text">${escHtml(p.description)}</p>` : note(t('tab.progetti.no_description')))
    + (statsHtml ? `<div class="wk-stats">${statsHtml}</div>` : '') + sectionError(h, 'tickets'));
  const mineHtml = tk && tk.assigned_to_me && tk.assigned_to_me.length
    ? card('task_alt', t('tab.lavoro.assigned'), String(tk.assigned_to_me.length),
      '<div class="wk-list">' + tk.assigned_to_me.map(x => ticketRow(x)).join('') + '</div>') : '';
  // SPEC §130: decisions/activity are hub (work-only) sections; a personal
  // project simply has no such cards rather than an empty, unexplained one.
  const personal = M.isPersonalSid(S.sid);
  const dec = h.sections.decisions;
  const decisionsHtml = personal ? '' : card('gavel', t('tab.progetti.decisions'), dec ? String(dec.items.length) : '',
    dec ? (dec.items.length ? '<div class="wk-list">' + dec.items.map(docRow).join('') + '</div>' : empty(t('tab.progetti.decisions_none')))
      : sectionError(h, 'decisions'));
  const act = h.sections.activity;
  const activityHtml = personal ? '' : card('history', t('tab.progetti.activity'), '',
    act ? (act.events.length ? '<div class="wk-list">' + act.events.map(eventRow).join('') + '</div>' : empty(t('tab.progetti.activity_none')))
      : sectionError(h, 'activity'));
  const gridHtml = sectionGridHtml(p, h);
  const facesHtml = await facesCardHtml();
  // my own tasks filed under this project (personal even here); every project has them, base ones have nothing else
  const tasksHtml = card('task_alt', t('tab.progetti.tasks_title'), '', '<div data-ptasks></div>');
  setTimeout(() => PT.mount(root && root.querySelector('[data-ptasks]'), p.id, appState.user), 0);
  // SPEC 922.6: linked Finance assets, resolved through the caller's own identity (hidden when the project links none)
  const assetsHtml = assetRefs(p).length ? `<div data-passets-card>${card('account_balance', t('finance.as.proj.title'), '', '<div data-passets></div>')}</div>` : '';
  if (assetsHtml) setTimeout(() => import('../chat/client.js').then(m => mountProjectAssets(root && root.querySelector('[data-passets]'), p, { assist: m.assist, t })), 0);
  return `${gridHtml}<div class="wk-grid"><div class="wk-col">${statusHtml}${facesHtml}${assetsHtml}${tasksHtml}${mineHtml}${activityHtml}</div><div class="wk-col">${decisionsHtml}</div></div>`;
}

// Project faces (SPEC §846): what the project is, and what that adds. The card hides itself on a server that
// does not know them (404), and says so while the migration is pending (503).
async function facesCardHtml() {
  let d, cat = null;
  try {
    [d, cat] = await Promise.all([W.projectFaces(S.sid, S.pid), W.facesCatalog().catch(() => null)]);
  } catch (e) {
    return e && e.code === 'project.faces_unavailable'
      ? card('category', t('tab.progetti.faces.title'), '', note(t('tab.progetti.faces.unavailable'))) : '';
  }
  const names = FM.faceNames(cat);
  const on = new Set(d.faces || []);
  const can = FM.canChange(d);
  const chipsHtml = names.map(f => {
    const label = t(`tab.progetti.faces.face.${f}.label`, null, f);
    const isOn = on.has(f);
    return `<button type="button" class="wk-chip${isOn ? ' active' : ''}" data-act="face-toggle" data-face="${escHtml(f)}"
      aria-pressed="${isOn ? 'true' : 'false'}" title="${escHtml(t(`tab.progetti.faces.face.${f}.desc`, null, ''))}"${can ? '' : ' disabled'}>${escHtml(label)}</button>`;
  }).join('');
  const sug = S.faces && S.faces.pid === S.pid ? S.faces.rows : null;
  // plain text first, escaped once where it enters the markup
  const sugLine = (k, items) => {
    const head = t(`tab.progetti.faces.suggest_${k}`);
    return items.length ? '<p>' + escHtml(head + ': ' + items.join(' · ')) + '</p>' : '';
  };
  const sugHtml = FM.hasSuggestions(sug) ? `<div class="wk-note"><strong>${escHtml(t('tab.progetti.faces.suggest_title'))}</strong>`
    + sugLine('milestones', sug.milestones.map(m => m.title + (m.date ? ' (' + m.date + ')' : '')))
    + sugLine('routines', sug.routines.map(r => r.title))
    + sugLine('links', sug.links.map(k => t(`tab.progetti.faces.link_kind.${k}`, null, k))) + '</div>' : '';
  const body = `<div class="wk-chips" role="group" aria-label="${escHtml(t('tab.progetti.faces.title'))}">${chipsHtml}</div>`
    + (on.size ? '' : note(t('tab.progetti.faces.hint'))) + (can ? '' : note(t('tab.progetti.faces.read_only'))) + sugHtml;
  return card('category', t('tab.progetti.faces.title'), on.size ? t('tab.progetti.faces.meta', { n: on.size }) : t('tab.progetti.faces.none'), body);
}

async function toggleFace(face) {
  const cur = ((await W.projectFaces(S.sid, S.pid)).faces) || [];
  const next = FM.toggle(cur, face, FM.faceNames(await W.facesCatalog().catch(() => null)));
  const r = await W.setProjectFaces(S.sid, S.pid, next);
  const c = FM.appliedCounts(r.applied_now);
  S.faces = { pid: S.pid, rows: FM.suggestionRows(r.suggestions) };
  toast(c.docs || c.goals ? t('tab.progetti.faces.saved', c) : t('tab.progetti.faces.saved_none'));
  S.projects = await W.projects(S.sid);
  S.hub = null;
  return renderTab();
}

function docRow(d) {
  return `<div class="wk-row wk-row--static">${badge(d.key, d.kind === 'decision' ? 'lilac' : '')}
    <span class="wk-row-main"><span class="wk-row-title">${escHtml(d.title || '')}</span>
      <span class="wk-row-meta">${escHtml([t(`work.docstatus.${d.status}`, null, d.status), ago(d.updated_at)].filter(Boolean).join(' · '))}</span></span></div>`;
}

function eventRow(e) {
  const l = M.eventLine(e);
  const text = t(`work.event.${l.kind}`, { key: l.key || '', value: l.value ? t(`work.status.${l.value}`, null, l.value) : '' });
  return `<div class="wk-row wk-row--static">${icon('radio_button_unchecked', { size: 14, cls: 'wk-row-icon' })}
    <span class="wk-row-main"><span class="wk-row-title">${escHtml(text)}</span>
      <span class="wk-row-meta">${escHtml([who(e.actor, S.members), ago(e.at)].filter(Boolean).join(' · '))}</span></span></div>`;
}

// Ticket: list or board, open/all, create
async function tabTickets() {
  if (M.isPersonalSid(S.sid)) return ticketsNoticeHtml();
  // SPEC §778: «Bacheca» is the editable ERI Board (mounted after the render); `board` here is only the
  // fallback for a server without it. The list stays the other half of the switch.
  if (S.ticketView === 'board') {
    return `<div class="wk-toolbar">
      ${chips('tview', [['list', t('work.view.list')], ['board', t('work.view.board')]], S.ticketView, t('work.view.label'))}
    </div><div class="wk-kb-host" data-kb-host></div>`;
  }
  const params = { project: S.pid, limit: 200 };
  if (S.ticketScope === 'open') params.open = 'true';
  const [d, wf] = await Promise.all([W.tickets(S.sid, params), W.workflow(S.sid, S.pid).catch(() => null)]);
  const list = d.tickets || [];
  const head = `<div class="wk-toolbar">
      ${chips('tscope', [['open', t('tab.progetti.tickets_open')], ['all', t('tab.progetti.tickets_all')]], S.ticketScope, t('tab.progetti.tickets_scope'))}
      ${chips('tview', [['list', t('work.view.list')], ['board', t('work.view.board')]], S.ticketView, t('work.view.label'))}
      <button type="button" class="wk-btn wk-btn--primary" data-act="new-ticket">${icon('add', { size: 18 })} ${escHtml(t('work.ticket.new'))}</button>
    </div>`;
  let body;
  if (!list.length) body = empty(t('tab.progetti.tickets_none'));
  else if (S.ticketView === 'board') body = boardHtml(M.board(list, wf, { withClosed: S.ticketScope === 'all' }), wf);
  else body = '<div class="wk-card wk-card--list"><div class="wk-list">' + M.sortTickets(list).map(x => ticketRow(x, { workflow: wf })).join('') + '</div></div>';
  const tr = M.trackers(project()).length ? note(t('tab.progetti.tickets_synced')) : '';
  return head + body + (d.next_cursor ? note(t('tab.progetti.tickets_more')) : '') + tr;
}

// SPEC §130: tickets are work-only (422 tickets.work_only) — a personal
// project's Ticket tab offers to move it instead of asking for tickets.
async function ticketsNoticeHtml() {
  let def = null;
  try { def = (await W.defaultProjectsSpace()).space; } catch { /* falls back to the first work space */ }
  const n = M.ticketsNotice(def, spaces());
  S.ticketsTarget = n.target;
  const spaceName = n.target ? (n.target.name || n.target.id) : '';
  const btn = n.target ? `<div class="wk-actions"><button type="button" class="wk-btn" data-act="tickets-move">${escHtml(t('tab.sistema.spazi.move.action'))}</button></div>` : '';
  return note(t(n.key, { space: spaceName })) + btn;
}

export function boardHtml(cols, wf) {
  return '<div class="wk-board">' + cols.map(c => `<section class="wk-col-board" aria-label="${escHtml(c.name)}">
      <header class="wk-col-head">${dot(M.categoryTone(c.category))}<h3>${escHtml(wf ? c.name : t(`work.status.${c.id}`, null, c.name))}</h3>
        <span class="wk-meta">${escHtml(String(c.items.length))}</span></header>
      ${c.items.map(x => `<button type="button" class="wk-bcard" data-ticket="${escHtml(x.id)}">
        <span class="wk-mono wk-meta">${escHtml(x.key)}</span><span class="wk-bcard-title">${escHtml(x.title || '')}</span>
        ${x.assignee ? `<span class="wk-meta">${escHtml(who(x.assignee, S.members))}</span>` : ''}</button>`).join('')
        || `<div class="wk-empty wk-empty--small">${escHtml(t('work.board.empty'))}</div>`}
    </section>`).join('') + '</div>';
}

// Codice: repos primary/mirror, PRs, CI, branchesHtml, ERI Code sessionsHtml, tracker
async function tabCode() {
  const h = await hub();
  const c = h.sections.code;
  const p = h.project || project();
  const r = M.repos(p);
  const repoRow = (l, kind) => `<div class="wk-row wk-row--static">${icon('code', { size: 18, cls: 'wk-row-icon' })}
    <span class="wk-row-main"><span class="wk-row-title">${escHtml(M.repoLabel(l.ref))}</span>
    <span class="wk-row-meta">${escHtml(`${t(`work.provider.${M.repoProvider(l)}`, null, M.repoProvider(l))} · ${t(`tab.progetti.repo.${kind}`)}`)}</span></span></div>`;
  const repoList = [r.primary ? repoRow(r.primary, 'primary') : '', ...r.mirrors.map(l => repoRow(l, 'mirror')), ...r.others.map(l => repoRow(l, 'unclassified'))].join('');
  let forgeHtml = '';
  const forge = c && c.forge;
  if (!c) forgeHtml = sectionError(h, 'code');
  else if (!forge || !forge.available) {
    forgeHtml = note(t(`tab.progetti.forge.${(forge && forge.reason) || 'no_primary'}`, null, t('tab.progetti.forge.unavailable')));
  } else {
    const ci = M.ciState(forge);
    const prsHtml = (forge.pulls || []).map(pr => `<a class="wk-row" href="${escHtml(httpsOnly(pr.url))}" target="_blank" rel="noopener noreferrer">
      ${icon('call_split', { size: 18, cls: 'wk-row-icon' })}<span class="wk-row-main"><span class="wk-row-title">#${escHtml(String(pr.number))} ${escHtml(pr.title || '')}</span>
      <span class="wk-row-meta">${escHtml([pr.author, `${pr.head || ''} → ${pr.base || ''}`].filter(Boolean).join(' · '))}</span></span>
      ${pr.draft ? badge(t('tab.progetti.draft'), '') : ''}</a>`).join('');
    const runsHtml = (forge.ci || []).slice(0, 6).map(run => {
      const st = M.ciState({ ci: [run], repo: {} });
      return `<a class="wk-row" href="${escHtml(httpsOnly(run.url))}" target="_blank" rel="noopener noreferrer">${dot(st.tone)}
        <span class="wk-row-main"><span class="wk-row-title">${escHtml(run.name || '')}</span>
        <span class="wk-row-meta">${escHtml([run.branch, run.event, ago(run.created_at)].filter(Boolean).join(' · '))}</span></span>
        ${badge(t(`work.ci.${st.state}`), st.tone)}</a>`;
    }).join('');
    const branchesHtml = (forge.branches || []).map(b => `<span class="wk-mini">${escHtml(b.name)}${b.protected ? ` ${icon('lock', { size: 12 })}` : ''}</span>`).join('');
    forgeHtml = `<h3 class="wk-sub-title">${escHtml(t('tab.progetti.prs'))}${forge.pulls ? ` <span class="wk-meta">${forge.pulls.length}</span>` : ''}</h3>`
      + (prsHtml ? `<div class="wk-list">${prsHtml}</div>` : empty(forge.errors && forge.errors.pulls ? t('tab.progetti.part_failed') : t('tab.progetti.prs_none')))
      + `<h3 class="wk-sub-title">${escHtml(t('tab.progetti.ci'))}${ci ? ` ${badge(t(`work.ci.${ci.state}`), ci.tone)}` : ''}</h3>`
      + (runsHtml ? `<div class="wk-list">${runsHtml}</div>` : empty(forge.ci_available === false ? t('tab.progetti.ci_unavailable') : t('tab.progetti.ci_none')))
      + (branchesHtml ? `<h3 class="wk-sub-title">${escHtml(t('tab.progetti.branches'))}</h3><div class="wk-minis">${branchesHtml}</div>` : '')
      + (forge.stale ? note(t('tab.progetti.stale')) : '');
  }
  const sessionsHtml = c && c.eri_code ? card('terminal', t('tab.progetti.sessions'), String((c.sessions || []).length),
    ((c.sessions || []).length ? '<div class="wk-list">' + c.sessions.map(s => `<div class="wk-row wk-row--static">
        ${icon('terminal', { size: 18, cls: 'wk-row-icon' })}<span class="wk-row-main"><span class="wk-row-title">${escHtml(s.title || s.branch || s.id)}</span>
        <span class="wk-row-meta">${escHtml([t(`tab.progetti.vis.${s.visibility || 'project'}`), who(s.author, S.members), s.status].filter(Boolean).join(' · '))}</span></span>
        <button type="button" class="wk-btn wk-btn--ghost" data-session="${escHtml(s.id)}">${escHtml(t('tab.progetti.open_session'))}</button></div>`).join('') + '</div>'
      : empty(t('tab.progetti.sessions_none')))
    + `<div class="wk-actions"><button type="button" class="wk-btn" data-act="new-session">${icon('add', { size: 17 })} ${escHtml(t('tab.progetti.new_session'))}</button></div>`)
    : (c ? card('terminal', t('tab.progetti.sessions'), '', note(t('tab.progetti.no_code_permission'))) : '');
  const graphOn = c && c.eri_code && S.forkView === 'graph';
  const [trackersHtml, forksHtml, graphHtml] = await Promise.all([trackerCard(), c && c.eri_code ? forksCard() : '',
    graphOn ? graphSection() : '']);
  return `<div class="wk-grid"><div class="wk-col">
      ${card('code', t('tab.progetti.repos'), '', (repoList ? `<div class="wk-list">${repoList}</div>` : empty(t('tab.progetti.no_repo'))) + forgeHtml)}
      ${forksHtml}
    </div><div class="wk-col">${sessionsHtml}${trackersHtml}</div></div>${graphHtml}`;
}

// Architettura (issue #355): the repo's services (docker-compose) or modules
// (code graph) as a Mermaid diagram made without any LLM, in the sandboxed
// viewer page of brain-assist (movable and zoomable, no network).
function archReason(reason) {
  switch (reason) {
    case 'no_repo': return t('tab.progetti.arch.reason.no_repo');
    case 'no_code_permission': return t('tab.progetti.arch.reason.no_code_permission');
    case 'not_configured': return t('tab.progetti.arch.reason.not_configured');
    case 'no_compose': return t('tab.progetti.arch.reason.no_compose');
    case 'no_graph': return t('tab.progetti.arch.reason.no_graph');
    case 'empty_scope': return t('tab.progetti.arch.reason.empty_scope');
    case 'bad_scope': return t('tab.progetti.arch.reason.bad_scope');
    default: return t('tab.progetti.arch.reason.unavailable');
  }
}

function archCurrentLevel() {
  if (S.archTrail.length > 0) return S.archTrail[S.archTrail.length - 1].level;
  return M.ARCH_LEVELS.includes(S.archLevel) ? S.archLevel : 'services';
}

function archCurrentScope() {
  if (S.archTrail.length > 0) return S.archTrail[S.archTrail.length - 1].scope || '';
  return '';
}

async function archRefresh() {
  if (document.hidden) return;
  const level = archCurrentLevel();
  const scope = archCurrentScope();
  try {
    const d = await W.architecture(S.sid, S.pid, level, scope);
    if (!root.isConnected) return;
    if (d.version && d.version !== S.archVersion) {
      S.archVersion = d.version;
      const details = d.details || {};
      if (S.archSel && !details[S.archSel]) S.archSel = null;
      await renderTab();
    }
  } catch (e) { /* swallow refresh errors */ }
}

function archStopRefresh() {
  if (archRefreshTimer) {
    clearInterval(archRefreshTimer);
    archRefreshTimer = null;
  }
}

function archStartRefresh() {
  archStopRefresh();
  archRefreshTimer = setInterval(archRefresh, 60000);
}

function archOnMessage(e) {
  if (!currentArchIframe || !M.archIsMessage(e, currentArchIframe.contentWindow)) return;
  const msg = e.data;
  if (msg.type === 'node') {
    S.archSel = msg.id || null;
    archRenderPanel();
  } else if (msg.type === 'export') {
    archHandleExport(msg);
  } else if (msg.type === 'ready') {
    if (S.archSel) {
      currentArchIframe.contentWindow.postMessage({ eri: 'arch/1', type: 'select', id: S.archSel }, '*');
    }
  }
}

async function archHandleExport(msg) {
  clearTimeout(archExportTimer);
  if (msg.error) {
    toast(t('tab.progetti.arch.export_error', { error: msg.error }));
    return;
  }
  if (!msg.format || !msg.data) return;
  try {
    let blob;
    let filename = M.archFileName(project().name || project().slug, archCurrentLevel(), archCurrentScope(), msg.format);
    if (msg.format === 'svg') {
      blob = new Blob([msg.data], { type: 'image/svg+xml' });
    } else if (msg.format === 'png') {
      const b64 = msg.data.split(',')[1] || msg.data;
      const binaryStr = atob(b64);
      const bytes = new Uint8Array(binaryStr.length);
      for (let i = 0; i < binaryStr.length; i++) bytes[i] = binaryStr.charCodeAt(i);
      blob = new Blob([bytes], { type: 'image/png' });
    } else return;
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  } catch (e) { toast(t('tab.progetti.arch.export_error', { error: e.message })); }
}

function archRenderPanel() {
  const el = root && root.querySelector('[data-arch-panel]');
  if (!el) return;
  const d = archCurrentData();
  if (!d || !d.details) {
    el.innerHTML = `<p class="wk-arch-empty">${escHtml(t('tab.progetti.arch.panel_empty'))}</p>`;
    return;
  }
  const detail = S.archSel ? d.details[S.archSel] : null;
  if (!detail) {
    el.innerHTML = `<p class="wk-arch-empty">${escHtml(t('tab.progetti.arch.panel_empty'))}</p>`;
    return;
  }
  const nv = M.archNodeView(detail);
  let html = `<header class="wk-arch-panel-head"><h3>${escHtml(nv.title || nv.kind)}</h3></header>
    <div class="wk-arch-panel-body">`;
  if (nv.kind) html += `<p class="wk-arch-panel-kind">${escHtml(t(`tab.progetti.arch.kind.${nv.kind}`, null, nv.kind))}</p>`;
  if (nv.description) html += `<p class="wk-text">${escHtml(nv.description)}</p>`;
  if (nv.path) html += `<p class="wk-mono wk-arch-panel-path">${escHtml(nv.path)}</p>`;
  if (nv.facts && nv.facts.length) {
    html += `<dl class="wk-arch-panel-facts">`;
    for (const [key, value] of nv.facts) {
      html += `<dt>${escHtml(t(key, null, key))}</dt><dd>${escHtml(String(value))}</dd>`;
    }
    html += `</dl>`;
  }
  if (nv.symbols && nv.symbols.length) {
    html += `<div class="wk-arch-panel-symbols">`;
    for (const sym of nv.symbols) html += `<span class="wk-mini">${escHtml(sym)}</span>`;
    html += `</div>`;
  }
  if (nv.files && nv.files.length) {
    html += `<h4 class="wk-arch-panel-subh">${escHtml(t('tab.progetti.arch.files'))}</h4><ul class="wk-arch-panel-files">`;
    for (const f of nv.files) {
      html += `<li><span class="wk-mono">${escHtml(f.path)}</span>`;
      if (f.nodes) html += ` <span class="wk-meta">${escHtml(t('tab.progetti.arch.n_nodes', { count: f.nodes }))}</span>`;
      if (f.description) html += ` <span class="wk-text">${escHtml(f.description)}</span>`;
      html += `</li>`;
    }
    html += `</ul>`;
    if (nv.more && nv.more > 0) {
      html += `<p class="wk-meta">+${escHtml(String(nv.more))} ${escHtml(t('tab.progetti.arch.other_files'))}</p>`;
    }
  }
  if (nv.drill) {
    html += `<button type="button" class="wk-btn wk-btn--primary" data-arch-drill="${escHtml(JSON.stringify(nv.drill))}">${escHtml(t('tab.progetti.arch.drill'))}</button>`;
  }
  html += `</div>`;
  el.innerHTML = html;
}

const archCurrentData = () => S.archData || {};

async function tabArchitecture() {
  if (M.isPersonalSid(S.sid)) {
    // SPEC §130: the diagram is a work-space route (404 space.not_found).
    archStopRefresh();
    return card('account_tree', t('tab.progetti.arch.title'), '', empty(t('tab.progetti.work_only')));
  }
  const level = archCurrentLevel();
  const scope = archCurrentScope();
  const theme = document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
  const archLevelChips = M.ARCH_LEVELS.map(lv => [lv, t(`tab.progetti.arch.${lv}`)]);
  const toolbarHtml = `<div class="wk-toolbar">
      ${chips('alevel', archLevelChips, level, t('tab.progetti.arch.view'))}
      ${S.archTrail.length > 0 ? `<nav class="wk-arch-breadcrumbs" aria-label="${escHtml(t('tab.progetti.arch.breadcrumbs'))}">
        <button type="button" class="wk-arch-crumb" data-arch-crumb="-1" aria-label="${escHtml(t('tab.progetti.arch.root'))}">${escHtml(t(`tab.progetti.arch.${M.ARCH_LEVELS.includes(S.archLevel) ? S.archLevel : 'services'}`))}</button>
        ${M.archCrumbs(S.archTrail).map((c, idx) => `<button type="button" class="wk-arch-crumb${c.last ? ' wk-arch-crumb--active' : ''}" data-arch-crumb="${escHtml(String(idx))}"${c.last ? ' aria-current="page"' : ''}>${escHtml(c.label || c.scope || String(idx + 1))}</button>`).join('')}
      </nav>` : ''}
      <button type="button" class="wk-btn wk-btn--ghost" data-arch-export="svg" aria-label="${escHtml(t('tab.progetti.arch.export_svg'))}">${icon('download', { size: 16 })}SVG</button>
      <button type="button" class="wk-btn wk-btn--ghost" data-arch-export="png" aria-label="${escHtml(t('tab.progetti.arch.export_png'))}">${icon('download', { size: 16 })}PNG</button>
      <button type="button" class="wk-btn wk-btn--ghost" data-arch-export="mmd" aria-label="${escHtml(t('tab.progetti.arch.export_mmd'))}">${icon('download', { size: 16 })}Mermaid</button>
    </div>`;

  const d = await W.architecture(S.sid, S.pid, level, scope);
  S.archData = d;
  S.archVersion = d.version;
  if (!d.available) {
    const nightlyHtml = ['no_graph', 'no_compose'].includes(d.reason) ? note(t('tab.progetti.arch.nightly')) : '';
    archStopRefresh();
    return toolbarHtml + card('account_tree', t('tab.progetti.arch.title'), d.repo || '', empty(archReason(d.reason)) + nightlyHtml);
  }
  archStartRefresh();
  const url = M.archRenderUrl(S.sid, S.pid, level, { theme, lang, scope });
  const src = d.source || {};
  const when = M.archWhen(src.updated_at || d.generated_at, lang);
  const from = src.kind === 'graphify' ? t('tab.progetti.arch.from_graph') : t('tab.progetti.arch.from_files', { files: M.archFiles(src) });
  const st = d.stats || {};
  const meta = [when ? t('tab.progetti.arch.updated', { when }) : '', from].filter(Boolean).join(' · ');
  const legends = {
    services: t('tab.progetti.arch.legend_services'),
    modules: t('tab.progetti.arch.legend_modules'),
    files: t('tab.progetti.arch.legend_files')
  };
  const legend = legends[level] || legends.modules;
  const cutHtml = st.truncated ? note(t('tab.progetti.arch.truncated', { shown: st.nodes || 0, total: st.total_nodes || 0 })) : '';
  const fallbackHtml = (d.available && d.fallback === 'code_graph') ? note(t('tab.progetti.arch.fallback_code_graph')) : '';
  const fullUrl = M.archRenderUrl(S.sid, S.pid, level, { theme, lang, scope });
  const fullHtml = `<a class="wk-btn wk-btn--ghost" href="${escHtml(fullUrl)}" target="_blank" rel="noopener noreferrer" aria-label="${escHtml(t('tab.progetti.arch.open_full'))}">${icon('open_in_new', { size: 16 })}<span class="wk-arch-full">${escHtml(t('tab.progetti.arch.open_full'))}</span></a>`;
  const bodyHtml = `<div class="wk-arch-body">
      <iframe class="wk-arch-frame" loading="lazy" sandbox="allow-scripts" referrerpolicy="no-referrer" allow=""
        title="${escHtml(t('tab.progetti.arch.frame_title'))}" src="${escHtml(url)}"></iframe>
      <aside class="wk-arch-panel" data-arch-panel aria-live="polite"></aside>
    </div>`;

  return toolbarHtml + `<section class="wk-card wk-arch">
      <header class="wk-card-head">${icon('account_tree', { size: 19, cls: 'wk-card-icon' })}
        <h2 class="wk-card-title">${escHtml(t('tab.progetti.arch.title'))}</h2>
        <span class="wk-meta">${escHtml(d.repo || '')}</span>${fullHtml}</header>
      <p class="wk-row-meta wk-arch-meta">${escHtml(meta)}</p>
      ${fallbackHtml}
      ${bodyHtml}
      <p class="wk-row-meta wk-arch-legend">${escHtml(legend)}</p>${cutHtml}
    </section>`;
}

// Mappe (SPEC §181): the code maps of the project's primary repository.
// Floorplan's map in a sandboxed frame (opaque origin, no network); its
// Health list only with the code permission (the server leaves it out).
function mapsStop() {
  if (mapsTimer) { clearTimeout(mapsTimer); mapsTimer = null; }
}

function mapsPoll(pid) {
  mapsStop();
  mapsTimer = setTimeout(() => {
    mapsTimer = null;
    if (root && root.isConnected && S.tab === 'mappe' && S.pid === pid) renderTab();
  }, 10000);
}

async function tabMaps() {
  if (M.isPersonalSid(S.sid)) {
    return card('map', t('tab.progetti.maps.title'), '', empty(t('tab.progetti.work_only')));
  }
  const pid = S.pid;
  const d = await W.maps(S.sid, pid);
  const m = M.mapsState(d);
  const meta = d.meta || {};
  const st = meta.stats || {};
  const rows = [];
  const ds = M.diagramsState(d);
  if (m.phase === 'active' || ds.job.phase === 'active') mapsPoll(pid);
  if (m.phase === 'active') {
    const pr = m.progress || {};
    rows.push(note(m.translating
      ? t('tab.progetti.maps.translating', { done: m.translating.done || 0, total: m.translating.total })
      : m.state === 'running'
      ? t('tab.progetti.maps.running', { calls: pr.llm_calls || 0, tokens: M.mapsTokens((pr.input_tokens || 0) + (pr.output_tokens || 0), lang) || '0' })
      : m.state === 'waiting' ? t('tab.progetti.maps.waiting')
        : t('tab.progetti.maps.queued', { position: m.position || 1 })));
  }
  if (m.error) rows.push(note(t(`tab.progetti.maps.error.${m.error}`, null, t('tab.progetti.maps.error.other', { code: m.error }))));
  if (m.phase === 'unavailable' || (m.phase === 'none' && m.reason)) {
    rows.push(empty(t(`tab.progetti.maps.reason.${m.reason || 'not_configured'}`, null, t('tab.progetti.maps.reason.not_configured'))));
  } else if (!d.meta && m.phase !== 'active') {
    rows.push(empty(t(d.can_generate ? 'tab.progetti.maps.none_generate' : 'tab.progetti.maps.none')));
  }
  let frameHtml = '';
  if (d.meta) {
    const when = M.archWhen(meta.generated_at, lang);
    const facts = [
      t('tab.progetti.maps.commit', { commit: m.commit, when }),
      m.behind === null ? '' : m.stale ? t('tab.progetti.maps.behind', { count: m.behind }) : t('tab.progetti.maps.current'),
    ].filter(Boolean).join(' · ');
    const made = [
      meta.model ? t('tab.progetti.maps.model', { model: meta.model }) : '',
      M.MAPS_LANGUAGES.includes(meta.language) ? t(`tab.progetti.maps.lang.${meta.language}`) : '',
      M.mapsDuration(meta.duration_s),
      M.mapsTokens((meta.input_tokens || 0) + (meta.output_tokens || 0), lang) ? t('tab.progetti.maps.tokens', { tokens: M.mapsTokens((meta.input_tokens || 0) + (meta.output_tokens || 0), lang) }) : '',
    ].filter(Boolean).join(' · ');
    const cover = st.files ? t('tab.progetti.maps.coverage', { described: st.files_described || 0, files: st.files }) : '';
    rows.push(`<p class="wk-row-meta">${escHtml(facts)}</p>`);
    if (made) rows.push(`<p class="wk-row-meta">${escHtml(made)}</p>`);
    if (cover) rows.push(`<p class="wk-row-meta">${escHtml(cover)}</p>`);
    const fb = M.mapsFallback(meta.cloud_fallback);
    if (fb) rows.push(note(t(`tab.progetti.maps.fallback.${fb}`, null, t('tab.progetti.maps.fallback.other', { code: meta.cloud_fallback }))));
    if (d.health && Number.isInteger(st.health_high)) rows.push(note(t('tab.progetti.maps.health', { count: st.health_high })));
    if (!d.health) rows.push(note(t('tab.progetti.maps.health_code_only')));
    const url = M.mapsViewUrl(S.sid, pid);
    frameHtml = `<div class="wk-arch-body wk-arch-body--solo">
        <iframe class="wk-arch-frame wk-arch-frame--map" loading="lazy" sandbox="allow-scripts" referrerpolicy="no-referrer" allow=""
          title="${escHtml(t('tab.progetti.maps.frame_title'))}" src="${escHtml(url)}"></iframe></div>`;
  }
  // SPEC §181 decision 9: the person chooses the model (local or the space's
  // Claude Haiku, the code then goes to Anthropic) and the map's language, per run
  if (m.action) rows.push(mapsChoiceHtml(d, pid));
  const autoHtml = mapsAutoHtml(d);
  if (autoHtml) rows.push(autoHtml);
  const budgetHtml = mapsBudgetHtml(d);
  if (budgetHtml) rows.push(budgetHtml);
  if (d.can_manage && d.settings) {
    const local = d.settings.initial_model === 'local';
    rows.push(`<label class="wk-check"><input type="checkbox" data-maps-local${local ? ' checked' : ''}>
      <span>${escHtml(t('tab.progetti.maps.force_local'))}</span></label>`);
  }
  const actions = [];
  if (m.action) {
    actions.push(`<button type="button" class="wk-btn wk-btn--primary" data-act="maps-generate">${icon(m.action === 'update' ? 'refresh' : 'add', { size: 17 })} ${escHtml(t(`tab.progetti.maps.${m.action}`))}</button>`);
  }
  if (d.meta) {
    actions.push(`<a class="wk-btn wk-btn--ghost" href="${escHtml(M.mapsViewUrl(S.sid, pid))}" target="_blank" rel="noopener noreferrer">${icon('open_in_new', { size: 16 })} ${escHtml(t('tab.progetti.maps.open'))}</a>`);
  }
  const actionsHtml = actions.join('');
  const bodyHtml = rows.join('') + (actionsHtml ? `<div class="wk-actions">${actionsHtml}</div>` : '')
    + note(t('tab.progetti.maps.local_hint'));
  return `<section class="wk-card wk-arch">
      <header class="wk-card-head">${icon('map', { size: 19, cls: 'wk-card-icon' })}
        <h2 class="wk-card-title">${escHtml(t('tab.progetti.maps.floorplan'))}</h2>
        <span class="wk-meta">${escHtml(t(`tab.progetti.maps.phase.${m.phase}`))}</span></header>
      ${bodyHtml}${frameHtml}
    </section>${diagramsHtml(d, ds, pid)}`;
}

// P4 (SPEC §181.17): Archify's diagrams on demand — one diagram per question,
// source-backed, checked by the runner without a browser; each one in a
// sandboxed frame (opaque origin, no network), like the map
function diagramsHtml(d, ds, pid) {
  if (d.available === false && !ds.list.length) return '';
  const rows = [];
  const j = ds.job;
  if (j.phase === 'active') {
    rows.push(note(j.checking ? t('tab.progetti.maps.diagram.checking')
      : j.state === 'running' ? t('tab.progetti.maps.diagram.running', { question: j.question, calls: j.calls || 0 })
        : j.state === 'waiting' ? t('tab.progetti.maps.waiting')
          : t('tab.progetti.maps.diagram.queued', { question: j.question, position: j.position || 1 })));
  } else if (j.phase === 'failed') {
    rows.push(note(t(`tab.progetti.maps.diagram.error.${j.error}`, null, t('tab.progetti.maps.diagram.error.other', { code: j.error }))));
  }
  if (!ds.list.length && j.phase !== 'active') rows.push(empty(t('tab.progetti.maps.diagram.none')));
  const open = S.diagramOpen && S.diagramOpen.pid === pid ? S.diagramOpen.slug : '';
  for (const g of ds.list) {
    const when = M.archWhen(g.generatedAt, lang);
    const facts = [g.type ? t(`tab.progetti.maps.diagram.type.${g.type}`) : '', g.commit ? t('tab.progetti.maps.commit', { commit: g.commit, when }) : when,
      g.model ? t('tab.progetti.maps.model', { model: g.model }) : ''].filter(Boolean).join(' · ');
    const delHtml = d.can_draw ? `<button type="button" class="wk-btn wk-btn--ghost" data-act="maps-diagram-delete" data-slug="${escHtml(g.slug)}">${icon('delete', { size: 16 })} ${escHtml(t('tab.progetti.maps.diagram.delete'))}</button>` : '';
    const frameHtml = open === g.slug ? `<div class="wk-arch-body wk-arch-body--solo">
        <iframe class="wk-arch-frame wk-arch-frame--map" loading="lazy" sandbox="allow-scripts" referrerpolicy="no-referrer" allow=""
          title="${escHtml(g.title)}" src="${escHtml(M.diagramViewUrl(S.sid, pid, g.slug))}"></iframe></div>` : '';
    rows.push(`<div class="wk-maps-diagram">
        <p class="wk-row-title">${escHtml(g.title)}</p>
        <p class="wk-row-meta">${escHtml(facts)}</p>
        ${g.question ? `<p class="wk-row-meta">${escHtml(t('tab.progetti.maps.diagram.asked', { question: g.question }))}</p>` : ''}
        ${g.fallback ? note(t(`tab.progetti.maps.fallback.${g.fallback}`, null, t('tab.progetti.maps.fallback.other', { code: g.fallback }))) : ''}
        <div class="wk-actions">
          <button type="button" class="wk-btn wk-btn--ghost" data-act="maps-diagram-show" data-slug="${escHtml(g.slug)}">${icon(open === g.slug ? 'visibility_off' : 'visibility', { size: 16 })} ${escHtml(t(open === g.slug ? 'tab.progetti.maps.diagram.hide' : 'tab.progetti.maps.diagram.show'))}</button>
          <a class="wk-btn wk-btn--ghost" href="${escHtml(M.diagramViewUrl(S.sid, pid, g.slug))}" target="_blank" rel="noopener noreferrer">${icon('open_in_new', { size: 16 })} ${escHtml(t('tab.progetti.maps.open'))}</a>
          ${delHtml}
        </div>${frameHtml}
      </div>`);
  }
  if (ds.canDraw && !ds.full) rows.push(diagramFormHtml(d, pid));
  if (ds.full) rows.push(note(t('tab.progetti.maps.diagram.full')));
  rows.push(note(t('tab.progetti.maps.diagram.hint')));
  const rowsHtml = rows.join('');
  return `<section class="wk-card wk-arch">
      <header class="wk-card-head">${icon('account_tree', { size: 19, cls: 'wk-card-icon' })}
        <h2 class="wk-card-title">${escHtml(t('tab.progetti.maps.diagram.title'))}</h2>
        <span class="wk-meta">${escHtml(String(ds.list.length))}</span></header>
      ${rowsHtml}
    </section>`;
}

/** The «Nuovo diagramma» draft of this project (kept across the tab's polls). */
function diagramDraft(pid) {
  if (!S.diagramDraft || S.diagramDraft.pid !== pid) S.diagramDraft = { pid, question: '', type: '', model: '', language: '' };
  return S.diagramDraft;
}

function diagramFormHtml(d, pid) {
  const dr = diagramDraft(pid);
  const ch = M.mapsChoice(d.choices, lang, { model: dr.model || (d.diagram_model === 'cloud' ? 'cloud' : 'local'), language: dr.language });
  const radio = (id, label, disabled) => `<label class="wk-check"><input type="radio" name="diagram-model-${escHtml(pid)}"
      value="${escHtml(id)}" data-diagram-model${ch.model === id ? ' checked' : ''}${disabled ? ' disabled' : ''}><span>${escHtml(label)}</span></label>`;
  const typesHtml = ['', ...M.DIAGRAM_TYPES].map(x => `<option value="${escHtml(x)}"${x === dr.type ? ' selected' : ''}>${escHtml(x ? t(`tab.progetti.maps.diagram.type.${x}`) : t('tab.progetti.maps.diagram.type_auto'))}</option>`).join('');
  const langsHtml = ch.languages.map(l => `<option value="${escHtml(l)}"${l === ch.language ? ' selected' : ''}>${escHtml(t(`tab.progetti.maps.lang.${l}`))}</option>`).join('');
  const cloudLabel = ch.cloud.label || t('tab.progetti.maps.choice.haiku');
  const localHtml = radio('local', t('tab.progetti.maps.choice.local'), false);
  const cloudHtml = radio('cloud', cloudLabel, !ch.cloud.available);
  return `<fieldset class="wk-maps-choice"><legend class="wk-row-meta">${escHtml(t('tab.progetti.maps.diagram.new'))}</legend>
      <textarea class="search-input" rows="2" maxlength="500" data-diagram-question
        placeholder="${escHtml(t('tab.progetti.maps.diagram.placeholder'))}" aria-label="${escHtml(t('tab.progetti.maps.diagram.question'))}">${escHtml(dr.question)}</textarea>
      <label class="wk-row-meta">${escHtml(t('tab.progetti.maps.diagram.type_label'))}
        <select class="search-input" data-diagram-type aria-label="${escHtml(t('tab.progetti.maps.diagram.type_label'))}">${typesHtml}</select></label>
      ${localHtml}
      ${cloudHtml}
      ${note(ch.model === 'cloud' ? t('tab.progetti.maps.diagram.next_cloud', { model: cloudLabel }) : t('tab.progetti.maps.diagram.next_local'))}
      <label class="wk-row-meta">${escHtml(t('tab.progetti.maps.choice.language'))}
        <select class="search-input" data-diagram-lang aria-label="${escHtml(t('tab.progetti.maps.choice.language'))}">${langsHtml}</select></label>
      <div class="wk-actions"><button type="button" class="wk-btn wk-btn--primary" data-act="maps-diagram-new">${icon('add', { size: 17 })} ${escHtml(t('tab.progetti.maps.diagram.draw'))}</button></div>
    </fieldset>`;
}

async function diagramNew(btn) {
  const dr = diagramDraft(S.pid);
  if (dr.question.trim().length < 3) return toast(t('tab.progetti.maps.diagram.too_short'));
  btn.disabled = true;
  try {
    const d = await W.maps(S.sid, S.pid);
    const ch = M.mapsChoice(d.choices, lang, { model: dr.model || (d.diagram_model === 'cloud' ? 'cloud' : 'local'), language: dr.language });
    const r = await W.mapsDiagram(S.sid, S.pid, M.diagramBody(dr.question, dr.type, ch));
    const fb = M.mapsFallback(r && r.run && r.run.cloud_fallback);
    toast(t(fb ? 'tab.progetti.maps.diagram.queued_local_toast' : 'tab.progetti.maps.diagram.queued_toast',
      { position: (r && r.job && r.job.position) || 1 }));
    S.diagramDraft = null;
  } catch (e) {
    toast(t('tab.progetti.maps.generate_error', { message: errText(e) }));
  }
  return renderTab();
}

async function diagramDelete(slug) {
  if (!window.confirm(t('tab.progetti.maps.diagram.delete_confirm'))) return;
  try {
    await W.mapsDiagramDelete(S.sid, S.pid, slug);
  } catch (e) {
    toast(t('tab.progetti.maps.generate_error', { message: errText(e) }));
  }
  return renderTab();
}

/** The person's pick for this project's next run (kept across the tab's polls). */
function mapsPick(pid) {
  if (!S.mapsPick || S.mapsPick.pid !== pid) S.mapsPick = { pid, model: '', language: '' };
  return S.mapsPick;
}

function mapsChoiceHtml(d, pid) {
  const pick = mapsPick(pid);
  pick.choices = d.choices;
  const ch = M.mapsChoice(d.choices, lang, pick);
  const radio = (id, label, disabled) => `<label class="wk-check"><input type="radio" name="maps-model-${escHtml(pid)}"
      value="${escHtml(id)}" data-maps-model${ch.model === id ? ' checked' : ''}${disabled ? ' disabled' : ''}><span>${escHtml(label)}</span></label>`;
  const cloudLabel = ch.cloud.label || t('tab.progetti.maps.choice.haiku');
  const localHtml = radio('local', t('tab.progetti.maps.choice.local'), false);
  const cloudHtml = radio('cloud', cloudLabel, !ch.cloud.available);
  const langsHtml = ch.languages.map(l => `<option value="${escHtml(l)}"${l === ch.language ? ' selected' : ''}>${escHtml(t(`tab.progetti.maps.lang.${l}`))}</option>`).join('');
  const kind = d.meta ? 'refresh' : 'local';
  return `<fieldset class="wk-maps-choice"><legend class="wk-row-meta">${escHtml(t('tab.progetti.maps.choice.model'))}</legend>
      ${localHtml}
      ${cloudHtml}
      ${ch.cloud.available ? '' : note(t(`tab.progetti.maps.choice.cloud_${ch.cloud.reason === 'policy' ? 'policy' : 'no_key'}`))}
      ${note(ch.model === 'cloud' ? t('tab.progetti.maps.next_cloud', { model: cloudLabel }) : t(`tab.progetti.maps.next_${kind}`))}
      <label class="wk-row-meta">${escHtml(t('tab.progetti.maps.choice.language'))}
        <select class="search-input" data-maps-lang aria-label="${escHtml(t('tab.progetti.maps.choice.language'))}">${langsHtml}</select></label>
    </fieldset>`;
}

// P2 (SPEC §181.15): refreshed by itself when work lands on the default
// branch (debounced), weekly at night as a fallback; local model unless chosen
function mapsAutoHtml(d) {
  const a = M.mapsAutoView(d);
  if (!a.show && !a.enabled) return '';
  const lines = [];
  if (a.enabled) {
    lines.push(note(t(a.model === 'cloud' ? 'tab.progetti.maps.auto.on_cloud' : 'tab.progetti.maps.auto.on_local')));
    if (a.due) {
      const when = new Date(a.due).toLocaleTimeString(lang, { hour: '2-digit', minute: '2-digit' });
      lines.push(note(t(d.meta ? 'tab.progetti.maps.auto.due' : 'tab.progetti.maps.auto.due_first', { when })));
    } else if (!d.meta) {
      lines.push(note(t('tab.progetti.maps.auto.first_night')));
    }
    if (a.last) lines.push(note(t(`tab.progetti.maps.auto.last.${a.last}`)));
    if (a.error) lines.push(note(t('tab.progetti.maps.auto.error', { code: a.error })));
  }
  const cloudHtml = a.enabled && a.show && (a.cloudAvailable || a.model === 'cloud')
    ? `<label class="wk-check"><input type="checkbox" data-maps-auto-cloud${a.model === 'cloud' ? ' checked' : ''}${a.cloudAvailable ? '' : ' disabled'}>
        <span>${escHtml(t('tab.progetti.maps.auto.cloud'))}</span></label>` : '';
  const linesHtml = lines.join('') + (a.enabled ? '' : note(t('tab.progetti.maps.auto.hint')));
  return `<fieldset class="wk-maps-choice"><legend class="wk-row-meta">${escHtml(t('tab.progetti.maps.auto.title'))}</legend>
      <label class="wk-check"><input type="checkbox" data-maps-auto${a.enabled ? ' checked' : ''}${a.show ? '' : ' disabled'}>
        <span>${escHtml(t('tab.progetti.maps.auto.toggle'))}</span></label>
      ${cloudHtml}
      ${linesHtml}
    </fieldset>`;
}

// SPEC §181.16: every run, local or cloud, is charged to the project's budget (§106.3)
function mapsBudgetHtml(d) {
  const b = M.mapsBudgetView(d);
  if (!b.show) return '';
  const used = [
    t('tab.progetti.maps.budget.runs', { count: b.runs }),
    b.tokens ? t('tab.progetti.maps.tokens', { tokens: M.mapsTokens(b.tokens, lang) }) : '',
    M.mapsDuration(b.seconds),
    b.amount !== null ? b.amount.toLocaleString(lang, { style: 'currency', currency: b.currency, maximumFractionDigits: 2 }) : '',
  ].filter(Boolean).join(' · ');
  return `<p class="wk-row-meta">${escHtml(t('tab.progetti.maps.budget.month', { used }))}</p>`
    + (b.blocked ? note(t(`tab.progetti.maps.budget.${b.paused ? 'paused' : 'over'}`)) : '');
}

async function mapsSetAuto(on, cloud) {
  try {
    await W.mapsAuto(S.sid, S.pid, M.mapsAutoBody(on, cloud));
  } catch (e) {
    toast(t('tab.progetti.maps.generate_error', { message: errText(e) }));
  }
  return renderTab();
}

async function mapsSetLocal(on) {
  try {
    await W.mapsSettings(S.sid, S.pid, { initial_model: on ? 'local' : 'auto' });
  } catch (e) {
    toast(t('tab.progetti.maps.generate_error', { message: errText(e) }));
  }
  return renderTab();
}

async function mapsGenerate(btn) {
  btn.disabled = true;
  try {
    const pick = mapsPick(S.pid);
    const r = await W.mapsGenerate(S.sid, S.pid, M.mapsGenerateBody(M.mapsChoice(pick.choices, lang, pick)));
    const job = (r && r.job) || {};
    const fb = M.mapsFallback(r && r.run && r.run.cloud_fallback);
    toast(fb ? t('tab.progetti.maps.queued_local_toast', { position: job.position || 1 })
      : t('tab.progetti.maps.queued_toast', { position: job.position || 1 }));
  } catch (e) {
    toast(t('tab.progetti.maps.generate_error', { message: errText(e) }));
  }
  return renderTab();
}

// «Grafo» (SPEC §87): the fork graph, laid out by the server; filters, search, a commit's detail
function graphState() {
  if (!S.graph || S.graph.pid !== S.pid) {
    S.graph = { pid: S.pid, include: new Set(['active', 'abandoned']), q: '', data: null, error: null, sel: -1,
      detail: null, limit: 300 };
  }
  return S.graph;
}

async function graphSection() {
  const G = graphState();
  try {
    G.data = await W.forksGraph(S.sid, S.pid, FG.includeParam(G.include), G.limit);
    G.error = null;
  } catch (e) { G.error = e; G.data = null; }
  return `<section class="wk-card fg-card" data-fg aria-label="${escHtml(t('tab.progetti.graph.title'))}">
    <div data-fg-head>${graphHeadHtml()}</div><div data-fg-main>${graphMainHtml()}</div></section>`;
}

function graphHeadHtml() {
  const G = graphState();
  const box = st => `<label class="fg-filter"><input type="checkbox" data-fg-include="${escHtml(st)}"${escHtml(G.include.has(st) ? ' checked' : '')}>
    <span>${escHtml(t(`tab.progetti.graph.show_${st}`))}</span></label>`;
  const boxesHtml = ['active', 'merged', 'abandoned'].map(box).join('');
  return `<header class="wk-card-head">${icon('account_tree', { size: 19, cls: 'wk-card-icon' })}
      <h2 class="wk-card-title">${escHtml(t('tab.progetti.graph.title'))}</h2></header>
    <div class="fg-tools">${boxesHtml}
      <input type="search" class="fg-search" data-fg-search value="${escHtml(G.q)}" placeholder="${escHtml(t('tab.progetti.graph.search'))}"
        aria-label="${escHtml(t('tab.progetti.graph.search'))}"></div>`;
}

function graphMainHtml() {
  const G = graphState();
  if (G.error) return failed(G.error, t('tab.progetti.graph.title'));
  const d = G.data;
  if (!d) return loading();
  if (d.available === false) return note(t('tab.progetti.forks_no_local'));
  const rows = d.rows || [];
  if (!rows.length) return empty(t('tab.progetti.graph.empty'));
  const hits = FG.search(rows, G.q);
  const legendHtml = FG.legend(rows).map(l => `<span class="fg-legend-item"><i class="fg-swatch ${escHtml(FG.colourClass(l.colour))}"></i>${escHtml(l.name)}${
    l.state ? ` <small>${escHtml(t(`tab.chat.code.forks.state.${l.state}`))}</small>` : ''}</span>`).join('');
  const stacksHtml = FG.stacks(d.forks).map(x => `<li>${escHtml(t('tab.progetti.graph.stacked', { branch: x.branch, on: x.on }))}</li>`).join('');
  const pad = FG.lanesWidth(d.lanes) + 8;
  const svgHtml = FG.svgHtml(rows, d.lanes, { hits, sel: G.sel });
  const rowsHtml = rows.map((r, i) => {
    const labelsHtml = (r.labels || []).map(l => `<span class="fg-label ${escHtml(FG.colourClass(l.colour))}${l.kind === 'default' ? ' fg-label--main' : ''}">${escHtml(l.name)}${
      l.pr && l.pr.number ? ` · #${escHtml(String(l.pr.number))}` : ''}${l.fork ? ` · ${escHtml(l.fork)}` : ''}</span>`).join('');
    const text = r.wip ? t('tab.progetti.graph.wip', { n: r.changes || 0 }) : r.subject;
    const meta = r.wip ? '' : [r.short, r.author, r.time ? ago(r.time) : ''].filter(Boolean).join(' · ');
    return `<li><button type="button" class="fg-row${i === G.sel ? ' fg-row--sel' : ''}${hits && !hits.has(i) ? ' fg-dim' : ''}" data-fg-row="${escHtml(String(i))}"
      style="padding-left:${Number(pad)}px">${labelsHtml}<span class="fg-subject">${escHtml(text || '')}</span><span class="fg-meta">${escHtml(meta)}</span></button></li>`;
  }).join('');
  const moreHtml = d.truncated && G.limit < 2000
    ? `<div class="wk-actions"><button type="button" class="wk-btn wk-btn--ghost" data-act="fg-more">${escHtml(t('tab.progetti.graph.more'))}</button></div>` : '';
  return `<div class="fg-legend">${legendHtml}<span class="fg-legend-item"><i class="fg-swatch fg-swatch--wip"></i>${escHtml(t('tab.progetti.graph.legend_wip'))}</span></div>`
    + (stacksHtml ? `<ul class="fg-stacks">${stacksHtml}</ul>` : '')
    + `<div class="fg-layout"><div class="fg-body">${svgHtml}<ol class="fg-rows">${rowsHtml}</ol></div>`
    + `<aside class="fg-detail">${detailHtml()}</aside></div>${moreHtml}`;
}

function detailHtml() {
  const G = graphState();
  const r = G.data && (G.data.rows || [])[G.sel];
  if (!r) return note(t('tab.progetti.graph.pick'));
  const fk = FG.forkOf(r, G.data.forks);
  let forkHtml = '';
  if (fk) {
    const facts = [fk.branch, fk.state ? t(`tab.chat.code.forks.state.${fk.state}`) : '',
      fk.ahead != null || fk.behind != null ? `↑${fk.ahead || 0} ↓${fk.behind || 0}` : '',
      fk.dirty ? t('tab.chat.code.forks.dirty', { n: fk.changes || 0 }) : fk.dirty === false ? t('tab.chat.code.forks.clean') : '',
      fk.stacked_on ? t('tab.progetti.graph.stacked', { branch: fk.branch, on: fk.stacked_on }) : ''].filter(Boolean).join(' · ');
    const prHtml = fk.pr && fk.pr.number && /^https:\/\//.test(fk.pr.url || '')
      ? `<a href="${escHtml(fk.pr.url)}" target="_blank" rel="noopener noreferrer">PR #${escHtml(String(fk.pr.number))}</a>` : '';
    const cleanHtml = fk.cleanable && G.data.can_clean
      ? `<button type="button" class="wk-btn wk-btn--ghost" data-act="fork-clean" data-fork="${escHtml(fk.path || '')}">${escHtml(t('tab.chat.code.forks.clean_fork'))}</button>` : '';
    forkHtml = `<div class="fg-fork"><h3 class="wk-sub-title">${escHtml(fk.path || fk.branch)}</h3><p class="wk-meta">${escHtml(facts)}</p>${prHtml}
      <div class="wk-actions"><button type="button" class="wk-btn" data-act="fork-session" data-branch="${escHtml(fk.branch || '')}">${escHtml(t('tab.progetti.graph.open_session'))}</button>${cleanHtml}</div></div>`;
  }
  if (r.wip) return forkHtml + note(t('tab.progetti.graph.wip', { n: r.changes || 0 }));
  const dt = G.detail && G.detail.sha === r.sha ? G.detail : null;
  let commitHtml = loading();
  if (dt && dt.error) commitHtml = failed(dt.error, r.short);
  else if (dt && dt.data) {
    const c = dt.data;
    const filesHtml = (c.files || []).map(f => `<li><span class="fg-fstat fg-fstat--${escHtml((f.status || 'M').toLowerCase())}">${escHtml(f.status || 'M')}</span>
      <span class="fg-fpath">${escHtml(f.path)}</span><span class="fg-fdelta">${escHtml(FG.fileDelta(f))}</span></li>`).join('');
    commitHtml = `<h3 class="wk-sub-title">${escHtml(r.short)}</h3><p class="wk-meta">${escHtml([c.author, c.time ? fmtDate(c.time * 1000) : ''].filter(Boolean).join(' · '))}</p>
      <pre class="fg-msg">${escHtml(c.message || '')}</pre>
      <p class="wk-meta">${escHtml(t('tab.progetti.graph.files', { count: c.files_total || 0 }))}</p><ul class="fg-files">${filesHtml}</ul>`;
  }
  return forkHtml + commitHtml;
}

function paintGraph() {
  const el = root && root.querySelector('[data-fg-main]');
  if (el) el.innerHTML = graphMainHtml();
}

async function selectRow(i) {
  const G = graphState();
  G.sel = i;
  const r = G.data && (G.data.rows || [])[i];
  paintGraph();
  if (!FG.isCommit(r) || (G.detail && G.detail.sha === r.sha && G.detail.data)) return;
  G.detail = { sha: r.sha };
  try { G.detail.data = await W.forksCommit(S.sid, S.pid, r.sha); } catch (e) { G.detail.error = e; }
  if (S.graph === G && G.sel === i) paintGraph();
}

async function refetchGraph() {
  const G = graphState();
  const el = root && root.querySelector('[data-fg-main]');
  if (el) el.innerHTML = loading();
  try { G.data = await W.forksGraph(S.sid, S.pid, FG.includeParam(G.include), G.limit); G.error = null; } catch (e) { G.error = e; }
  G.sel = -1;
  paintGraph();
}

// SPEC §98.10: the project's colour (its ERI Chat folder follows it)
function colorControlHtml(col) {
  const label = escHtml(t('tab.progetti.color'));
  const value = col ? ' value="' + escHtml(col) + '"' : '';
  const clear = col ? '<button type="button" class="icon-btn" data-act="color-clear" aria-label="' +
    escHtml(t('tab.progetti.color_clear')) + '">' + icon('close', { size: 18 }) + '</button>' : '';
  return '<label class="wk-pcolor" title="' + escHtml(t('tab.progetti.color_hint')) + '">' +
    '<input type="color" data-act-color' + value + ' aria-label="' + label + '"></label>' + clear;
}

async function setColor(color) {
  try {
    await W.patchProject(S.sid, S.pid, { color });
    toast(t('work.saved'));
    S.projects = await W.projects(S.sid);
    await renderProject();
  } catch (err) {
    toast(err.code === 'project.color_unavailable' ? t('tab.progetti.color_unavailable') : errText(err));
  }
}

function onChange(e) {
  const c = e.target.closest && e.target.closest('[data-act-color]');
  if (c) setColor(c.value);
  const ml = e.target.closest && e.target.closest('[data-maps-local]');
  if (ml) mapsSetLocal(ml.checked);
  const ma = e.target.closest && e.target.closest('[data-maps-auto]');
  if (ma) mapsSetAuto(ma.checked, false);
  const mc = e.target.closest && e.target.closest('[data-maps-auto-cloud]');
  if (mc) mapsSetAuto(true, mc.checked);
  const mm = e.target.closest && e.target.closest('[data-maps-model]');
  if (mm) { mapsPick(S.pid).model = mm.value; renderTab(); }
  const mg = e.target.closest && e.target.closest('[data-maps-lang]');
  if (mg) mapsPick(S.pid).language = mg.value;
  const dt = e.target.closest && e.target.closest('[data-diagram-type]');
  if (dt) diagramDraft(S.pid).type = dt.value;
  const dm = e.target.closest && e.target.closest('[data-diagram-model]');
  if (dm) { diagramDraft(S.pid).model = dm.value; renderTab(); }
  const dl = e.target.closest && e.target.closest('[data-diagram-lang]');
  if (dl) diagramDraft(S.pid).language = dl.value;
}

function onInput(e) {
  const dq = e.target.closest && e.target.closest('[data-diagram-question]');
  if (dq) { diagramDraft(S.pid).question = dq.value; return; }
  const q = e.target.closest && e.target.closest('[data-fg-search]');
  if (!q) return;
  graphState().q = q.value;
  paintGraph();
}

// «Fork» (SPEC §86): the local forks of the project's repo, their state, the cleanup
async function forksCard(fresh = false) {
  let d;
  try {
    d = await W.forks(S.sid, S.pid, fresh);
  } catch (e) { return card('call_split', t('tab.progetti.forks'), '', failed(e, t('tab.progetti.forks'))); }
  S.forks = { pid: S.pid, data: d, result: S.forks && S.forks.pid === S.pid ? S.forks.result : '' };
  if (!d.available) return card('call_split', t('tab.progetti.forks'), '', note(t('tab.progetti.forks_no_local')));
  const n = (d.forks || []).length;
  const viewHtml = `<button type="button" class="wk-btn wk-btn--ghost" data-act="fork-view" data-view="${S.forkView === 'graph' ? 'list' : 'graph'}"
    aria-pressed="${S.forkView === 'graph' ? 'true' : 'false'}">${escHtml(t(S.forkView === 'graph' ? 'tab.progetti.graph.hide' : 'tab.progetti.graph.show'))}</button>`;
  return card('call_split', t('tab.progetti.forks'), n ? String(n) : '',
    F.listHtml(d, { t, escHtml, canClean: !!d.can_clean, attr: 'data-act', project: d.project || '' })
    + (S.forks.result ? note(S.forks.result) : '')
    + (!d.can_clean && F.counts(d.forks).cleanable ? note(t('tab.progetti.forks_admin_only')) : ''), { action: viewHtml });
}

async function cleanForks(fork) {
  const d = S.forks && S.forks.pid === S.pid && S.forks.data;
  if (!d) return;
  const n = fork ? 1 : F.counts(d.forks).cleanable;
  if (!n || !window.confirm(F.confirmText(t, n))) return;
  let msg;
  try {
    msg = t('tab.chat.code.forks.done', F.result(await W.cleanForks(S.sid, S.pid, fork ? [fork] : [])));
  } catch (e) { msg = errText(e); }
  S.forks.result = msg;
  toast(msg);
  return reloadTab();
}

const httpsOnly = u => (/^https:\/\//.test(String(u || '')) ? String(u) : '#');

async function trackerCard() {
  if (M.isPersonalSid(S.sid) || !M.trackers(project()).length) return '';
  let d;
  try { d = await W.tracker(S.sid, S.pid); } catch (e) { return card('sync', t('tab.progetti.tracker_title'), '', failed(e, t('tab.progetti.tracker_title'))); }
  const rowsHtml = (d.trackers || []).map(tr => {
    const st = M.trackerState(tr, d.sync_enabled);
    return `<div class="wk-row wk-row--static">${dot(st.tone)}<span class="wk-row-main">
      <span class="wk-row-title">${escHtml(M.repoLabel(tr.ref))}</span>
      <span class="wk-row-meta">${escHtml([t(`work.tracker.${st.state}`), st.reason ? t(`work.tracker.reason.${st.reason}`, null, st.reason) : '',
        tr.last_run_at ? ago(tr.last_run_at) : ''].filter(Boolean).join(' · '))}</span></span></div>`;
  }).join('');
  return card('sync', t('tab.progetti.tracker_title'), '', `<div class="wk-list">${rowsHtml}</div>`
    + note(t('tab.progetti.tracker_hint')) + `<div class="wk-actions"><button type="button" class="wk-btn wk-btn--ghost" data-go-altro="forges">${escHtml(t('tab.progetti.tracker_manage'))}</button></div>`);
}

// Note (ERI Note folderHtml) and Documenti (Nextcloud folderHtml), SPEC §62
async function folderPanel(kind) {
  const link = M.linkOf(project(), kind);
  const manage = manages(openSpace());
  const title = t(`tab.progetti.folder.${kind}.title`);
  if (!link) {
    const form = manage ? `<form class="wk-inline-form" data-form="link-folder" data-kind="${escHtml(kind)}">
        <label class="visually-hidden" for="wk-folder-${escHtml(kind)}">${escHtml(t(`tab.progetti.folder.${kind}.input`))}</label>
        <input id="wk-folder-${escHtml(kind)}" name="ref" placeholder="${escHtml(t(`tab.progetti.folder.${kind}.placeholder`))}" required>
        <button type="submit" class="wk-btn">${escHtml(t('tab.progetti.folder.link'))}</button></form>` : '';
    return card(kind === 'note_folder' ? 'sticky_note_2' : 'folder_open', title, '',
      empty(t(`tab.progetti.folder.${kind}.none`)) + form + note(t(`tab.progetti.folder.${kind}.hint`)));
  }
  let body = `<div class="wk-row wk-row--static">${icon(kind === 'note_folder' ? 'sticky_note_2' : 'folder_open', { size: 18, cls: 'wk-row-icon' })}
    <span class="wk-row-main"><span class="wk-row-title wk-mono">${escHtml(link.ref)}</span></span></div>`;
  if (M.isPersonalSid(S.sid)) {
    // SPEC §130: the check is a work-space route (404 space.not_found) —
    // show the link as linked, with no live status.
    body += note(t(`tab.progetti.folder.${kind}.hint`));
    return card(kind === 'note_folder' ? 'sticky_note_2' : 'folder_open', title, '', body);
  }
  let chk = null, err = null;
  try { chk = await W.linkCheck(S.sid, S.pid, kind, link.ref); } catch (e) { err = e; }
  if (err) body += failed(err, title);
  else if (chk && chk.reason === 'not_configured') {
    body += `<div class="wk-callout">${escHtml(t('tab.progetti.folder.not_configured'))}
      <button type="button" class="wk-btn" data-go-altro="folders">${escHtml(t('tab.progetti.folder.connect'))}</button></div>`;
  } else if (chk && !chk.ok) {
    body += `<div class="wk-callout">${escHtml(t(`tab.progetti.folder.reason.${chk.reason}`, null, chk.reason || ''))}</div>`;
  } else if (chk) {
    if (kind === 'note_folder') body += `<p class="wk-text">${escHtml(chk.exists ? t('tab.progetti.folder.notes', { count: chk.notes || 0 }) : t('tab.progetti.folder.notes_new'))}</p>`;
    if (chk.link && /^https:\/\//.test(chk.link)) body += `<div class="wk-actions"><a class="wk-btn" href="${escHtml(chk.link)}" target="_blank" rel="noopener noreferrer">
      ${icon('open_in_new', { size: 17 })} ${escHtml(t('tab.progetti.folder.open'))}</a></div>`;
  }
  body += note(t(`tab.progetti.folder.${kind}.hint`));
  return card(kind === 'note_folder' ? 'sticky_note_2' : 'folder_open', title, '', body);
}

const tabNotes = () => folderPanel('note_folder');

// File: the project's local folder on the server, read-only (SPEC §147)
const tabFiles = async () => card('folder_open', t('work.files.title'), '', '<div class="wk-files" data-cf-host></div>');

async function tabDocs() {
  const folderHtml = await folderPanel('nextcloud_folder');
  if (M.isPersonalSid(S.sid)) return `<div class="wk-grid"><div class="wk-col">${folderHtml}</div></div>`;
  let docsCardHtml = '';
  try {
    const h = await hub();
    const docs = h.sections.docs;
    docsCardHtml = card('description', t('tab.progetti.docs'), docs ? String(docs.items.length) : '',
      docs ? (docs.items.length ? '<div class="wk-list">' + docs.items.map(docRow).join('') + '</div>' : empty(t('tab.progetti.docs_none')))
        : sectionError(h, 'docs'));
  } catch (e) { docsCardHtml = failed(e, t('tab.progetti.docs')); }
  return `<div class="wk-grid"><div class="wk-col">${folderHtml}</div><div class="wk-col">${docsCardHtml}</div></div>`;
}

// Chat: the project's chats, shared and private (SPEC §54.2)
async function tabChats() {
  if (M.isPersonalSid(S.sid)) return empty(t('tab.progetti.work_only'));
  const h = await hub();
  const c = h.sections.chats;
  if (!c) return sectionError(h, 'chats');
  const rowsHtml = (c.conversations || []).map(x => `<button type="button" class="wk-row" data-chat="${escHtml(x.id)}">
      ${icon('chat_bubble', { size: 18, cls: 'wk-row-icon' })}<span class="wk-row-main"><span class="wk-row-title">${escHtml(x.title || t('tab.progetti.chat_untitled'))}</span>
      <span class="wk-row-meta">${escHtml([who(x.author, S.members), ago(x.updated_at)].filter(Boolean).join(' · '))}</span></span>
      ${badge(t(`tab.progetti.vis.${x.visibility || 'project'}`), x.visibility === 'private' ? '' : 'lilac')}</button>`).join('');
  return card('forum', t('tab.progetti.chats'), String((c.conversations || []).length),
    (rowsHtml ? `<div class="wk-list">${rowsHtml}</div>` : empty(t('tab.progetti.chats_none')))
    + `<div class="wk-actions"><button type="button" class="wk-btn" data-act="new-chat">${icon('add', { size: 17 })} ${escHtml(t('tab.progetti.new_chat'))}</button></div>`);
}

// Membri: who reads the project, and how
async function tabMembers() {
  const people = await W.projectMembers(S.sid, S.pid);
  const membersHtml = people.map(m => `<div class="wk-row wk-row--static"><span class="wk-avatar" aria-hidden="true">${escHtml((m.display_name || m.user_id || '?').charAt(0).toUpperCase())}</span>
      <span class="wk-row-main"><span class="wk-row-title">${escHtml(m.display_name || m.user_id)}</span>
      <span class="wk-row-meta">${escHtml([t(`tab.sistema.spazi.role.${m.role}`, null, m.role),
        m.via === 'project' ? t(`tab.progetti.member.only_${m.project_role || 'member'}`, null, m.project_role || '') : t('tab.progetti.member.whole_space')].filter(Boolean).join(' · '))}</span></span></div>`).join('');
  return card('group', t('tab.progetti.members'), String(people.length), (membersHtml ? `<div class="wk-list">${membersHtml}</div>` : empty(t('tab.progetti.members_none')))
    + note(t('tab.progetti.members_hint')) + `<div class="wk-actions"><button type="button" class="wk-btn" data-share-project>${escHtml(t('tab.progetti.members_add'))}</button><button type="button" class="wk-btn wk-btn--ghost" data-go-altro="members">${escHtml(t('tab.progetti.members_manage'))}</button></div>`);
}

// «Add member…»: the same dialog and routes as sharing from the chat (a project's members, one source of truth;
// `GET/POST /v1/history/projects/{brain project id}/shares`). Personal calls: no space header.
async function shareProject() {
  const [sf, { assist }, ui] = await Promise.all([import('../chat/shared-folders-ui.js'), import('../chat/client.js'), import('../ui.js')]);
  sf.configure({ assist: (path, o = {}) => assist(path, { ...o, space: false }), t, escHtml, toast: ui.toast, modal: ui.modal,
    errorText: errText, me: '' });
  await sf.openShareDialog({ id: S.pid }, () => { if (S.tab === 'membri') renderTab(); });
}

// ── actions ─────────────────────────────────────────────────────────────────
// Switch the open project's section WITHOUT re-rendering the page (so no scroll position is lost): only the active marks move.
function gotoTab(key) {
  S.tab = key; save();
  root.querySelector('.wk-page')?.setAttribute('data-ptab-cur', S.tab);
  root.querySelectorAll('[data-ptab].wk-tab').forEach(b => {
    const on = b.dataset.ptab === S.tab;
    b.classList.toggle('active', on); b.setAttribute('aria-selected', String(on));
    if (on && b.scrollIntoView) b.scrollIntoView({ block: 'nearest', inline: 'center' });
  });
  const sel = root.querySelector('[data-psel]'); if (sel) sel.value = S.tab;
  root.querySelector('[data-panel]')?.setAttribute('aria-labelledby', `wk-ptab-${S.tab}`);
  panel(loading());
  return renderTab();
}

async function onClick(e) {
  const open = e.target.closest('[data-project]');
  if (open) {
    const sid = open.dataset.sid;
    const pid = open.dataset.project;
    if (sid && sid !== S.sid) {
      // A project of another space: its page reads that space (SPEC §131)
      S.sid = sid; S.pid = pid; S.tab = 'panoramica'; save();
      return refresh();
    }
    S.pid = pid; S.tab = 'panoramica'; save(); return renderProject();
  }
  if (e.target.closest('[data-share-project]')) return shareProject();
  const f = e.target.closest('[data-pfilter]');
  if (f) { S.filter = f.dataset.pfilter; return renderList(); }
  const tb = e.target.closest('[data-ptab]');
  if (tb) {
    return gotoTab(tb.dataset.ptab);
  }
  const sc = e.target.closest('[data-tscope]');
  if (sc) { S.ticketScope = sc.dataset.tscope; return renderTab(); }
  const al = e.target.closest('[data-alevel]');
  if (al) { S.archLevel = al.dataset.alevel; S.archTrail = []; S.archSel = null; return renderTab(); }
  const acr = e.target.closest('[data-arch-crumb]');
  if (acr) {
    const idx = Number(acr.dataset.archCrumb);
    S.archTrail = idx === -1 ? [] : S.archTrail.slice(0, idx + 1);
    S.archSel = null;
    return renderTab();
  }
  const aex = e.target.closest('[data-arch-export]');
  if (aex) {
    const fmt = aex.dataset.archExport;
    if (fmt === 'mmd') {
      const d = S.archData;
      if (d && d.mermaid) {
        const blob = new Blob([d.mermaid], { type: 'text/plain' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = M.archFileName(project().name || project().slug, archCurrentLevel(), archCurrentScope(), 'mmd');
        a.click();
        URL.revokeObjectURL(url);
      }
    } else if (fmt === 'svg' || fmt === 'png') {
      if (currentArchIframe) {
        clearTimeout(archExportTimer);
        archExportTimer = setTimeout(() => toast(t('tab.progetti.arch.export_error', { error: 'timeout' })), 8000);
        currentArchIframe.contentWindow.postMessage({ eri: 'arch/1', type: 'export', format: fmt }, '*');
      }
    }
    return;
  }
  const adr = e.target.closest('[data-arch-drill]');
  if (adr) {
    try {
      const drill = JSON.parse(adr.dataset.archDrill);
      if (drill && drill.level) {
        const sel = S.archSel && S.archData && S.archData.details ? S.archData.details[S.archSel] : null;
        S.archTrail = M.archDrill(S.archTrail, { drill, label: (sel && sel.label) || drill.scope || '' });
        S.archSel = null;
        return renderTab();
      }
    } catch (err) { /* invalid json */ }
  }
  const tv = e.target.closest('[data-tview]');
  if (tv) { S.ticketView = tv.dataset.tview; return renderTab(); }
  const tk = e.target.closest('[data-ticket]');
  if (tk) return openTicket({ sid: S.sid, ref: tk.dataset.ticket, members: S.members, projects: S.projects, onChange: () => reloadTab() });
  const chat = e.target.closest('[data-chat]');
  if (chat) return openInChat({ conversation: chat.dataset.chat, space: S.sid });
  const ses = e.target.closest('[data-session]');
  if (ses) return openInChat({ code: ses.dataset.session, space: S.sid });
  const inc = e.target.closest('[data-fg-include]');
  if (inc) {
    const G = graphState();
    if (inc.checked) G.include.add(inc.dataset.fgInclude); else G.include.delete(inc.dataset.fgInclude);
    if (!G.include.size) { G.include.add(inc.dataset.fgInclude); inc.checked = true; return; }
    return refetchGraph();
  }
  const fgRow = e.target.closest('[data-fg-row]');
  if (fgRow) return selectRow(Number(fgRow.dataset.fgRow));
  const alt = e.target.closest('[data-go-altro]');
  if (alt) { appState.section = alt.dataset.goAltro; appState.sectionSpace = S.sid; return showTab('altro'); }
  const act = e.target.closest('[data-act]');
  if (!act) return;
  const a = act.dataset.act;
  if (a === 'back') { S.pid = ''; save(); return renderList(); }
  if (a === 'new-ticket') return newTicket({ sid: S.sid, projects: S.projects, projectId: S.pid, members: S.members, onCreated: () => reloadTab() });
  if (a === 'new-chat') return openInChat({ newChat: true, brainProject: S.pid, space: S.sid });
  if (a === 'new-session') return openInChat({ codeNew: true, space: S.sid });
  if (a === 'new-project') return createProject();
  if (a === 'face-toggle') return toggleFace(act.dataset.face).catch(err => toast(errText(err)));
  if (a === 'color-clear') return setColor('');
  if (a === 'fork-clean') return cleanForks(act.dataset.fork);
  if (a === 'fork-view') { S.forkView = act.dataset.view === 'graph' ? 'graph' : 'list'; return reloadTab(); }
  if (a === 'fg-more') { const G = graphState(); G.limit = Math.min(2000, G.limit + 300); return refetchGraph(); }
  if (a === 'fork-session') return openInChat({ codeNew: true, project: graphState().data && graphState().data.project, base: act.dataset.branch, space: S.sid });
  if (a === 'fork-clean-all') return cleanForks(null);
  if (a === 'tickets-move') return moveToTickets();
  if (a === 'maps-generate') return mapsGenerate(act);
  if (a === 'maps-diagram-new') return diagramNew(act);
  if (a === 'maps-diagram-delete') return diagramDelete(act.dataset.slug);
  if (a === 'maps-diagram-show') {
    const open = S.diagramOpen && S.diagramOpen.pid === S.pid && S.diagramOpen.slug === act.dataset.slug;
    S.diagramOpen = open ? null : { pid: S.pid, slug: act.dataset.slug };
    return renderTab();
  }
}

function reloadTab() { S.hub = null; return renderTab(); }

async function openInChat(what) {
  const m = await import('./chat.js');
  m.openLater?.(what);
  showTab('chat');
}

// SPEC §130: the «Ticket» tab's way out for a personal project — the same
// «Sposta in…» dialog Sistema → Spazi and the chat's project page use.
function moveToTickets() {
  const personal = personalSpace();
  const p = project();
  if (!personal || !p) return;
  openMoveDialog({
    spaces: spaces(), source: personal, project: { id: S.pid, name: p.name || p.slug || '' },
    onDone: () => { S.pid = ''; save(); refresh(); },
  });
}

async function createProject() {
  const name = (prompt(t('tab.progetti.new_prompt')) || '').trim();
  if (!name) return;

  // The space it goes in: the only one the person manages, else the space of
  // the project opened last (when managed there).
  const managed = spaces().filter(s => s && s.kind === 'work' && manages(s));
  const sid = managed.length === 1 ? managed[0].id : (managed.some(s => s.id === S.sid) ? S.sid : '');
  if (!sid) {
    toast(managed.length > 1 ? t('tab.progetti.pick_space_first') : t('tab.progetti.no_managed_space'));
    return;
  }

  try {
    const p = await W.createProject(sid, { name });
    toast(t('tab.progetti.created', { name: p.name || name }));
    // created from the one list: open it, in its space (SPEC §95.7)
    S.sid = sid; S.pid = p.id; S.tab = 'panoramica'; save();
    await refresh();
  } catch (err) { toast(errText(err)); }
}

// The folderHtml form of Note / Documenti: check first (SPEC §62), then link.
document.addEventListener('submit', async e => {
  const f = e.target.closest && e.target.closest('[data-form="link-folder"]');
  if (!f || !root || !root.contains(f)) return;
  e.preventDefault();
  const kind = f.dataset.kind;
  const ref = M.folderRef(kind, f.elements.ref.value);
  if (!ref) { toast(t('tab.progetti.folder.bad')); return; }
  try {
    const chk = await W.linkCheck(S.sid, S.pid, kind, ref);
    if (chk.reason === 'not_configured') { toast(t('tab.progetti.folder.not_configured')); return; }
    if (!chk.ok) { toast(t(`tab.progetti.folder.reason.${chk.reason}`, null, chk.reason || '')); return; }
    await W.addLink(S.sid, S.pid, { kind, ref: chk.ref || ref });
    toast(t('work.saved'));
    S.projects = await W.projects(S.sid);
    reloadTab();
  } catch (err) { toast(errText(err)); }
});
