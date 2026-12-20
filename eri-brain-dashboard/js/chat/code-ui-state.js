// SPDX-License-Identifier: MPL-2.0
/**
 * Shared state and helpers of the Code page (module state, `M`, the `cfg` accessors).
 * Split out of code-ui.js without behaviour change; see code-ui.js.
 */
import { hasWorkSpaces } from '../space-state.js';
import * as C from './code.js';

export let cfg = null;      // {assist, base, t, escHtml, toast, stepsHtml, pageHead, icons, spaceId}
export let host = null;     // the .chat-page element the page renders into
export let stream = null;   // AbortController of the live event stream
export let timers = [];
export let liveTimer = null;   // ticks the activity line's seconds (SPEC §90), only while it shows
/**
 * SPEC §91: the session open INSIDE the chat's view (one conversation view):
 * {onChange, onLeave, gone}. The chat renders the messages and the composer;
 * this module keeps the session live and fills Code's extras (headline, mode
 * menu, permission chip, status line, terminal, «Modifiche»). null = page mode.
 */
export let embed = null;
export const OPEN_TIMEOUT_MS = 30000;

export const M = {
  page: 'home',          // home | new | session
  access: 'unknown',     // unknown | ok | forbidden | not_configured
  sessions: [],
  loading: false,
  error: '',
  form: null,
  open: null,            // {session, live, connected, tab, diff, approvals, caps, busy, checking, prPending, termOpen}
  maint: null,           // maintenance panel: {loading, data, view, error, selected: Set, running, result}
  forks: {},             // SPEC §86, the picker: folder -> {open, loading, data, error, busy, result}
  codeModels: null,      // SPEC §125: GET /v1/code/models, for the in-session model chips
  picker: null,          // the model picker open now: {id: 'session'|'executor'|'planner'} (code-ui-picker.js)
  pickerMore: false,     // «More models» expanded in it
  pins: null,            // the person's pinned cloud models (the chat's list); null = never customised
};

export function configure(c) { set_cfg(c); }

/** The work space the chat shows (SPEC §131), or '' (personal). */
export const viewSpaceId = () => (cfg && cfg.spaceId ? cfg.spaceId() || '' : '');
/** In a work space (SPEC §55): project sessions, worktree only, a visibility. */
export const inWork = () => !!viewSpaceId();

/**
 * SPEC §191.5: the sessions of Personal and of every work space together (the phone's way), each work row with
 * its space; without a work space the list is the personal one, as before. The list is the person's own view:
 * no space header.
 */
export const listSessions = () => (hasWorkSpaces()
  ? cfg.assist('/v1/code/sessions?limit=50&all_spaces=true&include=cli', { space: false })
  : cfg.assist('/v1/code/sessions?limit=50&include=cli'));

/** Access as last seen (the side panel hides the entry when 'forbidden'). */
export function access() { return M.access; }

export const t = (...a) => cfg.t(...a);
export const escHtml = s => cfg.escHtml(s);
export const lang = () => (cfg.lang ? cfg.lang() : 'en');

/** ERI Code error codes in the person's language (P3 §4); anything else as the chat says it. */
export function codeErr(e) {
  const k = C.errorKey(e && e.code);
  return k ? t(k) : cfg.errorText(e);
}

export function accessOf(e) {
  if (e && e.status === 403 && String(e.code || '').startsWith('code.')) { M.accessCode = e.code; return 'forbidden'; }
  if (e && e.code === 'code.not_configured') return 'not_configured';
  return null;
}
export const alive = () => host && host.isConnected;
export const later = (fn, ms) => { const id = setTimeout(fn, ms); timers.push(id); return id; };
export function set_cfg(v) { cfg = v; return v; }

export function set_host(v) { host = v; return v; }

export function set_stream(v) { stream = v; return v; }

export function set_timers(v) { timers = v; return v; }

export function set_liveTimer(v) { liveTimer = v; return v; }

export function set_embed(v) { embed = v; return v; }
