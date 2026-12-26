// SPDX-License-Identifier: MPL-2.0
/**
 * Lifecycle of the Chat page: init(), opening from another page, boot, work spaces (SPEC §54.2–§54.3, §56) and project choice for new chats.
 */
import { readStudioLink } from '../../settings-link.js';
import { t, lang, setAssistantName } from '../../i18n.js';
import { escHtml, toast, modal } from '../../ui.js';
import { BASE } from '../client.js';
import { api } from '../../api.js';
import {
  personalSpace, spaces as allSpaces, spacesEnabled, spaceById, setPageSpace, hasWorkSpaces,
} from '../../space-state.js';
import * as PM from '../../project-move.js';
import { openMoveDialog } from '../../project-move-ui.js';
import * as SC from '../space-chat.js';
import { renderMarkdown } from '../markdown.js';
import { openSchedulesPanel } from '../automation-ui.js';
import { createArtifactPanel } from '../artifacts-panel.js';
import * as pf from '../project-folders-ui.js';
import * as sf from '../shared-folders-ui.js';
import * as codeUi from '../code-ui.js';
import * as studioUi from '../studio-ui.js';
import { ICONS as UI } from '../layout.js';
import { applyDock, closeSide, dockMq, hookDockShortcut, menuButton } from './actions.js';
import { pickFromGallery } from './cards.js';
import {
  alive, assist, copyText, dictationRec, errorText, pending, root, S, setArt, setChatSpace,
  setDictationRec, setPending, setRoot, setSocket, setStudioLink, socket, store, studioLink, viewSpace,
  viewSpaceId, wantedSpace,
} from './core.js';
import {
  hookVisibility, loadAgents, loadChatPrefs, loadConversations, loadCounts, loadImageOffer, loadModels, loadProjects,
  newChat, openConversation, openInSpace,
} from './data.js';
import { bind } from './events.js';
import { parseProjectsLink } from '../shared-folders.js';
import { syncCode } from './main.js';
import { mdLabels, stepsHtml } from './messages.js';
import {
  loadInvites, openProject, pageHead, renderAll, renderHead, renderPage, renderSideChrome, sendArtifactToCode, showView,
  skeleton,
} from './render.js';
import { send } from './turns.js';

// ── lifecycle ────────────────────────────────────────────────────────────────
export async function init(el) {
  // The space of what opens now (SPEC §131); a different one starts afresh
  // (before `root` moves: the reset tidies the previous page's DOM).
  const want = wantedSpace(pending);
  if ((want ? want.id : '') !== viewSpaceId()) { spaceChanged(); setChatSpace(want); }
  setPageSpace(viewSpaceId());     // the dock and the voice follow this view
  // The dashboard has no tab-unmount hook (app.js:295: listeners die with the
  // old container, nothing calls back here) — a mic left recording when the
  // person left the Chat tab is only stopped the next time it is entered.
  dictationRec?.destroy(); setDictationRec(null); S.dictation = 'idle';
  setRoot(el);
  root.classList.add('chat-host');
  root.innerHTML = skeleton();
  hookVisibility();
  hookDockShortcut();
  applyDock();
  if (dockMq && !dockMq.onchange) dockMq.onchange = () => { if (alive()) { closeSide(); renderHead(); applyDock(); } };
  setStudioLink(readStudioLink() || studioLink);
  setArt(createArtifactPanel({
    state: S.art, chat: root.querySelector('.chat'), host: root.querySelector('.chat-art'),
    assist, base: BASE, t, escHtml, toast, copyText, modal, lang: () => lang,
    // #354: a follow-up tapped in an OpenUI card goes into the chat as typed
    onFollowup: text => { if (!S.turn || S.turn.done) send(text); },
    // #354: an action tapped in a card: the server makes it an approval
    // request (the Approva/Nega card arrives here or on the phone), never more
    onCardAction: a => {
      assist(`/v1/artifacts/${encodeURIComponent(a.id)}/action`,
        { body: { version: a.version, action: a.action, form: a.form } })
        .then(r => toast(t(r.status === 'duplicate' ? 'tab.chat.artifacts.action_waiting'
          : r.status === 'created' ? 'tab.chat.artifacts.action_asked' : 'tab.chat.artifacts.action_failed')))
        .catch(e => toast(errorText(e)));
    },
    // SPEC §145: «Manda a ERI Code» — a new session on the chat's project that reads it
    canSendToCode: () => codeUi.access() !== 'forbidden',
    onSendToCode: a => sendArtifactToCode(a),
  }));
  // Project folders (SPEC §21): logic and DOM in js/chat/project-folders*.js
  pf.configure({ assist, base: BASE, t, escHtml, toast, modal, errorText });
  // Shared chat folders (SPEC §805): logic and DOM in js/chat/shared-folders*.js (hooks for the folder page)
  sf.configure({ assist, t, escHtml, toast, modal, errorText, get me() { return S.me?.user_id || ''; } });
  // ERI Code (SPEC §25): the «Code» page, owner only
  studioUi.configure({
    me: () => S.me, agents: () => S.agents, reloadAgents: () => loadAgents(), errorText, assist, spaceId: viewSpaceId,
    startChat: id => { showView('chat'); pickFromGallery(id); },
    openConversation: id => { showView('chat'); openConversation(id); },       // SPEC §425: an agent's home chat
    sideButton: () => menuButton(),
  });
  codeUi.configure({ assist, spaceId: viewSpaceId, base: BASE, t, escHtml, toast, errorText, pageHead, stepsHtml, lang: () => lang,
    markdown: md => renderMarkdown(md, mdLabels()),
    // SPEC §91: a session opens where every conversation opens, in this view
    openConversation: (cid, sid) => {
      if (sid !== undefined && (sid || '') !== viewSpaceId() && hasWorkSpaces()) { openInSpace(sid, cid); return; }
      showView('chat'); openConversation(cid);
    },
    icons: { code: UI.code, plus: UI.plus } });
  bind();
  if (!S.me) await boot();
  else { renderAll(); refreshLists(); }
  consumePending();
}
export function openLater(what) { setPending(what || null); }
function consumePending() {
  const w = pending;
  setPending(null);
  if (!alive()) return;
  if (studioLink) {
    const sl = studioLink;
    setStudioLink(null);
    studioUi.show(sl.sub, sl.focus);
    showView('studio');
    return;
  }
  if (!w) return;
  if (w.code && /^[A-Za-z0-9_-]{1,64}$/.test(w.code)) codeUi.openInChat(w.code);
  else if (w.codeNew) {
    showView('code');
    // SPEC §87: «Apri sessione ERI Code» on a fork's branch, from the fork graph
    if (w.project) codeUi.startNewOn(w.project, w.base);
  }
  else if (w.conversation) openConversation(w.conversation);
  else if (w.view === 'auto-schedules') openSchedulesPanel({ errorText, openConversation: id => openConversation(id) });
  else if (w.projectView) showView('project', w.projectView);
  else if (w.newChat && w.brainProject) startInProject(w.brainProject);
  else if (w.newChat) newChat();
}

export function refresh() {
  // The dashboard's user chip does not change who is chatting (see header):
  // only the lists are reloaded, to pick up changes made elsewhere.
  if (S.me) { refreshLists(); loadModels(); }      // a key added meanwhile brings its models (SPEC §197)
}

let nameHooked = false;
let nameCheckedAt = 0;
/** The assistant can be renamed on another device or on the web while this tab is in the background: look again when
 *  the tab comes back (at most every 20 s) and redraw only when the name really changed. */
function hookNameRefresh() {
  if (nameHooked || typeof document === 'undefined') return;
  nameHooked = true;
  const look = async () => {
    const now = Date.now();
    if (now - nameCheckedAt < 20000 || !S.me) return;
    nameCheckedAt = now;
    try {
      const me = await assist('/v1/me');
      if (me && me.assistant_name !== S.me.assistant_name) {
        S.me = { ...S.me, assistant_name: me.assistant_name, assistant_name_source: me.assistant_name_source };
        setAssistantName(S.me.assistant_name);
        renderAll();
      }
    } catch { /* keep what is on screen */ }
  };
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') look(); });
  window.addEventListener('focus', look);
}

export async function boot() {
  S.error = null;
  try {
    S.me = await assist('/v1/me');
    setAssistantName(S.me && S.me.assistant_name); // `{assistantName}` in the catalog strings
  } catch (e) {
    S.error = e;
    renderAll();
    return;
  }
  renderAll();
  hookNameRefresh();
  await refreshLists();
  // Code is owner only: the entry disappears for anyone the server refuses
  codeUi.probe().then(() => { if (alive()) renderSideChrome(); });
  loadInvites();
  // `?projects=invites&folder=<id>` (an invitation notification, SPEC §832): the Projects page on the invitations, never a chat
  const projectsLink = parseProjectsLink(location.search);
  if (projectsLink) {
    const member = projectsLink.folder && S.projects.find(p => p.id === projectsLink.folder && !p.archived);
    if (member) { showView('project', member.id); return; }
    S.invitesFocus = projectsLink.folder;
    showView('projects');
    return;
  }
  // `?code=<session id>` (a link from a notification): open that Code session
  const codeLink = new URLSearchParams(location.search).get('code');
  if (codeLink && /^[A-Za-z0-9_-]{1,64}$/.test(codeLink)) {
    codeUi.openInChat(codeLink);
    return;
  }
  // `?c=<conversation id>` (a link from a web notification, SPEC §434): open that chat
  const convLink = new URLSearchParams(location.search).get('c');
  if (convLink && /^[A-Za-z0-9_-]{1,64}$/.test(convLink)) {
    openConversation(convLink);
    return;
  }
  const last = store.get('sb-chat-conv', '');
  // the desktop quick bar (SPEC §560) starts empty, like a launcher; the other pages go back to the last chat
  const quickBar = document.documentElement.getAttribute('data-quick') === 'bar';
  if (last && !S.current && !studioLink && !quickBar) openConversation(last, { quiet: true });
}

export async function refreshLists() {
  await Promise.all([loadCounts(), loadProjects(), loadConversations(), loadAgents(), loadModels(), loadImageOffer(),
    loadChatPrefs(), loadSpaceProjects()]);
}

// ── work spaces (SPEC §54.2–§54.3, §56) ─────────────────────────────────────
/** The view's space changed: nothing of the old one is kept. */
export function spaceChanged() {
  socket?.close(); setSocket(null);
  S.me = null; S.current = null; S.convs = []; S.projects = []; S.projectId = null;
  S.spaceProjects = null; S.pendingVisibility = ''; S.approvals = {}; S.browser = {}; S.counts = {}; S.models = null; S.imageOffer = null; S.imageMode = false;
  S.view = 'chat'; S.viewProject = null; S.projectConvs = null; S.agents = [];
  store.set('sb-chat-conv', '');
  codeUi.reset();
  syncCode();
}

async function loadSpaceProjects() {
  const ws = viewSpace();
  if (!ws) { S.spaceProjects = null; return; }
  try {
    const d = await api(`/v1/spaces/${encodeURIComponent(ws.id)}/projects`, { space: false });
    S.spaceProjects = d.projects || [];
  } catch { S.spaceProjects = []; }
  if (alive() && S.view === 'projects') renderPage();
}

export const workChoices = () => SC.projectChoices(S.spaceProjects, S.projects);

/** The chat folder of a project of the space, created on first use. */
async function ensureFolder(choice) {
  if (choice.folderId) return choice.folderId;
  try {
    const f = await assist('/v1/history/projects', { body: { name: choice.name, brain_project_id: choice.id } });
    await loadProjects();
    return f.id;
  } catch (e) {
    if (e && e.code === 'history.project_exists') {
      await loadProjects();
      const again = workChoices().find(c => c.id === choice.id);
      if (again && again.folderId) return again.folderId;
    }
    throw e;
  }
}

/** A new chat in the project the page asked for (Progetti → «Nuova chat», SPEC §95.8). */
async function startInProject(brainProjectId) {
  if (S.spaceProjects === null) await loadSpaceProjects();
  const choice = workChoices().find(c => c.id === brainProjectId);
  if (!choice) { pickProjectForChat(); return; }
  await startWorkChat(choice, 'project');
}

/** The chat in `choice` (its chat folder made on first use). */
async function startWorkChat(choice, vis) {
  try {
    const folder = await ensureFolder(choice);
    store.set(SC.lastProjectKey(viewSpace().id), choice.id);
    newChat(folder, { visibility: vis });
  } catch (err) { toast(errorText(err)); }
}

/** #30 (SPEC §95.10): space names only when the person has two or more work spaces. */
export const spaceLabels = () => SC.spaceLabelsShown((allSpaces() || []).map(sp => ({ space_id: sp && sp.id })));

/** «+ Nuova chat» in a work space: which project, shared or private (§7.3). */
export async function pickProjectForChat() {
  if (S.spaceProjects === null) await loadSpaceProjects();
  const ws = viewSpace();
  const choices = workChoices();
  // #30 (SPEC §95.8): «Nessun progetto» unless the open chat is in one of the projects
  const curFolder = S.current?.conv?.project_id || '';
  const sel = (curFolder && choices.find(c => c.folderId === curFolder)?.id) || '';
  const showSpaceName = spaceLabels();
  // Radio list: "No project" option + one per project choice
  const noProjectChecked = !sel || !choices.some(c => c.id === sel);
  const projectRadios = [
    `<label class="chat-check"><input type="radio" name="project" value=""${noProjectChecked ? ' checked' : ''}>
      ${escHtml(t('tab.chat.space.no_project_option'))}</label>`,
    ...choices.map(c => {
      const isSelected = c.id === sel;
      return `<label class="chat-check"><input type="radio" name="project" value="${escHtml(c.id)}"${isSelected ? ' checked' : ''}>
      ${escHtml(c.name)}</label>`;
    }),
  ].join('');
  const spaceNameLine = showSpaceName ? `<p class="chat-muted chat-muted--s">${escHtml(ws.name || '')}</p>` : '';
  const bk = modal(
    '<h2 id="chat-wproj-h">' + escHtml(t('tab.chat.space.which_project')) + '</h2>'
    + spaceNameLine
    + '<form class="chat-form" data-form="work-chat">'
    + '<fieldset class="chat-field"><legend>' + escHtml(t('tab.chat.space.project')) + '</legend>'
    + projectRadios
    + '</fieldset>'
    + '<fieldset class="chat-field" id="chat-vis-fs" hidden><legend>' + escHtml(t('tab.chat.space.visibility')) + '</legend>'
    + '<label class="chat-check"><input type="radio" name="vis" value="project" checked>'
    + escHtml(t('tab.chat.space.vis_project')) + '</label>'
    + '<label class="chat-check"><input type="radio" name="vis" value="private">'
    + escHtml(t('tab.chat.space.vis_private')) + '</label>'
    + '</fieldset>'
    + '<div class="chat-form-actions"><span class="chat-grow"></span>'
    + '<button type="button" class="btn" data-close>' + escHtml(t('common.cancel')) + '</button>'
    + '<button class="btn btn--primary">' + escHtml(t('tab.chat.new')) + '</button>'
    + '</div></form>');
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'chat-wproj-h');
  bk.querySelector('[data-close]').onclick = () => bk.remove();
  const visFs = bk.querySelector('#chat-vis-fs');
  const projectRadioInputs = bk.querySelectorAll('input[name="project"]');
  projectRadioInputs.forEach(r => {
    r.addEventListener('change', () => {
      // Show visibility fieldset only when a project (non-empty value) is selected
      visFs.hidden = !r.value || r.value === '';
    });
  });
  // Initialize visibility fieldset visibility based on initial selection
  const initialChecked = bk.querySelector('input[name="project"]:checked');
  if (initialChecked) visFs.hidden = !initialChecked.value || initialChecked.value === '';
  projectRadioInputs[0].focus();
  bk.querySelector('form').onsubmit = async e => {
    e.preventDefault();
    const f = e.target;
    const projectId = f.querySelector('input[name="project"]:checked')?.value || '';
    // If projectId is empty, submit as "no project"
    if (!projectId) {
      bk.remove();
      S.pendingVisibility = '';
      newChat(null, { noProject: true });
      return;
    }
    const choice = choices.find(c => c.id === projectId);
    if (!choice) return;
    const vis = f.querySelector('input[name="vis"]:checked')?.value || 'project';
    bk.remove();
    try {
      const folder = await ensureFolder(choice);
      store.set(SC.lastProjectKey(ws.id), choice.id);
      newChat(folder, { visibility: vis });
    } catch (err) { toast(errorText(err)); }
  };
}

/** A project of the space that has no chat folder yet: make it, open it. */
export async function openBrainProject(pid) {
  const choice = workChoices().find(c => c.id === pid);
  if (!choice) return;
  try { openProject(await ensureFolder(choice)); } catch (e) { toast(errorText(e)); }
}

/**
 * SPEC §57: the space a chat folder's first-class project can be moved from —
 * the active work space, or Personal — when the person administers it and has
 * somewhere to move it to. Only a folder linked to a project moves.
 */
export function projectMoveSource(p) {
  if (!p || p.system || !p.brain_project_id || !spacesEnabled()) return null;
  const src = spaceById(SC.projectSpaceId(p)) || viewSpace() || personalSpace();
  return src && PM.canMove(allSpaces(), src.id) ? src : null;
}

export function moveProject(p) {
  const source = projectMoveSource(p);
  if (!source) return;
  openMoveDialog({ spaces: allSpaces(), source, project: { id: p.brain_project_id, name: p.name },
    onDone: async () => { S.viewProject = null; await loadProjects(); showView('projects'); } });
}
