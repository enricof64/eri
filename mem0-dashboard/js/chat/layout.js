// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Side panel and header of the web chat — the pure part (tests/layout.test.mjs):
 * the kind of a conversation row, unread tracking, initials, the options of
 * the "model" menu (ERI, custom agents). No DOM here,
 * apart from the static icon markup.
 *
 * Unread: the browser remembers when each conversation was last SEEN
 * (localStorage, per browser). On the first run a baseline of "now" is
 * stored, so nothing is unread until something changes afterwards. A
 * conversation is unread when it was updated after it was last seen —
 * typically a scheduled task or a background turn that finished elsewhere.
 */

import { icon } from '../icons.js';

const SEEN_MAX = 400;

/**
 * Icons: Material Symbols Rounded (redesign 2026-10; the self-hosted subset,
 * fonts/material-symbols.txt). Same keys as the old stroke SVGs, so the callers
 * did not change; `chat-ico` keeps their size and alignment.
 */
const MS = { size: 18, cls: 'chat-ico' };
export const ICONS = {
  chat: icon('chat_bubble', MS),
  project: icon('folder', MS),
  code: icon('code', MS),
  artifact: icon('dashboard', MS),
  schedule: icon('schedule', MS),
  agent: icon('smart_toy', MS),
  search: icon('search', MS),
  plus: icon('add', MS),
  whatsapp: icon('chat', MS),
  assistant: icon('mic', MS),
  imported: icon('download', MS),
  secretary: icon('inbox', MS),
  api: icon('api', MS),
  down: icon('expand_more', MS),
  filter: icon('filter_list', MS),
  sparkle: icon('handyman', MS),
  check: icon('check', MS),
  bulb: icon('lightbulb', MS),
  plug: icon('extension', MS),
};

/** Which icon a conversation row gets. */
export function convKind(c) {
  if (!c) return 'chat';
  if (c.category === 'code' || c.channel === 'code') return 'code';
  if (c.project_id) return 'project';
  if (['whatsapp', 'assistant', 'secretary', 'api', 'imported'].includes(c.category)) return c.category;
  return 'chat';
}

/** The stored "seen" map from localStorage text (bad JSON = a fresh one). */
export function parseSeen(raw, nowSec) {
  try {
    const d = JSON.parse(raw || '');
    if (d && typeof d.b === 'number' && d.m && typeof d.m === 'object') return { b: d.b, m: d.m, fresh: false };
  } catch { /* first run, or a damaged value */ }
  return { b: nowSec, m: {}, fresh: true };
}

export function serializeSeen(seen) {
  // keep the newest marks only: the map must not grow forever
  const entries = Object.entries(seen.m).sort((x, y) => y[1] - x[1]).slice(0, SEEN_MAX);
  return JSON.stringify({ b: seen.b, m: Object.fromEntries(entries) });
}

/** Marks conversation `id` seen as of `ts` (seconds); returns the same object. */
export function markSeen(seen, id, ts) {
  if (id && ts > (seen.m[id] || 0)) seen.m[id] = ts;
  return seen;
}

/** Updated after it was last seen (1 s of slack for clock rounding). */
export function isUnread(c, seen, openId = null) {
  if (!c || !seen || c.id === openId) return false;
  const last = Math.max(seen.m[c.id] || 0, seen.b || 0);
  return Number(c.updated_at || 0) > last + 1;
}

/** "Alex Rivera" → "AR", "alex" → "A". */
export function initials(name) {
  const parts = String(name || '').trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return '?';
  const first = Array.from(parts[0])[0] || '';
  const last = parts.length > 1 ? Array.from(parts[parts.length - 1])[0] || '' : '';
  return (first + last).toUpperCase();
}

/**
 * Options of the header's model menu: the plain assistant, then the agents in
 * picker order. `key` identifies the option: `eri` or `agent:<id>`. Reasoning
 * is not a menu entry: it is the composer's «Reason» toggle, valid for any of
 * them (see `reasonForConversation`).
 */
export function modelOptions({ agents = [] } = {}) {
  const out = [{ key: 'eri', agentId: null }];
  for (const a of agents) out.push({ key: 'agent:' + a.id, agentId: a.id, agent: a });
  return out;
}

/** The selected option's key. A legacy `eri:reason` key maps to `eri`. */
export function modelKey(agentId) {
  return agentId ? 'agent:' + agentId : 'eri';
}

const REASON_KEEP = 300;

const REASON_LEVEL_RX = /^[a-z][a-z0-9_-]{0,15}$/;
const reasonValue = v => typeof v === 'boolean' || (typeof v === 'string' && REASON_LEVEL_RX.test(v) && v !== 'off' && v !== 'on' && v !== 'default');

/**
 * Per-conversation «Reason» choices from storage: {conversationId: true|false|level}
 * (SPEC §123: a level name = on at that level).
 */
export function parseReasonPrefs(raw) {
  try {
    const o = JSON.parse(raw || '{}');
    if (!o || typeof o !== 'object' || Array.isArray(o)) return {};
    const out = {};
    for (const [k, v] of Object.entries(o)) if (reasonValue(v)) out[k] = v;
    return out;
  } catch { return {}; }
}

/** Records the choice for one conversation, keeping only the most recent ones. */
export function rememberReason(prefs, convId, on) {
  if (!convId) return prefs;
  const out = { ...prefs };
  delete out[convId];
  out[convId] = reasonValue(on) ? on : !!on;  // re-inserted last = most recent
  const keys = Object.keys(out);
  for (const k of keys.slice(0, Math.max(0, keys.length - REASON_KEEP))) delete out[k];
  return out;
}

/**
 * Whether the «Reason» toggle starts ON for a conversation: the choice made
 * on it, if any; otherwise ON only for a plain-assistant chat whose last turn
 * ran on the reasoning model — the chats of the old «ERI · Reason» menu entry.
 * New chats (no conversation) start OFF.
 */
export function reasonForConversation(conv, prefs, reasoningModel) {
  if (!conv || !conv.id) return false;
  if (prefs && reasonValue(prefs[conv.id])) return prefs[conv.id];
  if (!reasoningModel) return false;
  return !conv.agent_id && conv.model === reasoningModel;
}

/**
 * `agent_id` for a new conversation: the picked agent; with no pick, "none"
 * when the project has a default agent (the person explicitly chose the
 * plain assistant), else nothing (the server applies the project default).
 */
export function newChatAgent(pickedId, project) {
  if (pickedId) return pickedId;
  return project && project.default_agent_id ? 'none' : null;
}

/**
 * The agent a new chat starts with: the project's default agent (when it is
 * still among [agents]), else the plain assistant ('' = ERI). Never the agent
 * of the previous chat: a chat with a given agent is started on purpose from
 * the agent gallery.
 */
export function newChatStartAgent(project, agents) {
  const id = project && project.default_agent_id;
  return id && (agents || []).some(a => a && a.id === id) ? id : '';
}


// ── the docked history column (wide screens) ────────────────────────────────
/** From this width the history column is docked beside the chat; below it is a drawer over it. */
export const DOCK_MIN_PX = 1024;
export const DOCK_KEY = 'sb-chat-dock';

export const dockWide = w => Number(w) >= DOCK_MIN_PX;

/** The stored choice of the device: only an explicit «0» closes it (open by default on wide screens). */
export const readDock = raw => raw !== '0';

/** The text to keep in storage for a choice. */
export const dockValue = open => (open ? '1' : '0');

/** What the menu button's `aria-expanded` says: the dock on a wide screen, the drawer on a narrow one. */
export const menuExpanded = (wide, dockOpen, drawerOpen) => (wide ? !!dockOpen : !!drawerOpen);

/** The key combination that shows or hides the column, as shown in a tooltip. */
export const dockShortcutLabel = isMac => (isMac ? '⌘\\' : 'Ctrl+\\');

/** Is this keydown the show/hide shortcut (⌘/Ctrl + \)? */
export const isDockShortcut = e => !!(e && (e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key === '\\');
