// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Pure helpers of the chat: streaming turn state, file → WebSocket messages,
 * conversation grouping, search snippets. No DOM, no fetch, no imports: they
 * run in node for the unit tests (mem0-dashboard/tests/). The one import is
 * another pure helper (steps.js).
 *
 * Wire contract: docs/brain-assist/SPEC.md §1.3 (WebSocket), §13.1 (files),
 * §16 (history).
 */

import { applyStep, applyReasoningDelta } from './steps.js';

// ── one streamed turn ────────────────────────────────────────────────────────
/**
 * Accumulates the server messages of ONE turn. `apply(msg)` returns true when
 * the visible state changed. Messages of another turn are ignored — after a
 * `cancel` the server may still flush a delta of the old turn, and it must not
 * end up in the new bubble.
 */
export class TurnState {
  constructor(turnId) {
    this.turnId = turnId;
    this.text = '';
    this.status = '';
    this.done = false;
    this.cancelled = false;
    this.error = null;          // {code, message}
    this.confirm = null;        // {id, tool, text} (SPEC §13.2)
    this.conversationId = null;
    this.messageId = null;
    this.timings = null;
    this.artifacts = [];        // refs written in this turn (SPEC §18)
    this.steps = [];            // step timeline (SPEC §23)
    this.context = null;        // context usage after the turn (SPEC §34)
    this.condensed = false;     // the server condensed the conversation in this turn
    // SPEC §153.2: when the turn started (this browser's clock; an attached
    // turn moves it back by the server's age of the turn) and whether the
    // latest `status` came after the latest step (it then says more)
    this.startedAt = Date.now();
    this.statusFresh = false;
  }

  /** Milliseconds since the turn started, at `nowMs`. */
  elapsed(nowMs = Date.now()) { return Math.max(0, nowMs - this.startedAt); }

  apply(msg) {
    if (!msg || typeof msg !== 'object') return false;
    if (msg.turn_id !== undefined && msg.turn_id !== '' && msg.turn_id !== this.turnId) return false;
    switch (msg.type) {
      case 'text_delta':
        if (this.done) return false;
        this.text += String(msg.delta ?? '');
        this.status = '';
        return true;
      case 'text_done':
        // The final text is authoritative: it can differ from the sum of the
        // deltas (a tool step that rewrote the answer).
        if (typeof msg.text === 'string' && msg.text) this.text = msg.text;
        this.status = '';
        return true;
      case 'status':
        if (this.done) return false;
        this.status = String(msg.text ?? '');
        this.statusFresh = !!this.status;
        return true;
      case 'step': {
        const s = msg.step;
        const next = applyStep(this.steps, s);
        if (next === this.steps) return false;
        this.steps = next;
        this.statusFresh = false;
        // An interim text moves from the bubble into the timeline — except
        // when replayed on attach: the snapshot text is already without it.
        if (s.kind === 'text' && !msg.replay) this.text = '';
        return true;
      }
      case 'reasoning_delta': {
        // SPEC §37.2: the thought streams into its running step
        const next = applyReasoningDelta(this.steps, msg.id, msg.delta);
        if (next === this.steps) return false;
        this.steps = next;
        return true;
      }
      case 'artifact': {
        const a = msg.artifact;
        if (!a || typeof a !== 'object' || !a.id) return false;
        this.artifacts = this.artifacts.filter(x => x.id !== a.id).concat([a]);
        return true;
      }
      case 'done':
        if (Array.isArray(msg.artifacts) && msg.artifacts.length) {
          for (const a of msg.artifacts) {
            if (a && a.id) this.artifacts = this.artifacts.filter(x => x.id !== a.id).concat([a]);
          }
        }
        this.done = true;
        this.status = '';
        this.cancelled = !!msg.cancelled;
        this.confirm = msg.confirm || null;
        this.conversationId = msg.conversation_id || this.conversationId;
        this.messageId = msg.message_id || this.messageId;
        this.timings = msg.timings || null;
        if (msg.context && typeof msg.context === 'object') this.context = msg.context;
        return true;
      case 'context_condensed':
        // SPEC §34: the older turns became the conversation's summary
        if (this.done) return false;
        this.condensed = true;
        return true;
      case 'turn_started':
        this.conversationId = msg.conversation_id || this.conversationId;
        return false;
      case 'turn_state':
        // Answer to `attach` (SPEC §16.8). Still running: the text written so
        // far replaces ours (we may have missed deltas while disconnected).
        // Finished meanwhile: the turn is over, the caller reloads the page.
        this.conversationId = msg.conversation_id || this.conversationId;
        if (msg.status === 'streaming') {
          if (typeof msg.text === 'string' && msg.text.length >= this.text.length) this.text = msg.text;
          this.status = String(msg.status_text || '');
          this.statusFresh = !!this.status;
          if (Number(msg.age_ms) > 0) this.startedAt = Math.min(this.startedAt, Date.now() - Number(msg.age_ms));
          return true;
        }
        this.done = true;
        this.status = '';
        if (msg.status === 'error' && msg.error !== 'cancelled')
          this.error = { code: String(msg.error || 'internal'), message: '' };
        return true;
      case 'error':
        // An error without turn_id (connection-level) also ends the turn.
        this.error = { code: String(msg.code || 'internal'), message: String(msg.message || '') };
        // file/image errors arrive BEFORE the turn runs and do not end it
        if (/^(file|image)\./.test(this.error.code)) return true;
        this.done = true;
        this.status = '';
        return true;
      default:
        return false;
    }
  }
}

/**
 * SPEC §76.5: a live Deep Research the server starts in the chat on screen
 * (`turn_started` of a `research-…` turn) is shown like our own turn — when
 * no turn of ours is running.
 */
export function adoptsResearchTurn(msg, turn, convId) {
  return !!msg && msg.type === 'turn_started' && typeof msg.turn_id === 'string'
    && isServerTurn(msg.turn_id) && !!convId && msg.conversation_id === convId
    && (!turn || turn.done);
}

/**
 * Turns the SERVER starts in a chat (SPEC §153.1): a live Deep Research
 * (§76.5), the continuation after a background job (`job-`, §151) or after an
 * approval (`approval-`, §26.5). Shown live like our own turn.
 */
export const SERVER_TURN_PREFIXES = ['research-', 'job-', 'approval-'];
export function isServerTurn(turnId) {
  return typeof turnId === 'string' && SERVER_TURN_PREFIXES.some(p => turnId.startsWith(p));
}

/**
 * What a chat on screen does with `GET …/turn` (SPEC §153.1), given the
 * newest seq it shows and whether a turn of its own is running:
 *   {attach, reload, poll}: attach to a turn streaming there, reload the page
 *   (a message it does not show yet), keep polling (work still to deliver).
 */
export function liveCheck(st, shownSeq, busy) {
  const out = { attach: false, reload: false, poll: false };
  if (!st || typeof st !== 'object') return out;
  const streaming = st.status === 'streaming';
  out.attach = streaming && !busy;
  out.reload = !busy && !streaming && Number(st.last_seq) > Number(shownSeq || 0);
  out.poll = streaming || Number(st.bg_pending) > 0;
  return out;
}

/** The newest `seq` of the messages shown (local bubbles have none). */
export function shownSeq(messages) {
  let n = 0;
  for (const m of Array.isArray(messages) ? messages : []) if (Number(m?.seq) > n) n = Number(m.seq);
  return n;
}

/** A short random id for turns (not a secret). */
export function newTurnId() {
  const r = Math.random().toString(36).slice(2, 10);
  return 'w' + Date.now().toString(36) + r;
}

// ── files (SPEC §13.1) ───────────────────────────────────────────────────────
export const FILE_SINGLE_MAX = 512 * 1024;     // ≤ this: one `file` message
export const FILE_CHUNK = 768 * 1024;          // decoded bytes per `file_chunk` (server cap 1 MB)
export const FILE_MAX_BYTES = 50 * 1024 * 1024; // server default FILE_MAX_BYTES
export const FILE_MAX_COUNT = 5;                // server default FILE_MAX_COUNT
// The operator's real limits (SPEC §839.5, sent with the chat registry); the defaults above until the registry loads.
let limits = { files: FILE_MAX_COUNT, bytes: FILE_MAX_BYTES };
/** The limits in force, for the messages that name them: `{files, mb}`. */
export const fileLimits = () => ({ files: limits.files, mb: Math.max(1, Math.round(limits.bytes / 1048576)) });
/** Adopt `registry.attachments` ({max_files, max_bytes}); anything else keeps the defaults. */
export function setFileLimits(a) {
  const files = Number(a && a.max_files), bytes = Number(a && a.max_bytes);
  limits = { files: files >= 1 ? files : FILE_MAX_COUNT, bytes: bytes >= 1 ? bytes : FILE_MAX_BYTES };
}

/** Base64 of a Uint8Array without blowing the call stack on big buffers. */
export function toBase64(bytes) {
  let bin = '';
  const step = 0x8000;
  for (let i = 0; i < bytes.length; i += step)
    bin += String.fromCharCode.apply(null, bytes.subarray(i, i + step));
  return btoa(bin);
}

/**
 * WebSocket messages that carry one file, to be sent BEFORE the `text` of
 * the same turn: one `file` when small, else file_start / file_chunk… / file_end.
 */
export function fileMessages(turnId, name, mime, bytes) {
  const base = { turn_id: turnId };
  if (bytes.length <= FILE_SINGLE_MAX)
    return [{ type: 'file', ...base, name, mime, data_b64: toBase64(bytes) }];
  const out = [{ type: 'file_start', ...base, name, mime, size: bytes.length }];
  for (let i = 0; i < bytes.length; i += FILE_CHUNK)
    out.push({ type: 'file_chunk', ...base, data_b64: toBase64(bytes.subarray(i, i + FILE_CHUNK)) });
  out.push({ type: 'file_end', ...base });
  return out;
}

/** Reasons a set of files cannot be sent, checked client-side first. */
export function checkFiles(files) {
  if (files.length > limits.files) return 'count';
  if (files.some(f => !f.size)) return 'empty';
  if (files.some(f => f.size > limits.bytes)) return 'size';
  return '';
}

/** Human-readable size, locale-independent units (B, KB, MB). */
export function fmtSize(bytes) {
  if (bytes < 1024) return bytes + ' B';
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(bytes < 10240 ? 1 : 0) + ' KB';
  return (bytes / 1024 / 1024).toFixed(1) + ' MB';
}

// ── conversation list ───────────────────────────────────────────────────────
const DAY = 86400;

/**
 * Sidebar groups: pinned first, then by last activity (`updated_at`, epoch
 * seconds). Group keys are i18n suffixes (`chat.group.<key>`).
 */
export function groupConversations(list, nowSec = Date.now() / 1000) {
  const startOfDay = (() => {
    const d = new Date(nowSec * 1000);
    d.setHours(0, 0, 0, 0);
    return d.getTime() / 1000;
  })();
  const groups = [];
  const by = new Map();
  const push = (key, c) => {
    if (!by.has(key)) { const g = { key, items: [] }; by.set(key, g); groups.push(g); }
    by.get(key).items.push(c);
  };
  const pinned = list.filter(c => c.pinned);
  const rest = list.filter(c => !c.pinned);
  for (const c of pinned) push('pinned', c);
  for (const c of rest) {
    const t = Number(c.updated_at) || 0;
    const key = t >= startOfDay ? 'today'
      : t >= startOfDay - DAY ? 'yesterday'
      : t >= startOfDay - 7 * DAY ? 'week'
      : t >= startOfDay - 30 * DAY ? 'month' : 'older';
    push(key, c);
  }
  return groups;
}

// ── search snippets ─────────────────────────────────────────────────────────
const ENT = { '&amp;': '&', '&lt;': '<', '&gt;': '>', '&quot;': '"', '&#39;': "'", '&#x27;': "'" };
const esc = s => String(s).replace(/[&<>"']/g, c =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/**
 * The server sends `snippet` already escaped, with matches in <mark>. It is
 * not trusted as HTML anyway: everything is decoded and escaped again, and
 * only <mark>/</mark> survive.
 */
export function safeSnippet(snippet) {
  return String(snippet ?? '').split(/(<\/?mark>)/).map(part =>
    part === '<mark>' || part === '</mark>' ? part
      : esc(part.replace(/&(amp|lt|gt|quot|#39|#x27);/g, e => ENT[e]))).join('');
}

// ── branches and edits ──────────────────────────────────────────────────────
/** Sibling to switch to (`dir` = -1 / +1), or null at the ends. */
export function siblingTarget(msg, dir) {
  const s = msg && msg.siblings;
  if (!s || !Array.isArray(s.ids)) return null;
  const j = s.index + dir;
  return j >= 0 && j < s.ids.length ? s.ids[j] : null;
}

/** `parent_id` of an edited user message: its parent, or "root" (SPEC §16.2). */
export function editParent(msg) {
  return msg && msg.parent_id ? msg.parent_id : 'root';
}

/** WebSocket URL of the proxied Assist, same origin as the page. */
export function wsUrl(loc, base = '/assist') {
  const proto = loc.protocol === 'https:' ? 'wss:' : 'ws:';
  return proto + '//' + loc.host + base + '/v1/assist/ws';
}

/** File name for an exported conversation. */
export function exportName(title, id) {
  const slug = String(title || '').normalize('NFD').replace(/[̀-ͯ]/g, '')
    .toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 50);
  return (slug || 'conversation-' + String(id || '').slice(0, 8)) + '.md';
}

/**
 * Each message once, by id (the LAST copy wins: it is the newest): a page
 * listed twice must never draw a bubble twice.
 */
export function uniqueById(messages) {
  const last = new Map();
  (messages || []).forEach((m, i) => last.set(m?.id, i));
  if (last.size === (messages || []).length) return messages || [];
  return messages.filter((m, i) => last.get(m?.id) === i);
}

/**
 * An older page put in front of what is shown: messages already shown stay as
 * they are (they may be newer than the page's copy), the rest goes before them.
 */
export function mergeOlder(older, shown) {
  const have = new Set((shown || []).map(m => m.id));
  return uniqueById((older || []).filter(m => !have.has(m.id)).concat(shown || []));
}
