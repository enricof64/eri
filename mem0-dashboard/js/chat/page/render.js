// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Rendering of the Chat page frame: skeleton, side column, conversation list, header, and the Projects / project / Artifacts / Code pages (SPEC §22).
 */
import { t, d as fmtDate } from '../../i18n.js';
import { escHtml, toast, icon, orb } from '../../ui.js';
import { hasWorkSpaces } from '../../space-state.js';
import * as SC from '../space-chat.js';
import * as AF from '../agent-filter.js';
import { headActions } from '../head-actions.js';
import { safeSnippet } from '../stream.js';
import { ICONS as ARTIFACT_ICONS, typeLabel, chatBrainProject, codeTaskText } from '../artifacts.js';
import * as pf from '../project-folders-ui.js';
import * as PP from '../project-page.js';
import { styleText } from '../style.js';
import * as sf from '../shared-folders-ui.js';
import * as codeUi from '../code-ui.js';
import * as studioUi from '../studio-ui.js';
import { api } from '../../api.js';
import { agentGlyph, findAgent, cssColor, pickerAgents } from '../agents.js';
import { ICONS as UI, convKind, isUnread, initials } from '../layout.js';
import { chatFolders, closeSide, menuButton } from './actions.js';
import { init, projectMoveSource, refreshLists, workChoices } from './boot.js';
import { agentAvatar, renderGallery } from './cards.js';
import {
  alive, art, assist, assistantName, CATEGORIES, chatError, currentAgent, errorText, projectById, root, S,
  SCOPES, setPending, viewSpace, viewSpaceId,
} from './core.js';
import { loadAgents, loadProjects, openConversation } from './data.js';
import { codeMarkHtml, codeView, renderMain, syncCode } from './main.js';

// ── rendering ────────────────────────────────────────────────────────────────
export function skeleton() {
  const nav = (act, icon, label) => `<button type="button" class="chat-nav-item" data-act="${escHtml(act)}" data-nav="${escHtml(act)}">`
    + icon + `<span>${escHtml(label)}</span></button>`;
  return `
  <div class="chat" data-side="closed" data-dock="${escHtml(S.dock ? 'open' : 'closed')}">
    <aside class="chat-side" id="chat-side" aria-label="${escHtml(t('tab.chat.history'))}">
      <div class="chat-side-head">
        <span class="chat-app-name"></span>
        <button type="button" class="chat-icon" data-act="search" aria-expanded="false"
          aria-label="${escHtml(t('tab.chat.search'))}" title="${escHtml(t('tab.chat.search'))}">` + UI.search + `</button>
        <button type="button" class="chat-icon chat-side-close" data-act="side-close"
          aria-label="${escHtml(t('common.close'))}" title="${escHtml(t('common.close'))}">${icon('close', { size: 18 })}</button>
      </div>
      <button type="button" class="chat-new-pill chat-new-pill--top" data-act="new">` + UI.plus + `<span>${escHtml(t('tab.chat.new'))}</span></button>
      <div class="chat-search-box" hidden>
        <input type="search" class="chat-search" placeholder="${escHtml(t('tab.chat.search'))}"
          aria-label="${escHtml(t('tab.chat.search'))}" value="${escHtml(S.q)}">
        <div class="chat-cats" role="tablist" aria-label="${escHtml(t('tab.chat.categories'))}"></div>
        <div class="chat-filters">
          <div class="chat-seg" role="group" aria-label="${escHtml(t('tab.chat.scope.label'))}"></div>
          <label class="chat-check"><input type="checkbox" data-act="archived"${S.archived ? ' checked' : ''}>
            ${escHtml(t('tab.chat.archived'))}</label>
        </div>
      </div>
      <nav class="chat-nav" aria-label="${escHtml(t('tab.chat.sections'))}">`
        + nav('projects', UI.project, t('tab.chat.nav.projects'))
        + nav('code', UI.code, t('tab.chat.nav.code'))
        + nav('artifacts', UI.artifact, t('tab.chat.nav.artifacts'))
        + nav('auto-schedules', UI.schedule, t('tab.chat.nav.scheduled'))   // panel title: t('tab.chat.sched.title')
        + nav('agents', UI.agent, t('tab.chat.nav.agents'))
        + nav('studio', UI.sparkle, t('tab.chat.nav.studio')) + `
      </nav>
      <div class="chat-recent-head"></div>
      <div class="chat-agent-filter" role="group" aria-label="${escHtml(t('tab.chat.agent_filter.chips_label'))}" hidden></div>
      <nav class="chat-list" aria-label="${escHtml(t('tab.chat.conversations'))}"></nav>
      <div class="chat-side-foot">
        <div class="chat-foot-me">
          <button type="button" class="chat-avatar" data-act="foot-menu" aria-haspopup="menu" aria-expanded="false"></button>
          <div class="chat-pop chat-foot-menu" role="menu" hidden>
            <button type="button" role="menuitem" data-act="auto-mcp">` + UI.plug + `<span>${escHtml(t('tab.chat.studio.sub.sources'))}</span></button>
            <button type="button" role="menuitem" data-act="auto-skills"><span class="chat-think-icon" aria-hidden="true">${icon('auto_awesome', { size: 16 })}</span><span>${escHtml(t('tab.chat.studio.sub.skills'))}</span></button>
            <button type="button" role="menuitem" data-act="auto-agenda">` + UI.schedule + `<span>${escHtml(t('tab.chat.agenda.title'))}</span></button>
            <button type="button" role="menuitem" data-act="project-new">` + UI.project + `<span>${escHtml(t('tab.chat.project.new'))}</span></button>
            <button type="button" role="menuitem" data-act="trash"><span class="chat-think-icon" aria-hidden="true">${icon('delete', { size: 16 })}</span><span>${escHtml(t('tab.chat.trash.open'))}</span></button>
            <button type="button" role="menuitemcheckbox" data-act="show-thinking" aria-checked="false"><span class="chat-think-icon" aria-hidden="true">${icon('lightbulb', { size: 16 })}</span><span>${escHtml(t('tab.chat.think.show'))}</span><span class="chat-check-mark" aria-hidden="true"></span></button>
          </div>
        </div>
      </div>
    </aside>
    <div class="chat-scrim" data-act="side-close"></div>
    <section class="chat-main" data-view="chat">
      <header class="chat-head"></header>
      <div class="chat-folderbar" hidden></div>
      <div class="chat-code-head" hidden></div>
      <div class="chat-log" role="log" aria-live="polite"></div>
      <div class="chat-code-live" hidden></div>
      <form class="chat-composer" autocomplete="off"></form>
      <div class="chat-drop" hidden>${escHtml(t('tab.chat.drop'))}</div>
      <div class="chat-page"></div>
    </section>
    <aside class="chat-art" hidden aria-label="${escHtml(t('tab.chat.artifacts.title'))}"></aside>
  </div>`;
}

export function renderAll() {
  if (!alive()) return;
  if (S.error) {
    const auth = S.error.status === 401 || String(S.error.code || '').startsWith('auth.');
    const ei = chatError(S.error, 'load');
    root.querySelector('.chat-main').innerHTML = `
      <div class="chat-blocked">
        <h2>${escHtml(t(auth ? 'tab.chat.err.auth_title' : 'tab.chat.err.unavailable_title'))}</h2>
        <p>${escHtml(auth ? t('tab.chat.err.auth_body') : ei.text)}</p>
        ${ei.code ? `<p><code class="chat-error-code">${escHtml(ei.code)}</code></p>` : ''}
        <button type="button" class="btn" data-act="${auth ? 'relogin' : 'retry'}">${escHtml(t(auth ? 'tab.chat.err.relogin' : 'tab.chat.retry'))}</button>
      </div>`;
    root.querySelector('.chat-side').hidden = true;
    return;
  }
  root.querySelector('.chat-side').hidden = false;
  renderSideChrome(); renderCats(); renderScope(); renderList();
  if (S.view === 'chat') renderMain(true); else renderPage();
}

/** App name, search box state, avatar, the highlighted section. */
export function renderSideChrome() {
  if (!alive()) return;
  root.querySelector('.chat-app-name').textContent = assistantName();
  const box = root.querySelector('.chat-search-box');
  box.hidden = !S.searchOpen;
  root.querySelector('[data-act="search"]').setAttribute('aria-expanded', String(S.searchOpen));
  const name = (S.me && (S.me.display_name || S.me.user_id)) || '';
  const av = root.querySelector('.chat-avatar');
  av.textContent = initials(name);
  av.title = name;
  av.setAttribute('aria-label', t('tab.chat.account', { name }));
  av.setAttribute('aria-expanded', String(S.footMenu));
  root.querySelector('.chat-foot-menu').hidden = !S.footMenu;
  const think = root.querySelector('[data-act="show-thinking"]');
  if (think) {
    think.setAttribute('aria-checked', String(S.showThinking));
    think.querySelector('.chat-check-mark').textContent = S.showThinking ? '✓' : '';
  }
  root.querySelectorAll('[data-nav]').forEach(b => {
    if (b.dataset.nav === 'code') b.hidden = codeUi.access() === 'forbidden';
    const on = b.dataset.nav === S.view || (b.dataset.nav === 'projects' && S.view === 'project');
    b.classList.toggle('active', on);
    if (on) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
  });
  paintInviteBadge();
}

export function renderCats() {
  const el = root?.querySelector('.chat-cats');
  if (!el) return;
  // every category; the ones with nothing are left out unless selected
  const shown = CATEGORIES.filter(c => c === S.category || (S.counts[c] || 0) > 0);
  // the Agents tab (§438) is offered once there is an agent, and while it is the chosen one
  if (S.category === AF.TAB || S.agents.length) shown.push(AF.TAB);
  const chip = (c, label, n) => `
    <button type="button" role="tab" class="chat-cat${c === S.category ? ' active' : ''}"
      aria-selected="${c === S.category}" data-cat="${escHtml(c)}">${escHtml(label)}<span
      class="chat-count">${escHtml(String(n ?? ''))}</span></button>`;
  el.innerHTML = chip('', t('tab.chat.cat.all'), '')
    + shown.map(c => chip(c, t(`tab.chat.cat.${c}`), S.counts[c])).join('');
}

export function renderScope() {
  const el = root?.querySelector('.chat-seg');
  if (!el) return;
  el.innerHTML = SCOPES.map(s => `
    <button type="button" class="chat-seg-btn${s === S.scope ? ' active' : ''}" aria-pressed="${s === S.scope}"
      data-scope="${escHtml(s)}">${escHtml(t(`tab.chat.scope.${s}`))}</button>`).join('');
}

function projectDot(p) {
  const color = p && /^#[0-9a-fA-F]{6}$/.test(p.color || '') ? p.color : '';
  return `<span class="chat-dot"${color ? ` style="background:${escHtml(color)}"` : ''} aria-hidden="true"></span>`;
}

/** Title to show. Until the server writes one (the automatic title arrives a
 * few seconds after the first exchange), the first question of the open
 * conversation, else the list preview with the markdown punctuation removed —
 * a raw table row is not a title. */
function convTitle(c) {
  if (c.title) return c.title;
  if (S.current?.conv?.id === c.id) {
    const first = S.current.messages.find(m => m.role === 'user');
    if (first) return displayContent(first).split('\n')[0].slice(0, 120);
  }
  const plain = String(c.preview || '').replace(/[|`#*_>~]+|-{3,}/g, ' ').replace(/\s+/g, ' ').trim();
  return plain || t('tab.chat.untitled');
}

/** A user message as typed: the server prefixes a turn with files with one
 * bracketed line naming them («[file …: a.pdf]») — the chips already say it. */
export function displayContent(m) {
  const text = String(m.content || '');
  if (m.role === 'user' && (m.attachments || []).length) {
    const nl = text.indexOf('\n');
    const first = nl < 0 ? text : text.slice(0, nl);
    if (/^\[[^\]]+\]$/.test(first.trim())) return nl < 0 ? '' : text.slice(nl + 1);
  }
  return text;
}

/** One row of «Recent» (also used by the project page): kind icon, title, dot. */
function convRowHtml(c, activeId) {
  const p = c.project_id ? projectById(c.project_id) : null;
  const kind = convKind(c);
  // SPEC §443: a plain chat held with an agent shows the robot (the «Agents» one), labelled for assistive tech
  const ico = kind === 'project' && p && /^#[0-9a-fA-F]{6}$/.test(p.color || '')
    ? `<span class="chat-row-ico" style="color:${escHtml(p.color)}" aria-hidden="true">` + UI.project + '</span>'
    : kind === 'chat' && AF.isAgentChat(c)
      ? `<span class="chat-row-ico chat-row-ico--agent" role="img" aria-label="${escHtml(t('tab.chat.kind.agent_chat'))}">` + UI.agent + '</span>'
      : '<span class="chat-row-ico" aria-hidden="true">' + (UI[kind] || UI.chat) + '</span>';
  const running = c.running || (S.turn && !S.turn.done && S.current?.conv?.id === c.id);
  const unread = !running && isUnread(c, S.seen, activeId);
  const dot = running ? `<span class="chat-state chat-state--run" title="${escHtml(t('tab.chat.running'))}"></span>`
    : unread ? `<span class="chat-state chat-state--new" title="${escHtml(t('tab.chat.unread'))}"></span>` : '';
  const kindLabel = kind === 'project' && p ? p.name : t(`tab.chat.kind.${kind}`);
  const snippet = c.match?.snippet ? safeSnippet(c.match.snippet) : '';
  const wm = SC.convSpaceMeta(c);       // project label, needs_project, private (SPEC §54.2)
  return `
    <button type="button" class="chat-item${c.id === activeId ? ' active' : ''}${unread ? ' chat-item--unread' : ''}"
      data-conv="${escHtml(c.id)}" data-space="${escHtml((c.space && c.space.id) || c.space_id || '')}" title="${escHtml(kindLabel)}"${c.id === activeId ? ' aria-current="true"' : ''}>
      <span class="chat-item-row">` + ico + `<span class="chat-item-title">${c.pinned ? '<span class="chat-pin" aria-hidden="true">' + icon('keep', { size: 13 }) + '</span>' : ''}${escHtml(convTitle(c))}</span>`
      + dot + `</span>
      ${c.shared || c.read_only || snippet || wm || c.space ? `<span class="chat-item-meta">
        ${c.space && c.space.name ? `<span class="space-tag space-tag--work">${escHtml(c.space.name)}</span>` : ''}
        ${c.shared ? `<span class="chat-tag">⚭ ${escHtml(c.owner)}</span>` : ''}
        ${c.read_only ? `<span class="chat-tag">${escHtml(t('tab.chat.read_only_short'))}</span>` : ''}
        ${wm && wm.project ? `<span class="space-tag">${escHtml(wm.project)}</span>` : ''}
        ${wm && wm.needsProject ? `<span class="space-tag space-tag--warn" title="${escHtml(t('tab.chat.space.needs_project_hint'))}">${escHtml(t('tab.chat.space.needs_project'))}</span>` : ''}
        ${wm && wm.private ? `<span class="space-tag">${escHtml(t('tab.chat.space.private'))}</span>` : ''}
      </span>` : ''}
      ${snippet ? '<span class="chat-item-snip">' + snippet + '</span>' : ''}
    </button>`;
}

/** SPEC §438: the chip row of the Agents tab (tap one to narrow the list to it, tap again for all); hidden in the other tabs. */
export function renderAgentFilter() {
  const el = root?.querySelector('.chat-agent-filter');
  if (!el) return;
  if (S.category !== AF.TAB) { el.hidden = true; el.innerHTML = ''; return; }
  el.hidden = false;
  const note = S.agentsFailed ? `<div class="chat-muted chat-muted--s">${escHtml(t('tab.chat.agent_filter.roster_failed'))}</div>` : '';
  el.innerHTML = note + AF.chips(S.agents, S.agentFilter, agentGlyph).map(o => {
    const on = S.agentFilter.includes(o.id);
    const color = cssColor(o.color);
    return `<button type="button" class="chat-agent-filter-chip${on ? ' active' : ''}" data-agent-pick="${escHtml(o.id)}" aria-pressed="${on}">
      <span class="chat-agent-av chat-agent-av--s"${color ? ` style="background:${escHtml(color)}"` : ''} aria-hidden="true">${escHtml(o.glyph)}</span>
      <span>${escHtml(o.name)}${o.archived ? ' (' + escHtml(t('tab.chat.agent_filter.archived')) + ')' : ''}</span></button>`;
  }).join('');
}

export function renderList() {
  const el = root?.querySelector('.chat-list');
  if (!el) return;
  const head = root.querySelector('.chat-recent-head');
  const filtered = !!(S.category || S.archived || S.scope !== 'all');
  const filterLabel = [S.category ? t(`tab.chat.cat.${S.category}`) : '', S.archived ? t('tab.chat.archived') : '',
    S.scope !== 'all' ? t(`tab.chat.scope.${S.scope}`) : '',
    S.category === AF.TAB && S.agentFilter.length ? (S.agents.find(a => a.id === S.agentFilter[0]) || {}).name || '' : ''].filter(Boolean).join(' · ');
  renderAgentFilter();
  head.innerHTML = `<span>${escHtml(t(S.q.trim() ? 'tab.chat.group.results' : 'tab.chat.recent'))}</span>`
    + (filtered
      ? `<button type="button" class="chat-filter-chip" data-act="filters-clear"
          title="${escHtml(t('tab.chat.filters_clear'))}">` + UI.filter + `<span>${escHtml(filterLabel)}</span> ✕</button>`
      : `<button type="button" class="chat-icon chat-filter-btn" data-act="search"
          aria-label="${escHtml(t('tab.chat.filters'))}" title="${escHtml(t('tab.chat.filters'))}">` + UI.filter + '</button>');
  if (!S.convs.length) {
    const key = AF.emptyKey(S.category, S.agentFilter, !!S.q.trim());
    const names = (S.agents.find(a => a.id === S.agentFilter[0]) || {}).name || '';
    el.innerHTML = key
      ? `<div class="chat-muted">${escHtml(t(key, { names, q: S.q.trim() }))}${S.agentFilter.length
          ? ` <button type="button" class="chat-filter-chip" data-act="agent-clear">${escHtml(t('tab.chat.agent_filter.show_all'))}</button>` : ''}</div>`
      : `<div class="chat-muted">${escHtml(t(S.q.trim() ? 'tab.chat.no_results' : 'tab.chat.empty_list'))}</div>`;
    return;
  }
  const activeId = S.view === 'chat' ? S.current?.conv?.id : null;
  el.innerHTML = S.convs.map(c => convRowHtml(c, activeId)).join('')
    + (S.nextBefore && !S.q.trim()
      ? `<button type="button" class="btn chat-more" data-act="more">${escHtml(t('tab.chat.load_more'))}</button>` : '');
}

/** The header's agent button: who answers (ERI or an agent); it opens the
 * agent gallery, where picking an agent starts a new chat with it (§17.6). */
function modelButtonHtml() {
  const ag = currentAgent();
  const label = ag ? ag.name : assistantName();
  const av = ag ? agentAvatar(ag, 'chat-agent-av--s') : '<span class="chat-model-mark" aria-hidden="true">' + orb(18, { nohalo: true, live: true }) + '</span>';
  const hint = t('tab.chat.gallery.switch', { name: label });
  return `<div class="chat-model-wrap"><button type="button" class="chat-model" data-act="model"
    aria-label="${escHtml(hint)}" title="${escHtml(hint)}">` + av
    + `<span>${escHtml(label)}</span>` + UI.down + '</button></div>';
}

export function renderHead() {
  const el = root?.querySelector('.chat-head');
  if (!el) return;
  const c = S.current?.conv;
  const bar = root.querySelector('.chat-folderbar');
  if (bar) {
    const folders = c?.read_only ? [] : chatFolders();
    bar.innerHTML = pf.chatFoldersHtml(folders, { files: !!c });
    bar.hidden = !folders.length;
    if (c?.shared_folder) { bar.innerHTML += sf.bannerHtml(); bar.hidden = false; }   // SPEC §805.5
  }
  const menuBtn = menuButton();
  if (!c) {
    const p = S.projectId ? projectById(S.projectId) : null;
    const subs = p ? `<div class="chat-sub">` + projectDot(p) + escHtml(t('tab.chat.in_project', { name: p.name })) + '</div>' : '';
    el.innerHTML = menuBtn + modelButtonHtml() + `<div class="chat-head-main chat-head-main--end">${subs}</div>`;
    return;
  }
  const p = c.project_id ? projectById(c.project_id) : null;
  const sub = [];
  if (p) sub.push(projectDot(p) + escHtml(p.name));
  if (c.shared) sub.push(escHtml('⚭ ' + t('tab.chat.shared_of', { owner: c.owner })));
  if (c.category !== 'chat' && !codeView()) sub.push(escHtml(t(`tab.chat.cat.${c.category}`)));
  if (c.read_only) sub.push(escHtml(t('tab.chat.read_only_short')));
  const wm = SC.convSpaceMeta(c);
  if (wm) {
    if (!p && wm.project) sub.push(escHtml(wm.project));
    sub.push(escHtml(t(wm.private ? 'tab.chat.space.private' : wm.needsProject ? 'tab.chat.space.needs_project'
      : 'tab.chat.space.shared')));
  }
  const list = headActions(c, { folders: chatFolders().length > 0, code: codeView(), wm }, t);
  const act = x => `<button type="button" class="chat-icon" data-act="${escHtml(x.act)}"
      aria-label="${escHtml(x.label)}" title="${escHtml(x.label)}"${x.pressed === undefined ? '' : ` aria-pressed="${x.pressed}"`}>${icon(x.glyph, { size: 18, fill: x.pressed === true })}</button>`;
  // Narrow screens: the same actions behind «⋯», so the header stays one row
  // and never spills over the messages (the icon row is hidden by CSS).
  const item = x => `<button type="button" role="menuitem" data-act="${escHtml(x.act)}"${x.pressed === undefined ? '' : ` aria-pressed="${x.pressed}"`}>`
    + `<span class="chat-think-icon" aria-hidden="true">${icon(x.glyph, { size: 16, fill: x.pressed === true })}</span><span>${escHtml(x.label)}</span></button>`;
  const moreLabel = t('tab.chat.more_actions');
  const more = `<div class="chat-head-more">
      <button type="button" class="chat-icon" data-act="head-menu" aria-haspopup="menu" aria-expanded="${S.headMenu}"
        aria-label="${escHtml(moreLabel)}" title="${escHtml(moreLabel)}">${icon('more_horiz', { size: 18 })}</button>
      <div class="chat-pop chat-head-menu" role="menu" aria-label="${escHtml(moreLabel)}"${S.headMenu ? '' : ' hidden'}>` + list.map(item).join('') + `</div>
    </div>`;
  const actions = (art ? art.headButtonHtml() : '') + list.map(act).join('') + more;
  el.innerHTML = menuBtn + (codeView() ? codeMarkHtml() : c.read_only ? '' : modelButtonHtml()) + `
    <div class="chat-head-main">
      <button type="button" class="chat-title" data-act="rename" title="${escHtml(t('tab.chat.rename'))}">${escHtml(convTitle(c))}</button>
      ${sub.length ? '<div class="chat-sub">' + sub.join('<span class="chat-sep">·</span>') + '</div>' : ''}
    </div>
    <div class="chat-head-actions">` + actions + '</div>';
}

// ── pages: Projects, a project, Artifacts, Code (SPEC §22) ──────────────────
export function showView(view, projectId = null) {
  if (S.view === 'code' && view !== 'code') codeUi.unmount();
  if (S.view === 'studio' && view !== 'studio') studioUi.unmount();
  S.view = view; S.viewProject = projectId; S.modelMenu = false;
  closeSide();
  syncCode();
  if (view === 'chat') { renderSideChrome(); renderList(); renderMain(true); return; }
  // a page takes the whole width: the artifact panel of the chat closes
  if (S.art.open) { S.art.close(); art?.render(); }
  if (view === 'artifacts') loadAllArtifacts();
  if (view === 'agents') { S.galMenu = null; loadAgents(); }
  if (view === 'project') loadProjectConvs(projectId);
  renderSideChrome(); renderList(); renderPage();
}

export function openProject(id) {
  // a project of another space opens in its own space, silently (the phone's way)
  const p = projectById(id);
  const sid = SC.projectSpaceId(p);
  if (p && hasWorkSpaces() && sid !== viewSpaceId()) { setPending({ space: sid, projectView: id }); init(root); return; }
  showView('project', id);
}

async function loadProjectConvs(pid) {
  S.projectConvs = null;
  try {
    const d = await assist(`/v1/history/conversations?project_id=${encodeURIComponent(pid)}&scope=all&limit=100`);
    if (S.viewProject === pid) S.projectConvs = d.results || [];
  } catch (e) { if (S.viewProject === pid) { S.projectConvs = []; toast(errorText(e)); } }
  if (alive() && S.view === 'project' && S.viewProject === pid) renderPage();
}

export async function loadAllArtifacts(more = false) {
  if (!more) { S.allArtifacts = null; S.artNext = null; }
  try {
    const q = new URLSearchParams({ limit: '60' });
    if (more && S.artNext) q.set('before', String(S.artNext));
    const d = await assist(`/v1/artifacts?${q}`);
    S.allArtifacts = (more ? S.allArtifacts || [] : []).concat(d.results || []);
    S.artNext = d.next_before || null;
  } catch (e) { S.allArtifacts = S.allArtifacts || []; toast(errorText(e)); }
  if (alive() && S.view === 'artifacts') renderPage();
}

/**
 * SPEC §145: «Manda a ERI Code» on an artifact — the new-session form of ERI
 * Code, on the chat's project (none: the person picks it in the form), with the
 * artifact sent to the session and a first message to finish.
 */
export function sendArtifactToCode(a) {
  const projectId = chatBrainProject(S.current?.conv, S.projects);
  const task = codeTaskText(t, a);
  showView('code');
  codeUi.startNewFor({ projectId, task, artifact: { id: a.id, title: a.title } });
}

/** Opens an artifact of any conversation: its conversation, then the panel. */
export async function openArtifact(id, version, cid) {
  if (S.current?.conv?.id !== cid) await openConversation(cid);
  else showView('chat');
  const b = document.createElement('button');
  b.dataset.artOpen = id; b.dataset.artVer = String(version || 1);
  art?.handleClick(b);
  renderHead();
}

// Shared chat folders (SPEC §805): offered by the server or not (`GET /v1/history` → `shared_folders`), read once.
let sharedOn = null;
function ensureShared() {
  if (sharedOn !== null) return;
  sharedOn = false;
  assist('/v1/history').then(i => { sharedOn = !!(i && i.shared_folders); if (sharedOn && alive()) renderPage(); }).catch(() => {});
}

/** The count of invitations waiting on the Projects entry of the side panel (SPEC §832). */
export function paintInviteBadge() {
  const b = root?.querySelector('[data-nav="projects"]');
  if (!b) return;
  b.querySelector('.chat-nav-badge')?.remove();
  if (S.pendingInvites > 0) {
    const n = document.createElement('span');
    n.className = 'chat-nav-badge';
    n.textContent = S.pendingInvites > 9 ? '9+' : String(S.pendingInvites);
    n.setAttribute('aria-label', t('tab.chat.shared.pending_count', { n: String(S.pendingInvites) }));
    b.append(n);
  }
}

/** Reads how many invitations wait (only when the server offers shared folders) and paints the count. */
export async function loadInvites() {
  ensureShared();
  S.pendingInvites = await sf.pendingCount();
  if (alive()) paintInviteBadge();
}

export function pageHead(title, extra = '') {
  return `<header class="chat-page-head">${menuButton()}
    <h2>${escHtml(title)}</h2><span class="chat-grow"></span>` + extra + '</header>';
}

export function renderPage() {
  if (!alive()) return;
  const main = root.querySelector('.chat-main');
  main.dataset.view = S.view;
  const el = root.querySelector('.chat-page');
  if (S.view === 'chat') { el.innerHTML = ''; return; }
  if (S.view === 'code') {
    codeUi.mount(el);
    return;
  }
  if (S.view === 'agents') { renderGallery(el); return; }
  if (S.view === 'studio') { studioUi.mount(el); return; }
  if (S.view === 'projects') {
    const list = S.projects.filter(p => !p.archived);
    // SPEC §56: the space's projects that have no chat folder yet
    const bare = viewSpace() ? workChoices().filter(c => !c.folderId) : [];
    const bareHtml = bare.map(c => `<button type="button" class="chat-card" data-open-brain="${escHtml(c.id)}">
          <span class="chat-card-top"><strong>${escHtml(c.name)}</strong></span>
          <span class="chat-card-meta"><span>${escHtml(t('tab.chat.space.no_chats_yet'))}</span></span>
        </button>`).join('');
    const cardHtml = p => {
      const ag = findAgent(S.agents, p.default_agent_id);
      const pinLabel = t(p.pinned ? 'tab.chat.project.page_unpin' : 'tab.chat.project.page_pin');
      return `<button type="button" class="chat-card" data-open-project="${escHtml(p.id)}">
          <span class="chat-card-top">` + projectDot(p) + `<strong>${escHtml(p.name)}</strong>
            ${p.shared ? `<span class="chat-tag">⚭ ${escHtml(p.owner)}</span>` : ''}${SC.projectSpaceId(p) ? `<span class="chat-tag chat-tag--work" title="${escHtml((p.space && p.space.name) || '')}">${escHtml(t('tab.chat.project.work_marker'))}</span>` : ''}
            <span class="chat-grow"></span><span role="button" tabindex="0" class="pp-pin${p.pinned ? ' is-on' : ''}" data-pin-toggle="${escHtml(p.id)}"
              title="${escHtml(pinLabel)}" aria-label="${escHtml(pinLabel)}" aria-pressed="${p.pinned ? 'true' : 'false'}">★</span></span>
          <span class="chat-card-sub">${escHtml(p.description || '')}</span>
          <span class="chat-card-meta"><span>${escHtml(t('tab.chat.project.count', { n: String(p.conversation_count ?? 0) }))}</span>
            ${ag ? '<span class="chat-agent-badge">' + agentAvatar(ag, 'chat-agent-av--s') + `<span>${escHtml(ag.name)}</span></span>` : ''}</span>
        </button>`;
    };
    // «Pinned» then «All», filtered by the search box (client side: name and description)
    const listHtml = query => {
      const shown = PP.filterProjects(list, query);
      const { pinned, rest } = PP.splitPinned(shown);
      const searching = !!String(query || '').trim();
      const pinnedHtml = !searching || pinned.length
        ? `<h3 class="pp-section">${escHtml(t('tab.chat.project.projects_pinned'))}</h3>`
          + (pinned.length ? '<div class="chat-cards">' + pinned.map(cardHtml).join('') + '</div>'
            : `<div class="chat-muted">${escHtml(t('tab.chat.project.projects_pinned_empty'))}</div>`) : '';
      const none = searching && !shown.length ? `<div class="chat-muted">${escHtml(t('tab.chat.project.projects_no_match'))}</div>` : '';
      const cards = rest.map(cardHtml).join('') + (searching ? '' : bareHtml);
      return pinnedHtml + none + `<h3 class="pp-section">${escHtml(t('tab.chat.project.projects_all'))}</h3>`
        + (cards ? '<div class="chat-cards">' + cards + '</div>' : '');
    };
    el.innerHTML = pageHead(t('tab.chat.nav.projects'), `<button type="button" class="btn btn--primary chat-page-btn" data-act="project-new">`
      + UI.plus + `<span>${escHtml(t('tab.chat.project.new'))}</span></button>`)
      + (list.length || bareHtml
        ? `<input type="search" class="pp-search" data-proj-search placeholder="${escHtml(t('tab.chat.project.projects_search'))}"
             aria-label="${escHtml(t('tab.chat.project.projects_search'))}"><div data-proj-list>` + listHtml('') + '</div>'
        : `<div class="chat-muted">${escHtml(t('tab.chat.project.empty'))}</div>`);
    ensureShared();
    if (sharedOn) {
      const inv = document.createElement('div');
      inv.className = 'shared-invitations'; inv.hidden = true;
      el.querySelector('.chat-page-head')?.after(inv);
      const focus = S.invitesFocus; S.invitesFocus = null;
      sf.mountInvitations(inv, () => { loadProjects().then(() => { if (alive()) renderPage(); }); }, {
        focus,
        onList: list => { S.pendingInvites = list.length; paintInviteBadge(); },
        onGone: () => toast(t('tab.chat.shared.invitation_gone')),
      });
    }
    const box = el.querySelector('[data-proj-list]');
    el.querySelector('[data-proj-search]')?.addEventListener('input', e => { box.innerHTML = listHtml(e.target.value); });
    el.addEventListener('click', async e => {
      const pin = e.target.closest('[data-pin-toggle]');
      if (!pin) return;
      e.stopPropagation(); e.preventDefault();
      const pr = projectById(pin.dataset.pinToggle); if (!pr) return;
      try {
        const saved = await assist(`/v1/history/projects/${encodeURIComponent(pr.id)}`, { method: 'PATCH', body: { pinned: !pr.pinned } });
        const i = S.projects.findIndex(x => x.id === saved.id);
        if (i >= 0) S.projects[i] = { ...saved, pinned: !!saved.pinned };
        renderPage();
      } catch (err) { toast(errorText(err)); }
    }, true);
    return;
  }
  if (S.view === 'project') {
    const p = projectById(S.viewProject);
    if (!p) { el.innerHTML = pageHead(t('tab.chat.nav.projects')) + `<div class="chat-muted">${escHtml(t('tab.chat.loading'))}</div>`; return; }
    const ag = findAgent(S.agents, p.default_agent_id);
    const convs = S.projectConvs;
    const moveFrom = projectMoveSource(p);
    const spaceProject = !!SC.projectSpaceId(p);
    const agentHtml = (ag ? agentAvatar(ag, 'chat-agent-av--s') + escHtml(ag.name) : '✦ ' + escHtml(assistantName()))
      + ` <small class="chat-muted chat-muted--s">${escHtml(t('tab.chat.project.default_agent'))}</small>`;
    // SPEC §842: the project's default Style stop; the stops come from the server's model list
    const styleCaps = (S.models || []).map(o => o.style).find(Boolean) || null;
    const styleHtml = styleCaps && !p.system
      ? escHtml(Number.isInteger(p.default_style) ? styleText(styleCaps, p.default_style) : t('tab.chat.project.default_style_none'))
        + ` <small class="chat-muted chat-muted--s">${escHtml(t('tab.chat.project.default_style'))}</small>` : '';
    ensureShared();
    const share = sf.shareMenuEntry(p, sharedOn, pr => sf.openShareDialog(pr, () => renderPage()));
    const extras = share ? [share] : [];
    el.innerHTML = pageHead(p.name, PP.menuHtml(p, { moveFrom, canDelete: !p.system && !p.managed, extras }))
      + `<div class="pp">` + PP.bodyHtml(p, { agentHtml, styleHtml, memory: !spaceProject, visibilityHtml: sf.chipHtml(p) })
      + (convs === null ? `<div class="chat-muted">${escHtml(t('tab.chat.loading'))}</div>`
        : convs.length ? '<div class="chat-list chat-list--page">' + convs.map(c => convRowHtml(c, null)).join('') + '</div>'
          : `<div class="chat-muted">${escHtml(t('tab.chat.project.no_chats'))}</div>`)
      + `</div>` + PP.fabHtml(p);
    el.querySelector('[data-shared-open]')?.addEventListener('click', () => sf.openShareDialog(p, () => renderPage()));
    PP.mount(el, p, {
      extras,
      style: styleCaps, styleText: id => styleText(styleCaps, id),
      assist, api, userId: S.me?.user_id, errorText, agents: pickerAgents(S.agents, S.me?.user_id), assistantName: assistantName(),
      memory: !spaceProject,
      openArtifact,
      onSaved: saved => {
        const i = S.projects.findIndex(x => x.id === saved.id);
        if (i >= 0) S.projects[i] = { ...saved, pinned: !!saved.pinned };
        renderPage();
      },
      onDelete: async pr => {
        if (!confirm(t('tab.chat.project.delete_confirm', { name: pr.name }))) return;
        try {
          await assist(`/v1/history/projects/${encodeURIComponent(pr.id)}`, { method: 'DELETE' });
          if (S.projectId === pr.id) S.projectId = null;
          showView('projects');
          refreshLists();
        } catch (e) { toast(errorText(e)); }
      },
    });
    const panel = el.querySelector('[data-pf-panel]');
    if (panel) {
      pf.foldersPanel(panel, {
        project: p, owner: p.owner,
        save: p.managed ? null : async list => {
          const saved = await assist(`/v1/history/projects/${encodeURIComponent(p.id)}`,
                                     { method: 'PATCH', body: { knowledge_folders: list } });
          const i = S.projects.findIndex(x => x.id === saved.id);
          if (i >= 0) S.projects[i] = saved;
          return saved;
        },
      });
    }
    return;
  }
  if (S.view === 'artifacts') {
    const list = S.allArtifacts;
    el.innerHTML = pageHead(t('tab.chat.nav.artifacts'))
      + (list === null ? `<div class="chat-muted">${escHtml(t('tab.chat.loading'))}</div>`
        : list.length ? '<div class="chat-cards">' + list.map(a => `
          <button type="button" class="chat-card chat-card--art" data-art-goto="${escHtml(a.id)}"
            data-art-v="${escHtml(String(a.latest_version || 1))}" data-art-conv="${escHtml(a.conversation_id)}">
            <span class="chat-card-top"><span class="art-card-icon" aria-hidden="true">${escHtml(ARTIFACT_ICONS[a.type] || '◻')}</span>
              <strong>${escHtml(a.title || a.type)}</strong></span>
            <span class="chat-card-sub">${escHtml(a.conversation_title || t('tab.chat.untitled'))}</span>
            <span class="chat-card-meta"><span>${escHtml(typeLabel(a.type, t))}</span>
              <span>${escHtml(t('tab.chat.artifacts.version', { n: a.latest_version || 1 }))}</span>
              <span>${escHtml(fmtDate(new Date((a.updated_at || 0) * 1000), { dateStyle: 'short' }))}</span></span>
          </button>`).join('') + '</div>'
          + (S.artNext ? `<button type="button" class="btn chat-more" data-act="art-more">${escHtml(t('tab.chat.load_more'))}</button>` : '')
          : `<div class="chat-muted">${escHtml(t('tab.chat.artifacts.none'))}</div>`);
  }
}
