/**
 * Tab Chat — the web version of the assistant's chat app (mirrors the Android
 * «app-chat»): conversation history on the left, a streamed conversation on
 * the right.
 *
 * Server: brain-assist, through nginx at `/assist/` (see js/chat/client.js for
 * why there is no token in the browser). Contract: docs/brain-assist/SPEC.md
 *   §16  history  — projects, conversations, categories, search, branches,
 *                   regenerate, promote, export (REST /v1/history/…)
 *   §1.3 turns    — WebSocket /v1/assist/ws, `hello {client:"chat"}`,
 *                   `text {conversation_id, parent_id?, model?}`, streamed
 *                   `text_delta` → `done {conversation_id, message_id}`
 *   §13  files    — `file` / `file_start…file_end` before the `text`
 *   §17  agents   — the agent gallery (the «Agenti» page, also opened by the
 *                   header's agent button), badge, starters, editor
 *                   (REST /v1/agents/…; helpers in js/chat/agents.js and
 *                   js/chat/gallery.js)
 *   §25  code     — the «Code» page (ERI Code sessions): js/chat/code-ui.js
 *   §17.7 studio  — the «Studio» page where agents are built and managed, and
 *                   its tool sources (MCP / OpenAPI, §19.8): js/chat/studio-ui.js
 *   §22  layout   — side panel like the Claude app (Projects, Code,
 *                   Artifacts, Scheduled, Agents, then every conversation),
 *                   question cards (`ask_user`, helpers in js/chat/ask.js)
 *   §33  timers   — timer cards with a live countdown (`timer`, helpers in
 *                   js/chat/timers.js); REST /v1/timers/{id}/{action}
 *
 * Identity: the chat is ALWAYS the signed-in person (OIDC), never the
 * dashboard's "active archive" chip — that chip chooses which memories you
 * browse, while a conversation is something you say. Shared-account
 * conversations (family…) appear because the person is a member (§16.6).
 *
 * The assistant's name comes from `/v1/me` → `assistant_name`, else the
 * translated fallback: nothing about one installation is written here.
 */
import { normalizePrefs } from './chat-prefs-model.js';
import { readStudioLink } from '../settings-link.js';
import { t, lang, d as fmtDate } from '../i18n.js';
import { escHtml, toast, modal, icon, orb } from '../ui.js';
import { assist as rawAssist, ChatSocket, AssistError, BASE } from '../chat/client.js';
import { api } from '../api.js';
import { personalSpace, spaces as allSpaces, spacesEnabled, spaceById, setPageSpace, hasWorkSpaces } from '../space-state.js';
import * as PM from '../project-move.js';
import { openMoveDialog } from '../project-move-ui.js';
import * as SC from '../chat/space-chat.js';
import * as AF from '../chat/agent-filter.js';
import { headActions } from '../chat/head-actions.js';
import { renderMarkdown } from '../chat/markdown.js';
import { openAgendaPanel, openSchedulesPanel } from '../chat/automation-ui.js';
import { openTrashPanel } from '../chat/trash-ui.js';
import { openFeedback } from '../chat/feedback-ui.js';
import { canReport } from '../chat/feedback.js';
import {
  TurnState, newTurnId, fileMessages, checkFiles, fmtSize,
  safeSnippet, siblingTarget, editParent, exportName, adoptsResearchTurn,
  isServerTurn, liveCheck, shownSeq, uniqueById, mergeOlder,
} from '../chat/stream.js';
import { ArtifactPanelState, messageRefs, ICONS as ARTIFACT_ICONS, typeLabel, chatBrainProject, codeTaskText } from '../chat/artifacts.js';
import { createArtifactPanel } from '../chat/artifacts-panel.js';
import { cardPending, patchLive, renderKeeping, sig as htmlSig } from '../chat/inline-cards.js';
import { cleanMailCard } from '../chat/mail-card.js';
import { mountMailCards } from '../chat/mail-card-ui.js';
import * as pf from '../chat/project-folders-ui.js';
import * as codeUi from '../chat/code-ui.js';
import { sessionOfConversation, reasoningText } from '../chat/code.js';
import * as studioUi from '../chat/studio-ui.js';
import { firstNextcloud, mergedFolders, addFolder, removeFolder, scopeOf, MAX_FOLDERS } from '../chat/project-folders.js';
import {
  agentGlyph, pickerAgents, findAgent, cssColor,
} from '../chat/agents.js';
import { gallerySections, cardActions, pickTarget, withPrefs, ERI as ERI_CARD } from '../chat/gallery.js';
import { cleanAsk, answerable, answeredBy, AskDraft, answerText } from '../chat/ask.js';
import * as appr from '../chat/approvals.js';
import { groupBadge } from '../chat/outcome-badge.js';
import * as pl from '../chat/progress.js';
import { progressListHtml } from '../chat/progress-ui.js';
import * as browserUi from '../chat/browser-ui.js';
import * as tmr from '../chat/timers.js';
import * as attUi from '../chat/attachment-viewer.js';
import { localAtt } from '../chat/attachment-model.js';
import * as cctx from '../chat/chat-context.js';
import {
  groupSteps, thoughtSeconds, fmtMs, prettyTool, sharedFileUrl, fmtBytes,
  nowLine, stepsSummary, fmtTurn, isCardRow, timelineModel,
} from '../chat/steps.js';
import { linkCitations, sourceList, lastLine, sourceDocHtml, pdfPageUrl } from '../chat/citations.js';
import { compactionLine } from '../chat/context-ring.js';
import * as RS from '../chat/reasoning.js';
import { menuHtml } from '../chat/model-menu.js';
import {
  chatModelOptions, pickOption, turnModel, needsPaidConfirm, parseConfirmed, rememberConfirmed,
  paidCost, usageTotal, costPerMtok, fmtMoney, priceLine,
} from '../chat/models.js';
import { hasDraft, insertDictation } from '../chat/composer.js';
import { describeChatError, chatErrorLine } from '../chat/errors-model.js';
import * as RP from '../chat/reply.js';
import { attachSwipe, jumpTo } from '../chat/reply-ui.js';
import { DictationRecorder } from '../chat/dictation.js';
import {
  ICONS as UI, convKind, parseSeen, serializeSeen, markSeen, isUnread, initials,
  newChatAgent, newChatStartAgent, parseReasonPrefs, rememberReason, reasonForConversation,
  dockWide, readDock, dockValue, menuExpanded, dockShortcutLabel, isDockShortcut, DOCK_KEY, DOCK_MIN_PX,
} from '../chat/layout.js';

const CATEGORIES = ['chat', 'assistant', 'whatsapp', 'secretary', 'api', 'imported'];
const SCOPES = ['all', 'mine', 'shared'];
const PAGE = 40;
const CFG = () => (typeof window !== 'undefined' && window.SB_CONFIG) || {};

const store = {
  get(k, dflt) { try { return localStorage.getItem(k) ?? dflt; } catch { return dflt; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
  drop(k) { try { localStorage.removeItem(k); } catch { /* private mode */ } },
};
// retired key: the agent of the next new chat is no longer remembered (new chats start with ERI)
store.drop('sb-chat-agent');

// Studio deep link: set by takeStudioLink() and consumed in init()
let studioLink = null;

// Module state survives tab switches (the module is imported once); the DOM
// does not — init() gets a fresh container each time and re-renders.
const S = {
  ctxMenu: false,            // context popover open (SPEC §34)
  ctxBusy: false,            // «Condensa ora» running
  me: null,
  // in-chat approval cards (SPEC §26.3), by conversation id
  approvals: {},
  // the explicit confirmation of an in-chat decision (SPEC §26.3):
  // {id, decision, remember} while the modal is open, null otherwise
  approvalConfirm: null,
  // SPEC §312: selection per group, and the last batch decision per conversation
  approvalSel: {},
  batchLast: {},
  // ERI's browser driven by a conversation (SPEC §157.6), by conversation id
  browser: {},
  browserTs: 0,
  // '' = every category: «Recenti» lists all conversations, the category is
  // a secondary filter (inside search, or the chip in the Recent header)
  category: store.get('sb-chat-cat2', ''),
  scope: store.get('sb-chat-scope', 'all'),
  archived: false,
  // SPEC §432: only the chats held with these agents (AF.ASSISTANT = ERI itself); [] = every chat. Kept on this device.
  agentFilter: AF.parse(store.get(AF.STORAGE_KEY, '')),   // the one agent the Agents tab is narrowed to ([] = all)
  agentsFailed: false,
  agentsLoaded: false,
  q: '',
  projectId: null,                 // project filter
  projects: [],
  counts: {},
  convs: [],
  nextBefore: null,
  current: null,                   // {conv, messages, hasMore, nextBeforeSeq}
  files: [],                       // File objects waiting for the next turn
  pendingFolders: [],              // folders linked to the NEXT new chat (SPEC §21.11)
  // «Reason» toggle of the composer: per conversation, OFF for a new chat
  reason: false,
  reasonPrefs: parseReasonPrefs(store.get('sb-chat-reason-convs', '')),
  // «Deep Search» toggle (SPEC §29.1): one-shot, never remembered — it turns
  // itself off as soon as the message it was meant for is sent, same as the
  // Android app's chip.
  deepResearch: false,
  reply: null,                     // SPEC §350: {convId, quote} the composer is answering
  // dictation (composer mic button): 'idle' | 'recording' | 'transcribing'
  dictation: 'idle',
  // model selector of the composer (P3 §6): '' = «Automatico» (the server routes)
  models: null,                    // chatModelOptions() of /v1/models/registry?use=chat
  modelChoice: '',
  paidConfirmed: parseConfirmed(store.get('sb-chat-paid-ok', '')),
  paidCosts: {},                   // message id → paidCost() of a turn of this page
  paidTotals: {},                  // conversation id → usageTotal()
  turn: null,                      // TurnState of the streaming turn
  openSteps: new Set(),            // expanded timeline rows (SPEC §23), kept across re-renders
  plOpen: new Set(),               // progress lists expanded past 8 rows (SPEC §312.5b)
  plPrev: new Map(),               // progress list key -> last drawn statuses (one-shot animations)
  animations: 'playful',           // chat pref: playful | calm | off
  showThinking: true,              // SPEC §37.3: the person's «Ragionamento» preference
  chatPrefs: { showThinking: true, ironicTone: false, reasoningDefault: false, reasoningLevel: '', defaultModel: '' }, // full chat prefs from /v1/app/chat/prefs
  turnKind: '',                    // 'send' | 'edit' | 'regenerate'
  editing: null,                   // message id being edited
  sideOpen: false,                 // drawer (narrow screens)
  dock: readDock(storedDock()),    // docked column open (wide screens), per device
  error: null,                     // blocking error (auth / unavailable)
  art: new ArtifactPanelState(),   // artifacts of the open conversation (SPEC §18)
  agents: [],                      // custom agents the person can use (§17)
  pendingAgent: '',                // agent of the new chat on screen ('' = plain ERI); not remembered
  galQuery: '',                    // search box of the agent gallery (§17.6)
  galMenu: null,                   // '<section>:<agent id>' whose ⋯ menu is open
  galResume: store.get('sb-chat-agent-resume', '0') === '1',   // tap = resume its last chat
  // SPEC §56, work spaces only: the space's projects (mem0-api) and the
  // visibility of the next new chat ('' = the server's default)
  spaceProjects: null,
  pendingVisibility: '',
  view: 'chat',                    // chat | projects | project | artifacts | code
  viewProject: null,               // project shown by the `project` view
  projectConvs: null,              // its conversations (null = loading)
  allArtifacts: null,              // the Artifacts page (null = loading)
  artNext: null,
  searchOpen: false,
  modelMenu: false,
  footMenu: false,
  headMenu: false,           // the header's «⋯» overflow menu (narrow screens)
  askDraft: null,                  // AskDraft of the answerable card
  askHidden: new Set(),            // ask ids collapsed with «Cancel»
  seen: parseSeen(store.get('sb-chat-seen', ''), Date.now() / 1000),
};
if (S.seen.fresh) store.set('sb-chat-seen', serializeSeen(S.seen));

let root = null;
let socket = null;

// ── the space this view shows (SPEC §131) ───────────────────────────────────
// There is no active space. The chat shows ONE space at a time — the space of
// what is open: a project's chat opened from its page (or a link), or, with
// «Modalità Lavoro», the first (or only) work space. It is never stored; every
// request and the socket's hello name it, and a personal view names nothing.
let chatSpace = null;
/** The work space the chat shows, or null (personal). */
const viewSpace = () => chatSpace;
const viewSpaceId = () => (chatSpace ? chatSpace.id : '');
/** brain-assist, in the view's space unless the call says otherwise. */
const assist = (path, o = {}) => rawAssist(path, o.space === false || o.spaceId ? o : { ...o, spaceId: viewSpaceId() });

/**
 * The space to show for what is being opened: what names a space opens in it
 * (a project page passes its own, `''` = personal); otherwise the lens —
 * on, the space already shown or the first work space; off, personal.
 */
function wantedSpace(w) {
  if (w && 'space' in w) return spaceById(w.space);
  if (w) return null;
  // «Modalità Lavoro» is a lens of the dashboard only: it never picks the chat's space (SPEC §290).
  return spaceById(viewSpaceId());
}
let art = null;                    // artifacts panel bound to the current DOM
let dictationRec = null;           // DictationRecorder bound to the composer's mic button
let renderQueued = false;
let reattachTimer = null;          // SPEC §16.8: reconnecting to a turn that kept running
let reattachTries = 0;
const REATTACH_TRIES = 6;
let searchTimer = null;

const assistantName = () => (S.me && S.me.assistant_name) || t('tab.chat.assistant_fallback');
const reasoningModel = () => String(CFG().assistReasoningModel || '').trim();
/**
 * SPEC §123: the reasoning caps of whoever answers the next turn — the picked
 * model, else «Automatico» (the server's default model). An older server (no
 * caps in the list) keeps the legacy toggle when a reasoning model is configured.
 */
function reasonCaps() {
  const o = pickOption(S.models || [], S.modelChoice);
  if (o && o.capsKnown) return o.thinking;
  return reasoningModel() && !S.modelChoice ? RS.legacyCaps() : null;
}
/** The selector's option for the next message, and the turn's fields for it. */
const reasonOption = () => RS.currentOption(reasonCaps(), S.reason);
function turnReasoning() {
  const caps = reasonCaps();
  if (caps && !caps.legacy) return { model: turnModel(S.modelChoice, false, ''), ...RS.turnThinking(caps, reasonOption()) };
  return { model: turnModel(S.modelChoice, S.reason, reasoningModel()) };
}
const projectById = id => S.projects.find(p => p.id === id) || null;
const CAT_ICON = c => UI[c === 'chat' ? 'chat' : c] || UI.chat;
const currentAgent = () => findAgent(S.agents, S.current?.conv ? S.current.conv.agent_id : S.pendingAgent);
const speakerName = () => currentAgent()?.name || assistantName();
const alive = () => root && root.isConnected;

// ── lifecycle ────────────────────────────────────────────────────────────────
export async function init(el) {
  // The space of what opens now (SPEC §131); a different one starts afresh
  // (before `root` moves: the reset tidies the previous page's DOM).
  const want = wantedSpace(pending);
  if ((want ? want.id : '') !== viewSpaceId()) { spaceChanged(); chatSpace = want; }
  setPageSpace(viewSpaceId());     // the dock and the voice follow this view
  // The dashboard has no tab-unmount hook (app.js:295: listeners die with the
  // old container, nothing calls back here) — a mic left recording when the
  // person left the Chat tab is only stopped the next time it is entered.
  dictationRec?.destroy(); dictationRec = null; S.dictation = 'idle';
  root = el;
  root.classList.add('chat-host');
  root.innerHTML = skeleton();
  hookVisibility();
  hookDockShortcut();
  applyDock();
  if (dockMq && !dockMq.onchange) dockMq.onchange = () => { if (alive()) { closeSide(); renderHead(); applyDock(); } };
  studioLink = readStudioLink() || studioLink;
  art = createArtifactPanel({
    state: S.art, chat: root.querySelector('.chat'), host: root.querySelector('.chat-art'),
    assist, base: BASE, t, escHtml, toast, copyText, lang: () => lang,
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
  });
  // Project folders (SPEC §21): logic and DOM in js/chat/project-folders*.js
  pf.configure({ assist, base: BASE, t, escHtml, toast, modal, errorText });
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

// ── opened from another page (Lavoro's project page) ────────────────────────
// A chat, an ERI Code session, or a new chat to open as soon as this tab is
// shown: the caller sets it, then switches tab.
let pending = null;
export function openLater(what) { pending = what || null; }
function consumePending() {
  const w = pending;
  pending = null;
  if (!alive()) return;
  if (studioLink) {
    const sl = studioLink;
    studioLink = null;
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

async function boot() {
  S.error = null;
  try {
    S.me = await assist('/v1/me');
  } catch (e) {
    S.error = e;
    renderAll();
    return;
  }
  renderAll();
  await refreshLists();
  // Code is owner only: the entry disappears for anyone the server refuses
  codeUi.probe().then(() => { if (alive()) renderSideChrome(); });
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

async function refreshLists() {
  await Promise.all([loadCounts(), loadProjects(), loadConversations(), loadAgents(), loadModels(),
    loadChatPrefs(), loadSpaceProjects()]);
}

// ── work spaces (SPEC §54.2–§54.3, §56) ─────────────────────────────────────
/** The view's space changed: nothing of the old one is kept. */
export function spaceChanged() {
  socket?.close(); socket = null;
  S.me = null; S.current = null; S.convs = []; S.projects = []; S.projectId = null;
  S.spaceProjects = null; S.pendingVisibility = ''; S.approvals = {}; S.browser = {}; S.counts = {}; S.models = null;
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

const workChoices = () => SC.projectChoices(S.spaceProjects, S.projects);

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
const spaceLabels = () => SC.spaceLabelsShown((allSpaces() || []).map(sp => ({ space_id: sp && sp.id })));

/** «+ Nuova chat» in a work space: which project, shared or private (§7.3). */
async function pickProjectForChat() {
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

/** A new project of the work space (mem0-api), with its chat folder. */
function workProjectForm() {
  const ws = viewSpace();
  const bk = modal(`
    <h2 id="chat-wnew-h">${escHtml(t('tab.chat.project.new'))}</h2>
    <form class="chat-form" data-form="work-project">
      <label class="chat-field"><span>${escHtml(t('tab.chat.project.name'))}</span>
        <input name="name" maxlength="120" required></label>
      <p class="chat-muted chat-muted--s">${escHtml(t('tab.chat.space.project_hint', { space: ws.name || '' }))}</p>
      <div class="chat-form-actions">
        <span class="chat-grow"></span>
        <button type="button" class="btn" data-close>${escHtml(t('common.cancel'))}</button>
        <button class="btn btn--primary">${escHtml(t('common.save'))}</button>
      </div>
    </form>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'chat-wnew-h');
  bk.querySelector('[data-close]').onclick = () => bk.remove();
  bk.querySelector('input').focus();
  bk.querySelector('form').onsubmit = async e => {
    e.preventDefault();
    const name = e.target.name.value.trim();
    if (!name) return;
    bk.remove();
    try {
      const p = await api(`/v1/spaces/${encodeURIComponent(ws.id)}/projects`, { body: { name }, space: false });
      await loadSpaceProjects();
      const folder = await ensureFolder({ id: p.id, name: p.name, folderId: null });
      openProject(folder);
    } catch (err) { toast(errorText(err)); }
  };
}

/** A project of the space that has no chat folder yet: make it, open it. */
async function openBrainProject(pid) {
  const choice = workChoices().find(c => c.id === pid);
  if (!choice) return;
  try { openProject(await ensureFolder(choice)); } catch (e) { toast(errorText(e)); }
}

/**
 * SPEC §57: the space a chat folder's first-class project can be moved from —
 * the active work space, or Personal — when the person administers it and has
 * somewhere to move it to. Only a folder linked to a project moves.
 */
function projectMoveSource(p) {
  if (!p || p.system || !p.brain_project_id || !spacesEnabled()) return null;
  const src = spaceById(SC.projectSpaceId(p)) || viewSpace() || personalSpace();
  return src && PM.canMove(allSpaces(), src.id) ? src : null;
}

function moveProject(p) {
  const source = projectMoveSource(p);
  if (!source) return;
  openMoveDialog({ spaces: allSpaces(), source, project: { id: p.brain_project_id, name: p.name },
    onDone: async () => { S.viewProject = null; await loadProjects(); showView('projects'); } });
}

/** The sentence for a failure (what failed, why, what to do) with its code at the end; `what`: send|regen|load|upload|login|save. */
function errorText(e, what = '') {
  return chatErrorLine(chatError(e, what), t);
}

function chatError(e, what = '') {
  return describeChatError(e, { t, what, host: (typeof location !== 'undefined' && location.hostname) || '' });
}

// ── data ─────────────────────────────────────────────────────────────────────
/** The chat models of the registry (paid ones only for who may use them). No list = no selector. */
/** SPEC §37.3: load the person's chat preferences (server-side, shared with the app) */
async function loadChatPrefs() {
  try {
    S.chatPrefs = normalizePrefs(await assist('/v1/app/chat/prefs'));
    S.showThinking = S.chatPrefs.showThinking;
    S.animations = S.chatPrefs.animations;
  } catch { /* default: shown */ }
}

async function toggleThinking() {
  const want = !S.showThinking;
  S.showThinking = want;
  S.footMenu = false; renderSideChrome(); renderMain(false);
  try {
    S.showThinking = (await assist('/v1/app/chat/prefs', { method: 'PUT', body: { show_thinking: want } })).show_thinking !== false;
  } catch (e) { S.showThinking = !want; toast(errorText(e)); }
  renderSideChrome(); renderMain(false);
}

async function loadModels() {
  try {
    S.models = chatModelOptions(await assist('/v1/models/registry?use=chat'));
  } catch { S.models = chatModelOptions([]); }
  const o = pickOption(S.models, S.modelChoice);
  if (!o || o.key !== S.modelChoice) S.modelChoice = '';
  if (alive()) renderComposer();
}

/** The paid model's cost note + price, confirmed once per conversation. Resolves true/false. */
function confirmPaid(o) {
  return new Promise(resolve => {
    const c = costPerMtok(o.cost, lang);
    const bk = modal(`<h2 id="paid-ok-h">${escHtml(t('tab.chat.models.confirm_title', { model: o.label }))}</h2>
      <p>${escHtml(o.costNote || t('tab.chat.models.confirm_note'))}</p>
      ${c ? `<p class="chat-muted">${escHtml(t('tab.chat.models.cost_mtok', c))}</p>` : ''}
      ${o.cloud ? `<p class="chat-muted">${escHtml(t('tab.chat.models.privacy_note'))}</p>` : ''}
      <div class="chat-form-actions">
        <span class="chat-grow"></span>
        <button type="button" class="btn" data-no>${escHtml(t('common.cancel'))}</button>
        <button type="button" class="btn btn--primary" data-yes>${escHtml(t('tab.chat.models.confirm_yes'))}</button>
      </div>`);
    bk.querySelector('.modal').setAttribute('aria-labelledby', 'paid-ok-h');
    let done = false;
    const end = v => { if (done) return; done = true; bk.remove(); resolve(v); };
    bk.querySelector('[data-yes]').onclick = () => end(true);
    bk.querySelector('[data-no]').onclick = () => end(false);
    bk.addEventListener('click', e => { if (e.target === bk) end(false); });
    bk.querySelector('[data-yes]').focus();
  });
}

/** Asks for a paid model before the first paid turn of the conversation. */
async function paidOk(convId) {
  const o = pickOption(S.models || [], S.modelChoice);
  if (!needsPaidConfirm(o, convId, S.paidConfirmed)) return { ok: true, confirmed: false };
  return { ok: await confirmPaid(o), confirmed: true };
}

function rememberPaid(convId) {
  S.paidConfirmed = rememberConfirmed(S.paidConfirmed, convId);
  store.set('sb-chat-paid-ok', JSON.stringify(S.paidConfirmed));
}

/** After a paid turn: its cost, then the conversation total. */
async function notePaidTurn(turn, convId) {
  const p = paidCost(turn && turn.timings);
  if (!p) return;
  if (turn.messageId) S.paidCosts[turn.messageId] = p;
  if (!convId) return;
  try {
    const tot = usageTotal(await assist(`/v1/models/paid/usage?ref=${encodeURIComponent(convId)}&days=366`));
    if (tot) S.paidTotals[convId] = tot;
  } catch { /* the per-answer cost is enough */ }
  if (alive() && S.current?.conv?.id === convId) renderMain(false);
}

async function loadCounts() {
  try {
    const d = await assist(`/v1/history/categories?scope=${encodeURIComponent(S.scope)}&archived=${S.archived}`);
    S.counts = d.counts || {};
  } catch { S.counts = {}; }
  if (alive()) renderCats();
}

async function loadProjects() {
  try {
    // ONE list (SPEC §290), as the phone: with a work space, the folders of every space (no space header).
    const d = await assist(SC.projectsListPath(hasWorkSpaces(), S.scope), { space: false });
    S.projects = d.results || [];
  } catch { S.projects = []; }
  if (S.projectId && !projectById(S.projectId)) S.projectId = null;
  if (alive()) { renderHead(); if (S.view === 'projects' || S.view === 'project') renderPage(); }
}

async function loadAgents() {
  try {
    const d = await assist('/v1/agents');
    S.agents = d.results || [];
    S.agentsFailed = false; S.agentsLoaded = true;
    // an agent deleted since (or another profile's) leaves the filter: nothing could be listed under it
    const kept = AF.prune(S.agentFilter, S.agents);
    if (kept.length !== S.agentFilter.length) setAgentFilter(kept);
  } catch { S.agents = []; S.agentsFailed = true; S.agentsLoaded = true; }
  if (S.pendingAgent && !findAgent(S.agents, S.pendingAgent)) S.pendingAgent = '';
  if (alive()) renderAgentFilter();
  // the Agents tab lists by roster: it could not be asked before the roster was known
  if (alive() && S.category === AF.TAB) { renderCats(); loadConversations(); }
  if (alive() && S.view === 'agents') renderPage();
  if (alive() && S.view === 'studio') studioUi.refresh();
  // names and badges depend on the agents; never under an edit or a streaming turn
  if (alive() && !S.turn && !S.editing) renderMain(false);
}

/**
 * SPEC §191.5: «Recenti» lists the chats of Personal and of every work space together, each work row with
 * its space's chip (the phone's way, §78). Not while searching or filtering by owner (those stay per view),
 * and only with a work space to show.
 */
const everywhere = () => hasWorkSpaces() && S.scope === 'all' && !S.q.trim();

function listQuery(before) {
  if (everywhere()) {
    return SC.everywherePath({ archived: S.archived, limit: PAGE, category: listCategory(), before, agents: agentIds() });
  }
  const p = new URLSearchParams({ scope: S.scope, archived: String(S.archived), limit: String(PAGE) });
  if (listCategory()) p.set('category', listCategory());
  if (agentIds().length) p.set('agent', AF.param(agentIds()));
  if (S.q.trim()) p.set('q', S.q.trim());
  if (before) p.set('before', String(before));
  return `/v1/history/conversations?${p}`;
}

/** The `category=` of the list: the Agents tab is not a server category (it is the `agent` list instead). */
const listCategory = () => (S.category === AF.TAB ? '' : S.category);
/** SPEC §438: the agent ids the list is cut to (all of the roster in the Agents tab, or the narrowed one). */
const agentIds = () => AF.effective(S.category, S.agentFilter, S.agents);

/** Picks a category tab; leaving the Agents tab clears its narrowing (§438). */
function setCategory(c) {
  S.category = c; store.set('sb-chat-cat2', c);
  if (c !== AF.TAB && S.agentFilter.length) { S.agentFilter = []; store.drop(AF.STORAGE_KEY); }
}

/** SPEC §438: the narrowed agent changed: kept on the device, the list and the chips redrawn. */
function setAgentFilter(next) {
  S.agentFilter = next;
  if (next.length) store.set(AF.STORAGE_KEY, AF.serialize(next)); else store.drop(AF.STORAGE_KEY);
  if (alive()) { renderAgentFilter(); renderList(); loadConversations(); }
}

async function loadConversations(more = false) {
  const listEl = root?.querySelector('.chat-list');
  if (!more && listEl && !S.convs.length) listEl.innerHTML = `<div class="chat-muted">${escHtml(t('tab.chat.loading'))}</div>`;
  // the Agents tab with no agent (or the roster not known yet) has nothing to ask the server for
  if (S.category === AF.TAB && (!S.agentsLoaded || AF.noAgents(S.category, S.agents))) {
    if (!more) { S.convs = []; S.nextBefore = null; }
    if (alive()) renderList();
    return;
  }
  try {
    // the lists of every space are the person's own view: never the header of a space (§78)
    const d = await assist(listQuery(more ? S.nextBefore : null), everywhere() ? { space: false } : {});
    // a server before §432 ignores `agent=`: the rows are cut here too (no change on a newer one)
    const rows = (d.results || []).filter(r => AF.matches(r, agentIds()));
    S.convs = more ? S.convs.concat(rows) : rows;
    S.nextBefore = d.next_before || null;
  } catch (e) {
    if (!more) S.convs = [];
    if (alive() && listEl) listEl.innerHTML = `<div class="chat-muted">${escHtml(errorText(e))}</div>`;
    return;
  }
  if (alive()) renderList();
}

/**
 * SPEC §191.5: a chat or Code session of ANOTHER space opens in its own space, silently — what the deep links
 * already do (`openLater` + `init`): requests carry that space's header and the socket its `hello.space_id`.
 * The space of a request stays the open conversation's, never a remembered choice (§131).
 */
function openInSpace(spaceId, convId) {
  if (!root) return;
  pending = { space: spaceId || '', conversation: convId };
  init(root);
}

/** A row of a list: in this view's space opens here, in another one switches to it first. */
function openFromList(convId, spaceId) {
  if (spaceId !== viewSpaceId() && hasWorkSpaces()) openInSpace(spaceId, convId);
  else openConversation(convId);
}

async function openConversation(id, { quiet = false } = {}) {
  S.editing = null;
  if (S.reply && S.reply.convId !== id) S.reply = null;     // SPEC §350: the chip belongs to its conversation
  S.view = 'chat';
  S.modelMenu = false;
  closeSide();
  try {
    const d = await assist(`/v1/history/conversations/${encodeURIComponent(id)}?limit=60`);
    setCurrent(d);
    loadChatCost(id);
    S.reason = reasonForConversation(d.conversation, S.reasonPrefs, reasoningModel());
    store.set('sb-chat-conv', id);
    // SPEC §157.6: the browser this conversation drives, if any (no feature = null)
    browserUi.forConversation(id).then(b => {
      if (b) S.browser[id] = b; else delete S.browser[id];
      if (b && alive() && S.current?.conv?.id === id) renderMain(false);
    });
  } catch (e) {
    if (!quiet) toast(errorText(e));
    store.set('sb-chat-conv', '');
    S.current = null;
  }
  syncCode();
  if (alive()) { renderSideChrome(); renderList(); renderMain(true); }
  if (S.current?.conv?.id === id && !codeView()) {
    resumeIfRunning(id);
    // tell the server what is on screen: it replays pending approval cards
    socket?.send({ type: 'view', conversation_id: id, visible: true });
  }
}

// ── a chat on screen stays live (SPEC §153.1) ──────────────────────────────
// `GET …/turn` says whether background work is still to come here
// (`bg_pending`). While it is, the socket is opened even with no message sent
// (the server then pushes `conversation_updated` — the job's report,
// «[Lavoro in background finito]» — and streams the continuation turn it
// starts here) and the same cheap call is repeated as a backup; also after a
// reconnect and when the tab is visible again.
let livePoll = null;
let liveReconnect = null;
let liveReconnectTries = 0;
let liveVisibilityHooked = false;
let liveWanted = '';
let lastEndedTurn = '';       // `…/turn` may still call the turn that just ended streaming          // the chat whose background work is still to come
const LIVE_POLL_MS = 12000;

async function watchLive(id) {
  if (!id || codeView()) return;
  try { await ensureSocket().connect(); } catch { return; }   // the poll still works
  if (S.current?.conv?.id === id && !codeView()) socket?.send({ type: 'view', conversation_id: id, visible: true });
}

function scheduleLivePoll(id) {
  clearTimeout(livePoll);
  livePoll = setTimeout(() => {
    livePoll = null;
    if (!alive() || S.current?.conv?.id !== id) return;
    // a hidden tab does not poll: `visibilitychange` checks again on return
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return;
    resumeIfRunning(id);
  }, LIVE_POLL_MS);
}

/** The socket closed with no turn of ours running: reconnect while a chat is on screen. */
function reconnectLive() {
  clearTimeout(liveReconnect);
  const delay = Math.min(3000 * 2 ** liveReconnectTries, 60000);
  liveReconnectTries += 1;
  liveReconnect = setTimeout(() => {
    liveReconnect = null;
    const id = S.current?.conv?.id;
    if (!alive() || !id || codeView() || (S.turn && !S.turn.done)) return;
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return;
    watchLive(id);
  }, delay);
}

function onSocketState(st) {
  if (st === 'auth') { toast(errorText({ status: 401, code: 'auth.session' }, 'login')); return; }
  const id = S.current?.conv?.id;
  if (st === 'ready') {
    liveReconnectTries = 0;
    // after a reconnect: say again what is on screen and catch up on what was missed
    if (id && !codeView() && (!S.turn || S.turn.done)) {
      socket?.send({ type: 'view', conversation_id: id, visible: true });
      resumeIfRunning(id);
    }
  } else if (st === 'closed' && id && liveWanted === id && !codeView() && (!S.turn || S.turn.done)) {
    reconnectLive();
  }
}

function hookVisibility() {
  if (liveVisibilityHooked || typeof document === 'undefined') return;
  liveVisibilityHooked = true;
  document.addEventListener('visibilitychange', () => {
    const id = S.current?.conv?.id;
    if (document.visibilityState !== 'visible' || !alive() || !id || codeView()) return;
    if (!S.turn || S.turn.done) resumeIfRunning(id);
  });
}

/** The server says the conversation changed outside our stream (SPEC §153.1). */
function onConversationUpdated(msg) {
  const id = S.current?.conv?.id;
  if (!id || msg.conversation_id !== id) return;
  if (S.turn && !S.turn.done) return;          // finishTurn reloads it anyway
  resumeIfRunning(id);
}

/**
 * The conversation may have a turn still running on the server (the page was
 * reloaded or closed mid-answer, SPEC §16.8): show it and re-attach.
 */
async function resumeIfRunning(id) {
  clearTimeout(livePoll); livePoll = null;
  let st = null;
  try { st = await assist(`/v1/history/conversations/${encodeURIComponent(id)}/turn`); }
  catch { /* the next poll retries */ }
  if (!alive() || S.current?.conv?.id !== id) return;
  const go = liveCheck(st, shownSeq(S.current.messages), !!S.turn);
  if (go.attach && !S.turn && st.turn_id !== lastEndedTurn) {
    S.turn = new TurnState(st.turn_id);
    S.turnKind = 'send';
    S.turn.conversationId = id;
    S.turn.text = st.text || '';
    if (Number(st.age_ms) > 0) S.turn.startedAt = Date.now() - Number(st.age_ms);
    S.turn.status = t('tab.chat.still_answering', { name: speakerName() });
    S.turn.statusFresh = true;
    // a turn the server started answers an entry already in the history (SPEC §153.1)
    if (isServerTurn(st.turn_id)) await reloadCurrent();
    else if (st.user_text) S.current.messages.push({ id: 'local-' + st.turn_id, role: 'user', content: st.user_text, local: true });
    if (alive()) renderMain(true);
    reattachTries = 0;
    scheduleReattach(id);
  } else if (go.reload) {
    await reloadCurrent();
    if (alive() && S.current?.conv?.id === id && !S.turn) { renderMain(true); loadConversations(); }
  }
  liveWanted = go.poll ? id : '';
  if (go.poll) watchLive(id);
  if (go.poll || !st) scheduleLivePoll(id);
}

/** The socket closed mid-turn: the server keeps answering (§16.8), so reconnect and `attach`. */
function stillAnswering() {
  const cid = S.turn.conversationId || S.current?.conv?.id;
  if (!cid || reattachTries >= REATTACH_TRIES) {
    S.turn.apply({ type: 'error', code: 'ws.closed', message: '' });
    finishTurn();
    return;
  }
  S.turn.status = t('tab.chat.still_answering', { name: speakerName() });
  scheduleStreamRender();
  scheduleReattach(cid);
}

function scheduleReattach(cid) {
  clearTimeout(reattachTimer);
  const delay = reattachTries ? Math.min(1000 * 2 ** reattachTries, 15000) : 300;
  reattachTries += 1;
  reattachTimer = setTimeout(async () => {
    if (!S.turn || S.turn.done || S.current?.conv?.id !== cid) return;
    try {
      await ensureSocket().connect();
      if (!socket.send({ type: 'attach', conversation_id: cid })) throw new Error('ws.closed');
    } catch {
      if (!S.turn || S.turn.done) return;
      if (reattachTries >= REATTACH_TRIES) {
        S.turn.apply({ type: 'error', code: 'ws.closed', message: '' });
        finishTurn();
      } else scheduleReattach(cid);
    }
  }, delay);
}

/** Answer to `attach`: still running → keep streaming; finished → reload the conversation. */
function onTurnState(msg) {
  if (!S.turn || S.turn.done) return;
  if (msg.status === 'streaming') {
    if (msg.turn_id && msg.turn_id !== S.turn.turnId) {
      const prev = S.turn;
      S.turn = new TurnState(msg.turn_id);
      S.turn.conversationId = prev.conversationId;
    }
    reattachTries = 0;
    if (S.turn.apply(msg)) scheduleStreamRender();
    return;
  }
  S.turn.apply({ ...msg, turn_id: S.turn.turnId });
  finishTurn();
}

/** The conversation was looked at: it is no longer unread. */
function markRead(conv) {
  if (!conv) return;
  markSeen(S.seen, conv.id, Math.max(Number(conv.updated_at || 0), Date.now() / 1000));
  store.set('sb-chat-seen', serializeSeen(S.seen));
}

function setCurrent(d) {
  S.current = { conv: d.conversation, messages: uniqueById(d.messages || []), hasMore: !!d.has_more,
                nextBeforeSeq: d.next_before_seq ?? null, context: d.context || null };
  markRead(d.conversation);
  art?.setConversation(d.conversation?.id);
  art?.learn(S.current.messages);
}

async function reloadCurrent() {
  if (!S.current?.conv) return;
  try {
    const d = await assist(`/v1/history/conversations/${encodeURIComponent(S.current.conv.id)}?limit=60`);
    setCurrent(d);
  } catch { /* keep what we have */ }
}

let loadingEarlier = false;
async function loadEarlier() {
  const c = S.current;
  // one page at a time: a double click used to put the same page in front twice
  if (!c || !c.hasMore || c.nextBeforeSeq == null || loadingEarlier) return;
  loadingEarlier = true;
  try {
    const d = await assist(`/v1/history/conversations/${encodeURIComponent(c.conv.id)}/messages?before_seq=${c.nextBeforeSeq}&limit=60`);
    if (S.current !== c) return;     // another chat (or a reload) meanwhile
    c.messages = mergeOlder(d.messages, c.messages);
    c.hasMore = !!d.has_more; c.nextBeforeSeq = d.next_before_seq ?? null;
    renderMain(false);
  } catch (e) { toast(errorText(e)); }
  finally { loadingEarlier = false; }
}

/** Remembers the «Reason» toggle for a conversation (nothing to keep for a new chat yet). */
function saveReason(convId) {
  if (!convId) return;
  S.reasonPrefs = rememberReason(S.reasonPrefs, convId, S.reason);
  store.set('sb-chat-reason-convs', JSON.stringify(S.reasonPrefs));
}

/** A new chat: always the plain assistant (ERI), or in a project its default
 * agent — never the agent of the previous chat (pickFromGallery picks one). */
function newChat(projectId = null, { noProject = false, visibility = '' } = {}) {
  // SPEC §56: in a work space every chat lives in a project — ask which one
  if (viewSpace() && !projectId && !noProject) { pickProjectForChat(); return; }
  S.pendingVisibility = viewSpace() && projectId ? (visibility || 'project') : '';
  S.current = null; S.editing = null; S.reply = null; S.reason = false; S.pendingFolders = [];
  S.view = 'chat'; S.modelMenu = false; S.ctxMenu = false;
  S.projectId = projectId;
  const p = projectId ? projectById(projectId) : null;
  S.pendingAgent = newChatStartAgent(p, S.agents);
  store.set('sb-chat-conv', '');
  art?.setConversation(null);
  closeSide();
  syncCode();
  // Load chat prefs (non-blocking): changes made in settings → chat apply here
  loadChatPrefs();
  // Apply chat preferences to the new chat
  // SPEC §123: the person's default (on, at their level), else off — what the selector then shows
  S.reason = S.chatPrefs.reasoningDefault ? (S.chatPrefs.reasoningLevel || true) : false;
  if (S.chatPrefs.defaultModel && S.models) {
    const opt = pickOption(S.models, S.chatPrefs.defaultModel);
    if (opt && opt.key === S.chatPrefs.defaultModel) S.modelChoice = S.chatPrefs.defaultModel;
  }
  renderSideChrome(); renderList(); renderMain(true);
  root.querySelector('.chat-input')?.focus();
}

// ── turns ────────────────────────────────────────────────────────────────────
function ensureSocket() {
  if (!socket) {
    socket = new ChatSocket({
      lang,
      space: viewSpaceId,
      onMessage: onSocketMessage,
      onState: onSocketState,
    });
  }
  return socket;
}

function onSocketMessage(msg) {
  if (msg.type === 'device_action') {
    // The web chat announces no device tools; never leave the server waiting.
    socket?.send({ type: 'action_result', id: msg.id, ok: false, error: 'unsupported' });
    return;
  }
  if (msg.type === 'error' && msg.code === 'ws.closed' && !msg.turn_id
      && S.turn && !S.turn.done && S.turnKind !== 'regenerate') {
    stillAnswering();
    return;
  }
  if (msg.type === 'turn_state') { onTurnState(msg); return; }
  if (msg.type === 'conversation_updated') { onConversationUpdated(msg); return; }
  if (msg.type === 'approval_request' || msg.type === 'approval_update') { onApproval(msg); return; }
  if (msg.type === 'browser') { onBrowser(msg); return; }
  if (msg.type === 'artifact' && msg.artifact && (!S.turn || msg.turn_id === S.turn.turnId)) {
    art?.onEvent(msg.artifact);
    renderHead();
  }
  if (adoptsResearchTurn(msg, S.turn, S.current?.conv?.id)) {
    // SPEC §76.5: the Deep Research streams its steps here; «Stop» cancels it.
    // SPEC §153.1: so does the continuation after a background job or an approval
    S.turn = new TurnState(msg.turn_id);
    S.turnKind = 'send';
    S.turn.conversationId = msg.conversation_id;
    if (alive()) renderMain(true);
    if (!msg.turn_id.startsWith('research-')) {
      // the entry it answers («[Lavoro in background finito]») is in the history already
      reloadCurrent().then(() => { if (alive()) renderMain(true); });
    }
    return;
  }
  if (!S.turn) return;
  if (S.turn.apply(msg)) {
    if (S.turn.done) finishTurn();
    else if (msg.type === 'context_condensed') renderMain(true);
    else scheduleStreamRender();
  }
}

/** An approval asked from a conversation (SPEC §26.3): a card in it. */
function onApproval(msg) {
  const cid = msg.conversation_id || msg.approval?.conversation_id || S.turn?.conversationId || S.current?.conv?.id;
  if (!cid) return;
  // SPEC §26.5: a final outcome leaves the fixed area (bug: it used to stay
  // there forever, stacking under the answer — the history's own
  // `approval_outcome` note, already inline where it happened, is the
  // timeline event the card turns into).
  S.approvals[cid] = appr.applyCard(S.approvals[cid] || [], msg.approval).filter(appr.pinned);
  if (cid === S.current?.conv?.id) {
    renderMain(true);
    if (msg.type === 'approval_request' && !msg.replay) startApprovalTicker();
  }
}

/** SPEC §157.6: ERI's browser moved (a page opened, a step done): the chip shows it. */
function onBrowser(msg) {
  const cid = msg.conversation_id || S.turn?.conversationId || S.current?.conv?.id;
  if (!cid || !msg.session) return;
  S.browser[cid] = { id: msg.session, url: msg.url, title: msg.title };
  S.browserTs = Date.now();
  if (cid === S.current?.conv?.id && alive()) renderMain(false);
}

let approvalTicker = null;
/** Keep the countdown of pending cards moving (stops when none is pending). */
function startApprovalTicker() {
  if (approvalTicker) return;
  approvalTicker = setInterval(() => {
    const cards = S.approvals[S.current?.conv?.id] || [];
    if (!alive() || !cards.some(c => c.status === 'pending')) { clearInterval(approvalTicker); approvalTicker = null; }
    const box = root?.querySelector('.chat-approvals');
    if (!box) return;
    // Only the countdown texts move: a full re-render every second would drop the focus
    // from a checkbox or a button (SPEC §312, keyboard use of the group card).
    const now = Date.now() / 1000;
    let expired = false;
    box.querySelectorAll('[data-countdown]').forEach(el => {
      const left = Number(el.dataset.countdown) - now;
      if (left <= 0) { expired = true; return; }
      el.textContent = t('tab.chat.approval.expires', { time: appr.countdown({ expires: Number(el.dataset.countdown) }, now) });
    });
    if (expired) box.outerHTML = approvalsHtml();
  }, 1000);
}

function approvalsHtml() {
  const cid = S.current?.conv?.id;
  const cards = S.approvals[cid] || [];
  const last = S.batchLast[cid];
  if (!cards.length && !last) return '';
  const now = Date.now() / 1000;
  const items = appr.layout(cards, now).map(it => it.type === 'group'
    ? groupCardHtml(it, now) : singleCardHtml(it.card, now));
  return '<div class="chat-approvals">' + items.join('') + (last ? batchResultHtml(last) : '') + '</div>';
}

function singleCardHtml(c, now) {
  const st = appr.stateKey(c, now);
  const left = c.status === 'pending' && c.expires > now
    ? ` · <span data-countdown="${escHtml(c.expires)}">${escHtml(t('tab.chat.approval.expires', { time: appr.countdown(c, now) }))}</span>` : '';
  const buttons = appr.actionable(c, now)
    ? `<div class="chat-form-actions">
        <button type="button" class="btn" data-approval="deny" data-id="${escHtml(c.id)}">${escHtml(t('tab.chat.approval.deny'))}</button>
        ${c.remember ? `<button type="button" class="btn" data-approval="approve" data-remember="1" data-id="${escHtml(c.id)}">${escHtml(c.remember)}</button>` : ''}
        <button type="button" class="btn btn--primary" data-approval="approve" data-id="${escHtml(c.id)}">${escHtml(t('tab.chat.approval.approve'))}</button>
      </div>` : '';
  const det = appr.details(c.result);
  // SPEC §157.3: what will be clicked, outlined on the page (also when only the phone can approve)
  const imgHtml = c.image ? `<img class="chat-approval-img" src="${escHtml(BASE + c.image)}" alt="${escHtml(t('tab.chat.approval.image'))}" loading="lazy">` : '';
  // The explicit confirmation (SPEC §26.3): repeats the action and its
  // parameters from the server's structured fields (title + params_text).
  const confirmHtml = S.approvalConfirm?.id === c.id
    ? approvalConfirmHtml(c, now) : '';
  return `<div class="chat-confirm chat-approval" role="group" aria-label="${escHtml(t('tab.chat.approval.label'))}">
    <p><strong>${escHtml(c.outcomeTitle || c.title)}</strong></p>
    ${imgHtml}
    ${c.status === 'pending' && c.remember && !appr.actionable(c, now) ? `<small class="chat-muted chat-muted--s">${escHtml(t('tab.chat.approval.remember_phone', { what: c.remember }))}</small>` : ''}
    ${c.paramsText ? `<pre class="chat-muted chat-muted--s">${escHtml(c.paramsText)}</pre>` : ''}
    ${c.summary ? `<p>${escHtml(c.summary)}</p>` : ''}
    ${outcomeCheckHtml(c.check)}
    ${det ? `<details><summary>${escHtml(t('tab.chat.approval.details'))}</summary><pre>${escHtml(det)}</pre></details>` : ''}
    <small class="chat-muted chat-muted--s">${escHtml(t(`tab.chat.approval.state.${st}`))}${left}</small>
    ${buttons}${confirmHtml}</div>`;
}

/**
 * SPEC §312: several pending requests of one group = ONE card. The summary line, a list that shows
 * EVERY item with its real parameters, a checkbox per item (a higher-risk one starts unselected and
 * marked), «Approve selected (N)», «Deny all» and a per-item «Deny».
 */
function groupCardHtml(g, now) {
  const sel = (S.approvalSel[g.id] = appr.syncSelection(S.approvalSel[g.id], g.cards));
  const n = g.cards.length;
  const picked = g.cards.filter(c => sel.on.has(c.id));
  const agent = g.cards[0].agent;
  const head = g.title ? t('tab.chat.approval.batch.summary', { n, title: g.title })
    : t('tab.chat.approval.batch.summary_notitle', { n, agent });
  const openHtml = n <= 8 ? ' open' : '';
  const soonest = Math.min(...g.cards.map(c => c.expires));
  const rowsHtml = g.cards.map(c => {
    const hi = c.risk === 'higher';
    const checkedHtml = sel.on.has(c.id) ? ' checked' : '';
    const errHtml = c.errorCode ? `<small class="chat-batch-err" role="alert">${escHtml(t(`tab.chat.approval.batch.err.${appr.errorKey(c.errorCode)}`))}</small>` : '';
    return `<li class="chat-batch-item${hi ? ' chat-batch-item--higher' : ''}">
      <label class="chat-batch-pick"><input type="checkbox" data-batch-item="${escHtml(c.id)}"${checkedHtml}>
        <span class="chat-batch-name">${escHtml(c.text || c.title)}</span></label>
      ${hi ? `<span class="chat-batch-risk">${icon('warning', { size: 15 })} ${escHtml(t('tab.chat.approval.batch.risk'))}</span>` : ''}
      ${c.paramsText ? `<pre class="chat-muted chat-muted--s">${escHtml(c.paramsText)}</pre>` : ''}
      ${errHtml}
      <button type="button" class="btn btn--s" data-batch-deny-one="${escHtml(c.id)}">${escHtml(t('tab.chat.approval.batch.deny_item'))}</button>
    </li>`;
  }).join('');
  const confirmHtml = S.approvalConfirm?.group === g.id ? batchConfirmHtml(g, picked) : '';
  return `<div class="chat-confirm chat-approval chat-approval--group" role="group" data-group="${escHtml(g.id)}" aria-label="${escHtml(head)}">
    <p><strong>${escHtml(head)}</strong></p>
    <details class="chat-batch-list"${openHtml}>
      <summary>${escHtml(t('tab.chat.approval.batch.show_all', { n }))}</summary>
      <div class="chat-batch-tools">
        <button type="button" class="btn btn--s" data-batch-all="1" data-group="${escHtml(g.id)}">${escHtml(t('tab.chat.approval.batch.select_all'))}</button>
        <button type="button" class="btn btn--s" data-batch-all="0" data-group="${escHtml(g.id)}">${escHtml(t('tab.chat.approval.batch.select_none'))}</button>
      </div>
      <ul class="chat-batch-items">${rowsHtml}</ul>
    </details>
    <small class="chat-muted chat-muted--s">${escHtml(t('tab.chat.approval.state.pending'))} · <span data-countdown="${escHtml(soonest)}">${escHtml(t('tab.chat.approval.expires', { time: appr.countdown({ expires: soonest }, now) }))}</span></small>
    <div class="chat-form-actions">
      <button type="button" class="btn" data-batch-deny-all="${escHtml(g.id)}">${escHtml(t('tab.chat.approval.batch.deny_all'))}</button>
      <button type="button" class="btn btn--primary" data-batch-approve="${escHtml(g.id)}"${picked.length ? '' : ' disabled'}>${escHtml(t('tab.chat.approval.batch.approve', { n: picked.length }))}</button>
    </div>${confirmHtml}</div>`;
}

/** The explicit confirmation of a group approve: EVERY selected item, with its parameters. */
function batchConfirmHtml(g, picked) {
  if (!picked.length) return '';
  const itemsHtml = picked.map(c => `<li><strong>${escHtml(c.text || c.title)}</strong>${c.risk === 'higher' ? ` <span class="chat-batch-risk">${icon('warning', { size: 14 })} ${escHtml(t('tab.chat.approval.batch.risk'))}</span>` : ''}${c.paramsText ? `<pre class="chat-muted chat-muted--s">${escHtml(c.paramsText)}</pre>` : ''}</li>`).join('');
  return `<div class="chat-approval-confirm" role="alertdialog" aria-label="${escHtml(t('tab.chat.approval.batch.confirm.title', { n: picked.length }))}">
    <p>${escHtml(t('tab.chat.approval.batch.confirm.title', { n: picked.length }))}</p>
    <ul class="chat-batch-confirm-items">${itemsHtml}</ul>
    <div class="chat-form-actions">
      <button type="button" class="btn" data-approval-cancel="1">${escHtml(t('tab.chat.approval.confirm.cancel'))}</button>
      <button type="button" class="btn btn--primary" data-batch-confirm="${escHtml(g.id)}">${escHtml(t('tab.chat.approval.batch.confirm.approve', { n: picked.length }))}</button>
    </div></div>`;
}

/** The last group decision: counts (polite live region), failures first, per-item rows under the expander. */
function batchResultHtml(last) {
  const counts = ['approved', 'denied', 'expired', 'already_decided', 'error'].filter(k => last.counts[k])
    .map(k => t(`tab.chat.approval.batch.result.${k}`, { n: last.counts[k] })).join(', ');
  const rowsHtml = last.rows.map(r => `<li class="chat-outcome-row chat-outcome-row--${escHtml(r.state)}">
    <span class="chat-outcome-ico">${icon(r.state === 'error' ? 'error' : appr.rowIcon(r.state === 'approved' ? 'requested' : r.state), { size: 16 })}</span>
    <span class="chat-outcome-main"><strong>${escHtml(r.name)}</strong>${r.note ? `<small>${escHtml(r.note)}</small>` : ''}</span></li>`).join('');
  return `<div class="chat-confirm chat-approval chat-approval--result">
    <p role="status" aria-live="polite"><strong>${escHtml(t('tab.chat.approval.batch.result_title'))}</strong> · ${escHtml(counts)}</p>
    <details><summary>${escHtml(t('tab.chat.approval.outcome.expand'))}</summary><ul class="chat-outcome-rows">${rowsHtml}</ul></details>
    <div class="chat-form-actions"><button type="button" class="btn btn--s" data-batch-dismiss="1">${escHtml(t('tab.chat.approval.batch.dismiss'))}</button></div></div>`;
}

/** «Approve selected (N)» follows the checkboxes without a re-render. */
function syncGroupButtons(gid) {
  const n = S.approvalSel[gid]?.on.size || 0;
  const b = root?.querySelector(`[data-batch-approve="${CSS.escape(gid)}"]`);
  if (!b) return;
  b.textContent = t('tab.chat.approval.batch.approve', { n });
  b.disabled = n === 0;
}

/** The confirmation modal of one card's decision (SPEC §26.3). */
function approvalConfirmHtml(c, now) {
  const copy = appr.confirmCopy(c, now);
  if (!copy) return '';
  const { decision, remember } = S.approvalConfirm;
  return `<div class="chat-approval-confirm" role="alertdialog" aria-label="${escHtml(t('tab.chat.approval.confirm.title'))}">
    <p>${escHtml(t('tab.chat.approval.confirm.title'))}</p>
    <p><strong>${escHtml(copy.action)}</strong></p>
    ${copy.params ? `<pre class="chat-muted chat-muted--s">${escHtml(copy.params)}</pre>` : ''}
    <div class="chat-form-actions">
      <button type="button" class="btn" data-approval-cancel="1">${escHtml(t('tab.chat.approval.confirm.cancel'))}</button>
      <button type="button" class="btn btn--primary" data-approval-confirm="${escHtml(decision)}" data-id="${escHtml(c.id)}"${remember ? ' data-remember="1"' : ''}>${escHtml(decision === 'approve' ? t('tab.chat.approval.confirm.approve') : t('tab.chat.approval.confirm.deny'))}</button>
    </div></div>`;
}

async function decideApproval(id, decision, remember = false) {
  S.approvalConfirm = null;
  const cid = S.current?.conv?.id;
  const card = (S.approvals[cid] || []).find(c => c.id === id);
  if (!card?.nonce) return;
  try {
    const body = { decision, nonce: card.nonce };
    if (remember && decision === 'approve' && card.remember) body.remember = true;
    const r = await assist(`/v1/app/approvals/${encodeURIComponent(id)}`, { body });
    S.approvals[cid] = appr.applyCard(S.approvals[cid], { ...r, nonce: null, can_approve: false }).filter(appr.pinned);
  } catch (e) { toast(errorText(e)); }
  renderMain(false);
}

/**
 * SPEC §312.2: ONE call for a group. `decision` = approve (the selected items) | deny (every item).
 * Each item is verified alone by the server; the answer is a result per item, applied to the cards,
 * with failures first in the summary.
 */
async function decideBatch(gid, decision, onlyId = '') {
  S.approvalConfirm = null;
  const cid = S.current?.conv?.id;
  const cards = S.approvals[cid] || [];
  const group = appr.layout(cards).find(x => x.type === 'group' && x.id === gid);
  if (!group) return;
  const g = onlyId ? { ...group, cards: group.cards.filter(c => c.id === onlyId) } : group;
  const body = appr.batchRequest(g, S.approvalSel[gid], decision, appr.newBatchId());
  if (!body) return;
  try {
    const r = await assist('/v1/app/approvals/batch', { body });
    const done = appr.applyBatchResults(cards, r.results);
    const name = id => { const c = cards.find(x => x.id === id); return c ? (c.text || c.title) : id; };
    const rows = (r.results || []).map(x => ({
      id: x.id, name: name(x.id), state: x.result,
      note: x.result === 'error' ? t(`tab.chat.approval.batch.err.${appr.errorKey(x.code)}`) : '',
    })).sort((a, b) => (a.state === 'error' ? 0 : 1) - (b.state === 'error' ? 0 : 1));
    S.batchLast[cid] = { counts: done.counts, rows };
    S.approvals[cid] = done.cards.filter(appr.pinned);
  } catch (e) { toast(errorText(e)); }
  renderMain(false);
}

/** Create the conversation first, so that the turn names it explicitly. */
async function ensureConversation() {
  if (S.current?.conv) return S.current.conv;
  const proj = S.projectId ? projectById(S.projectId) : null;
  const body = {};
  if (proj && !proj.system) body.project_id = proj.id;
  const agentId = newChatAgent(findAgent(S.agents, S.pendingAgent) ? S.pendingAgent : '', proj);
  if (agentId) body.agent_id = agentId;
  if (S.pendingFolders.length) body.knowledge_folders = S.pendingFolders;
  const conv = await assist('/v1/history/conversations',
                            { body: SC.withVisibility(body, !!viewSpace(), S.pendingVisibility) });
  S.pendingVisibility = '';
  S.pendingFolders = [];
  S.current = { conv, messages: [], hasMore: false, nextBeforeSeq: null };
  store.set('sb-chat-conv', conv.id);
  saveReason(conv.id);   // the toggle chosen before the first message belongs to it
  art?.setConversation(conv.id);
  // a brand-new conversation is a `chat`: show it where it lives
  if (S.category && S.category !== 'chat') setCategory('');
  return conv;
}

const replyNames = () => ({ you: t('tab.chat.you'), eri: speakerName() });

/** SPEC §350: start answering a message (menu, swipe, key `r`): the composer shows its quote. */
function startReply(id) {
  const m = findMessage(id);
  if (!m || !S.current?.conv || !RP.canReply(m, { readOnly: !!S.current.conv.read_only })) return;
  S.reply = { convId: S.current.conv.id, quote: RP.quoteOf(m, '') };
  renderComposer();
  root.querySelector('.chat-input')?.focus();
}

/** Tap on a quoted block: jump to the original, loading earlier pages while it is missing. */
async function gotoQuoted(id) {
  for (let i = 0; i < 6; i++) {
    if (jumpTo(root, id)) return;
    if (!S.current?.hasMore) break;
    await loadEarlier();
  }
  toast(t('tab.chat.reply.gone'));
}

async function send(text, { edit = null, kind = 'send', askAnswer = null } = {}) {
  if (S.turn && !S.turn.done) return;
  const files = kind === 'send' ? S.files.slice() : [];
  const why = checkFiles(files);
  if (why) { toast(t(`tab.chat.files.${why}`)); return; }
  if (!text.trim() && !files.length) return;
  const paid = await paidOk(S.current?.conv?.id || '');
  if (!paid.ok) return;
  let conv;
  try { conv = await ensureConversation(); }
  catch (e) { toast(errorText(e)); return; }
  if (conv.read_only) { toast(t('tab.chat.read_only')); return; }
  if (paid.confirmed) rememberPaid(conv.id);
  // «Deep Search» (SPEC §29.1): only a plain send of typed text, one-shot —
  // off again before this very message renders, never for an edit or an
  // answer to a question card.
  const deepResearch = kind === 'send' && !askAnswer && S.deepResearch;
  if (deepResearch) S.deepResearch = false;

  const turnId = newTurnId();
  S.turn = new TurnState(turnId);
  S.turnKind = kind;
  S.editing = null;
  // optimistic user message
  const optimistic = {
    id: 'local-' + turnId, role: 'user', content: text, local: true,
    ask_answer: askAnswer || undefined,
    attachments: files.map(f => localAtt(f)),
  };
  // SPEC §350: the quote of this message (not for an edit or a card's answer)
  const replyId = kind === 'send' && !askAnswer ? RP.replyTarget(S.reply, conv.id) : undefined;
  if (replyId) optimistic.reply_to = S.reply.quote;
  S.reply = null;
  if (kind === 'edit') {
    const i = S.current.messages.findIndex(m => m.id === edit.editedId);
    if (i >= 0) S.current.messages = S.current.messages.slice(0, i);
  }
  S.current.messages.push(optimistic);
  S.files = [];
  renderMain(true);
  renderList();

  try {
    const msgs = [];
    for (const f of files) {
      const bytes = new Uint8Array(await f.arrayBuffer());
      msgs.push(...fileMessages(turnId, f.name, f.type || 'application/octet-stream', bytes));
    }
    const turn = { type: 'text', turn_id: turnId, text, conversation_id: conv.id };
    if (kind === 'edit') turn.parent_id = edit.parent;
    // SPEC §22: the answer to a question card; the server rewrites the text from it
    if (askAnswer) turn.ask_answer = askAnswer;
    if (deepResearch) turn.mode = 'deep_research';
    if (replyId) turn.reply_to = replyId;
    const { model, thinking, reasoning_level: level } = turnReasoning();
    if (model) turn.model = model;
    if (typeof thinking === 'boolean') turn.thinking = thinking;
    if (level) turn.reasoning_level = level;
    msgs.push(turn);
    await ensureSocket().sendAll(msgs);
  } catch (e) {
    S.turn.apply({ type: 'error', code: e.message === 'auth' ? 'auth.invalid' : 'ws.closed', message: '' });
    finishTurn();
  }
}

function stop() {
  if (!S.turn || S.turn.done) return;
  if (S.turnKind === 'regenerate') return;     // REST: nothing to cancel server-side
  socket?.send({ type: 'cancel', turn_id: S.turn.turnId });
}

async function finishTurn() {
  const turn = S.turn;
  const turnWhat = S.turnKind === 'regenerate' ? 'regen' : 'send';
  renderStream();
  const convId = turn?.conversationId || S.current?.conv?.id;
  notePaidTurn(turn, convId);
  if (turn?.context && S.current) S.current.context = turn.context;
  if (turn?.error && !/^(file|image)\./.test(turn.error.code) && turn.error.code !== 'ws.closed')
    toast(errorText({ code: turn.error.code, message: turn.error.message }, turnWhat));
  await reloadCurrent();
  const confirm = turn?.confirm || null;
  const err = turn?.error || null;
  S.turn = null; S.turnKind = '';
  S.askDraft = null;
  markRead(S.current?.conv);
  if (S.current) S.current.confirm = confirm;
  if (S.current && err) S.current.lastError = { ...err, what: turnWhat };
  if (alive()) renderMain(true);
  loadConversations(); loadCounts();
  // SPEC §153.1: the turn may have started background work: keep watching for it
  lastEndedTurn = turn?.turnId || '';
  if (convId && S.current?.conv?.id === convId && !codeView()) resumeIfRunning(convId);
  // The automatic title arrives a moment after the first exchange (§16.3).
  if (convId && S.current?.conv?.title_source !== 'user')
    setTimeout(async () => {
      if (S.current?.conv?.id !== convId) return;
      const before = S.current.conv.title;
      await reloadCurrent();
      if (S.current?.conv?.title !== before && alive()) { renderHead(); loadConversations(); }
    }, 5000);
}

async function regenerate() {
  const c = S.current;
  if (!c?.conv || (S.turn && !S.turn.done)) return;
  const paid = await paidOk(c.conv.id);
  if (!paid.ok) return;
  if (paid.confirmed) rememberPaid(c.conv.id);
  S.turn = new TurnState('regen');
  S.turnKind = 'regenerate';
  c.lastError = null;
  // hide the answer being replaced, show the streaming placeholder
  const last = c.messages[c.messages.length - 1];
  if (last && last.role === 'assistant') c.messages = c.messages.slice(0, -1);
  S.turn.status = t('tab.chat.regenerating');
  renderMain(true);
  try {
    const { model, ...think } = turnReasoning();
    const r = await assist(`/v1/history/conversations/${encodeURIComponent(c.conv.id)}/regenerate`,
                           { body: { ...(model ? { model } : {}), ...think } });
    S.turn.apply({ type: 'done', timings: (r && r.timings) || null, message_id: (r && r.message_id) || undefined });
  } catch (e) {
    S.turn.apply({ type: 'error', code: e.code || 'internal', message: e.message });
  }
  finishTurn();
}

async function switchBranch(msg, dir) {
  const target = siblingTarget(msg, dir);
  if (!target || (S.turn && !S.turn.done)) return;
  try {
    const d = await assist(`/v1/history/conversations/${encodeURIComponent(S.current.conv.id)}/branch`,
                           { body: { message_id: target } });
    setCurrent(d);
    renderMain(false);
  } catch (e) { toast(errorText(e)); }
}

async function promote(msg) {
  try {
    const d = await assist(`/v1/history/conversations/${encodeURIComponent(S.current.conv.id)}/promote`,
                           { body: { message_id: msg.id } });
    if (S.category && S.category !== 'chat') setCategory('');
    setCurrent(d);
    store.set('sb-chat-conv', d.conversation.id);
    toast(t('tab.chat.promoted'));
    renderAll();
    refreshLists();
  } catch (e) { toast(errorText(e)); }
}

// ── conversation actions ─────────────────────────────────────────────────────
async function patchConversation(fields) {
  const c = S.current?.conv;
  if (!c) return;
  try {
    const conv = await assist(`/v1/history/conversations/${encodeURIComponent(c.id)}`,
                              { method: 'PATCH', body: fields });
    S.current.conv = conv;
    renderHead();
    loadConversations(); loadCounts(); loadProjects();
  } catch (e) { toast(errorText(e)); }
}

function renameConversation() {
  const c = S.current?.conv;
  if (!c) return;
  const bk = modal(`
    <h2 id="chat-rename-h">${escHtml(t('tab.chat.rename'))}</h2>
    <form class="chat-form" data-form="rename">
      <input name="title" maxlength="200" required value="${escHtml(c.title || '')}"
        aria-labelledby="chat-rename-h">
      <div class="chat-form-actions">
        <button type="button" class="btn" data-close>${escHtml(t('common.cancel'))}</button>
        <button class="btn btn--primary">${escHtml(t('common.save'))}</button>
      </div>
    </form>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'chat-rename-h');
  const input = bk.querySelector('input'); input.focus(); input.select();
  bk.querySelector('[data-close]').onclick = () => bk.remove();
  bk.querySelector('form').onsubmit = e => {
    e.preventDefault();
    const title = input.value.trim();
    bk.remove();
    if (title && title !== c.title) patchConversation({ title });
  };
}

function moveConversation() {
  const c = S.current?.conv;
  if (!c) return;
  const options = [`<option value="">${escHtml(t('tab.chat.project.none'))}</option>`]
    .concat(S.projects.filter(p => !p.system && p.owner === c.owner).map(p =>
      `<option value="${escHtml(p.id)}"${p.id === c.project_id ? ' selected' : ''}>${escHtml(p.name)}</option>`));
  const bk = modal(`
    <h2 id="chat-move-h">${escHtml(t('tab.chat.move'))}</h2>
    <form class="chat-form" data-form="move">
      <select name="project" aria-labelledby="chat-move-h">` + options.join('') + `</select>
      <div class="chat-form-actions">
        <button type="button" class="btn" data-close>${escHtml(t('common.cancel'))}</button>
        <button class="btn btn--primary">${escHtml(t('common.save'))}</button>
      </div>
    </form>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'chat-move-h');
  bk.querySelector('[data-close]').onclick = () => bk.remove();
  bk.querySelector('form').onsubmit = e => {
    e.preventDefault();
    const pid = bk.querySelector('select').value || null;
    bk.remove();
    patchConversation({ project_id: pid });
  };
}

async function deleteConversation() {
  const c = S.current?.conv;
  const code = !!codeView();
  if (!c || !confirm(code ? t('tab.chat.code.delete_confirm')
    : t('tab.chat.delete_confirm', { title: c.title || t('tab.chat.untitled') }))) return;
  try {
    // SPEC §91: a Code conversation — its session (and workspace) goes, the chat to the bin
    if (code) await codeUi.deleteSession();
    await assist(`/v1/history/conversations/${encodeURIComponent(c.id)}`, { method: 'DELETE' });
    toast(t('tab.chat.deleted'));
    // in a work space the empty chat stays in the same project, no picker
    if (viewSpace()) newChat(c.project_id || null, { noProject: true }); else newChat();
    loadConversations(); loadCounts(); loadProjects();
  } catch (e) { toast(errorText(e)); }
}

async function exportConversation() {
  const c = S.current?.conv;
  if (!c) return;
  try {
    const res = await assist(`/v1/history/conversations/${encodeURIComponent(c.id)}/export?format=markdown`, { raw: true });
    const blob = await res.blob();
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = exportName(c.title, c.id);
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  } catch (e) { toast(errorText(e)); }
}

// ── projects ─────────────────────────────────────────────────────────────────
function projectForm(p) {
  const editing = !!p;
  const isManaged = editing && p.managed;
  const owners = [S.me.user_id].concat((S.me.scope || []).filter(s => s !== S.me.user_id &&
    S.me.declared_scope && S.me.declared_scope.split('+').includes(s)));
  const ownerOptions = owners.map(o => `<option value="${escHtml(o)}">${escHtml(o)}</option>`).join('');
  const ownerSel = !editing && owners.length > 1
    ? `<label class="chat-field"><span>${escHtml(t('tab.chat.project.owner'))}</span>
         <select name="owner">` + ownerOptions + '</select></label>'
    : '';
  const accent = getComputedStyle(document.documentElement).getPropertyValue('--accent').trim();
  const colorValue = /^#[0-9a-fA-F]{6}$/.test(p?.color || '') ? p.color
    : (/^#[0-9a-fA-F]{6}$/.test(accent) ? accent : '');
  const managedNote = isManaged ? '<small class="chat-muted">' + escHtml(t('tab.chat.project.managed_note')) + '</small>' : '';
  const bk = modal(`
    <h2 id="chat-proj-h">${escHtml(t(editing ? 'tab.chat.project.edit' : 'tab.chat.project.new'))}</h2>
    <form class="chat-form" data-form="project">
      <label class="chat-field"><span>${escHtml(t('tab.chat.project.name'))}</span>
        <input name="name" maxlength="120" required value="${escHtml(p?.name || '')}"${isManaged ? ' readonly' : ''}></label>
      <label class="chat-field"><span>${escHtml(t('tab.chat.project.description'))}</span>
        <input name="description" maxlength="2000" value="${escHtml(p?.description || '')}"></label>
      <label class="chat-field"><span>${escHtml(t('tab.chat.project.instructions'))}</span>
        <textarea name="instructions" rows="6" maxlength="8000"
          placeholder="${escHtml(t('tab.chat.project.instructions_hint'))}">${escHtml(p?.instructions || '')}</textarea></label>
      <label class="chat-field chat-field--row"><span>${escHtml(t('tab.chat.project.color'))}</span>
        <input type="color" name="color" value="${escHtml(colorValue)}"${isManaged ? ' disabled' : ''}></label>
      ` + projectAgentField(p) + ownerSel + `
      <label class="chat-field" data-brain-field hidden><span>${escHtml(t('tab.chat.project.brain'))}</span>
        <select name="brain_project"></select>
        <small class="chat-muted chat-muted--s">${escHtml(t('tab.chat.project.brain_hint'))}</small></label>
      <div class="chat-field pf-field" data-pf-field hidden></div>
      ` + managedNote + `
      <div class="chat-form-actions">
        ` + (editing && !isManaged ? `<button type="button" class="btn btn--danger" data-del>${escHtml(t('tab.chat.project.delete'))}</button>` : '') + `
        <span class="chat-grow"></span>
        <button type="button" class="btn" data-close>${escHtml(t('common.cancel'))}</button>
        <button class="btn btn--primary">${escHtml(t('common.save'))}</button>
      </div>
    </form>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'chat-proj-h');
  bk.querySelector('[data-close]').onclick = () => bk.remove();
  bk.querySelector('input[name=name]').focus();
  const ownerSelect = bk.querySelector('select[name=owner]');
  const brainSel = linkableToProject(p) ? bk.querySelector('select[name=brain_project]') : null;
  if (brainSel) fillBrainProjects(brainSel, p);
  // SPEC §98: a managed folder's folders are its ERI Work project's: shown, not edited
  const folderFieldEl = bk.querySelector('[data-pf-field]');
  const folderField = isManaged ? null : pf.mountFolderField(folderFieldEl, {
    folders: p?.knowledge_folders || [],
    ownerOf: () => (editing ? p.owner : (ownerSelect?.value || S.me.user_id)),
  });
  if (isManaged && (p.knowledge_folders || []).length) {
    folderFieldEl.innerHTML = '<div class="pf-chips">' + p.knowledge_folders.map(f =>
      `<span class="pf-chip">${escHtml(f.path || '')}</span>`).join('') + '</div>';
    folderFieldEl.hidden = false;
  }
  bk.querySelector('[data-del]')?.addEventListener('click', async () => {
    if (!confirm(t('tab.chat.project.delete_confirm', { name: p.name }))) return;
    try {
      await assist(`/v1/history/projects/${encodeURIComponent(p.id)}`, { method: 'DELETE' });
      bk.remove();
      if (S.projectId === p.id) S.projectId = null;
      if (S.viewProject === p.id) showView('projects');
      refreshLists();
    } catch (e) { toast(errorText(e)); }
  });
  bk.querySelector('form').onsubmit = async e => {
    e.preventDefault();
    const f = new FormData(e.target);
    // SPEC §98: name, colour and folders of a managed folder are not sent
    const body = { description: String(f.get('description') || ''),
                   instructions: String(f.get('instructions') || '') };
    if (!isManaged) {
      body.name = String(f.get('name') || '').trim();
      body.color = String(f.get('color') || '') || null;
      body.knowledge_folders = folderField.value();
    }
    if (!editing && f.get('owner')) body.owner = String(f.get('owner'));
    // SPEC §22: new chats of the project start with this agent ('' = the assistant)
    body.default_agent_id = String(f.get('default_agent') || '') || null;
    // SPEC §54.3 (M4): the first-class project this personal folder belongs to,
    // so that «Sposta in…» moves its chats with it (SPEC §57)
    if (brainSel && !brainSel.disabled && brainSel.value !== (p.brain_project_id || '')) {
      body.brain_project_id = brainSel.value;
    }
    try {
      const saved = editing
        ? await assist(`/v1/history/projects/${encodeURIComponent(p.id)}`, { method: 'PATCH', body })
        : await assist('/v1/history/projects', { body });
      bk.remove();
      await loadProjects();
      openProject(saved.id);
    } catch (err) { toast(errorText(err)); }
  };
}

/** A personal folder of mine can be linked to one of my projects (spaces on). */
function linkableToProject(p) {
  return !!p && !p.system && !viewSpace() && !SC.projectSpaceId(p) && spacesEnabled() && !!personalSpace()
    && p.owner === S.me?.user_id;
}

async function fillBrainProjects(sel, p) {
  const field = sel.closest('[data-brain-field]');
  let list = [];
  try {
    const d = await api(`/v1/spaces/${encodeURIComponent(personalSpace().id)}/projects`, { space: false });
    list = (d.projects || []).filter(x => x.status !== 'archived');
  } catch { return; }
  if (!list.length || !sel.isConnected) return;
  const cur = p.brain_project_id || '';
  sel.innerHTML = `<option value="">${escHtml(t('tab.chat.project.brain_none'))}</option>`
    + list.map(x => `<option value="${escHtml(x.id)}"${x.id === cur ? ' selected' : ''}>${escHtml(x.name || x.slug)}</option>`).join('');
  field.hidden = false;
}

/** The folders the open chat (or the new one) works with: its project's and its own (SPEC §21.11). */
function chatFolders() {
  const c = S.current?.conv;
  const p = projectById(c ? c.project_id : S.projectId);
  return c ? mergedFolders(p, c) : mergedFolders(p, null, S.pendingFolders);
}

/** «File» of the open chat (its project's folders and its own), in a dialog. */
function chatFilesModal() {
  const c = S.current?.conv;
  const folders = chatFolders();
  if (!c || !folders.length) return;
  const bk = modal(`<div class="pf-modal"></div>
    <div class="chat-form-actions"><span class="chat-grow"></span>
      <button type="button" class="btn" data-close>${escHtml(t('common.close'))}</button></div>`);
  bk.querySelector('.modal').classList.add('pf-modal-wide');
  bk.querySelector('[data-close]').onclick = () => bk.remove();
  pf.filesSection(bk.querySelector('.pf-modal'), { id: c.id, knowledge_folders: folders },
                  { scope: scopeOf('conversation', c.id), title: t('tab.chat.pf.chat_files_title') });
}

/** «Collega cartella…» for this chat: a new chat keeps the list until it is created. */
function linkChatFolder() {
  const c = S.current?.conv;
  if (c?.read_only) return;
  const p = projectById(c ? c.project_id : S.projectId);
  if (chatFolders().length >= MAX_FOLDERS) { toast(t('tab.chat.pf.full')); return; }
  pf.openPicker({
    owner: c?.owner || p?.owner || S.me?.user_id || '',
    title: t('tab.chat.pf.link_chat'),
    onChoose: (path, provider) => {
      if (c) patchConversation({ knowledge_folders: addFolder(c.knowledge_folders, path, provider) });
      else { S.pendingFolders = addFolder(S.pendingFolders, path, provider); renderHead(); }
    },
  });
}

function unlinkChatFolder(path, provider) {
  const c = S.current?.conv;
  if (c) patchConversation({ knowledge_folders: removeFolder(c.knowledge_folders, path, provider) });
  else { S.pendingFolders = removeFolder(S.pendingFolders, path, provider); renderHead(); }
}

/** The project form's «Default agent» select (self-contained: one field). */
function projectAgentField(p) {
  const cur = p?.default_agent_id || '';
  const opts = [`<option value="">${escHtml(assistantName())}</option>`]
    .concat(pickerAgents(S.agents, S.me?.user_id).map(a =>
      `<option value="${escHtml(a.id)}"${a.id === cur ? ' selected' : ''}>${escHtml(agentGlyph(a) + ' ' + a.name)}</option>`));
  return `<label class="chat-field"><span>${escHtml(t('tab.chat.project.default_agent'))}</span>
      <select name="default_agent">` + opts.join('') + `</select>
      <small class="chat-muted chat-muted--s">${escHtml(t('tab.chat.project.default_agent_hint'))}</small></label>`;
}

// ── drawer (narrow screens) ──────────────────────────────────────────────────
// On a wide screen the column is docked beside the chat (open by default, the choice is kept per device);
// below DOCK_MIN_PX it is a drawer over it, as before. Opening a chat never closes the dock.
const dockMq = typeof matchMedia === 'function' ? matchMedia(`(min-width: ${DOCK_MIN_PX}px)`) : null;
const wideNow = () => (dockMq ? dockMq.matches : dockWide(typeof innerWidth === 'number' ? innerWidth : 0));
function storedDock() { try { return localStorage.getItem(DOCK_KEY); } catch { return null; } }
const isMac = () => /mac|iphone|ipad/i.test((typeof navigator !== 'undefined' && navigator.platform) || '');

/** The «menu» button of a header: shows the history column (a drawer, or the dock when it is hidden). */
function menuButton() {
  const label = `${t('tab.chat.history')} (${dockShortcutLabel(isMac())})`;
  return `<button type="button" class="chat-icon chat-menu" data-act="side-open" aria-controls="chat-side"
      aria-expanded="${escHtml(String(menuExpanded(wideNow(), S.dock, S.sideOpen)))}"
      aria-label="${escHtml(t('tab.chat.history'))}" title="${escHtml(label)}">${icon('menu', { size: 19 })}</button>`;
}

/** Paints the dock/drawer state on the DOM (idempotent). */
function applyDock() {
  const wide = wideNow();
  const chat = root?.querySelector('.chat');
  if (!chat) return;
  chat.setAttribute('data-dock', S.dock ? 'open' : 'closed');
  const side = chat.querySelector('.chat-side');
  const hidden = wide && !S.dock;
  if (side) { side.inert = hidden; if (hidden) side.setAttribute('aria-hidden', 'true'); else side.removeAttribute('aria-hidden'); }
  const exp = String(menuExpanded(wide, S.dock, S.sideOpen));
  root.querySelectorAll('.chat-menu').forEach(b => b.setAttribute('aria-expanded', exp));
}
function setDock(open, { focus = false } = {}) {
  S.dock = !!open;
  try { localStorage.setItem(DOCK_KEY, dockValue(S.dock)); } catch { /* private mode: lasts the page */ }
  applyDock();
  if (focus) {
    const to = S.dock ? root?.querySelector('.chat-side [data-act="new"]')
      : [...(root?.querySelectorAll('.chat-menu') || [])].find(b => b.offsetParent !== null);
    to?.focus();
  }
}
let dockShortcutHooked = false;
/** ⌘/Ctrl + \ anywhere on the page (the chat has focus only after a click on a control). */
function hookDockShortcut() {
  if (dockShortcutHooked || typeof document === 'undefined') return;
  dockShortcutHooked = true;
  document.addEventListener('keydown', e => {
    if (!alive() || e.isComposing || !isDockShortcut(e)) return;
    e.preventDefault(); openSide();
  });
}
function openSide() {
  if (wideNow()) { setDock(!S.dock, { focus: true }); return; }
  S.sideOpen = true; root?.querySelector('.chat')?.setAttribute('data-side', 'open'); applyDock();
}
/** Closes the drawer (narrow); on a wide screen the dock stays: opening a chat must not hide the list. */
function closeSide() {
  S.sideOpen = false; root?.querySelector('.chat')?.setAttribute('data-side', 'closed'); applyDock();
}
/** The «✕» of the column: collapses the dock on a wide screen, closes the drawer on a narrow one. */
function dismissSide() { if (wideNow()) setDock(false, { focus: true }); else closeSide(); }

// ── rendering ────────────────────────────────────────────────────────────────
function skeleton() {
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

function renderAll() {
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
function renderSideChrome() {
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
}

function renderCats() {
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

function renderScope() {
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
function displayContent(m) {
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
function renderAgentFilter() {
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

function renderList() {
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

function renderHead() {
  const el = root?.querySelector('.chat-head');
  if (!el) return;
  const c = S.current?.conv;
  const bar = root.querySelector('.chat-folderbar');
  if (bar) {
    const folders = c?.read_only ? [] : chatFolders();
    bar.innerHTML = pf.chatFoldersHtml(folders, { files: !!c });
    bar.hidden = !folders.length;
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
function showView(view, projectId = null) {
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

function openProject(id) {
  // a project of another space opens in its own space, silently (the phone's way)
  const p = projectById(id);
  const sid = SC.projectSpaceId(p);
  if (p && hasWorkSpaces() && sid !== viewSpaceId()) { pending = { space: sid, projectView: id }; init(root); return; }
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

async function loadAllArtifacts(more = false) {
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
function sendArtifactToCode(a) {
  const projectId = chatBrainProject(S.current?.conv, S.projects);
  const task = codeTaskText(t, a);
  showView('code');
  codeUi.startNewFor({ projectId, task, artifact: { id: a.id, title: a.title } });
}

/** Opens an artifact of any conversation: its conversation, then the panel. */
async function openArtifact(id, version, cid) {
  if (S.current?.conv?.id !== cid) await openConversation(cid);
  else showView('chat');
  const b = document.createElement('button');
  b.dataset.artOpen = id; b.dataset.artVer = String(version || 1);
  art?.handleClick(b);
  renderHead();
}

function pageHead(title, extra = '') {
  return `<header class="chat-page-head">${menuButton()}
    <h2>${escHtml(title)}</h2><span class="chat-grow"></span>` + extra + '</header>';
}

function renderPage() {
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
    el.innerHTML = pageHead(t('tab.chat.nav.projects'), `<button type="button" class="btn btn--primary chat-page-btn" data-act="project-new">`
      + UI.plus + `<span>${escHtml(t('tab.chat.project.new'))}</span></button>`)
      + (list.length ? '<div class="chat-cards">' + list.map(p => {
        const ag = findAgent(S.agents, p.default_agent_id);
        return `<button type="button" class="chat-card" data-open-project="${escHtml(p.id)}">
          <span class="chat-card-top">` + projectDot(p) + `<strong>${escHtml(p.name)}</strong>
            ${p.shared ? `<span class="chat-tag">⚭ ${escHtml(p.owner)}</span>` : ''}${SC.projectSpaceId(p) ? `<span class="chat-tag chat-tag--work" title="${escHtml((p.space && p.space.name) || '')}">${escHtml(t('tab.chat.project.work_marker'))}</span>` : ''}</span>
          <span class="chat-card-sub">${escHtml(p.description || '')}</span>
          <span class="chat-card-meta"><span>${escHtml(t('tab.chat.project.count', { n: String(p.conversation_count ?? 0) }))}</span>
            ${ag ? '<span class="chat-agent-badge">' + agentAvatar(ag, 'chat-agent-av--s') + `<span>${escHtml(ag.name)}</span></span>` : ''}</span>
        </button>`;
      }).join('') + bareHtml + '</div>'
        : bareHtml ? '<div class="chat-cards">' + bareHtml + '</div>'
          : `<div class="chat-muted">${escHtml(t('tab.chat.project.empty'))}</div>`);
    return;
  }
  if (S.view === 'project') {
    const p = projectById(S.viewProject);
    if (!p) { el.innerHTML = pageHead(t('tab.chat.nav.projects')) + `<div class="chat-muted">${escHtml(t('tab.chat.loading'))}</div>`; return; }
    const ag = findAgent(S.agents, p.default_agent_id);
    const convs = S.projectConvs;
    const moveFrom = projectMoveSource(p);
    el.innerHTML = pageHead(p.name, (p.system ? '' : `<button type="button" class="btn chat-page-btn" data-project-edit="${escHtml(p.id)}">${icon('edit', { size: 16 })} <span>${escHtml(t('tab.chat.project.edit'))}</span></button>`)
      + (moveFrom ? `<button type="button" class="btn chat-page-btn" data-project-move="${escHtml(p.id)}">${icon('swap_horiz', { size: 16 })} <span>${escHtml(t('tab.sistema.spazi.move.action'))}</span></button>` : '')
      + `<button type="button" class="btn btn--primary chat-page-btn" data-new-in="${escHtml(p.id)}">` + UI.plus
      + `<span>${escHtml(t('tab.chat.new'))}</span></button>`)
      + `<div class="chat-proj-info">` + projectDot(p)
      + `<span>${escHtml(p.description || t('tab.chat.project.no_description'))}</span>
        <span class="chat-agent-badge">${ag ? agentAvatar(ag, 'chat-agent-av--s') + escHtml(ag.name) : '✦ ' + escHtml(assistantName())}
          <small class="chat-muted chat-muted--s">${escHtml(t('tab.chat.project.default_agent'))}</small></span>
        ${p.instructions ? `<span class="chat-tag">${escHtml(t('tab.chat.project.has_instructions'))}</span>` : ''}</div>`
      // «Cartelle e file» (SPEC §21.7): visible at the top, with an empty state
      + (p.system ? '' : `<section class="pf-files pf-panel" data-pf-panel aria-label="${escHtml(t('tab.chat.pf.panel_title'))}"></section>`)
      + `<button type="button" class="btn chat-back" data-act="projects">← ${escHtml(t('tab.chat.nav.projects'))}</button>`
      + (convs === null ? `<div class="chat-muted">${escHtml(t('tab.chat.loading'))}</div>`
        : convs.length ? '<div class="chat-list chat-list--page">' + convs.map(c => convRowHtml(c, null)).join('') + '</div>'
          : `<div class="chat-muted">${escHtml(t('tab.chat.project.no_chats'))}</div>`);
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

const attachmentsHtml = list => attUi.attachmentsHtml(list);   // SPEC §313: thumbnails + the viewer

function branchHtml(m) {
  if (!m.siblings || m.siblings.ids.length < 2) return '';
  const i = m.siblings.index, nIds = m.siblings.ids.length;
  const atFirst = i <= 0, atLast = i >= nIds - 1;
  return `<span class="chat-branch" role="group" aria-label="${escHtml(t('tab.chat.branches'))}">
    <button type="button" class="chat-icon" data-branch="-1" data-msg="${escHtml(m.id)}"${atFirst ? ' disabled' : ''}
      aria-label="${escHtml(t('tab.chat.branch_prev'))}">‹</button>
    <span class="chat-branch-n">${escHtml(String(i + 1))}/${escHtml(String(nIds))}</span>
    <button type="button" class="chat-icon" data-branch="1" data-msg="${escHtml(m.id)}"${atLast ? ' disabled' : ''}
      aria-label="${escHtml(t('tab.chat.branch_next'))}">›</button></span>`;
}

function mdLabels() { return { copy: t('common.copy') }; }

/**
 * SPEC §153.1: the entry the server writes when a background job finished
 * («[Lavoro in background finito] …», answered by the continuation turn) is
 * a compact system chip, not a bubble of the person.
 */
function backgroundChipHtml(m) {
  const title = String(m.event?.title || '').trim();
  const label = title ? t('tab.chat.bg_done.title', { title }) : t('tab.chat.bg_done.label');
  return `<div class="chat-sys-chip" role="note" data-id="${escHtml(m.id)}">`
    + `<span class="chat-sys-chip-ico" aria-hidden="true">${icon('task_alt', { size: 15 })}</span>`
    + `<span class="chat-sys-chip-text">${escHtml(label)}</span>`
    + (m.created_at ? `<time>${escHtml(fmtDate(new Date(m.created_at * 1000), { timeStyle: 'short' }))}</time>` : '')
    + '</div>';
}

/**
 * SPEC §26.5: once an approval has a final outcome, its card leaves the chat's
 * fixed area (`appr.pinned`, used when storing `S.approvals`) and the
 * conversation keeps this compact chip instead, at the point it happened —
 * not a stack of resolved cards under the answer.
 * §26.7: a debounced batch (several approvals settled together) is ONE
 * history entry; `m.approvals` lists every outcome, `m.event` is always the
 * first one (also the only one on an older server, or a silent note).
 */
function approvalOutcomeChipHtml(m) {
  const list = appr.outcomeEvents(m);
  if (!list.length) return approvalOutcomeChipLine(null, m);
  // SPEC §312.4: ONE grouped outcome for a batch («12 done, 2 failed»), failures first,
  // per-item rows under the expander; a single outcome is a compact row.
  if (list.length >= 2) return approvalOutcomeGroupHtml(list, m);
  const row = appr.outcomeRow(list[0]);
  return row.fields.length || row.tech || row.progress || row.check ? approvalOutcomeRowHtml(row, m) : approvalOutcomeChipLine(list[0], m);
}

function outcomeStatusLabel(status) { return t(`tab.chat.approval.outcome.status.${status}`); }

function outcomeRowBody(r) {
  const fieldsHtml = r.fields.length
    ? `<dl class="chat-outcome-fields">${r.fields.map(f => `<dt>${escHtml(f.label)}</dt><dd>${escHtml(f.value)}</dd>`).join('')}</dl>` : '';
  const techHtml = r.tech ? `<details class="chat-outcome-tech"><summary>${escHtml(t('tab.chat.approval.outcome.tech'))}</summary><pre>${escHtml(r.tech)}</pre></details>` : '';
  return outcomeCheckHtml(r.check) + fieldsHtml + techHtml;
}

/**
 * SPEC §420/§428: green check / amber «not verifiable» / red «you approved X, the server acted on Y». ONE function for
 * every place an outcome is drawn (the history row, a grouped item, the approval card), so none can forget it.
 */
function outcomeCheckHtml(check) {
  return check ? `<p class="chat-outcome-check chat-outcome-check--${escHtml(check.level)}" role="${check.level === 'bad' ? 'alert' : 'note'}">${icon(check.icon, { size: 14 })} ${escHtml(t(check.key, check.params))}</p>` : '';
}

function approvalOutcomeRowHtml(r, m) {
  const bodyHtml = outcomeRowBody(r);
  const headHtml = `<span class="chat-outcome-ico">${icon(appr.rowIcon(r.status), { size: 16 })}</span>
    <span class="chat-outcome-main"><strong>${escHtml(r.title)}</strong>${r.summary ? `<small>${escHtml(r.summary)}</small>` : ''}</span>
    <span class="chat-outcome-state">${escHtml(outcomeStatusLabel(r.status))}</span>`;
  return `<div class="chat-outcome chat-outcome--${escHtml(r.status)}" role="note" data-id="${escHtml(m.id)}">`
    + (bodyHtml ? `<details${r.check && r.check.level === 'bad' ? ' open' : ''}><summary class="chat-outcome-row" aria-label="${escHtml(t('tab.chat.approval.outcome.expand'))}">${headHtml}</summary>${bodyHtml}</details>`
      : `<div class="chat-outcome-row">${headHtml}</div>`) + '</div>';
}

function outcomeItemHtml(r) {
  const bodyHtml = outcomeRowBody(r);
  const headHtml = `<span class="chat-outcome-ico">${icon(appr.rowIcon(r.status), { size: 16 })}</span>
    <span class="chat-outcome-main"><strong>${escHtml(r.title)}</strong>${r.summary ? `<small>${escHtml(r.summary)}</small>` : ''}</span>
    <span class="chat-outcome-state">${escHtml(outcomeStatusLabel(r.status))}</span>`;
  return `<li class="chat-outcome chat-outcome--${escHtml(r.status)}">`
    + (bodyHtml ? `<details${r.check && r.check.level === 'bad' ? ' open' : ''}><summary class="chat-outcome-row">${headHtml}</summary>${bodyHtml}</details>`
      : `<div class="chat-outcome-row">${headHtml}</div>`) + '</li>';
}

function approvalOutcomeGroupHtml(list, m) {
  const rows = appr.sortOutcomeRows(list.map((e, i) => appr.outcomeRow(e, `${m.id}:${i}`)));
  const counts = appr.outcomeCounts(rows)
    .map(([k, n]) => t('tab.chat.approval.outcome.count', { n, status: outcomeStatusLabel(k).toLowerCase() })).join(', ');
  const worst = rows[0].status;
  const itemsHtml = rows.map(outcomeItemHtml).join('');
  // SPEC §428: a red or amber check inside the group shows on the group's own line, red opens it
  const gc = groupBadge(rows.map(r => r.check));
  return `<div class="chat-outcome chat-outcome--group chat-outcome--${escHtml(worst)}" role="note" data-id="${escHtml(m.id)}">
    <details${gc && gc.level === 'bad' ? ' open' : ''}><summary class="chat-outcome-row"><span class="chat-outcome-ico">${icon(appr.rowIcon(worst), { size: 16 })}</span>
      <span class="chat-outcome-main"><strong>${escHtml(t('tab.chat.approval.outcome.group_title', { n: rows.length }))}</strong><small>${escHtml(counts)}</small></span></summary>
      ${outcomeCheckHtml(gc)}<ul class="chat-outcome-rows">${itemsHtml}</ul></details></div>`;
}

function approvalOutcomeChipLine(ev, m) {
  const label = ev ? [ev.title, ev.summary].filter(Boolean).join(' · ') : t('tab.chat.approval.label');
  return `<div class="chat-sys-chip" role="note" data-id="${escHtml(m.id)}">`
    + `<span class="chat-sys-chip-ico" aria-hidden="true">${icon(appr.outcomeIcon(ev?.status), { size: 15 })}</span>`
    + `<span class="chat-sys-chip-text">${escHtml(label)}</span>`
    + (m.created_at ? `<time>${escHtml(fmtDate(new Date(m.created_at * 1000), { timeStyle: 'short' }))}</time>` : '')
    + '</div>';
}

function messageHtml(m, { isLastAssistant, busy, readOnly, category, footHtml = '' }) {
  if (m.role === 'user' && m.kind === 'background_result') return backgroundChipHtml(m);
  if (m.kind === 'approval_outcome') return approvalOutcomeChipHtml(m);
  const note = appr.noteView(m, S.current?.messages, S.approvals[S.current?.conv?.id]);   // SPEC §393
  if (note === 'hide') return '';
  if (note === 'trim') m = { ...m, content: appr.noteFirstLine(m.content) };
  const who = m.role === 'user'
    ? (m.sender || (S.me && S.me.display_name) || t('tab.chat.you'))
    : speakerName();
  const actions = [];
  const btn = (a, glyph, label) => `<button type="button" class="chat-icon" data-msg-act="${escHtml(a)}"
      data-msg="${escHtml(m.id)}" aria-label="${escHtml(label)}" title="${escHtml(label)}">${icon(glyph, { size: 17 })}</button>`;
  if (!m.local) {
    actions.push(btn('copy', 'content_copy', t('common.copy')));
    if (RP.canReply(m, { readOnly })) actions.push(btn('reply', 'format_quote', t('tab.chat.reply.reply')));
    if (m.role === 'user' && !busy && !readOnly) actions.push(btn('edit', 'edit', t('tab.chat.edit')));
    if (m.role === 'assistant' && isLastAssistant && !busy && !readOnly)
      actions.push(btn('regen', 'refresh', t('tab.chat.regenerate')));
    if ((category === 'assistant' || category === 'api') && !busy)
      actions.push(btn('promote', 'open_in_new', t('tab.chat.promote')));
    if (m.role === 'assistant' && !busy
        && firstNextcloud(chatFolders()) >= 0)
      actions.push(btn('save-file', 'upload', t('tab.chat.pf.save_action')));
    // SPEC §152: «Non va» → automatic diagnosis of this answer (the owner only)
    if (m.role === 'assistant' && !busy && canReport(S.current?.conv, S.me))
      actions.push(btn('feedback', 'thumb_down', t('tab.chat.feedback.action')));
  }
  let body;
  if (S.editing === m.id) {
    body = `<form class="chat-edit" data-edit="${escHtml(m.id)}">
      <textarea class="chat-edit-input" rows="3">${escHtml(displayContent(m))}</textarea>
      <div class="chat-form-actions">
        <button type="button" class="btn" data-act="edit-cancel">${escHtml(t('common.cancel'))}</button>
        <button class="btn btn--primary">${escHtml(t('tab.chat.edit_send'))}</button>
      </div></form>`;
  } else if (m.role === 'assistant') {
    body = '<div class="chat-md">' + linkCitations(renderMarkdown(m.content, mdLabels()), m.sources) + '</div>';
  } else {
    body = `<div class="chat-plain">${escHtml(displayContent(m))}</div>`;
  }
  const tools = (m.tools || []).map(x => x && (x.tool || x.name)).filter(Boolean);
  const timeline = m.role === 'assistant' ? stepsHtml(m.steps, m.id, { fold: !codeView(), totalMs: m.timings?.total }) : '';
  const toolsHtml = tools.length && !timeline
    ? `<span class="chat-tools" title="${escHtml(tools.join(', '))}">⚙ ${escHtml(tools.slice(0, 3).join(', ') + (tools.length > 3 ? '…' : ''))}</span>` : '';
  const html = `
    <article class="chat-msg chat-msg--${escHtml(m.role)}" data-id="${escHtml(m.id)}">
      <div class="chat-msg-who">${m.role === 'assistant' ? `<span class="chat-msg-av" aria-hidden="true">${orb(24, { nohalo: true, core: 0.62 })}</span>` : ''}${escHtml(who)}${m.created_at ? `<time>${escHtml(fmtDate(new Date(m.created_at * 1000), { timeStyle: 'short' }))}</time>` : ''}</div>`
    + attachmentsHtml(m.attachments)
    + RP.quoteBlockHtml(m.reply_to, { escHtml, t, ...replyNames() })
    + timeline
    + (m.role === 'assistant' && !String(m.content || '').trim() && m.ask ? '' : '<div class="chat-bubble">' + body + '</div>')
    + (m.role === 'assistant' && art ? art.cardsHtml(messageRefs(m)) : '')
    + (m.role === 'assistant' ? sourcesHtml(m) : '')
    + (m.role === 'assistant' ? pf.citationsHtml(m, S.current?.conv) : '')
    + (m.role === 'assistant' && m.ask ? askCardHtml(m) : '')
    + (m.role === 'assistant' && m.mail_card ? mailCardSlotHtml(m) : '')
    + (m.role === 'assistant' && m.timers?.length ? timerCardsHtml(m, readOnly) : '')
    + footHtml
    + '<div class="chat-msg-foot">'
    + branchHtml(m) + toolsHtml + (m.role === 'assistant' ? costHtml(m, isLastAssistant) : '')
    + '<span class="chat-msg-actions">' + actions.join('') + '</span></div></article>';
  // OpenUI: a message with a card drawn inside it keeps its DOM (and the card's
  // running frame) across re-renders while its markup does not change
  return html.includes('data-art-inline=') || html.includes('data-mail-card=')
    ? html.replace('<article ', '<article data-keep="' + htmlSig(html) + '" ') : html;
}

/** «≈ 0,012 $» under a paid answer; the conversation total under the last one. */
function costHtml(m, isLast) {
  const p = paidCost(m.timings) || S.paidCosts[m.id] || null;
  if (!p) return '';
  const tot = isLast ? S.paidTotals[S.current?.conv?.id || ''] : null;
  const title = [p.model, p.input || p.output ? t('tab.chat.models.tokens', { input: p.input, output: p.output }) : '']
    .filter(Boolean).join(' · ');
  return `<span class="chat-cost" title="${escHtml(title)}">${escHtml('≈ ' + fmtMoney(p.amount, p.currency, lang))}`
    + (tot ? ` · ${escHtml(t('tab.chat.models.total', { amount: fmtMoney(tot.amount, tot.currency, lang) }))}` : '')
    + '</span>';
}

/** The model selector of the composer: «Automatico» + the registry's chat models. */
/**
 * SPEC §123: the one reasoning selector — «No ragionamento» / «Ragiona · Alto» …,
 * the options of whoever answers (server metadata); hidden for a model without reasoning.
 */
function reasonPickHtml(ro) {
  const caps = reasonCaps();
  if (!caps || !caps.options.length) return '';
  const cur = reasonOption();
  const text = o => {
    const x = RS.optionText(o);
    const k = x.level ? RS.levelKey(x.level) : '';
    return t(x.key, x.level ? { level: k ? t(k) : x.level.charAt(0).toUpperCase() + x.level.slice(1) } : undefined);
  };
  const sel = pickOption(S.models || [], S.modelChoice);
  const hint = RS.costHintKey(cur, !!(sel && sel.paid));
  const title = t('tab.chat.reason_hint') + (hint ? ` ${t(hint)}` : '');
  // the same listbox menu as the model picker (js/chat/model-menu.js), no native <select>
  return menuHtml({
    attr: 'reason', current: cur, disabled: !!ro, label: t('tab.chat.reason_select.label'), title, t, escHtml,
    btnClass: cur !== RS.OFF ? 'chat-reason-pick--on' : '',
    options: caps.options.map(o => ({ key: o, label: text(o), location: null, available: true })),
  });
}

/**
 * SPEC §193.2: «Secondo parere» — ask ANOTHER model, an API model of the person's, about this conversation,
 * without changing the conversation's own model. One call; the answer joins the chat labelled with the model.
 * Offered only with an open conversation and an API model to pick.
 */
function secondOpinionHtml(ro) {
  const apis = (S.models || []).filter(o => !o.auto && o.paid && o.available);
  const c = S.current && S.current.conv;
  if (!apis.length || !c || c.read_only || !S.current.messages?.length) return '';
  const busy = (S.turn && !S.turn.done) || S.secondBusy;
  return menuHtml({
    attr: 'second', current: '', placeholder: t('tab.chat.second.label'), disabled: !!ro || !!busy,
    label: t('tab.chat.second.label'), title: t('tab.chat.second.hint'), t, escHtml,
    options: apis.map(o => ({ key: o.key, label: o.label, location: o.location, available: true })),
  });
}

async function askSecondOpinion(model) {
  const o = pickOption(S.models || [], model);
  const id = S.current?.conv?.id;
  if (!o || !o.paid || !id || S.secondBusy) return;
  const c = costPerMtok(o.cost, lang);
  const msg = [t('tab.chat.second.confirm', { model: o.label }), o.costNote || t('tab.chat.models.confirm_note'),
    c ? t('tab.chat.models.cost_mtok', c) : ''].filter(Boolean).join('\n\n');
  if (!window.confirm(msg)) return;
  S.secondBusy = true; renderComposer();
  toast(t('tab.chat.second.asking', { model: o.label }));
  try {
    await assist(`/v1/history/conversations/${encodeURIComponent(id)}/second-opinion`, { body: { model } });
    if (S.current?.conv?.id === id) await openConversation(id, { quiet: true });   // reloads the spend too
  } catch (e) {
    toast(errorText(e));
  } finally {
    S.secondBusy = false;
    if (alive()) renderComposer();
  }
}

function modelPickHtml(ro) {
  const opts = S.models || [];
  // Built out even with a single («Automatico») entry on purpose: more are
  // coming (paid API models, later a local on-device one on a Mac app), and
  // the picker should already exist rather than appear the day a second
  // option does. Hidden only before the registry has loaded at all (null).
  if (!opts.length) return '';
  // one compact line per model: name + its location tag (SERVER/LOCAL/API); price and
  // the reason a model is unavailable live in the paid confirm dialog / disabled state
  // SPEC §197: the model's own name and a coloured tag of where it runs (API / locale), not a yellow «paid» select
  const cur = pickOption(opts, S.modelChoice);
  return menuHtml({
    attr: 'chat', current: cur ? cur.key : '', disabled: !!ro,
    label: t('tab.chat.models.label'), t, escHtml,
    options: opts.map(o => ({ key: o.key, available: o.available,
      label: o.auto ? (o.label || t('tab.chat.models.auto')) : o.label,
      location: o.auto ? 'server' : o.location, price: priceLine(o, lang, t) })),
  });
}

// ── step timeline (SPEC §23) ───────────────────────────────────────────────
function toolLabel(name) {
  return t(`tab.chat.steps.tool.${name}`, undefined, prettyTool(name));
}

function stepCallHtml(c) {
  const bits = [];
  if (c.args) bits.push(`<code>${escHtml(c.args)}</code>`);
  const st = c.status === 'running' ? t('tab.chat.steps.running')
    : c.status === 'error' ? t('tab.chat.steps.failed') : t('tab.chat.steps.ok');
  bits.push(escHtml(st));
  if (typeof c.results === 'number') bits.push(escHtml(t('tab.chat.steps.results', { count: c.results })));
  const d = fmtMs(c.ms);
  if (d) bits.push(escHtml(d));
  if (c.error) bits.push(escHtml(c.error));
  // SPEC §117: a consulted agent's own tool calls, nested under the consult
  const sub = Array.isArray(c.sub) && c.sub.length
    ? `<ul class="chat-step-calls chat-step-calls--sub">${c.sub.map(x => stepCallHtml({ ...x,
      args: [toolLabel(x.name), x.args].filter(Boolean).join(' ') })).join('')}</ul>` : '';
  return `<li class="chat-step-call${c.status === 'error' ? ' chat-step-call--error' : ''}">${bits.join(' · ')}${sub}</li>`;
}

/**
 * Condensed timeline above an answer: collapsed rows, one tap opens them.
 * `scope` keeps the open rows of THIS message open across re-renders.
 */
function stepsHtml(steps, scope, { fold = false, totalMs = null, live = false } = {}) {
  // SPEC §37.3: the person may hide the reasoning entirely
  const shown = S.showThinking ? steps
    : (Array.isArray(steps) ? steps : []).filter(s => s?.kind !== 'reasoning');
  const rows = groupSteps(shown);
  if (!rows.length) return '';
  const row = (key, cls, label, body) => {
    const k = `${scope}:${key}`;
    const open = S.openSteps.has(k) ? ' open' : '';
    return `<details class="chat-step ${cls}" data-step-key="${escHtml(k)}"${open}>
      <summary aria-label="${escHtml(label)}"><span class="chat-step-label">${escHtml(label)}</span><span class="chat-step-chev" aria-hidden="true">›</span></summary>
      <div class="chat-step-body">${body}</div></details>`;
  };
  const one = r => {
    if (r.type === 'text') return '<div class="chat-step-text chat-md">' + renderMarkdown(r.text, mdLabels()) + '</div>';
    if (r.type === 'loop') {
      return `<div class="chat-step chat-step--loop" role="status"><span aria-hidden="true">${icon('warning', { size: 15 })}</span> ${escHtml(
        t('tab.chat.steps.loop', { tool: toolLabel(r.tool), n: r.count }))}</div>`;
    }
    if (r.type === 'task') {
      // one task of an ERI Code plan (§25.16): ✓ / ✗ / running, "1.2 · text"
      const mark = r.status === 'running' ? '' : r.status === 'error' ? '✗' : '✓';
      const label = [[r.task, r.text].filter(Boolean).join(' · '), fmtMs(r.ms), r.error].filter(Boolean).join(' — ');
      const cls = 'chat-step chat-step--task chat-step--task-' + r.status + (r.status === 'running' ? ' chat-step--running' : '');
      return `<div class="${escHtml(cls)}"${r.status === 'running' ? ' role="status"' : ''}>`
        + (mark ? `<span class="chat-step-mark" aria-hidden="true">${escHtml(mark)}</span> ` : '')
        + `<span class="chat-step-label">${escHtml(label)}</span></div>`;
    }
    if (r.type === 'compaction') {
      // the engine condensed its context (ERI Code; ERI Chat's condensation too): a divider
      const l = compactionLine(r);
      const cls = 'chat-step chat-step--compaction' + (r.status === 'running' ? ' chat-step--running' : '')
        + (r.status === 'error' ? ' chat-step--error' : '');
      return `<div class="${escHtml(cls)}" role="separator" aria-label="${escHtml(t(l.key, l.params))}">`
        + `<span class="chat-step-label">${escHtml(t(l.key, l.params))}</span></div>`;
    }
    if (r.type === 'perm') {
      const modeMap = { ask: 'classic', auto: 'semi_auto', plan: 'plan', bypass: 'full_auto' };
      const codeMode = modeMap[r.mode] || r.mode;
      const mode = ['ask', 'auto', 'plan', 'bypass'].includes(r.mode) ? t(`tab.chat.code.mode.${codeMode}`) : r.mode;
      return `<div class="chat-step chat-step--perm" role="note">${escHtml(t('tab.chat.steps.mode', { mode }))}</div>`;
    }
    if (r.type === 'net') {
      // SPEC §138: «Internet consentito per questa sessione» / revoked
      return `<div class="chat-step chat-step--perm" role="note">${escHtml(t(r.state === 'on' ? 'tab.chat.steps.net_on' : 'tab.chat.steps.net_off'))}</div>`;
    }
    if (r.type === 'model') {
      // SPEC §125: «Modello: Qwen 3.8 27B · Ragiona · Alto», same family as the mode note
      const model = [r.text, r.mode ? reasoningText(r.mode, t) : ''].filter(Boolean).join(' · ');
      return `<div class="chat-step chat-step--perm chat-step--model" role="note">${escHtml(t('tab.chat.code.model_note', { model }))}</div>`;
    }
    if (r.type === 'codetask') {
      // SPEC §144: an ERI Code session started from the chat — state, task, «Apri sessione», the PR
      const head = t(`tab.chat.code_task.${r.state}`, { project: r.project });
      const mode = r.mode ? t(`tab.chat.code_task.mode.${r.mode}`) : '';
      return `<div class="chat-step chat-step--shared chat-step--codetask chat-step--codetask-${escHtml(r.state)}" role="group" aria-label="${escHtml(head)}">`
        + `<span class="chat-step-mark" aria-hidden="true">${icon('code', { size: 17 })}</span>`
        + `<span class="chat-step-shared-text"><span class="chat-step-label">${escHtml(head)}</span>`
        + (r.task || mode ? `<small>${escHtml([r.task, mode].filter(Boolean).join(' · '))}</small>` : '') + '</span>'
        + (r.url ? `<a class="btn btn-sm chat-step-shared-dl" href="${escHtml(r.url)}" target="_blank" rel="noopener noreferrer">`
          + `${escHtml(t('tab.chat.code_task.open_pr'))}</a>` : '')
        + (r.session ? `<button type="button" class="btn btn-sm chat-step-shared-dl" data-code-open="${escHtml(r.session)}"`
          + ` data-code-space="${escHtml(r.space)}">${escHtml(t('tab.chat.code_task.open'))}</button>` : '')
        + '</div>';
    }
    if (r.type === 'shared') {
      // SPEC §137: a file ERI Code's agent handed over — «File condiviso: name · size» + Scarica
      const what = [r.name, fmtBytes(r.size)].filter(Boolean).join(' · ');
      const url = sharedFileUrl(BASE, r, viewSpaceId());
      return `<div class="chat-step chat-step--shared" role="group" aria-label="${escHtml(t('tab.chat.code.shared.label', { what }))}">`
        + `<span class="chat-step-mark" aria-hidden="true">${icon('attach_file', { size: 17 })}</span>`
        + `<span class="chat-step-shared-text"><span class="chat-step-label">${escHtml(t('tab.chat.code.shared.label', { what }))}</span>`
        + (r.note ? `<small>${escHtml(r.note)}</small>` : '') + '</span>'
        + (url ? `<a class="btn btn-sm chat-step-shared-dl" href="${escHtml(url)}" download="${escHtml(r.name)}" rel="noopener">`
          + `${icon('download', { size: 16 })}${escHtml(t('tab.chat.code.shared.download'))}</a>` : '')
        + '</div>';
    }
    if (r.type === 'auto' && r.readonly) {
      return `<div class="chat-step chat-step--auto"><span class="chat-step-mark" aria-hidden="true">✓</span> ${escHtml(
        t('tab.chat.steps.auto_readonly', { what: r.args }))}</div>`;
    }
    if (r.type === 'auto') {
      const what = [r.reason, r.args].filter(Boolean).join(' · ');
      return `<div class="chat-step chat-step--auto"><span class="chat-step-mark" aria-hidden="true">${icon('bolt', { size: 15 })}</span> ${escHtml(
        t('tab.chat.steps.auto_approved', { what }))}</div>`;
    }
    if (r.type === 'reasoning') return thinkHtml(r, scope);
    const name = toolLabel(r.name);
    // SPEC §117: «Chiedo a Finance…» / «Ha chiesto a Finance»
    const agentsAsked = r.name === 'consult_agent'
      ? [...new Set(r.calls.map(c => String(c.agent || '')).filter(Boolean))].join(', ') : '';
    const label = agentsAsked ? t(r.running ? 'tab.chat.steps.consulting' : 'tab.chat.steps.consulted', { agent: agentsAsked })
      : r.count > 1 ? t('tab.chat.steps.used_n', { tool: name, n: r.count })
        : t('tab.chat.steps.used', { tool: name });
    const cls = 'chat-step--tool' + (r.error ? ' chat-step--error' : '') + (r.running ? ' chat-step--running' : '');
    return row(r.key, cls, label, `<ul class="chat-step-calls">${r.calls.map(stepCallHtml).join('')}</ul>`);
  };
  const box = inner => `<div class="chat-steps" role="group" aria-label="${escHtml(t('tab.chat.steps.label'))}">${inner}</div>`;
  if (!fold) return box(rows.map(one).join(''));
  return box(timelineHtml(shown, scope, { totalMs, live, one }));
}

/**
 * SPEC §312.5 — the turn, in the order a person reads it: ONE «Thinking» expander (collapsed), ONE
 * compact «N steps» row (live: the current step and the time), the tools' progress lists, then the
 * interim text as normal message text, in order. The final answer is the bubble the caller draws below.
 */
function timelineHtml(steps, scope, { totalMs, live, one }) {
  const m = timelineModel(steps, { totalMs });
  const out = [];
  if (m.thinking) out.push(thinkingToggleHtml(m.thinking, scope));
  if (m.work && m.work.count) {
    const n = Math.max(1, m.work.count);
    let head = t(live ? 'tab.chat.now.steps_so_far' : 'tab.chat.now.steps', { count: n, n });
    if (live && m.work.current?.tool) head += ' · ' + toolLabel(m.work.current.tool);
    if (!live) head = [head, fmtTurn(m.work.ms)].filter(Boolean).join(' · ');
    const k = `${scope}:fold`;
    out.push(`<details class="chat-steps-fold${m.work.running ? ' chat-steps-fold--running' : ''}" data-step-key="${escHtml(k)}"${S.openSteps.has(k) ? ' open' : ''}>`
      + `<summary aria-label="${escHtml(head)}"><span class="chat-step-label">${escHtml(head)}</span>`
      + '<span class="chat-step-chev" aria-hidden="true">›</span></summary>'
      + `<div class="chat-steps-fold-body">${m.work.rows.map(one).join('')}</div></details>`);
  }
  for (const p of m.progress) out.push(progressCardHtml(p, scope));
  for (const x of m.texts) {
    out.push('<div class="chat-interim chat-md">' + linkCitations(renderMarkdown(x.text, mdLabels()), null, true) + '</div>');
  }
  for (const c of m.cards) out.push(one(c));
  return out.join('');
}

/** All the reasoning of the turn behind ONE toggle, collapsed by default (never logged). */
function thinkingToggleHtml(th, scope) {
  const k = `${scope}:thinking`;
  const label = th.running ? t('tab.chat.think.running') : t('tab.chat.think.done', { n: thoughtSeconds(th.ms) });
  const body = th.rows.filter(r => r.text).map(r => `<div class="chat-think-text">${escHtml(r.text)}</div>`).join('');
  const head = '<span class="chat-think-icon" aria-hidden="true">' + icon('lightbulb', { size: 15 }) + '</span><span class="chat-step-label">'
    + escHtml(label) + '</span>';
  if (!body) return `<div class="chat-step chat-think${th.running ? ' chat-think--running' : ''}"${th.running ? ' role="status"' : ''}>${head}</div>`;
  return `<details class="chat-step chat-think${th.running ? ' chat-think--running' : ''}" data-step-key="${escHtml(k)}"${S.openSteps.has(k) ? ' open' : ''}>`
    + `<summary aria-label="${escHtml(label)}">${head}<span class="chat-step-chev" aria-hidden="true">›</span></summary>`
    + `<div class="chat-step-body">${body}</div></details>`;
}

/** A tool's live progress list (SPEC §312.5b), with the person's animation preference. */
function progressCardHtml(p, scope) {
  const list = pl.cleanList(p.display);
  if (!list) return '';
  const key = `${scope}:${p.key}`;
  const reduced = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
  const html = progressListHtml(list, {
    key, expanded: S.plOpen.has(key), prev: S.plPrev.get(key), mode: pl.motion(S.animations, reduced),
    techOpen: S.openSteps.has(`${key}:tech`), raw: JSON.stringify(p.display, null, 2),
  }, { t, escHtml });
  S.plPrev.set(key, pl.snapshot(list.items));
  return html;
}

/**
 * The «Ragionamento» block (SPEC §37.2): collapsed by default; while the model
 * thinks, the latest line shows under the label and the open block streams.
 */
function thinkHtml(r, scope) {
  const k = `${scope}:${r.key}`;
  const isOpen = S.openSteps.has(k);
  const label = r.running ? t('tab.chat.think.running') : t('tab.chat.think.done', { n: thoughtSeconds(r.ms) });
  const head = '<span class="chat-think-icon" aria-hidden="true">' + icon('lightbulb', { size: 15 }) + '</span><span class="chat-step-label">'
    + escHtml(label) + '</span>';
  if (!r.text) {
    return '<div class="chat-step chat-think' + (r.running ? ' chat-think--running' : '') + '"'
      + (r.running ? ' role="status"' : '') + '>' + head + '</div>';
  }
  const preview = r.running && !isOpen ? lastLine(r.text) : '';
  return '<details class="chat-step chat-think' + (r.running ? ' chat-think--running' : '') + '" data-step-key="'
    + escHtml(k) + '"' + (isOpen ? ' open' : '') + '><summary aria-label="' + escHtml(label) + '">' + head
    + '<span class="chat-step-chev" aria-hidden="true">›</span></summary>'
    + '<div class="chat-step-body"><div class="chat-think-text">' + escHtml(r.text) + '</div></div></details>'
    + (preview ? '<div class="chat-think-preview" aria-hidden="true">' + escHtml(preview) + '</div>' : '');
}

/** «Fonti» under an answer (SPEC §37.1): number, domain badge, domain, title. */
function sourcesHtml(m) {
  const list = sourceList(m.sources);
  if (!list.length) return '';
  const label = t('tab.chat.sources.label');
  return '<div class="chat-sources" aria-label="' + escHtml(label) + '"><span class="chat-muted chat-muted--s">'
    + escHtml(label) + '</span>'
    + list.map(s => '<button type="button" class="chat-src" data-src="' + escHtml(String(s.n)) + '" title="'
      + escHtml(s.title + (s.url ? ' — ' + s.url : '')) + '">'
      + '<span class="chat-src-n">' + escHtml(String(s.n)) + '</span>'
      + '<span class="chat-src-badge chat-src-badge--' + escHtml(s.kind) + '" aria-hidden="true">' + escHtml(s.badge) + '</span>'
      + '<span class="chat-src-domain">' + escHtml(s.domain) + '</span>'
      + '<span class="chat-src-title">' + escHtml(s.title) + '</span>'
      // SPEC §156: «p. 12» when the cited passage has a PDF page
      + (s.page ? '<span class="chat-src-page">' + escHtml(t('tab.chat.sources.page_short', { n: s.page })) + '</span>' : '')
      + '</button>').join('')
    + '</div>';
}

/** A tapped [n] or «Fonti» chip: the page in a new tab, a Brain document in a dialog. */
async function openSource(messageId, n) {
  const m = (S.current?.messages || []).find(x => x.id === messageId);
  const s = sourceList(m?.sources).find(x => x.n === n);
  if (!s) return;
  if (s.kind === 'web') { window.open(s.url, '_blank', 'noopener,noreferrer'); return; }
  const bk = modal('<h2 id="chat-src-h">' + escHtml(s.title) + '</h2>'
    + '<div class="chat-src-doc" aria-busy="true">…</div>'
    + '<div class="chat-form-actions">'
    + (s.link ? '<a class="btn" href="' + escHtml(s.link) + '" target="_blank" rel="noopener noreferrer">'
      + escHtml(t('tab.chat.sources.open_original')) + '</a>' : '')
    + '<span class="chat-grow"></span><button type="button" class="btn" data-close>'
    + escHtml(t('common.close')) + '</button></div>');
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'chat-src-h');
  bk.querySelector('[data-close]').onclick = () => bk.remove();
  const box = bk.querySelector('.chat-src-doc');
  try {
    const q = new URLSearchParams({ doc_id: s.docId });
    if (s.userId) q.set('user_id', s.userId);
    const d = await assist('/v1/app/document?' + q.toString());
    const chunks = Array.isArray(d?.chunks) ? d.chunks : [];
    if (!chunks.some(c => String(c?.text || '').trim())) box.textContent = t('tab.chat.sources.empty');
    else {
      // SPEC §153.3: open at the passage the answer used (its chunk, the quote marked)
      const doc = sourceDocHtml(chunks, s);
      box.innerHTML = doc.html;
      if (doc.hit >= 0 || doc.page) {
        const where = document.createElement('p');
        where.className = 'chat-muted chat-muted--s chat-src-where';
        where.textContent = [doc.hit >= 0 ? t(s.quote ? 'tab.chat.sources.at_quote' : 'tab.chat.sources.at_passage') : '',
          doc.page ? t('tab.chat.sources.page', { n: doc.page }) : ''].filter(Boolean).join(' · ');
        box.before(where);
      }
      // SPEC §156: the original PDF in the browser's viewer, at the page
      const pdf = pdfPageUrl(BASE, d?.file_url, doc.page, s.quote);
      if (pdf) {
        const a = document.createElement('a');
        a.className = 'btn';
        a.href = pdf; a.target = '_blank'; a.rel = 'noopener noreferrer';
        a.textContent = doc.page ? t('tab.chat.sources.open_pdf_page', { n: doc.page }) : t('tab.chat.sources.open_pdf');
        bk.querySelector('.chat-form-actions')?.prepend(a);
      }
      const hit = box.querySelector('mark') || box.querySelector('.chat-src-chunk--hit');
      if (hit) requestAnimationFrame(() => hit.scrollIntoView({ block: 'center' }));
    }
  } catch (e) {
    box.textContent = errorText(e);
  }
  box.removeAttribute('aria-busy');
}

function streamHtml() {
  const tr = S.turn;
  if (!tr) return '';
  const content = tr.text
    ? '<div class="chat-md">' + linkCitations(renderMarkdown(tr.text, mdLabels()), null, true) + '</div>'
    : `<div class="chat-typing"><span></span><span></span><span></span></div>`;
  return `
    <article class="chat-msg chat-msg--assistant chat-msg--live" data-live="1">
      <div class="chat-msg-who"><span class="chat-msg-av" aria-hidden="true">${orb(24, { nohalo: true, core: 0.62, mode: 'speaking' })}</span>${escHtml(speakerName())}</div>`
    + stepsHtml(tr.steps, 'live', { fold: true, live: true }) + nowLineHtml(tr) + `
      <div class="chat-bubble">` + content + `</div>`
    // OpenUI: a card being written is a skeleton; once stored it is drawn here
    + (art ? art.cardsHtml(tr.artifacts, { pending: cardPending(tr.steps, tr.artifacts) }) : '') + `
      <div class="chat-status" aria-live="polite">${escHtml(tr.status || '')}</div>
    </article>`;
}

/**
 * SPEC §153.2: what ERI is doing right now, under the folded steps — the
 * step in words («Cerco nei documenti… · offerta luce»), the time since the
 * turn started (ticking: proof it is alive) and how many steps so far.
 */
function nowLineHtml(tr) {
  if (!tr || tr.done) return '';
  const v = nowLine(tr.steps, { status: tr.status, statusFresh: tr.statusFresh, writing: !!tr.text });
  if (v.kind === 'write') return '';           // the text itself streams below
  let label, detail = '';
  if (v.kind === 'status') label = v.text;
  else if (v.kind === 'tool') {
    label = v.tool === 'consult_agent' ? t('tab.chat.now.tool.consult_agent')
      : t(`tab.chat.now.tool.${v.tool}`, undefined, t('tab.chat.now.tool_generic', { tool: toolLabel(v.tool) }));
    detail = v.detail || '';
  } else if (v.kind === 'think') { label = t('tab.chat.now.think'); detail = v.detail || ''; }
  else label = t('tab.chat.now.wait');
  return '<div class="chat-now" role="status" aria-live="polite">'
    + '<span class="chat-now-dot" aria-hidden="true"></span>'
    + `<span class="chat-now-label">${escHtml(label)}</span>`
    + (detail ? `<span class="chat-now-detail">${escHtml(detail)}</span>` : '')
    + `<span class="chat-now-time" data-now-since="${escHtml(String(tr.startedAt))}">${escHtml(fmtElapsed(tr.elapsed()))}</span>`
    + '</div>';
}

/** `0:07`, `2:10`, `1:02:05`: the elapsed time of a running turn. */
function fmtElapsed(ms) {
  const s = Math.max(0, Math.floor((Number(ms) || 0) / 1000));
  const h = Math.floor(s / 3600), mm = Math.floor((s % 3600) / 60), ss = s % 60;
  return (h ? `${h}:${String(mm).padStart(2, '0')}` : String(mm)) + ':' + String(ss).padStart(2, '0');
}

let nowTicker = null;
/** Ticks the elapsed time of the live line once a second (text only, no re-render). */
function syncNowTicker() {
  const running = !!(S.turn && !S.turn.done);
  if (running && !nowTicker) {
    nowTicker = setInterval(() => {
      if (!alive() || !S.turn || S.turn.done) { clearInterval(nowTicker); nowTicker = null; return; }
      for (const el of root.querySelectorAll('.chat-now-time[data-now-since]'))
        el.textContent = fmtElapsed(Date.now() - Number(el.dataset.nowSince));
    }, 1000);
  } else if (!running && nowTicker) { clearInterval(nowTicker); nowTicker = null; }
}

function emptyConversationHtml() {
  const p = S.projectId ? projectById(S.projectId) : null;
  const ag = currentAgent();
  const sub = ag ? (ag.description || t('tab.chat.agents.hello_sub'))
    : (p ? t('tab.chat.hello_project', { name: p.name }) : t('tab.chat.hello_sub'));
  const mark = ag ? agentAvatar(ag, 'chat-agent-av--l')
    // ERI's mark: the living orb (js/orb.js), as the dock and the apps
    : '<div class="chat-hello-mark" aria-hidden="true">' + orb(220, { interactive: true, rings: true, core: 0.4, live: true }) + '</div>';
  return `
    <div class="chat-hello">` + mark + `
      <h2>${escHtml(t('tab.chat.hello', { name: speakerName() }))}</h2>
      <p>${escHtml(sub)}</p>` + startersHtml(ag)
    + (p && !S.current ? pf.filesSectionHtml(p) : '') + `
    </div>`;
}

// ── agents (SPEC §17) ────────────────────────────────────────────────────────
function agentAvatar(a, cls = '') {
  const color = cssColor(a?.color);
  return `<span class="chat-agent-av ${escHtml(cls)}"${color ? ` style="background:${escHtml(color)}"` : ''}
    aria-hidden="true">${escHtml(agentGlyph(a))}</span>`;
}

function agentBadge(a) {
  return '<span class="chat-agent-badge">' + agentAvatar(a, 'chat-agent-av--s')
    + `<span>${escHtml(a.name)}</span></span>`;
}

function startersHtml(a) {
  const list = (a?.starters || []).slice(0, 8);
  if (!list.length) return '';
  return `<div class="chat-starters" role="group" aria-label="${escHtml(t('tab.chat.agents.starters'))}">`
    + list.map((x, i) => `<button type="button" class="chat-starter" data-starter="${escHtml(String(i))}">${escHtml(x)}</button>`).join('')
    + '</div>';
}

// ── agent gallery (SPEC §17.6) ──────────────────────────────────────────────
/** The «Agenti» page: search, «Recenti», «Tutti» (the assistant first, then
 * the agents, then «+ Nuovo agente»), «Nascosti» collapsed. */
function renderGallery(el) {
  const search = el.querySelector('.chat-gal-search');
  const focused = !!search && document.activeElement === search;
  el.innerHTML = pageHead(t('tab.chat.agents.title'), `<button type="button" class="btn btn--primary chat-page-btn" data-gal-new>`
      + UI.plus + `<span>${escHtml(t('tab.chat.agents.new'))}</span></button>`)
    + `<div class="chat-gal-tools">
        <input type="search" class="chat-gal-search" value="${escHtml(S.galQuery)}"
          placeholder="${escHtml(t('tab.chat.gallery.search'))}" aria-label="${escHtml(t('tab.chat.gallery.search'))}">
        <label class="chat-check chat-gal-resume"><input type="checkbox" data-gal-resume${S.galResume ? ' checked' : ''}>
          ${escHtml(t('tab.chat.gallery.resume'))}</label>
      </div>
      <div class="chat-gal-body"></div>`;
  renderGalleryBody(el.querySelector('.chat-gal-body'));
  if (focused) el.querySelector('.chat-gal-search')?.focus();
}

function renderGalleryBody(body) {
  if (!body) return;
  const sec = gallerySections(S.agents, { query: S.galQuery, userId: S.me?.user_id, assistantName: assistantName() });
  const current = currentAgent()?.id || ERI_CARD;
  const grid = (cards, label) => `<div class="chat-gal-grid" role="list" aria-label="${escHtml(label)}">` + cards.join('') + '</div>';
  const searching = !!S.galQuery.trim();
  const allCards = (sec.eri ? [eriCardHtml(current === ERI_CARD)] : [])
    .concat(sec.all.map(a => agentCardHtml(a, current === a.id, 'a')))
    .concat(searching ? [] : [`<div class="chat-gal-cell" role="listitem"><button type="button" class="chat-gal-card chat-gal-card--new" data-gal-new>
        <span class="chat-gal-av chat-gal-av--new" aria-hidden="true">＋</span>
        <span class="chat-gal-name">${escHtml(t('tab.chat.agents.new'))}</span>
        <span class="chat-gal-desc">${escHtml(t('tab.chat.gallery.new_sub'))}</span></button></div>`]);
  let html = '';
  if (sec.recent.length) {
    html += `<section class="chat-gal-sec"><h3>${escHtml(t('tab.chat.gallery.recent'))}</h3>`
      + grid(sec.recent.map(a => agentCardHtml(a, current === a.id, 'r')), t('tab.chat.gallery.recent')) + '</section>';
  }
  const allTitle = t(searching ? 'tab.chat.group.results' : 'tab.chat.gallery.all');
  html += `<section class="chat-gal-sec"><h3>${escHtml(allTitle)}</h3>`
    + (allCards.length ? grid(allCards, allTitle)
      : `<div class="chat-muted">${escHtml(t('tab.chat.no_results'))}</div>`) + '</section>';
  if (sec.hidden.length) {
    const hidTitle = t('tab.chat.gallery.hidden', { n: String(sec.hidden.length) });
    html += `<details class="chat-gal-sec chat-gal-hidden"${searching ? ' open' : ''}><summary>${escHtml(hidTitle)}</summary>`
      + grid(sec.hidden.map(a => agentCardHtml(a, current === a.id, 'h')), hidTitle) + '</details>';
  }
  body.innerHTML = html;
}

function eriCardHtml(selected) {
  return `<div class="chat-gal-cell" role="listitem"><button type="button" class="chat-gal-card${selected ? ' is-current' : ''}"
      data-gal-pick="${ERI_CARD}"${selected ? ' aria-current="true"' : ''}>
    <span class="chat-gal-av chat-gal-av--eri" aria-hidden="true">${orb(32, { nohalo: true })}</span>
    <span class="chat-gal-name">${escHtml(assistantName())}</span>
    <span class="chat-gal-desc">${escHtml(t('tab.chat.model.eri_sub'))}</span></button></div>`;
}

const GAL_ACT = {
  edit: () => t('tab.chat.gallery.act_edit'), duplicate: () => t('tab.chat.gallery.act_duplicate'),
  hide: () => t('tab.chat.gallery.act_hide'), show: () => t('tab.chat.gallery.act_show'),
  delete: () => t('tab.chat.gallery.act_delete'),
};

/** A card; `sec` tells apart the same agent in «Recenti» and «Tutti» (one ⋯ menu open). */
function agentCardHtml(a, selected, sec) {
  const color = cssColor(a.color);
  const menuKey = sec + ':' + a.id;
  const open = S.galMenu === menuKey;
  const menu = open ? `<div class="chat-pop chat-gal-menu" role="menu" aria-label="${escHtml(a.name)}">`
    + cardActions(a).map(k => `<button type="button" role="menuitem"${k === 'delete' ? ' class="chat-gal-danger"' : ''}
        data-gal-do="${escHtml(k)}" data-id="${escHtml(a.id)}">${escHtml(GAL_ACT[k]())}</button>`).join('')
    + '</div>' : '';
  const more = t('tab.chat.gallery.more', { name: a.name });
  return `<div class="chat-gal-cell" role="listitem">
    <button type="button" class="chat-gal-card${selected ? ' is-current' : ''}${a.hidden ? ' is-hidden' : ''}"
      data-gal-pick="${escHtml(a.id)}"${selected ? ' aria-current="true"' : ''}${color ? ` style="--gal-color:${escHtml(color)}"` : ''}>
      <span class="chat-gal-av" aria-hidden="true">${escHtml(agentGlyph(a))}</span>
      <span class="chat-gal-name">${escHtml(a.name)}</span>
      <span class="chat-gal-desc">${escHtml(a.description || agentScopeLabel(a))}</span>
    </button>
    <div class="chat-gal-menu-wrap">
      <button type="button" class="chat-icon chat-gal-more" data-gal-menu="${escHtml(menuKey)}" aria-haspopup="menu"
        aria-expanded="${open}" aria-label="${escHtml(more)}" title="${escHtml(more)}">${icon('more_horiz', { size: 18 })}</button>` + menu + `
    </div></div>`;
}

/** A card tapped: a new chat with that agent (or its last chat, when the
 * person prefers it). */
function pickFromGallery(id) {
  S.galMenu = null;
  const a = id === ERI_CARD ? null : findAgent(S.agents, id);
  if (id !== ERI_CARD && !a) return;
  const target = pickTarget(a, S.galResume);
  if (target.open) { openConversation(target.open); return; }
  // a work space: the agent's chat goes in the project on screen (no picker)
  if (viewSpace()) newChat(S.projectId, { noProject: true }); else newChat(null);
  S.pendingAgent = target.agentId;
  renderMain(true);
  root.querySelector('.chat-input')?.focus();
  if (a) {
    S.agents = withPrefs(S.agents, a.id, { last_used_at: Date.now() / 1000 });
    assist(`/v1/agents/${encodeURIComponent(a.id)}/used`, { method: 'POST' }).catch(() => {});
  }
}

/** An entry of a card's ⋯ menu. */
async function galleryAction(kind, id) {
  S.galMenu = null;
  const a = findAgent(S.agents, id);
  if (!a) { renderPage(); return; }
  try {
    if (kind === 'edit') { openStudio(a); return; }
    if (kind === 'hide' || kind === 'show') {
      const saved = await assist(`/v1/agents/${encodeURIComponent(id)}/prefs`,
        { method: 'PUT', body: { hidden: kind === 'hide' } });
      S.agents = withPrefs(S.agents, id, { hidden: !!saved.hidden });
      toast(t(kind === 'hide' ? 'tab.chat.gallery.hidden_done' : 'tab.chat.gallery.shown_done', { name: a.name }));
    } else if (kind === 'duplicate') {
      const copy = await assist(`/v1/agents/${encodeURIComponent(id)}/duplicate`,
        { body: { name: t('tab.chat.gallery.copy_of', { name: a.name }).slice(0, 80) } });
      await loadAgents();
      openStudio(findAgent(S.agents, copy.id) || copy);
      return;
    } else if (kind === 'delete') {
      if (!confirm(t('tab.chat.agents.delete_confirm', { name: a.name }))) { renderPage(); return; }
      await assist(`/v1/agents/${encodeURIComponent(id)}`, { method: 'DELETE' });
      if (S.pendingAgent === id) S.pendingAgent = '';
      await loadAgents();
      renderHead();
    }
  } catch (e) { toast(errorText(e)); }
  if (alive() && S.view === 'agents') renderPage();
}

function agentScopeLabel(a) {
  if (a.source === 'openwebui') return t('tab.chat.agents.imported');
  if (a.visibility === 'everyone') return t('tab.chat.agents.public');
  if (a.shared) return t('tab.chat.shared_of', { owner: a.owner });
  return t('tab.chat.agents.private');
}

/** The Agent Studio's builder (SPEC §17.7) for an agent, or a new one (`null`). */
function openStudio(a) {
  showView('studio');
  studioUi.openBuilder(a);
}

// ── the email composer card (SPEC §263) ─────────────────────────────────────
/** The empty slot of a message's email card; js/chat/mail-card-ui.js fills it and keeps it alive. */
function mailCardSlotHtml(m) {
  const ref = cleanMailCard(m.mail_card);
  return ref ? `<div class="mail-card-slot" data-mail-card="${escHtml(ref.id)}" data-nonce="${escHtml(ref.nonce)}"></div>` : '';
}

// ── question cards (SPEC §22) ───────────────────────────────────────────────
/** The card of an assistant message: interactive when it can be answered now. */
function askCardHtml(m) {
  const ask = cleanAsk(m.ask);
  if (!ask) return '';
  const c = S.current;
  const live = answerable(c?.messages || [], { readOnly: !!c?.conv?.read_only, busy: !!(S.turn && !S.turn.done) });
  if (!live || live.id !== m.id) {
    const done = answeredBy(c?.messages || [], ask.id);
    return `<div class="chat-ask chat-ask--done"><div class="chat-ask-top">` + UI.check
      + `<span>${escHtml(t(done ? 'tab.chat.ask.answered' : 'tab.chat.ask.closed'))}</span></div>`
      + '<ul>' + ask.questions.map(q => `<li>${escHtml(q.question)}</li>`).join('') + '</ul></div>';
  }
  if (S.askHidden.has(ask.id)) {
    return `<div class="chat-ask chat-ask--folded"><span>${escHtml(t('tab.chat.ask.waiting', { n: ask.questions.length }))}</span>
      <button type="button" class="btn" data-act="ask-open">${escHtml(t('tab.chat.ask.answer'))}</button></div>`;
  }
  if (!S.askDraft || S.askDraft.ask.id !== ask.id) S.askDraft = new AskDraft(ask);
  const d = S.askDraft;
  const qi = d.page;
  const q = d.question;
  const type = q.multi ? 'checkbox' : 'radio';
  const opts = q.options.map((o, oi) => `
    <label class="chat-ask-opt${d.picked(qi, o.label) ? ' on' : ''}">
      <input type="${type}" name="ask-${escHtml(String(qi))}" data-ask-opt="${escHtml(String(oi))}"${d.picked(qi, o.label) ? ' checked' : ''}>
      <span class="chat-ask-opt-txt"><strong>${escHtml(o.label)}</strong>${o.description ? `<small>${escHtml(o.description)}</small>` : ''}</span>
    </label>`).join('');
  const other = q.allowOther ? `
    <label class="chat-ask-opt chat-ask-opt--other${d.otherOn[qi] ? ' on' : ''}">
      <input type="${type}" name="ask-${escHtml(String(qi))}" data-ask-other-on="1"${d.otherOn[qi] ? ' checked' : ''}>
      <span class="chat-ask-opt-txt"><strong>${escHtml(t('tab.chat.ask.other'))}</strong>
        <input type="text" class="chat-ask-other" maxlength="500" value="${escHtml(d.other[qi])}"
          placeholder="${escHtml(t('tab.chat.ask.other_hint'))}" aria-label="${escHtml(t('tab.chat.ask.other'))}"></span>
    </label>` : '';
  return `<form class="chat-ask" data-ask="${escHtml(ask.id)}" aria-label="${escHtml(t('tab.chat.ask.label'))}">
    <div class="chat-ask-top"><span class="chat-ask-title">${escHtml(q.title)}</span>
      ${d.total > 1 ? `<span class="chat-ask-pager">${escHtml(String(qi + 1))}/${escHtml(String(d.total))}</span>` : ''}</div>
    <p class="chat-ask-q">${escHtml(q.question)}</p>
    ${q.multi ? `<small class="chat-muted chat-muted--s">${escHtml(t('tab.chat.ask.multi'))}</small>` : ''}
    <div class="chat-ask-opts" role="group">` + opts + other + `</div>
    <div class="chat-form-actions">
      <button type="button" class="btn" data-act="ask-cancel">${escHtml(t('common.cancel'))}</button>
      ${d.isFirst ? '' : `<button type="button" class="btn" data-act="ask-prev">${escHtml(t('tab.chat.ask.back'))}</button>`}
      ${d.isLast ? `<button type="submit" class="btn btn--primary">${escHtml(t('tab.chat.ask.send'))}</button>`
        : `<button type="button" class="btn btn--primary" data-act="ask-next">${escHtml(t('tab.chat.ask.next'))}</button>`}
    </div></form>`;
}

/** Sends the card's answer as the next turn. */
// ── timer cards (SPEC §33) ──────────────────────────────────────────────────

let timerTicker = null;
let timerBook = null;
const TIMER_RUNG_KEY = 'sb-chat-timers-rung';

/** The message's timers, cleaned ONCE (the clock offset is taken on arrival). */
function msgTimers(m) {
  if (!m._timers) m._timers = (m.timers || []).map(x => tmr.cleanTimer(x)).filter(Boolean);
  return m._timers;
}

function allTimers() {
  return (S.current?.messages || []).flatMap(m => (m.role === 'assistant' && m.timers?.length ? msgTimers(m) : []));
}

function timerCardsHtml(m, readOnly) {
  return msgTimers(m).map(tm => timerCardHtml(tm, readOnly)).join('');
}

function timerCardHtml(tm, readOnly) {
  const now = Date.now();
  const st = tmr.liveState(tm, now);
  const left = tmr.remaining(tm, now);
  const pct = Math.round(tmr.progress(tm, now) * 1000) / 10;
  const btns = tmr.controls(tm, { readOnly, nowMs: now }).map(a => `<button type="button"
      class="btn${a === 'cancel' ? '' : ' btn--primary'}" data-act="timer-${escHtml(a)}">${escHtml(timerWord(a))}</button>`).join('');
  const hint = tm.phone
    ? (st === 'cancelled' ? t('tab.chat.timer.phone_cancelled') : st === 'done' ? '' : t('tab.chat.timer.phone_hint'))
    : '';
  return `<div class="chat-timer chat-timer--${escHtml(st)}" data-timer="${escHtml(tm.id)}" data-state="${escHtml(st)}"
      role="timer" aria-label="${escHtml(t('tab.chat.timer.label') + ': ' + tm.label)}">
    <div class="chat-timer-top"><span class="chat-timer-label">⏱ ${escHtml(tm.label)}</span>
      <span class="chat-timer-state">${escHtml(timerWord(st))}</span></div>
    <div class="chat-timer-left">${escHtml(st === 'done' ? t('tab.chat.timer.done') : tmr.clock(left))}</div>
    <div class="chat-timer-bar"><span style="width:${escHtml(String(pct))}%"></span></div>
    ${tm.note ? `<p class="chat-timer-note">${escHtml(tm.note)}</p>` : ''}
    ${hint ? `<small class="chat-muted chat-muted--s">${escHtml(hint)}</small>` : ''}`
    + (btns ? '<div class="chat-form-actions">' + btns + '</div>' : '') + '</div>';
}

/** The translated word for a timer state or button (literal keys: i18n-lint). */
function timerWord(k) {
  switch (k) {
    case 'running': return t('tab.chat.timer.running');
    case 'paused': return t('tab.chat.timer.paused');
    case 'cancelled': return t('tab.chat.timer.cancelled');
    case 'pause': return t('tab.chat.timer.pause');
    case 'resume': return t('tab.chat.timer.resume');
    case 'add': return t('tab.chat.timer.add');
    case 'cancel': return t('tab.chat.timer.cancel');
    default: return t('tab.chat.timer.done');
  }
}

/** Called after every render: keeps the countdown moving while a timer runs. */
function syncTimers() {
  const timers = allTimers();
  if (!timerBook) timerBook = new tmr.AlarmBook(tmr.parseRung(store.get(TIMER_RUNG_KEY, '[]')));
  timerBook.observe(timers);
  // ask once for the browser notification, when a timer the browser rings for appears
  if (timers.some(tm => !tm.phone && tmr.liveState(tm) === 'running')
      && typeof Notification !== 'undefined' && Notification.permission === 'default') {
    try { Notification.requestPermission(); } catch { /* old browsers */ }
  }
  if (timerTicker || !tmr.anyRunning(timers)) return;
  timerTicker = setInterval(tickTimers, 1000);
}

function tickTimers() {
  const timers = alive() ? allTimers() : [];
  for (const tm of timers) {
    const el = root.querySelector(`.chat-timer[data-timer="${CSS.escape(tm.id)}"]`);
    if (!el) continue;
    const st = tmr.liveState(tm);
    if (el.dataset.state !== st) { el.outerHTML = timerCardHtml(tm, !!S.current?.conv?.read_only); continue; }
    const left = el.querySelector('.chat-timer-left');
    if (left && st === 'running') left.textContent = tmr.clock(tmr.remaining(tm));
    const bar = el.querySelector('.chat-timer-bar > span');
    if (bar) bar.style.width = `${Math.round(tmr.progress(tm) * 1000) / 10}%`;
  }
  if (timerBook) {
    for (const tm of timerBook.observe(timers)) ringTimer(tm);
    store.set(TIMER_RUNG_KEY, tmr.serializeRung(timerBook.rung));
  }
  if (!tmr.anyRunning(timers)) { clearInterval(timerTicker); timerTicker = null; }
}

/** The end of a timer without a phone behind it: notification + three beeps. */
function ringTimer(tm) {
  const title = '⏰ ' + tm.label;
  const body = [t('tab.chat.timer.ended'), tm.note].filter(Boolean).join(' ');
  toast(title + ' — ' + body);
  try {
    if (typeof Notification !== 'undefined' && Notification.permission === 'granted') {
      new Notification(title, { body, tag: tm.id, requireInteraction: true });
    }
  } catch { /* notifications blocked */ }
  try {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return;
    const ctx = new Ctx();
    [0, 0.45, 0.9].forEach(at => {
      const o = ctx.createOscillator(); const g = ctx.createGain();
      o.type = 'sine'; o.frequency.value = 880;
      g.gain.setValueAtTime(0.0001, ctx.currentTime + at);
      g.gain.exponentialRampToValueAtTime(0.3, ctx.currentTime + at + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + at + 0.35);
      o.connect(g).connect(ctx.destination);
      o.start(ctx.currentTime + at); o.stop(ctx.currentTime + at + 0.4);
    });
    setTimeout(() => ctx.close().catch(() => {}), 2000);
  } catch { /* no audio */ }
}

async function timerAction(el, action) {
  const id = el?.closest('[data-timer]')?.dataset.timer;
  if (!id) return;
  try {
    const raw = await assist(`/v1/timers/${encodeURIComponent(id)}/${action}`,
      { method: 'POST', body: action === 'add' ? { seconds: 60 } : {} });
    const fresh = tmr.cleanTimer(raw);
    for (const m of S.current?.messages || []) {
      if (!m._timers) continue;
      m._timers = m._timers.map(x => (x.id === id && fresh ? fresh : x));
    }
    const card = root.querySelector(`.chat-timer[data-timer="${CSS.escape(id)}"]`);
    if (card && fresh) card.outerHTML = timerCardHtml(fresh, !!S.current?.conv?.read_only);
    syncTimers();
  } catch (e) { toast(errorText(e)); }
}

function sendAskAnswer() {
  const d = S.askDraft;
  if (!d || (S.turn && !S.turn.done)) return;
  const answer = d.answer();
  S.askDraft = null;
  send(answerText(answer), { askAnswer: answer });
}

// ── ERI Code in this view (SPEC §91) ────────────────────────────────────────
// ONE conversation view: a Code conversation opens here, from any entry point
// (Recenti, the Code page, a notification, a link), with Code's extras plugged
// in by js/chat/code-ui.js (headline, status line, permission chip, «Modifiche»).

/** What the Code session of the current conversation shows; null = a plain chat. */
function codeView() {
  return S.view === 'chat' && sessionOfConversation(S.current?.conv) ? codeUi.embedView() : null;
}

/** Follows (or stops following) the Code session of the conversation on screen. */
function syncCode() {
  if (!root) return;
  const sid = S.view === 'chat' && codeUi.access() !== 'forbidden' ? sessionOfConversation(S.current?.conv) : null;
  const head = root.querySelector('.chat-code-head');
  const live = root.querySelector('.chat-code-live');
  if (sid) {
    if (codeUi.attachedTo() !== sid) {
      root.querySelector('.chat-page').innerHTML = '';
      head.innerHTML = codeUi.embedHeadHtml(); live.innerHTML = codeUi.embedLiveHtml();
      head.hidden = false; live.hidden = false;
      codeUi.attach(root.querySelector('.chat-main'), sid, {
        onChange: () => { if (alive() && S.view === 'chat') renderMain(false); },
        onLeave: () => newChat(),
      });
    }
    return;
  }
  if (codeUi.attachedTo()) codeUi.detach();
  if (head) { head.innerHTML = ''; head.hidden = true; }
  if (live) { live.innerHTML = ''; live.hidden = true; }
}

/** «ERI Code» where a chat has its agent picker: it leads to the Code page. */
function codeMarkHtml() {
  return `<div class="chat-model-wrap"><button type="button" class="chat-model" data-act="code-page" title="${escHtml(t('tab.chat.nav.code'))}">`
    + '<span class="chat-model-mark" aria-hidden="true">' + UI.code + `</span><span class="chat-code-mark">${escHtml(t('tab.chat.code.chat.name'))}</span></button></div>`;
}

function renderCodeMain(v, scrollToEnd) {
  renderHead();
  const log = root.querySelector('.chat-log');
  const c = S.current;
  const near = scrollToEnd || log.scrollHeight - log.scrollTop - log.clientHeight < 80;
  const top = log.scrollTop;
  if (!v.gone && v.tab && v.tab !== 'activity') {
    log.innerHTML = codeUi.embedPanelHtml(v.tab);
  } else {
    // the session's turns once loaded; until then (or if it is gone) the conversation's archive
    const msgs = v.messages || c?.messages || [];
    const lastA = [...msgs].reverse().find(m => m.role === 'assistant');
    log.innerHTML = codeUi.embedLeadHtml() + msgs.map(m => messageHtml(m, {
      isLastAssistant: lastA && m.id === lastA.id, busy: !!v.active, readOnly: true, category: 'code',
      footHtml: v.messages ? codeUi.embedFootHtml(m) : '',
    })).join('') + codeUi.embedTailHtml();
  }
  renderComposer();
  codeUi.paint();
  log.scrollTop = near ? log.scrollHeight : top;
}

function renderCodeComposer(form, v) {
  const prev = form.querySelector('.chat-input');
  const draft = prev ? prev.value : '';
  if (!v.canSend) {
    form.innerHTML = `<div class="chat-code-closed" role="status">${icon('lock', { size: 16 })}<span>${escHtml(t(v.closedKey))}</span>`
      + (v.failed || v.gone ? `<button type="button" class="btn" data-act="code-reopen">${escHtml(t('tab.chat.code.chat.retry'))}</button>` : '') + '</div>';
    return;
  }
  form.innerHTML = `
    ${!ro && S.reply && S.reply.convId === S.current?.conv?.id
      ? RP.chipHtml(S.reply.quote, { escHtml, t, ...replyNames(), whatsapp: RP.isWhatsApp(S.current.conv) }) : ''}
    <div class="chat-compose-row">
      <textarea class="chat-input" rows="1" placeholder="${escHtml(v.hint)}" aria-label="${escHtml(v.hint)}">${escHtml(draft)}</textarea>
    </div>
    <div class="chat-compose-bar">
      <button type="button" class="code-permchip" data-code-act="perm-menu" aria-haspopup="menu" aria-expanded="false"></button>
      <span class="chat-grow"></span>
      ${v.active ? `<button type="button" class="chat-send chat-stop" data-act="stop" aria-label="${escHtml(t('tab.chat.stop'))}"
          title="${escHtml(t('tab.chat.stop'))}"${v.busy ? ' disabled' : ''}>${icon('stop', { size: 19, fill: true })}</button>` : ''}
      <button class="chat-send" aria-label="${escHtml(t('tab.chat.send'))}" title="${escHtml(t('tab.chat.send'))}"${v.busy ? ' disabled' : ''}>${icon('arrow_upward', { size: 19 })}</button>
    </div>`;
  autosize(form.querySelector('.chat-input'));
}

function renderMain(scrollToEnd) {
  if (!alive()) return;
  if (S.view !== 'chat') { renderPage(); return; }
  const main = root.querySelector('.chat-main');
  if (main) main.dataset.view = 'chat';
  const cv = codeView();
  if (cv) { renderCodeMain(cv, scrollToEnd); return; }
  renderHead();
  const log = root.querySelector('.chat-log');
  const c = S.current;
  const busy = !!(S.turn && !S.turn.done);
  if (!c || (!c.messages.length && !S.turn)) {
    log.innerHTML = emptyConversationHtml();
    pf.mountFiles(log, projectById);
  } else {
    const lastA = [...c.messages].reverse().find(m => m.role === 'assistant');
    const readOnly = !!c.conv?.read_only;
    let html = c.hasMore
      ? `<button type="button" class="btn chat-earlier" data-act="earlier">${escHtml(t('tab.chat.load_earlier'))}</button>` : '';
    const divAfter = cctx.dividerAfter(c.messages, c.context);
    const divider = cctx.dividerHtml({ escHtml, t });
    html += c.messages.map(m => (m.local && S.turn?.condensed ? divider : '') + messageHtml(m, {
      isLastAssistant: lastA && m.id === lastA.id && c.messages[c.messages.length - 1] === m,
      busy, readOnly, category: c.conv?.category,
    }) + (m.id === divAfter ? divider : '')).join('');
    html += streamHtml();
    html += approvalsHtml();
    html += browserUi.chipHtml(S.browser[c.conv?.id], S.browserTs);
    if (!S.turn && c.confirm) {
      html += `<div class="chat-confirm" role="group">
        <p>${escHtml(c.confirm.text || '')}</p>
        <div class="chat-form-actions">
          <button type="button" class="btn" data-confirm="no">${escHtml(t('tab.chat.confirm_no'))}</button>
          <button type="button" class="btn btn--primary" data-confirm="yes">${escHtml(t('tab.chat.confirm_yes'))}</button>
        </div></div>`;
    }
    if (!S.turn && c.lastError) {
      const ei = chatError(c.lastError, c.lastError.what);
      const lastRole = c.messages[c.messages.length - 1]?.role;
      html += `<div class="chat-error" role="alert"><span>${escHtml(ei.text)}</span>`
        + (ei.code ? ` <code class="chat-error-code" title="${escHtml(t('tab.chat.err.code', { code: ei.code }))}">${escHtml(ei.code)}</code>` : '')
        + (ei.relogin ? ` <button type="button" class="btn" data-act="relogin">${escHtml(t('tab.chat.err.relogin'))}</button>`
          : ei.retry && lastRole === 'user' && !c.conv?.read_only ? ` <button type="button" class="btn" data-act="regenerate-last">${escHtml(t('tab.chat.retry'))}</button>` : '')
        + '</div>';
    }
    renderKeeping(log, html);
    art?.mountInline(log);
    mountMailCards(log, { assist, t, toast, readOnly: () => !!S.current?.conv?.read_only });
  }
  syncTimers();
  syncNowTicker();
  renderComposer();
  if (scrollToEnd) log.scrollTop = log.scrollHeight;
  const ed = log.querySelector('.chat-edit-input');
  if (ed) { ed.focus(); ed.setSelectionRange(ed.value.length, ed.value.length); }
}

function scheduleStreamRender() {
  if (renderQueued) return;
  renderQueued = true;
  requestAnimationFrame(() => { renderQueued = false; renderStream(); });
}

function renderStream() {
  if (!alive()) return;
  const log = root.querySelector('.chat-log');
  const live = log.querySelector('[data-live]');
  const near = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
  if (!live) { renderMain(true); return; }
  const tmp = document.createElement('div');
  tmp.innerHTML = streamHtml();
  // the text streams around a card already drawn in the answer (OpenUI)
  patchLive(live, tmp.firstElementChild);
  art?.mountInline(live.isConnected ? live : log);
  if (near) log.scrollTop = log.scrollHeight;
}

function renderComposer() {
  const form = root.querySelector('.chat-composer');
  if (!form) return;
  const cv = codeView();
  if (cv) { renderCodeComposer(form, cv); return; }
  const busy = !!(S.turn && !S.turn.done);
  const ro = !!S.current?.conv?.read_only;
  const prev = form.querySelector('.chat-input');
  const draft = prev ? prev.value : '';
  // «Lavoro · Acme Care»: in a work space the composer names the world (§7.1)
  const ws = viewSpace();
  const showSpace = ws ? spaceLabels() : false;
  const where = ws ? SC.spaceLabel(ws.name || '', (projectById(S.current?.conv?.project_id || S.projectId) || {}).name || '', showSpace) : '';
  // SPEC §29.1: the Deep Search hint replaces the normal placeholder while it's on
  const ph = S.deepResearch ? t('tab.chat.deep_research.placeholder')
    : where ? t('tab.chat.space.placeholder', { where, name: speakerName() })
    : t('tab.chat.placeholder', { name: speakerName() });
  const ready = hasDraft(draft, !!S.files.length);
  const dictating = S.dictation === 'recording';
  form.innerHTML = `
    ${S.files.length ? attUi.attachmentsHtml(S.files.map(f => localAtt(f)), { pending: true }) : ''}
    ${ro ? `<div class="chat-muted chat-muted--s">${escHtml(t('tab.chat.read_only'))}</div>` : ''}
    <div class="chat-compose-row">
      <textarea class="chat-input" rows="1" placeholder="${escHtml(ph)}"
        aria-label="${escHtml(ph)}"${ro ? ' disabled' : ''}>${escHtml(draft)}</textarea>
    </div>
    <div class="chat-compose-bar">
      <button type="button" class="chat-icon" data-act="attach" aria-label="${escHtml(t('tab.chat.attach'))}"
        title="${escHtml(t('tab.chat.attach'))}"${ro ? ' disabled' : ''}>${icon('attach_file', { size: 19 })}</button>
      <button type="button" class="chat-icon" data-act="link-folder" aria-label="${escHtml(t('tab.chat.pf.link_chat'))}"
        title="${escHtml(t('tab.chat.pf.link_chat'))}"${ro ? ' disabled' : ''}>${icon('folder_open', { size: 19 })}</button>
      <button type="button" class="chat-icon" data-act="dictate" aria-pressed="${dictating ? 'true' : 'false'}"
        aria-label="${escHtml(t('tab.chat.dictate'))}" title="${escHtml(t('tab.chat.dictate'))}"
        ${ro || S.dictation === 'transcribing' || (busy && S.dictation === 'idle') ? ' disabled' : ''}>${icon('mic', { size: 19, fill: S.dictation !== 'idle' })}</button>
      <input type="file" class="chat-file" multiple hidden>
      <button type="button" class="chat-icon" data-act="deep-research" aria-pressed="${S.deepResearch ? 'true' : 'false'}"
        aria-label="${escHtml(t('tab.chat.deep_research.toggle'))}" title="${escHtml(t('tab.chat.deep_research.hint'))}"
        ${ro || busy ? ' disabled' : ''}>${icon('travel_explore', { size: 19, fill: S.deepResearch })}</button>
      ${modelPickHtml(ro)}
      ${reasonPickHtml(ro)}
      ${secondOpinionHtml(ro)}
      <span class="chat-grow"></span>` + ctxRingHtml(ro, busy) + `
      ${busy
        ? `<button type="button" class="chat-send chat-stop" data-act="stop" aria-label="${escHtml(t('tab.chat.stop'))}"
            title="${escHtml(t('tab.chat.stop'))}"${S.turnKind === 'regenerate' ? ' disabled' : ''}>${icon('stop', { size: 19, fill: true })}</button>`
        : `<button class="chat-send${ready ? ' chat-send--ready' : ''}${S.voiceOpen ? ' chat-send--voice' : ''}"
            aria-label="${escHtml(t(ready ? 'tab.chat.send' : 'tab.chat.voice.start'))}" title="${escHtml(t(ready ? 'tab.chat.send' : 'tab.chat.voice.start'))}"${ro ? ' disabled' : ''}>
            <span class="chat-send-icon chat-send-icon--orb">${orb(34, { nohalo: true, live: true })}</span>
            <span class="chat-send-icon chat-send-icon--arrow">${icon('arrow_upward', { size: 19 })}</span>
          </button>`}
    </div>`;
  autosize(form.querySelector('.chat-input'));
}

// ── context ring (SPEC §34) ─────────────────────────────────────────────────
function ctxRingHtml(ro, busy) {
  const ctx = S.current?.context;
  if (!ctx || !S.current?.conv) return '';
  // SPEC §197: what this chat has cost on API models (the main model, a second opinion, an advisor)
  const tot = S.paidTotals[S.current.conv.id];
  const spend = tot && tot.amount > 0 ? t('tab.chat.models.total', { amount: '≈ ' + fmtMoney(tot.amount, tot.currency, lang) }) : '';
  return '<span class="chat-ctx-wrap">' + (spend ? '<span class="chat-ctx-cost">' + escHtml(spend) + '</span>' : '')
    + cctx.chatRingHtml(ctx, { escHtml, t, open: S.ctxMenu })
    + (S.ctxMenu ? cctx.chatPopoverHtml(ctx, { escHtml, t, lang, busy: S.ctxBusy, disabled: ro || busy, spend }) : '')
    + '</span>';
}

/** The conversation's total spend on API models (every kind of use: turns, second opinions), for the ring. */
async function loadChatCost(cid) {
  if (!cid || !(S.models || []).some(o => o.paid)) return;
  try {
    const tot = usageTotal(await assist(`/v1/models/paid/usage?ref=${encodeURIComponent(cid)}&days=366`));
    if (tot) S.paidTotals[cid] = tot;
  } catch { /* the ring simply shows no spend */ }
  if (alive() && S.current?.conv?.id === cid) renderComposer();
}

/** «Condensa ora»: the older turns become the summary now. */
async function condenseNow() {
  const cid = S.current?.conv?.id;
  if (!cid || S.ctxBusy || (S.turn && !S.turn.done)) return;
  S.ctxBusy = true;
  renderComposer();
  try {
    const r = await assist(`/v1/history/conversations/${encodeURIComponent(cid)}/condense`, { body: {} });
    if (S.current?.conv?.id === cid) {
      await reloadCurrent();
      if (r?.context) S.current.context = { ...r.context };
    }
    toast(t('tab.chat.context.done', { n: r?.dropped_turns ?? 0 }));
  } catch (e) {
    toast(t(cctx.condenseErrorKey(e?.code)));
  } finally {
    S.ctxBusy = false;
    S.ctxMenu = false;
    if (alive()) renderMain(false);
  }
}

/** The voice conversation of the web dashboard (js/voice-chat.js), opened from the composer's idle orb. */
function openVoice() {
  if (S.voiceOpen) return;
  import('../voice-chat.js').then(m => m.openVoiceChat()).catch(() => toast(t('voice.err.generic')));
}

function autosize(ta) {
  if (!ta) return;
  ta.style.height = 'auto';
  ta.style.height = Math.min(ta.scrollHeight, 240) + 'px';
}

/** The send control's idle orb ↔ ready arrow (SPEC parity with Android's
 * ComposerVoice.primary): recomputed on every keystroke without a full
 * renderComposer(), which would drop the caret. */
function updateSendLook(text) {
  const btn = root?.querySelector('.chat-send:not(.chat-stop)');
  if (!btn) return;
  const ready = hasDraft(text, !!S.files.length);
  btn.classList.toggle('chat-send--ready', ready);
  const label = t(ready ? 'tab.chat.send' : 'tab.chat.voice.start');
  btn.setAttribute('aria-label', label);
  btn.title = label;
}

/** Composer mic button: tap to record, tap again to stop and transcribe
 * (js/chat/dictation.js), then the text is merged into whatever is already
 * typed (js/chat/composer.js's insertDictation — never overwrites a draft). */
function toggleDictation() {
  if (S.dictation === 'transcribing') return;
  if (!dictationRec) {
    dictationRec = new DictationRecorder({
      onState: s => { S.dictation = s; if (alive()) renderComposer(); },
      onText: text => {
        const ta = root?.querySelector('.chat-input');
        if (!ta) return;
        ta.value = insertDictation(ta.value, text);
        autosize(ta);
        updateSendLook(ta.value);
        ta.focus();
      },
      onError: () => { if (alive()) toast(t('tab.chat.dictate_error')); },
    });
  }
  if (S.dictation === 'idle') dictationRec.start(); else dictationRec.stop();
}

// ── events ───────────────────────────────────────────────────────────────────
function addFiles(list) {
  const next = S.files.concat(Array.from(list || []));
  const why = checkFiles(next);
  if (why) { toast(t(`tab.chat.files.${why}`)); return; }
  S.files = next;
  renderComposer();
}

async function copyText(text) {
  try { await navigator.clipboard.writeText(text); }
  catch {
    const ta = document.createElement('textarea');
    ta.value = text; document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); } catch { /* nothing else to try */ }
    ta.remove();
  }
  toast(t('common.copied'));
}

function findMessage(id) { return S.current?.messages.find(m => m.id === id) || null; }

// init() runs again on the same element (a view in another space): bind its listeners once.
const boundRoots = new WeakSet();
function bind() {
  if (boundRoots.has(root)) return;
  boundRoots.add(root);
  attUi.bindOpen(root, el => {                       // SPEC §313: open a sent or pending attachment
    if (el.closest('.chat-atts--pending')) return S.files.map(f => localAtt(f));
    const id = el.closest('[data-id]')?.dataset.id;
    return (findMessage(id)?.attachments) || [];
  });
  attachSwipe(root, startReply, id => RP.canReply(findMessage(id), { readOnly: !!S.current?.conv?.read_only }));                     // SPEC §350: swipe a message to the right
  root.addEventListener('click', async e => {
    const x = e.target;
    // popovers close on any click outside them
    if (S.modelMenu && !x.closest('.chat-model-wrap')) { S.modelMenu = false; renderHead(); }
    if (S.ctxMenu && !x.closest('.chat-ctx-wrap')) { S.ctxMenu = false; renderComposer(); }
    if (S.footMenu && !x.closest('.chat-foot-me')) { S.footMenu = false; renderSideChrome(); }
    const agentPick = x.closest('[data-agent-pick]');
    if (agentPick) { setAgentFilter(AF.narrow(S.agentFilter, agentPick.dataset.agentPick)); return; }
    // the «⋯» menu closes on a click outside it, and after picking an item
    if (S.headMenu && (!x.closest('.chat-head-more') || x.closest('.chat-head-menu [data-act]'))) { S.headMenu = false; renderHead(); }
    if (art?.handleClick(x)) { renderHead(); return; }
    if (S.galMenu && !x.closest('.chat-gal-menu-wrap')) { S.galMenu = null; renderPage(); }
    const cite = x.closest('[data-cite],[data-src]');
    if (cite) {
      openSource(cite.closest('[data-id]')?.dataset.id, Number(cite.dataset.cite || cite.dataset.src));
      return;
    }
    const gp = x.closest('[data-gal-pick]');
    if (gp) { pickFromGallery(gp.dataset.galPick); return; }
    const gm = x.closest('[data-gal-menu]');
    if (gm) {
      S.galMenu = S.galMenu === gm.dataset.galMenu ? null : gm.dataset.galMenu;
      renderPage();
      root.querySelector('.chat-gal-menu [role="menuitem"]')?.focus();
      return;
    }
    const gd = x.closest('[data-gal-do]');
    if (gd) { galleryAction(gd.dataset.galDo, gd.dataset.id); return; }
    if (x.closest('[data-gal-new]')) { openStudio(null); return; }
    const plt = x.closest('[data-pl-toggle]');
    if (plt) { const k = plt.dataset.plToggle; if (S.plOpen.has(k)) S.plOpen.delete(k); else S.plOpen.add(k); renderMain(false); return; }
    const ap = x.closest('[data-approval]');
    if (ap) {
      // The decision needs an explicit, TRUSTED click (a real gesture): a
      // programmatic click from model-generated content must never approve
      // or deny anything by itself (SPEC §26.3). The card button only opens
      // the confirmation modal.
      if (e.isTrusted) {
        S.approvalConfirm = { id: ap.dataset.id, decision: ap.dataset.approval,
                              remember: ap.dataset.remember === '1' };
        renderMain(false);
      }
      return;
    }
    // SPEC §312: the group card. Same rule as the single card: only a TRUSTED click decides.
    const bi = x.closest('[data-batch-item]');
    if (bi) {
      // ticking a higher-risk item IS its individual confirmation: a real gesture only
      if (!e.isTrusted) { e.preventDefault?.(); return; }
      const gid = bi.closest('[data-group]')?.dataset.group;
      if (gid && S.approvalSel[gid]) S.approvalSel[gid] = appr.toggleSelection(S.approvalSel[gid], bi.dataset.batchItem);
      syncGroupButtons(gid);          // no re-render: the keyboard focus stays on the checkbox
      return;
    }
    const ba = x.closest('[data-batch-all]');
    if (ba) {
      const gid = ba.dataset.group;
      const grp = appr.layout(S.approvals[S.current?.conv?.id] || []).find(z => z.type === 'group' && z.id === gid);
      if (grp && S.approvalSel[gid]) {
        S.approvalSel[gid] = appr.setAll(S.approvalSel[gid], grp.cards, ba.dataset.batchAll === '1');
        root.querySelectorAll(`[data-group="${CSS.escape(gid)}"] [data-batch-item]`).forEach(cb => {
          cb.checked = S.approvalSel[gid].on.has(cb.dataset.batchItem);
        });
      }
      syncGroupButtons(gid);
      return;
    }
    const bap = x.closest('[data-batch-approve]');
    if (bap) { if (e.isTrusted) { S.approvalConfirm = { group: bap.dataset.batchApprove }; renderMain(false); } return; }
    const bcf = x.closest('[data-batch-confirm]');
    if (bcf) { if (e.isTrusted && S.approvalConfirm?.group === bcf.dataset.batchConfirm) decideBatch(bcf.dataset.batchConfirm, 'approve'); return; }
    const bda = x.closest('[data-batch-deny-all]');
    if (bda) { if (e.isTrusted) decideBatch(bda.dataset.batchDenyAll, 'deny'); return; }
    const bdo = x.closest('[data-batch-deny-one]');
    if (bdo) {
      if (e.isTrusted) decideBatch(bdo.closest('[data-group]')?.dataset.group, 'deny', bdo.dataset.batchDenyOne);
      return;
    }
    if (x.closest('[data-batch-dismiss]')) { delete S.batchLast[S.current?.conv?.id]; renderMain(false); return; }
    const ac = x.closest('[data-approval-confirm]');
    if (ac) {
      // Same rule for the confirmation itself: trusted click only, and it
      // must be the confirmation of the card it belongs to.
      if (e.isTrusted && S.approvalConfirm && S.approvalConfirm.id === ac.dataset.id) {
        const { id, decision, remember } = S.approvalConfirm;
        decideApproval(id, decision, remember === true || ac.dataset.remember === '1');
      }
      return;
    }
    if (x.closest('[data-approval-cancel]')) { S.approvalConfirm = null; renderMain(false); return; }
    const bl = x.closest('[data-browser-live]');
    if (bl) { const b = S.browser[S.current?.conv?.id]; if (b && b.id === bl.dataset.browserLive) browserUi.openLive(b); return; }
    const co = x.closest('[data-code-open]');
    if (co && /^[A-Za-z0-9_-]{1,64}$/.test(co.dataset.codeOpen || '')) { codeUi.openInChat(co.dataset.codeOpen); return; }
    const opt = x.closest('[data-ask-opt]');
    if (opt && S.askDraft) {
      const q = S.askDraft.question;
      S.askDraft.toggle(S.askDraft.page, q.options[Number(opt.dataset.askOpt)]?.label);
      renderMain(false);
      return;
    }
    if (x.closest('[data-ask-other-on]') && S.askDraft) {
      S.askDraft.toggleOther(S.askDraft.page);
      renderMain(false);
      root.querySelector('.chat-ask-other')?.focus();
      return;
    }
    if (x.closest('.chat-ask-other')) return;
    const goProj = x.closest('[data-open-project]');
    if (goProj) { openProject(goProj.dataset.openProject); return; }
    const goBrain = x.closest('[data-open-brain]');
    if (goBrain) { openBrainProject(goBrain.dataset.openBrain); return; }
    const newIn = x.closest('[data-new-in]');
    if (newIn) { newChat(newIn.dataset.newIn); return; }
    const ag = x.closest('[data-art-goto]');
    if (ag) { openArtifact(ag.dataset.artGoto, Number(ag.dataset.artV), ag.dataset.artConv); return; }
    const cat = x.closest('[data-cat]');
    if (cat) {
      setCategory(cat.dataset.cat);
      renderCats(); renderAgentFilter(); renderList(); loadConversations();
      return;
    }
    const sc = x.closest('[data-scope]');
    if (sc) {
      S.scope = sc.dataset.scope; store.set('sb-chat-scope', S.scope);
      renderScope(); refreshLists();
      return;
    }
    const pe = x.closest('[data-project-edit]');
    if (pe) { projectForm(projectById(pe.dataset.projectEdit)); return; }
    const pm = x.closest('[data-project-move]');
    if (pm) { moveProject(projectById(pm.dataset.projectMove)); return; }
    const conv = x.closest('[data-conv]');
    if (conv) { openFromList(conv.dataset.conv, conv.dataset.space || ''); return; }
    const st = x.closest('[data-starter]');
    if (st) {
      const text = (currentAgent()?.starters || [])[Number(st.dataset.starter)];
      if (text) send(text);
      return;
    }
    const br = x.closest('[data-branch]');
    if (br) { const m = findMessage(br.dataset.msg); if (m) switchBranch(m, Number(br.dataset.branch)); return; }
    const cf = x.closest('[data-confirm]');
    if (cf) {
      if (S.current) S.current.confirm = null;
      send(t(cf.dataset.confirm === 'yes' ? 'tab.chat.confirm_yes' : 'tab.chat.confirm_no'));
      return;
    }
    const fx = x.closest('[data-file-x]');
    if (fx) { S.files.splice(Number(fx.dataset.fileX), 1); renderComposer(); return; }
    const code = x.closest('[data-action="copy-code"]');
    if (code) { copyText(code.closest('.md-code')?.querySelector('code')?.textContent || ''); return; }
    if (pf.handleClick(x)) return;
    const unlink = x.closest('.pf-chatbar [data-pf-remove]');
    if (unlink) { unlinkChatFolder(unlink.dataset.pfRemove, unlink.dataset.pfProv); return; }
    const qb = x.closest('[data-quote-id]');
    if (qb) { gotoQuoted(qb.dataset.quoteId); return; }
    const ma = x.closest('[data-msg-act]');
    if (ma) {
      const m = findMessage(ma.dataset.msg);
      if (!m) return;
      const a = ma.dataset.msgAct;
      if (a === 'copy') copyText(m.content || '');
      else if (a === 'reply') startReply(m.id);
      else if (a === 'edit') { S.editing = m.id; renderMain(false); }
      else if (a === 'regen') regenerate();
      else if (a === 'promote') promote(m);
      else if (a === 'save-file' && S.current?.conv) pf.saveAnswer(S.current.conv, m);
      else if (a === 'feedback' && S.current?.conv) openFeedback({ conv: S.current.conv, message: m, assist, errorText });
      return;
    }
    const act = x.closest('[data-act]')?.dataset.act;
    switch (act) {
      case 'reply-cancel': S.reply = null; renderComposer(); root.querySelector('.chat-input')?.focus(); break;
      case 'new': newChat(); break;
      case 'search':
        S.searchOpen = !S.searchOpen; renderSideChrome();
        if (S.searchOpen) { loadCounts(); root.querySelector('.chat-search')?.focus(); }
        else if (S.q) { S.q = ''; root.querySelector('.chat-search').value = ''; loadConversations(); }
        break;
      case 'agent-clear': setAgentFilter([]); break;
      case 'filters-clear':
        setCategory(''); S.archived = false; S.scope = 'all'; renderAgentFilter();
        store.set('sb-chat-scope', 'all');
        root.querySelector('[data-act="archived"]').checked = false;
        renderCats(); renderScope(); refreshLists(); break;
      case 'projects': showView('projects'); break;
      case 'code': showView('code'); break;
      case 'artifacts': showView('artifacts'); break;
      case 'art-more': loadAllArtifacts(true); break;
      case 'model': showView('agents'); break;
      case 'ctx': S.ctxMenu = !S.ctxMenu; renderComposer(); break;
      case 'ctx-condense': condenseNow(); break;
      case 'foot-menu': S.footMenu = !S.footMenu; renderSideChrome(); break;
      case 'head-menu':
        S.headMenu = !S.headMenu; renderHead();
        if (S.headMenu) root.querySelector('.chat-head-menu [role="menuitem"]')?.focus();
        break;
      case 'ask-cancel':
        if (S.askDraft) S.askHidden.add(S.askDraft.ask.id);
        renderMain(false); break;
      case 'ask-open': S.askHidden.clear(); renderMain(true); break;
      case 'ask-next': if (S.askDraft?.next()) renderMain(false); break;
      case 'ask-prev': if (S.askDraft?.prev()) renderMain(false); break;
      case 'timer-pause': timerAction(x, 'pause'); break;
      case 'timer-resume': timerAction(x, 'resume'); break;
      case 'timer-add': timerAction(x, 'add'); break;
      case 'timer-cancel': timerAction(x, 'cancel'); break;
      case 'side-open': openSide(); break;
      case 'side-close': dismissSide(); break;
      case 'retry': boot(); break;
      case 'relogin': location.reload(); break;
      case 'regenerate-last': regenerate(); break;
      case 'more': loadConversations(true); break;
      case 'earlier': loadEarlier(); break;
      case 'project-new': S.footMenu = false; renderSideChrome();
        if (viewSpace()) workProjectForm(); else projectForm(null);
        break;
      case 'visibility': {
        const wm = SC.convSpaceMeta(S.current?.conv);
        if (wm) patchConversation({ visibility: wm.private ? 'project' : 'private' });
        break;
      }
      case 'show-thinking': toggleThinking(); break;
      case 'agents': showView('agents'); break;
      case 'auto-mcp':
        S.footMenu = false;
        studioUi.show('sources');
        showView('studio');
        break;
      case 'auto-skills':                 // SPEC §42: the person's skills
        S.footMenu = false;
        studioUi.show('skills');
        showView('studio');
        break;
      case 'studio': showView('studio'); break;
      case 'auto-agenda':
        S.footMenu = false; renderSideChrome();
        openAgendaPanel({ errorText, openConversation: id => openConversation(id) });
        break;
      case 'trash':                       // SPEC §74: chats (and, in a work space, tickets)
        S.footMenu = false; renderSideChrome();
        openTrashPanel({ errorText, space: viewSpace(), onChange: () => { loadConversations(); loadCounts(); loadProjects(); } });
        break;
      case 'auto-schedules':
        closeSide();
        openSchedulesPanel({ errorText, openConversation: id => openConversation(id) });
        break;
      case 'rename': renameConversation(); break;
      case 'move': moveConversation(); break;
      case 'chat-files': chatFilesModal(); break;
      case 'link-folder': linkChatFolder(); break;
      case 'export': exportConversation(); break;
      case 'delete': deleteConversation(); break;
      case 'pin': patchConversation({ pinned: !S.current?.conv?.pinned }); break;
      case 'archive': patchConversation({ archived: !S.current?.conv?.archived }); break;
      case 'attach': root.querySelector('.chat-file')?.click(); break;
      case 'deep-research': S.deepResearch = !S.deepResearch; renderComposer(); break;
      case 'dictate': toggleDictation(); break;
      case 'stop': if (codeView()) codeUi.embedAbort(); else stop(); break;
      case 'code-page': showView('code'); break;
      case 'code-reopen': codeUi.reopen(); break;
      case 'edit-cancel': S.editing = null; renderMain(false); break;
      default: break;
    }
  });

  // the voice overlay (js/voice-chat.js) opens/closes: the composer's orb shows it
  window.addEventListener('eri-voice-chat', e => {
    S.voiceOpen = !!(e.detail && e.detail.open);
    root?.querySelector('.chat-send:not(.chat-stop)')?.classList.toggle('chat-send--voice', S.voiceOpen);
  });

  // SPEC §312.5b: animations pause while the tab is hidden
  document.addEventListener('visibilitychange', () => document.documentElement.toggleAttribute('data-tab-hidden', document.hidden));

  // Timeline rows remember being open across the live re-renders (SPEC §23).
  root.addEventListener('toggle', e => {
    const d = e.target;
    if (!(d instanceof HTMLElement) || !d.dataset.stepKey) return;
    if (d.open) S.openSteps.add(d.dataset.stepKey); else S.openSteps.delete(d.dataset.stepKey);
  }, true);
  root.addEventListener('change', e => {
    if (e.target.matches('[data-act="archived"]')) {
      S.archived = e.target.checked; refreshLists();
    } else if (e.target.matches('.chat-file')) {
      addFiles(e.target.files); e.target.value = '';
    } else if (e.target.matches('[data-gal-resume]')) {
      S.galResume = e.target.checked; store.set('sb-chat-agent-resume', S.galResume ? '1' : '0');
    } else if (e.target.matches('[data-reason-pick]')) {
      S.reason = RS.pickReason(e.target.value);
      saveReason(S.current?.conv?.id);
      renderComposer();
    } else if (e.target.matches('[data-second-pick]')) {
      const m = e.target.value;
      e.target.value = '';
      if (m) askSecondOpinion(m);
    }
  });
  // SPEC §197: the model menu (coloured tags) announces a pick; the cost note shows right away, the
  // confirmation comes before the first paid turn
  root.addEventListener('mmenu-pick', e => {
    if (e.detail.attr === 'second') { if (e.detail.key) askSecondOpinion(e.detail.key); return; }
    if (e.detail.attr === 'reason') {
      S.reason = RS.pickReason(e.detail.key);
      saveReason(S.current?.conv?.id);
      renderComposer();
      root.querySelector('[data-mmenu="reason"] [data-mmenu-toggle]')?.focus();   // the re-render dropped the focus
      return;
    }
    if (e.detail.attr !== 'chat') return;
    const o = pickOption(S.models || [], e.detail.key);
    S.modelChoice = o ? o.key : '';
    if (o && o.paid) toast(o.costNote || t('tab.chat.models.confirm_note'));
    renderComposer();
  });

  root.addEventListener('input', e => {
    if (e.target.matches('.chat-search')) {
      S.q = e.target.value;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => loadConversations(), 300);
    } else if (e.target.matches('.chat-gal-search')) {
      S.galQuery = e.target.value;
      renderGalleryBody(root.querySelector('.chat-gal-body'));
    } else if (e.target.matches('.chat-input')) { autosize(e.target); updateSendLook(e.target.value); }
    else if (e.target.matches('.chat-ask-other') && S.askDraft) {
      const was = S.askDraft.otherOn[S.askDraft.page];
      S.askDraft.setOther(S.askDraft.page, e.target.value);
      // reflect «Other» turning on without re-rendering under the caret
      if (!was && S.askDraft.otherOn[S.askDraft.page]) {
        const box = e.target.closest('.chat-ask-opt');
        box?.classList.add('on');
        const radio = box?.querySelector('[data-ask-other-on]');
        if (radio) radio.checked = true;
        root.querySelectorAll('.chat-ask-opt:not(.chat-ask-opt--other)').forEach(l => {
          if (!S.askDraft.question.multi) { l.classList.remove('on'); l.querySelector('input').checked = false; }
        });
      }
    }
  });

  root.addEventListener('keydown', e => {
    if (e.key === 'Escape' && S.galMenu) {
      const id = S.galMenu;
      S.galMenu = null; renderPage();
      root.querySelector(`[data-gal-menu="${CSS.escape(id)}"]`)?.focus();
      return;
    }
    if (e.key === 'Escape' && (S.modelMenu || S.footMenu || S.headMenu)) {
      S.modelMenu = false; S.footMenu = false; S.headMenu = false; renderHead(); renderSideChrome();
      return;
    }
    if (e.key === 'Escape' && S.reply && e.target.matches('.chat-input')) {
      S.reply = null; renderComposer(); root.querySelector('.chat-input')?.focus();
      return;
    }
    if (e.key === 'r' && !e.ctrlKey && !e.metaKey && !e.altKey && !e.isComposing
        && !e.target.matches('input, textarea, select, [contenteditable]')) {
      const id = e.target.closest?.('.chat-msg[data-id]')?.dataset.id;
      if (id) { e.preventDefault(); startReply(id); return; }
    }
    if (e.key === 'Enter' && e.target.matches('.chat-ask-other')) {
      e.preventDefault();
      if (S.askDraft?.isLast) sendAskAnswer(); else if (S.askDraft?.next()) renderMain(false);
      return;
    }
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing
        && (e.target.matches('.chat-input') || e.target.matches('.chat-edit-input'))) {
      e.preventDefault();
      e.target.closest('form')?.requestSubmit();
    } else if (e.key === 'Escape' && S.editing && e.target.matches('.chat-edit-input')) {
      S.editing = null; renderMain(false);
    }
  });

  root.addEventListener('submit', e => {
    e.preventDefault();
    const f = e.target;
    if (f.matches('.chat-ask')) { sendAskAnswer(); return; }
    if (f.matches('.chat-composer')) {
      const ta = f.querySelector('.chat-input');
      const text = ta.value;
      // SPEC §91: a Code conversation — the message goes to its session (a steer while it works)
      if (codeView()) {
        if (!text.trim()) return;
        ta.value = '';
        codeUi.embedSend(text);
        return;
      }
      if (S.turn && !S.turn.done) return;
      if (!text.trim() && !S.files.length) {
        // the idle orb (empty field) is the voice entry point: only a click on the button, never Enter on an empty field
        if (e.submitter && e.submitter.classList.contains('chat-send') && !S.current?.conv?.read_only) openVoice();
        return;
      }
      ta.value = '';
      if (S.current) { S.current.confirm = null; S.current.lastError = null; }
      send(text);
    } else if (f.matches('.chat-edit')) {
      const m = findMessage(f.dataset.edit);
      const text = f.querySelector('textarea').value;
      if (!m || !text.trim()) return;
      if (S.current) S.current.lastError = null;
      send(text, { kind: 'edit', edit: { parent: editParent(m), editedId: m.id } });
    }
  });

  // drag & drop anywhere on the conversation
  const main = root.querySelector('.chat-main');
  const drop = root.querySelector('.chat-drop');
  let depth = 0;
  const hasFiles = e => Array.from(e.dataTransfer?.types || []).includes('Files');
  main.addEventListener('dragenter', e => {
    if (!hasFiles(e) || S.current?.conv?.read_only || codeView()) return;
    e.preventDefault(); depth++; drop.hidden = false;
  });
  main.addEventListener('dragover', e => { if (hasFiles(e)) e.preventDefault(); });
  main.addEventListener('dragleave', () => { depth = Math.max(0, depth - 1); if (!depth) drop.hidden = true; });
  main.addEventListener('drop', e => {
    if (!hasFiles(e)) return;
    e.preventDefault(); depth = 0; drop.hidden = true;
    if (!S.current?.conv?.read_only && !codeView()) addFiles(e.dataTransfer.files);
  });
  // paste images/files into the composer
  main.addEventListener('paste', e => {
    const files = Array.from(e.clipboardData?.files || []);
    if (files.length && e.target.matches('.chat-input')) { e.preventDefault(); addFiles(files); }
  });
}
