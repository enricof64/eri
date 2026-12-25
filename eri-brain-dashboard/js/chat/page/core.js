// SPDX-License-Identifier: MPL-2.0
/**
 * Shared state of the Chat page: the `S` state object, the module-level handles (root, socket, artifacts panel, timers) with their setters, and small helpers every other page module uses.
 */
import { t } from '../../i18n.js';
import { cleanName, isolateName } from '../../assistant.js';
import { toast } from '../../ui.js';
import { assist as rawAssist } from '../client.js';
import { spaceById } from '../../space-state.js';
import * as AF from '../agent-filter.js';
import { ArtifactPanelState } from '../artifacts.js';
import { findAgent } from '../agents.js';
import * as RS from '../reasoning.js';
import * as ST from '../style.js';
import { pickOption, turnModel, parseConfirmed } from '../models.js';
import { describeChatError, chatErrorLine } from '../errors-model.js';
import { ICONS as UI, parseSeen, serializeSeen, parseReasonPrefs, readDock, DOCK_KEY } from '../layout.js';

export const CATEGORIES = ['chat', 'assistant', 'whatsapp', 'secretary', 'api', 'imported'];
export const SCOPES = ['all', 'mine', 'shared'];
export const PAGE = 40;
const CFG = () => (typeof window !== 'undefined' && window.SB_CONFIG) || {};

export const store = {
  get(k, dflt) { try { return localStorage.getItem(k) ?? dflt; } catch { return dflt; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
  drop(k) { try { localStorage.removeItem(k); } catch { /* private mode */ } },
};
// retired key: the agent of the next new chat is no longer remembered (new chats start with ERI)
store.drop('sb-chat-agent');

// Studio deep link: set by takeStudioLink() and consumed in init()
export let studioLink = null;
export const setStudioLink = v => { studioLink = v; };

// Module state survives tab switches (the module is imported once); the DOM
// does not — init() gets a fresh container each time and re-renders.
export const S = {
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
  style: null,            // SPEC §842: the chat's Style stop (-2..2); null = none chosen (the project's, else the model's)
  reasonPrefs: parseReasonPrefs(store.get('sb-chat-reason-convs', '')),
  // «Deep Search» toggle (SPEC §29.1): one-shot, never remembered — it turns
  // itself off as soon as the message it was meant for is sent, same as the
  // Android app's chip.
  deepResearch: false,
  // «Generate image» (SPEC §712/§718): one-shot like Deep Search. `imageOffer` is what
  // GET /v1/app/image-models allows this person (null = not offered, the entry is not drawn).
  imageMode: false,
  imageOffer: null,
  imageModel: '',
  reply: null,                     // SPEC §350: {convId, quote} the composer is answering
  // dictation (composer mic button): 'idle' | 'recording' | 'transcribing'
  dictation: 'idle',
  // model selector of the composer (P3 §6): '' = «Automatico» (the server routes)
  modelsSpaceScoped: false,        // the registry list is a work space's (own keys only)
  models: null,                    // chatModelOptions() of /v1/models/registry?use=chat
  modelsSurface: null,             // the catalog's `surface` block (which parts of the picker apply), see models.js catalogSurface
  modelChoice: '',
  // SPEC §722: the composer's «+» menu, the model picker (screen: '' | model | effort | second) and an armed second opinion
  plusMenu: false, pickScreen: '', moreModels: false, secondArmed: '',
  paidConfirmed: parseConfirmed(store.get('sb-chat-paid-ok', '')),
  paidCosts: {},                   // message id → paidCost() of a turn of this page
  paidTotals: {},                  // conversation id → usageTotal()
  turn: null,                      // TurnState of the streaming turn
  openSteps: new Set(),            // expanded timeline rows (SPEC §23), kept across re-renders
  plOpen: new Set(),               // progress lists expanded past 8 rows (SPEC §312.5b)
  plPrev: new Map(),               // progress list key -> last drawn statuses (one-shot animations)
  animations: 'playful',           // chat pref: playful | calm | off
  showThinking: true,              // SPEC §37.3: the person's «Ragionamento» preference
  chatPrefs: { showThinking: true, ironicTone: false, board: false, reasoningDefault: true, reasoningLevel: '', defaultModel: '', pinnedModels: null }, // full chat prefs from /v1/app/chat/prefs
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
  // SPEC §56, work spaces only: the space's projects (eri-brain-api) and the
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
  pendingInvites: 0,         // invitations to a shared folder / project waiting for an answer (the count on the Projects entry, SPEC §832)
  invitesFocus: null,        // the folder a notification's link was about, until the invitations list has shown it
  headMenu: false,           // the header's «⋯» overflow menu (narrow screens)
  askDraft: null,                  // AskDraft of the answerable card
  askHidden: new Set(),            // ask ids collapsed with «Cancel»
  seen: parseSeen(store.get('sb-chat-seen', ''), Date.now() / 1000),
};
if (S.seen.fresh) store.set('sb-chat-seen', serializeSeen(S.seen));

export let root = null;
export const setRoot = v => { root = v; };
export let socket = null;
export const setSocket = v => { socket = v; };

// ── the space this view shows (SPEC §131) ───────────────────────────────────
// There is no active space. The chat shows ONE space at a time — the space of
// what is open: a project's chat opened from its page (or a link). It is never stored; every
// request and the socket's hello name it, and a personal view names nothing.
export let chatSpace = null;
export const setChatSpace = v => { chatSpace = v; };
/** The work space the chat shows, or null (personal). */
export const viewSpace = () => chatSpace;
export const viewSpaceId = () => (chatSpace ? chatSpace.id : '');
/** brain-assist, in the view's space unless the call says otherwise. */
export const assist = (path, o = {}) => rawAssist(path, o.space === false || o.spaceId ? o : { ...o, spaceId: viewSpaceId() });

/**
 * The space to show for what is being opened: what names a space opens in it
 * (a project page passes its own, `''` = personal); otherwise the space already shown.
 */
export function wantedSpace(w) {
  if (w && 'space' in w) return spaceById(w.space);
  if (w) return null;
  return spaceById(viewSpaceId());
}
export let art = null;                    // artifacts panel bound to the current DOM
export const setArt = v => { art = v; };
export let dictationRec = null;           // DictationRecorder bound to the composer's mic button
export const setDictationRec = v => { dictationRec = v; };
export let renderQueued = false;
export const setRenderQueued = v => { renderQueued = v; };
export let reattachTimer = null;          // SPEC §16.8: reconnecting to a turn that kept running
export const setReattachTimer = v => { reattachTimer = v; };
export let reattachTries = 0;
export const setReattachTries = v => { reattachTries = v; };
export const REATTACH_TRIES = 6;
export let searchTimer = null;
export const setSearchTimer = v => { searchTimer = v; };

/** The caller's own assistant name (`/v1/me`: user > instance > ERI, sanitised); ERI until /v1/me has answered. */
export const assistantName = () => cleanName(S.me && S.me.assistant_name);
/** The same name for display, bidi-isolated (never for search or comparisons). */
export const assistantLabel = () => isolateName(assistantName());
export const reasoningModel = () => String(CFG().assistReasoningModel || '').trim();
/**
 * SPEC §123: the reasoning caps of whoever answers the next turn — the picked
 * model, else «Automatico» (the server's default model). An older server (no
 * caps in the list) keeps the legacy toggle when a reasoning model is configured.
 */
export function reasonCaps() {
  const o = pickOption(S.models || [], S.modelChoice);
  if (o && o.capsKnown) return o.thinking;
  return reasoningModel() && !S.modelChoice ? RS.legacyCaps() : null;
}
/** The selector's option for the next message, and the turn's fields for it. */
export const reasonOption = () => RS.currentOption(reasonCaps(), S.reason);
export function turnReasoning() {
  const caps = reasonCaps();
  if (caps && !caps.legacy) return { model: turnModel(S.modelChoice, false, ''), ...RS.turnThinking(caps, reasonOption()) };
  return { model: turnModel(S.modelChoice, S.reason, reasoningModel()) };
}
/** SPEC §842: the Style slider of whoever answers the next turn (null = it does not apply). */
export function styleCaps() {
  const o = pickOption(S.models || [], S.modelChoice);
  return o && o.style ? o.style : null;
}
/** Whether the reasoning option in force is a level (not «off»): the slider's own rule differs with it. */
const reasoningOn = () => { const o = reasonOption(); return !!o && o !== RS.OFF; };
export const styleShown = () => ST.styleVisible(styleCaps(), reasoningOn());
export const styleStop = () => ST.currentStop(styleCaps(), S.style);
export const turnStyleField = () => ST.turnStyle(styleCaps(), S.style, reasoningOn());
export const projectById = id => S.projects.find(p => p.id === id) || null;
const CAT_ICON = c => UI[c === 'chat' ? 'chat' : c] || UI.chat;
export const currentAgent = () => findAgent(S.agents, S.current?.conv ? S.current.conv.agent_id : S.pendingAgent);
export const speakerName = () => currentAgent()?.name || assistantLabel();
export const alive = () => root && root.isConnected;

// ── opened from another page (Lavoro's project page) ────────────────────────
// A chat, an ERI Code session, or a new chat to open as soon as this tab is
// shown: the caller sets it, then switches tab.
export let pending = null;
export const setPending = v => { pending = v; };

/** The sentence for a failure (what failed, why, what to do) with its code at the end; `what`: send|regen|load|upload|login|save. */
export function errorText(e, what = '') {
  return chatErrorLine(chatError(e, what), t);
}

export function chatError(e, what = '') {
  return describeChatError(e, { t, what, host: (typeof location !== 'undefined' && location.hostname) || '' });
}
export let lastEndedTurn = '';       // `…/turn` may still call the turn that just ended streaming          // the chat whose background work is still to come
export const setLastEndedTurn = v => { lastEndedTurn = v; };
function storedDock() { try { return localStorage.getItem(DOCK_KEY); } catch { return null; } }

export async function copyText(text) {
  try { await navigator.clipboard.writeText(text); }
  catch {
    const ta = document.createElement('textarea');
    ta.value = text; document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); } catch { /* nothing else to try */ }
    ta.remove();
  }
  toast(t('common.copied'));
}

export function findMessage(id) { return S.current?.messages.find(m => m.id === id) || null; }
