// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Code (SPEC §25) in the web chat: pure helpers, no DOM — unit-tested in
 * node (eri-brain-dashboard/tests/code.test.mjs). Same semantics as the Android
 * app's CodeModel.kt, so the two clients tell a session the same way.
 *
 * The event stream of a session (`GET /v1/code/sessions/{id}/events`, SSE with
 * `id: <seq>`) is replayed from seq 0 when the session opens, then followed
 * live; after a reconnect it resumes from the last seq seen, and `reduce`
 * ignores anything it already applied.
 */
import { applyStep } from './steps.js';
import { fmtMoney, modelLocation, rowOption } from './models.js';
import { reasoningCaps, optionText, levelKey } from './reasoning.js';

export const CONTINUED = 'continued';
export const MAX_TERMINALS = 30;
export const MAX_LINES_PER_FILE = 3000;
/** Approvals of the session itself (not a runner request id). */
export const START = 'start';
export const PR = 'pr';
export const PUBLISH = 'publish';

export const ACTIVE = new Set(['running', 'queued', 'starting', 'waiting_approval']);
export const CLOSED = new Set(['finished', 'discarded', 'denied']);

/** Empty live state of a session. */
/** SPEC §203: the approval is the crash offer («the local model keeps failing: ask an API advisor?»). */
export const ADVISOR_CRASH_TOOL = 'advisor_crash';
export function isAdvisorOffer(p) { return !!p && p.tool === ADVISOR_CRASH_TOOL; }

export function newLive() {
  return {
    seq: 0, status: '', position: null, queueLength: null, turns: [], terminals: [], files: {},
    pending: [], secrets: [], resolved: {}, usage: null, check: null, finished: null, engineStatus: null,
    context: null, workspace: null,
    // SPEC §138: internet after a private read (`net_access` event): {state, by, at} | null
    netAccess: null,
    // SPEC §125: the last model change of the session (`model` event)
    modelChange: null,
    // the engine's context window in use (`context_usage`, the ring in the headline)
    contextUsage: null,
    // code mode (§25.16): the mode after a switch, auto caps, plan
    codeMode: null, auto: null, checkpoints: [], review: null,
    plan: null,
    // what the agent does right now (`activity`, SPEC §90); `receivedAt` = this browser's clock
    activity: null,
  };
}

const str = v => (v === undefined || v === null ? null : String(v));

function withLast(s, f) {
  const turns = s.turns.length ? s.turns.slice() : [newTurn(null)];
  turns[turns.length - 1] = f({ ...turns[turns.length - 1] });
  return { ...s, turns };
}

function newTurn(user, delivery = 'prompt') {
  return { user, delivery, steps: [], text: '', outcome: null, error: null, errorCode: null, checkpoints: [] };
}

const num = v => (Number.isFinite(Number(v)) && v !== null && v !== '' ? Number(v) : 0);

function fileStat(o) {
  if (!o || !o.path) return null;
  return {
    path: String(o.path),
    added: Number.isFinite(o.added) ? o.added : null,
    removed: Number.isFinite(o.removed) ? o.removed : null,
    status: o.status || 'modified',
  };
}

/** `s` with the event `ev` applied (a new object; `s` is not modified). */
export function reduce(s, ev) {
  if (!ev || typeof ev !== 'object') return s;
  const seq = Number(ev.seq) || 0;
  if (seq && seq <= s.seq) return s;            // replayed after a reconnect
  const next = apply(s, ev);
  return seq > next.seq ? { ...next, seq } : next;
}

export function reduceAll(s, events) {
  return (events || []).reduce(reduce, s);
}

function apply(s, ev) {
  switch (ev.type) {
    case 'status': {
      const queued = (ev.status || s.status) === 'queued';
      return { ...s, status: ev.status || s.status,
        position: queued && Number.isFinite(ev.position) ? ev.position : null,
        queueLength: queued && Number.isFinite(ev.length) ? ev.length : null };
    }
    case 'user_message': {
      // a steer / follow-up while a run goes on: the run continues in the new turn
      const turns = s.turns.map(t => (t.outcome === null ? { ...t, outcome: CONTINUED } : t));
      turns.push(newTurn(String(ev.text || ''), ev.delivery || 'prompt'));
      return { ...s, turns };
    }
    case 'text_delta':
      return withLast(s, t => ({ ...t, text: t.text + String(ev.delta || '') }));
    case 'step': {
      const step = ev.step;
      if (!step || typeof step !== 'object') return s;
      return withLast(s, t => ({ ...t, steps: applyStep(t.steps, step), text: step.kind === 'text' ? '' : t.text }));
    }
    case 'terminal': {
      const id = String(ev.tool_call_id || '');
      let command = null;
      for (let i = s.turns.length - 1; i >= 0 && command === null; i--) {
        const st = s.turns[i].steps.find(x => x.id === id);
        if (st) command = st.args || null;
      }
      const out = { id, command, text: String(ev.text || ''), final: ev.final === true };
      const list = s.terminals.slice();
      const i = list.findIndex(x => x.id === id);
      if (i < 0) list.push(out); else list[i] = { ...out, command: out.command || list[i].command };
      return { ...s, terminals: list.slice(-MAX_TERMINALS) };
    }
    case 'file_changed': {
      const f = fileStat(ev);
      return f ? { ...s, files: { ...s.files, [f.path]: f } } : s;
    }
    case 'approval_pending': {
      const p = { request_id: String(ev.request_id || ''), reason: str(ev.reason) || '', tool: str(ev.tool) || '', args: str(ev.args) || '',
        ...(ev.net_session === true ? { net_session: true } : {}) };
      return { ...s, status: 'waiting_approval', pending: s.pending.filter(x => x.request_id !== p.request_id).concat([p]) };
    }
    case 'secret_pending': {
      // design 2026-11-17 §13.2: a card the PERSON fills; the event carries a name and a purpose, never a value
      const q = { request_id: String(ev.request_id || ''), name: str(ev.name) || '', purpose: str(ev.purpose) || '', project: str(ev.project) || '' };
      if (!/^[0-9a-f]{32}$/.test(q.request_id) || !/^[A-Z][A-Z0-9_]{1,63}$/.test(q.name)) return s;
      return { ...s, status: 'waiting_approval', secrets: (s.secrets || []).filter(x => x.request_id !== q.request_id).concat([q]) };
    }
    case 'secret_resolved':
      return { ...s, secrets: (s.secrets || []).filter(x => x.request_id !== String(ev.request_id || '')) };
    case 'approval_resolved': {
      const rid = String(ev.request_id || '');
      return { ...s, pending: s.pending.filter(x => x.request_id !== rid), resolved: { ...s.resolved, [rid]: ev.approved === true } };
    }
    case 'usage': {
      const b = ev.budget && typeof ev.budget === 'object' ? ev.budget : null;
      return { ...s, usage: {
        llm_calls: num(ev.llm_calls), input: num(ev.input), output: num(ev.output), cache_read: num(ev.cache_read),
        prompt_llm_calls: num(ev.prompt_llm_calls), prompt_elapsed_s: num(ev.prompt_elapsed_s),
        budget: b ? { wall_s: num(b.wall_s), max_llm_calls: num(b.max_llm_calls) } : (s.usage && s.usage.budget) || null,
      } };
    }
    case 'context':
      return { ...s, context: { sessions: num(ev.sessions), graph: ev.graph === true, lessons: num(ev.lessons),
        doc: ev.doc === true, chars: num(ev.chars) } };
    case 'context_usage':
      return { ...s, contextUsage: contextUsageOf(ev) };
    case 'workspace':
      return ev.state === 'parked' || ev.state === 'restored' ? { ...s, workspace: ev.state } : s;
    case 'check':
      return { ...s, check: { ok: typeof ev.ok === 'boolean' ? ev.ok : null, rc: ev.rc ?? null, output: String(ev.output || '') } };
    case 'done': {
      const final = typeof ev.text === 'string' && ev.text.trim() ? ev.text : null;
      const out = withLast(s, t => ({
        ...t,
        outcome: ev.status || 'error',
        text: final ?? t.text,
        // the final answer replaces the streamed one: a text step equal to it is not shown twice
        steps: final ? t.steps.filter(x => !(x.kind === 'text' && String(x.text || '').trim() === final.trim())) : t.steps,
        error: str(ev.error),
        errorCode: str(ev.error_code),
        // SPEC §25.22: the risky actions that ran in this turn (the end-of-run summary)
        risky: Array.isArray(ev.risky) ? ev.risky.filter(x => x && typeof x === 'object') : [],
      }));
      const files = Array.isArray(ev.files) ? Object.fromEntries(ev.files.map(fileStat).filter(Boolean).map(f => [f.path, f])) : s.files;
      const status = ['waiting_approval', 'running', 'queued'].includes(s.status) ? 'idle' : s.status;
      const plan = ev.plan && typeof ev.plan === 'object'
        ? (Array.isArray(ev.plan.tasks) ? ev.plan : { ...ev.plan, tasks: (s.plan && s.plan.tasks) || undefined })
        : s.plan;
      const auto = ev.auto && typeof ev.auto === 'object' ? ev.auto : s.auto;
      return { ...out, pending: [], files, status, position: null, queueLength: null, plan, auto, activity: null };
    }
    case 'activity':
      // ephemeral on the server: only the latest is kept; `idle` = nothing to show
      return { ...s, activity: ev.phase && ev.phase !== 'idle' ? { ...ev, receivedAt: activityClock() } : null };
    case 'finished':
      return {
        ...s,
        finished: { action: str(ev.action), branch: str(ev.branch), commit: str(ev.commit), pr_url: str(ev.pr_url) },
        status: ev.action === 'discard' ? 'discarded' : 'finished',
      };
    case 'plan':
      return ev.plan && typeof ev.plan === 'object' ? { ...s, plan: ev.plan } : s;
    case 'mode': {
      const cm = ev.code_mode || ev.to;
      return CODE_MODES.includes(cm) ? { ...s, codeMode: cm } : s;
    }
    case 'net_access':
      return ['on', 'guarded', 'open', 'off'].includes(ev.state)
        ? { ...s, netAccess: { state: ev.state === 'off' ? 'guarded' : ev.state, by: str(ev.by), at: num(ev.at) } } : s;
    case 'plan_review':
      return { ...s, review: { action: str(ev.action), feedback: str(ev.feedback) } };
    case 'auto':
      return ev.auto && typeof ev.auto === 'object' ? { ...s, auto: ev.auto } : s;
    case 'checkpoint': {
      const c = { task: str(ev.task), commit: str(ev.commit), error: str(ev.error) };
      return { ...withLast(s, t => ({ ...t, checkpoints: (t.checkpoints || []).concat([c]) })),
        checkpoints: s.checkpoints.concat([c]) };
    }
    case 'engine_status':
      return { ...s, engineStatus: str(ev.text) };
    case 'model':
      // SPEC §125: the model changed between prompts; the timeline step comes as a `step`
      return ev.model ? { ...s, modelChange: { from: str(ev.from), model: String(ev.model),
        planner_model: str(ev.planner_model) } } : s;
    default:
      return s;
  }
}

/** `{used, window, percent, threshold, estimated, compactions}` of an event or session field, or null. */
export function contextUsageOf(o) {
  if (!o || typeof o !== 'object' || !Number.isFinite(Number(o.window)) || !(Number(o.window) > 0)) return null;
  const n = v => (v === null || v === undefined || v === '' || !Number.isFinite(Number(v)) ? null : Number(v));
  return { used: n(o.used), window: Number(o.window), percent: n(o.percent), threshold: n(o.threshold),
    estimated: o.estimated === true, compactions: n(o.compactions) || 0 };
}

/** The ring's data: the live stream wins, the session (persisted last value) is the fallback. */
export function contextUsage(session, live) {
  return (live && live.contextUsage) || contextUsageOf(session && session.context_usage);
}

/** A compaction (manual or automatic) is running now: the last compaction step is `running`. */
export function compacting(live) {
  const turns = (live && live.turns) || [];
  for (let i = turns.length - 1; i >= 0; i--) {
    const c = turns[i].steps.filter(x => x.kind === 'compaction');
    if (c.length) return c[c.length - 1].status === 'running';
  }
  return false;
}

/** The last turn is still running. */
export function running(s) {
  const t = s.turns[s.turns.length - 1];
  return !!t && t.user !== null && t.outcome === null;
}

/** brain-assist's status wins where the runner knows nothing (start approval, denied, closed). */
export function effectiveStatus(session, live) {
  const st = session?.status || '';
  if (['pending_approval', 'denied', 'finished', 'discarded'].includes(st)) return st;
  if (live?.finished) return live.status;
  return live?.status || st;
}

/**
 * SPEC §28.5: the session was opened without a task and nothing was sent yet —
 * the environment is ready and the first message starts the work.
 */
export function awaitingFirstMessage(session, live) {
  if (!session || session.awaiting_first_message !== true) return false;
  return !(live && Array.isArray(live.turns) && live.turns.some(x => x && x.user));
}

export function isActive(session, live) {
  const st = effectiveStatus(session, live);
  return ACTIVE.has(st) || (running(live) && !CLOSED.has(st));
}

/** The keys waiting for a phone answer: `start`, runner request ids, then `pr` / `publish`. */
export function pendingKeys(session, live, finishKey) {
  const out = [];
  if (effectiveStatus(session, live) === 'pending_approval') out.push(START);
  for (const p of live?.pending || []) out.push(p.request_id);
  if (finishKey) out.push(finishKey === true ? PR : finishKey);
  return out;
}

/**
 * The session's event stream URL. `view=1` only while the page is visible (19/12): the server then shows
 * the session's approvals HERE (no push to the phone) when this login can approve (SPEC §26.3); hidden or
 * closed, the stream goes and the phone gets them after a short grace.
 */
export function eventsUrl(base, id, after, visible) {
  return `${base}/v1/code/sessions/${encodeURIComponent(id)}/events?after=${Number(after) || 0}${visible ? '&view=1' : ''}`;
}

/**
 * The pending cards of the session's conversation (`GET /v1/history/conversations/{cid}/approvals`,
 * cleaned by approvals.js `cleanCard`) matched with what the page shows (19/12):
 * `byKey` = {pending key: card} for the keys linked to an approval id (`session.approvals`), `extra` = the
 * pending cards of this session no key shows (Full-auto, host access, merge…), so they appear too.
 */
export function matchCards(cards, session, keys) {
  const map = (session && session.approvals) || {};
  const pending = (cards || []).filter(c => c && c.id && c.status === 'pending');
  const byKey = {};
  const used = new Set();
  for (const k of keys || []) {
    const c = pending.find(x => x.id === map[k]);
    if (c) { byKey[k] = c; used.add(c.id); }
  }
  const mine = new Set(Object.values(map));
  const extra = pending.filter(c => !used.has(c.id) && mine.has(c.id));
  return { byKey, extra };
}

/**
 * What to show for one approval: 'preparing' (not linked yet), 'waiting' (on
 * the approver phone), 'decided', and (19/12) 'approvable' when the server gave
 * THIS login the card with its nonce (`card.canApprove`: the owner's web or
 * desktop login, SPEC §26.3): Approve / Deny here, after an explicit confirmation.
 */
export function approvalView(approvalId, request, nowMs, card = null) {
  if (!approvalId) return { state: 'preparing' };
  if (card && card.id === approvalId && card.canApprove && card.nonce && card.status === 'pending'
      && !(card.expires && card.expires * 1000 <= nowMs)) {
    return { state: 'approvable', id: approvalId, expires: card.expires || 0, card };
  }
  if (!request) return { state: 'waiting', id: approvalId };
  if (request.status && request.status !== 'pending') return { state: 'decided', status: request.status, id: approvalId };
  if (request.expires && request.expires * 1000 <= nowMs) return { state: 'decided', status: 'expired', id: approvalId };
  return { state: 'waiting', id: approvalId, expires: request.expires || 0 };
}

/**
 * Connections a draft PR (`pr`) or a new repository (`publish`) can go to,
 * from `GET /v1/code/capabilities` (`{providers: {github: {usable, push, pr,
 * create_repo, connections: [{id, label, login, web_url}]}, …}}`; 404 = none):
 * `[{provider, id, label, login, web_url}]`.
 */
export function forgeTargets(caps, action) {
  const out = [];
  for (const [provider, c] of Object.entries((caps && caps.providers) || {})) {
    if (!c || !c.usable || !c.push || !(action === 'publish' ? c.create_repo : c.pr)) continue;
    // the install's GitHub App (`id: "app"`) pushes and opens PRs, it does not create repositories (SPEC §88)
    // nor does «Connetti GitHub» (`app: true`, SPEC §89)
    for (const k of c.connections || []) if (!(action === 'publish' && (k.id === 'app' || k.app))) out.push({ provider, ...k });
  }
  return out;
}

/** The forge action of a session's mode: `pr` (branch), `publish` (new project), null. */
export function forgeAction(mode) {
  return mode === 'worktree' ? PR : mode === 'new' ? PUBLISH : null;
}

/** The server offers `action` in `mode` (true when it does not say). */
export function offers(caps, mode, action) {
  const list = caps && caps.finish_actions && caps.finish_actions[mode];
  return Array.isArray(list) ? list.includes(action) : true;
}

/** A slug the server accepts for a new project. */
export function slugify(raw) {
  return String(raw || '').trim().toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 63);
}

export function validSlug(s) {
  return /^[a-z0-9][a-z0-9-]{0,62}$/.test(String(s || ''));
}

/** Seconds since `epochSeconds`. */
export function ago(epochSeconds, nowMs) {
  return Math.max(0, Math.floor(nowMs / 1000 - (Number(epochSeconds) || 0)));
}

/**
 * The «agents at work» strip of the Code home: the sessions that run, queue or wait for an approval, from the list the
 * home already loaded (no extra request). Terminal-mirrored sessions (`cli`) are left out: they are read-only copies.
 * Waiting first, then running, then queued; at most `max` tiles, the true counts kept. `null` when nothing is active.
 */
export function stripView(sessions, nowMs, max = 6) {
  const rank = st => (st === 'waiting_approval' ? 0 : st === 'running' || st === 'starting' ? 1 : 2);
  const act = (Array.isArray(sessions) ? sessions : []).filter(x => x && x.id && ACTIVE.has(x.status) && x.origin !== 'cli' && !x.cli);
  if (!act.length) return null;
  act.sort((a, b) => rank(a.status) - rank(b.status) || (b.updated || 0) - (a.updated || 0));
  const n = k => act.filter(x => rank(x.status) === k).length;
  return { running: n(1), waiting: n(0), queued: n(2), total: act.length,
    tiles: act.slice(0, max).map(x => ({ id: x.id, title: x.title || x.path || String(x.id).slice(0, 8), status: x.status,
      branch: x.branch || '', ago: ago(x.updated, nowMs) })), more: Math.max(0, act.length - max) };
}

// ── P3: queue, budget, cost, context, errors, maintenance ──────────────────

/** `{position, length}` while the session waits for its turn, else null. */
export function queueView(session, live) {
  const st = effectiveStatus(session, live);
  if (st !== 'queued') return null;
  const q = (session && session.queue) || {};
  const position = live && Number.isFinite(live.position) ? live.position : Number.isFinite(q.position) ? q.position : null;
  const length = live && Number.isFinite(live.queueLength) ? live.queueLength : Number.isFinite(q.length) ? q.length : null;
  if (position === null) return null;
  return { position, length: length !== null && length >= position ? length : null };
}

/** `190` → `3:10`; `3700` → `1:01:40`. */
export function fmtDuration(seconds) {
  const s = Math.max(0, Math.floor(Number(seconds) || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const ss = String(s % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
}

/** `45210` → `45k`, `1250000` → `1.3M`, `900` → `900`. */
export function fmtTokens(n) {
  const v = Math.max(0, Number(n) || 0);
  if (v >= 1e6) return `${(v / 1e6).toFixed(v >= 1e7 ? 0 : 1).replace(/\.0$/, '')}M`;
  if (v >= 1000) return `${Math.round(v / 1000)}k`;
  return String(Math.round(v));
}

/**
 * The budget bar of the prompt running now: live `usage` events win, the
 * session object (`budget`, `usage`) is the fallback. Null when no limit is known.
 * `pct` is the fullest of the two limits (calls, wall clock), 0..100.
 */
export function budgetView(session, live) {
  const u = (live && live.usage) || null;
  const sb = (session && session.budget) || null;
  const su = (session && session.usage) || null;
  const b = (u && u.budget) || sb;
  const maxCalls = num(b && b.max_llm_calls);
  const wall = num(b && b.wall_s);
  if (!maxCalls && !wall) return null;
  const calls = u ? num(u.prompt_llm_calls) : num(sb && sb.prompt_llm_calls);
  const elapsed = u ? num(u.prompt_elapsed_s) : num(sb && sb.prompt_elapsed_s);
  const tok = u || su || {};
  const tokens = num(tok.input) + num(tok.output);
  const callsPct = maxCalls ? Math.min(100, (calls / maxCalls) * 100) : 0;
  const wallPct = wall ? Math.min(100, (elapsed / wall) * 100) : 0;
  return { calls, maxCalls, elapsed, wall, tokens, pct: Math.round(Math.max(callsPct, wallPct)),
    text: [maxCalls ? `LLM ${calls}/${maxCalls}` : '', wall ? `${fmtDuration(elapsed)} / ${fmtDuration(wall)}` : '',
      tokens ? `${fmtTokens(tokens)} token` : ''].filter(Boolean).join(' · ') };
}

/** The estimated cost of a session (`{amount, currency}`) as text, or ''. */
export function costText(session, lang) {
  const c = session && session.cost;
  if (!c || !Number.isFinite(Number(c.amount))) return '';
  return (c.estimated === false ? '' : '≈ ') + fmtMoney(c.amount, c.currency, lang);
}

/**
 * What project context the agent got at start (session.memory or the
 * `context` event): translation keys + params, e.g. «2 sessioni · grafo · 1 lezione».
 */
export function contextParts(memory) {
  const m = memory || null;
  if (!m) return [];
  const out = [];
  if (num(m.sessions)) out.push({ key: 'tab.chat.code.context.sessions', params: { count: num(m.sessions) } });
  if (m.graph) out.push({ key: 'tab.chat.code.context.graph', params: {} });
  if (num(m.lessons)) out.push({ key: 'tab.chat.code.context.lessons', params: { count: num(m.lessons) } });
  if (m.doc) out.push({ key: 'tab.chat.code.context.doc', params: {} });
  return out;
}

/** Error codes of ERI Code (HTTP `error.code` and `done.error_code`) → translation key. */
export const ERROR_KEYS = {
  'code.disk_low': 'tab.chat.code.err.disk_low',
  'code.runner_down': 'tab.chat.code.err.runner_down',
  'code.not_configured': 'tab.chat.code.err.not_configured',
  'code.state': 'tab.chat.code.err.state',
  'code.model': 'tab.chat.code.err.model',
  'code.budget_exceeded': 'tab.chat.code.err.budget_exceeded',
  'models.budget_exceeded': 'tab.chat.code.err.budget_exceeded',
  'code.forbidden': 'tab.chat.code.err.forbidden',
  'engine.exit': 'tab.chat.code.err.engine_exit',
  'sandbox.network': 'tab.chat.code.err.sandbox_network',
  'sandbox.start': 'tab.chat.code.err.sandbox_start',
  'disk.low': 'tab.chat.code.err.disk_low',
  'workspace.missing': 'tab.chat.code.err.workspace_missing',
  'runner.restart': 'tab.chat.code.err.runner_restart',
  'budget.calls': 'tab.chat.code.err.budget_calls',
  'budget.wall': 'tab.chat.code.err.budget_wall',
  'stall': 'tab.chat.code.err.stall',
  'loop': 'tab.chat.code.err.loop',
  'model.error': 'tab.chat.code.err.model_error',
  'context.exceeded': 'tab.chat.code.err.context_exceeded',
  'session.busy': 'tab.chat.code.err.session_busy',
  'compact.empty': 'tab.chat.code.err.compact_empty',
  'compact.already': 'tab.chat.code.err.compact_already',
  'compact.failed': 'tab.chat.code.err.compact_failed',
  'compact.timeout': 'tab.chat.code.err.compact_failed',
  'compact.aborted': 'tab.chat.code.err.compact_failed',
  'compact.context': 'tab.chat.code.err.context_exceeded',
  // ERI Code in a work space (SPEC §55, §56)
  'code.space_forbidden': 'tab.chat.code.err.space_forbidden',
  'code.project_required': 'tab.chat.code.err.project_required',
  'code.not_primary': 'tab.chat.code.err.not_primary',
  'code.mode_work': 'tab.chat.code.err.mode_work',
  'code.personal_only': 'tab.chat.code.err.personal_only',
  'code.manage_forbidden': 'tab.chat.code.err.manage_forbidden',
  'code.work_only': 'tab.chat.code.err.work_only',
  'code.project_not_found': 'tab.chat.code.err.project_not_found',
  'code.permission_gone': 'tab.chat.code.err.permission_gone',
  'space.member_gone': 'tab.chat.code.err.member_gone',
  // `!<command>` owner-direct exec (SPEC §27.10). `code.direct_exec_forbidden`
  // is deliberately NOT mapped here: its message is the specific reason
  // (hostops.forbidden_reason), more useful shown as-is than generalised.
  'code.direct_exec_space': 'tab.chat.code.err.direct_exec_space',
  'code.direct_exec_owner': 'tab.chat.code.err.direct_exec_owner',
  'code.direct_exec_host_off': 'tab.chat.code.err.direct_exec_host_off',
};

/** The translation key of a code, or null (unknown codes: show the server's message). */
export function errorKey(code) {
  return Object.prototype.hasOwnProperty.call(ERROR_KEYS, code) ? ERROR_KEYS[code] : null;
}

/** «Riprendi» makes sense: the server says so, or the last turn did not end well. */
export function canResume(session, live) {
  if (isActive(session, live)) return false;
  if (CLOSED.has(effectiveStatus(session, live))) return false;
  if (session && session.resumable === true) return true;
  const last = live && live.turns[live.turns.length - 1];
  return !!last && !!last.outcome && last.outcome !== 'ok' && last.outcome !== CONTINUED;
}

/** The worktree was archived by the cleanup and comes back with the next message. */
export function isParked(session, live) {
  if (live && live.workspace) return live.workspace === 'parked';
  return !!(session && session.parked);
}

export const MAINTENANCE_ACTIONS = ['park', 'delete', 'needs_approval', 'skip_dirty'];

/**
 * `GET /v1/code/maintenance` → what the panel draws: disk line, and the stale
 * worktrees with the translation key of what the cleanup will do to each.
 */
export function maintenanceView(m) {
  const d = (m && m.disk) || {};
  const disk = Number.isFinite(Number(d.free_gb)) ? {
    free: num(d.free_gb), total: num(d.total_gb), min: num(d.min_free_gb),
    ok: d.ok !== false, pct: num(d.total_gb) ? Math.round((1 - num(d.free_gb) / num(d.total_gb)) * 100) : null,
  } : null;
  const stale = ((m && m.stale) || []).filter(x => x && x.id).map(x => {
    const action = MAINTENANCE_ACTIONS.includes(x.action) ? x.action : 'skip_dirty';
    return { id: String(x.id), title: x.title || x.path || String(x.id).slice(0, 8), branch: x.branch || '',
      age: num(x.age_days), dirty: !!x.dirty, unpushed: num(x.unpushed), action,
      key: `tab.chat.code.maint.action.${action}`, selectable: action === 'needs_approval' };
  });
  const gc = (m && m.gc) || {};
  return { disk, stale, gc: { days: num(gc.days), enabled: gc.enabled !== false, lastRun: gc.last_run || null,
    lastResult: gc.last_result || null } };
}

/** The body of POST /v1/code/maintenance/gc: only the rows that need approval may be listed. */
export function gcBody(view, selectedIds) {
  const ok = new Set((view && view.stale || []).filter(x => x.selectable).map(x => x.id));
  const ids = [...new Set(selectedIds || [])].filter(id => ok.has(id));
  return ids.length ? { delete_branches: ids } : {};
}

/** The result of a gc: `{pending}` (phone approval) or the counts. */
export function gcResult(r) {
  if (r && r.status === 'approval_pending') return { pending: true, approvalId: r.approval_id || '' };
  return { pending: false, parked: ((r && r.parked) || []).length, deleted: ((r && r.deleted) || []).length,
    skipped: ((r && r.skipped) || []).length };
}

// ── SSE ─────────────────────────────────────────────────────────────────────

/**
 * Incremental Server-Sent Events parser: feed text chunks, get back
 * `{type:'event', id, data}` and `{type:'ping'}` items.
 */
export class SseParser {
  constructor() { this.buf = ''; this.data = []; this.id = null; }

  push(chunk) {
    this.buf += chunk;
    const out = [];
    let i;
    while ((i = this.buf.indexOf('\n')) >= 0) {
      const line = this.buf.slice(0, i).replace(/\r$/, '');
      this.buf = this.buf.slice(i + 1);
      const r = this.line(line);
      if (r) out.push(r);
    }
    return out;
  }

  line(line) {
    if (line === '') {
      if (!this.data.length) { this.id = null; return null; }
      const ev = { type: 'event', id: this.id, data: this.data.join('\n') };
      this.data = []; this.id = null;
      return ev;
    }
    if (line.startsWith(':')) return line.startsWith(': ping') ? { type: 'ping' } : null;
    const k = line.indexOf(':');
    const field = k < 0 ? line : line.slice(0, k);
    const value = k < 0 ? '' : line.slice(k + 1).replace(/^ /, '');
    if (field === 'data') this.data.push(value);
    else if (field === 'id') this.id = value;
    return null;
  }
}

// ── diff ────────────────────────────────────────────────────────────────────

const HUNK = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/;

/**
 * A git unified diff → files: `{path, oldPath, status, added, removed, binary,
 * lines: [{kind: add|del|ctx|hunk|meta, text, oldNo, newNo}], hidden}`.
 */
export function parseDiff(text) {
  const out = [];
  let cur = null;
  let inHunk = false;
  let oldNo = 0;
  let newNo = 0;
  const add = l => { if (cur.lines.length < MAX_LINES_PER_FILE) cur.lines.push(l); else cur.hidden++; };
  for (const raw of String(text || '').split('\n')) {
    const line = raw.replace(/\r$/, '');
    if (line.startsWith('diff --git ')) {
      const m = /^diff --git a\/(.+) b\/(.+)$/.exec(line);
      cur = { path: m ? m[2] : line.slice(11), oldPath: m ? m[1] : null, status: 'modified', added: 0, removed: 0,
        binary: false, lines: [], hidden: 0 };
      out.push(cur);
      inHunk = false;
      continue;
    }
    if (!cur) continue;
    if (!inHunk || line.startsWith('@@')) {
      if (line.startsWith('new file mode')) { cur.status = 'added'; continue; }
      if (line.startsWith('deleted file mode')) { cur.status = 'deleted'; continue; }
      if (line.startsWith('rename from ')) { cur.status = 'renamed'; cur.oldPath = line.slice(12); continue; }
      if (line.startsWith('rename to ')) { cur.path = line.slice(10); continue; }
      if (line.startsWith('Binary files ')) { cur.binary = true; continue; }
      if (line.startsWith('--- ')) { if (line.slice(4) === '/dev/null') cur.status = 'added'; continue; }
      if (line.startsWith('+++ ')) {
        const p = line.slice(4);
        if (p === '/dev/null') { cur.status = 'deleted'; cur.path = cur.oldPath || cur.path; } else cur.path = p.replace(/^b\//, '');
        continue;
      }
      if (line.startsWith('@@')) {
        const m = HUNK.exec(line);
        oldNo = m ? Number(m[1]) : 0;
        newNo = m ? Number(m[2]) : 0;
        inHunk = true;
        add({ kind: 'hunk', text: line });
        continue;
      }
      if (!inHunk) continue;
    }
    if (line.startsWith('+')) { add({ kind: 'add', text: line.slice(1), newNo: newNo++ }); cur.added++; }
    else if (line.startsWith('-')) { add({ kind: 'del', text: line.slice(1), oldNo: oldNo++ }); cur.removed++; }
    else if (line.startsWith(' ')) add({ kind: 'ctx', text: line.slice(1), oldNo: oldNo++, newNo: newNo++ });
    else if (line !== '') add({ kind: 'meta', text: line });
  }
  return out;
}

// ── code modes (SPEC §25.16): classic · plan · semi_auto · full_auto ────────

/** The four code modes, replacing session_mode and permission_mode. */
export const CODE_MODES = ['classic', 'plan', 'semi_auto', 'full_auto'];
/** Auto modes that need a cap and approval flow. */
export const AUTO_MODES = new Set(['semi_auto', 'full_auto']);
/** Modes driven by an OpenSpec change (they need a git workspace). */
export const PLANNED = new Set(['plan']);

export const PLAN_STATES = ['exploring', 'proposed', 'revising', 'approved', 'applying', 'blocked', 'verifying',
  'archived', 'failed', 'rejected'];
const PLAN_TONE = { exploring: 'run', proposed: 'wait', revising: 'run', approved: 'run', applying: 'run',
  blocked: 'wait', verifying: 'run', archived: 'done', failed: 'bad', rejected: 'bad' };

/** The code mode of a session (live wins over session); maps old fields. */
export function codeModeOf(session, live) {
  const lm = live && live.codeMode;
  if (CODE_MODES.includes(lm)) return lm;
  const sm = session && session.code_mode;
  if (CODE_MODES.includes(sm)) return sm;
  // Map old fields: session_mode plan/task → plan; permission_mode bypass → full_auto;
  // auto (either field) → semi_auto; permission plan → plan; else classic
  const sess = session || {};
  const perm = sess.permission_mode;
  if (perm === 'bypass') return 'full_auto';
  if (perm === 'plan') return 'plan';
  if (perm === 'auto' || sess.session_mode === 'auto') return 'semi_auto';
  if (sess.session_mode === 'plan' || sess.session_mode === 'task') return 'plan';
  return 'classic';
}

/** The modes a session offers (e.g. ['classic','plan','semi_auto'] or + 'full_auto'). */
export function codeModeOptions(session) {
  const o = session && Array.isArray(session.code_modes) ? session.code_modes : null;
  const list = (o || ['classic', 'plan', 'semi_auto']).filter(m => CODE_MODES.includes(m));
  return list.length ? list : ['classic', 'plan', 'semi_auto'];
}

/** A switch to semi_auto (from not in AUTO_MODES) or to full_auto (from anything else) needs confirmation. */
export function modeNeedsConfirm(from, to) {
  if (to === 'full_auto' && from !== 'full_auto') return true;
  if (to === 'semi_auto' && !AUTO_MODES.has(from)) return true;
  return false;
}

/** The body of POST /v1/code/sessions/{id}/mode for a code mode switch. */
export function modeSwitchBody(to, { planTasks, openspecInit, confirmed } = {}) {
  const out = { code_mode: to };
  if (to === 'plan' && planTasks) out.plan_tasks = true;
  if (openspecInit) out.openspec_init = true;
  if (confirmed) out.confirmed = true;
  return out;
}

/** Legacy: the session mode is still stored as `session_mode` in old format. Maps to code_mode. */
export function sessionModeOf(session, live) {
  return codeModeOf(session, live);
}

/** Plan mode needs a git workspace: not available with workspace mode `direct`. */
export function modeAvailable(codeMode, workspaceMode) {
  return !(codeMode === 'plan' && workspaceMode === 'direct');
}

/**
 * Consent to create `openspec/` is needed for plan when the project does
 * not use OpenSpec yet (or is unknown), and always for a new project.
 */
export function openspecConsentNeeded(codeMode, workspaceMode, project) {
  if (codeMode !== 'plan') return false;
  if (workspaceMode === 'new') return true;
  return !(project && project.openspec === true);
}

/** `{specs}` when plan mode and the project already uses OpenSpec, else null. */
export function openspecNote(codeMode, workspaceMode, project) {
  if (codeMode !== 'plan' || workspaceMode === 'new' || !project || project.openspec !== true) return null;
  return { specs: num(project.openspec_specs) };
}

/** The mode part of a new session is complete. */
export function modeReady(form, project) {
  const cm = form && form.codeMode;
  if (!CODE_MODES.includes(cm)) return false;
  if (!modeAvailable(cm, form && form.mode)) return false;
  if (openspecConsentNeeded(cm, form && form.mode, project) && !(form && form.openspecInit)) return false;
  return true;
}

/** The code-mode fields of POST /v1/code/sessions. */
export function modeFields(form, project, confirmed) {
  const cm = form && form.codeMode;
  const out = { code_mode: cm || 'classic' };
  if (cm === 'plan' && form && form.planTasks) out.plan_tasks = true;
  if (openspecConsentNeeded(cm, form && form.mode, project) && form && form.openspecInit) out.openspec_init = true;
  if (AUTO_MODES.has(cm)) out.auto_confirmed = confirmed === true;
  return out;
}


/** The body of POST …/plan/review, or null (revise needs feedback). */
export function reviewBody(action, feedback) {
  const fb = String(feedback || '').trim();
  if (action === 'revise') return fb ? { action, feedback: fb } : null;
  if (action === 'approve' || action === 'reject') return { action, feedback: fb };
  return null;
}

export function planStateKey(state) {
  return PLAN_STATES.includes(state) ? `tab.chat.code.plan.state.${state}` : 'tab.chat.code.plan.state.none';
}

export function planStateTone(state) {
  return PLAN_TONE[state] || 'idle';
}

/** The plan now: the live `plan` event wins; a summary without tasks keeps the tasks known. */
export function planOf(session, live) {
  const lp = live && live.plan;
  const sp = session && session.plan;
  if (!lp) return sp || null;
  if (Array.isArray(lp.tasks)) return lp;
  const tasks = (sp && Array.isArray(sp.tasks) && sp.tasks) || [];
  return { ...lp, tasks };
}

/** `{done, total, pct}` of a plan (counts from the server, else from the tasks). */
export function planProgress(plan) {
  if (!plan) return { done: 0, total: 0, pct: 0 };
  const tasks = Array.isArray(plan.tasks) ? plan.tasks : [];
  const total = Number.isFinite(Number(plan.total)) && plan.total !== null ? num(plan.total) : tasks.length;
  const done = Number.isFinite(Number(plan.done)) && plan.done !== null ? num(plan.done) : tasks.filter(x => x && x.done).length;
  const d = Math.min(done, total);
  return { done: d, total, pct: total ? Math.round((d / total) * 100) : 0 };
}

/** Tasks grouped by `section`, in order: `[{section, tasks: [{id, text, done, current}]}]`. */
export function planSections(plan) {
  const out = [];
  const cur = plan && plan.current !== undefined && plan.current !== null ? String(plan.current) : null;
  for (const x of (plan && Array.isArray(plan.tasks) ? plan.tasks : [])) {
    if (!x) continue;
    const section = String(x.section || '');
    let g = out[out.length - 1];
    if (!g || g.section !== section) { g = { section, tasks: [] }; out.push(g); }
    g.tasks.push({ id: String(x.id ?? ''), text: String(x.text || ''), done: x.done === true,
      current: cur !== null && String(x.id) === cur });
  }
  return out;
}

/** Approve / revise / reject are offered: a proposed plan in Plan mode. */
export function canReview(sessionMode, plan) {
  return normMode(sessionMode) === 'plan' && !!plan && plan.state === 'proposed';
}

/** The verify results as rows: `[{kind: check|validate|review, ok, text}]`. */
export function verifyRows(plan) {
  const v = plan && plan.verify;
  if (!v || typeof v !== 'object') return [];
  const out = [];
  if (v.check) out.push({ kind: 'check', ok: v.check.ok === true ? true : v.check.ok === false ? false : null,
    text: String(v.check.output || ''), rc: v.check.rc ?? null });
  if (v.validate) out.push({ kind: 'validate', ok: v.validate.ok === true ? true : v.validate.ok === false ? false : null,
    text: String(v.validate.output || '') });
  if (v.review) out.push({ kind: 'review', ok: v.review.ok === true ? true : v.review.ok === false ? false : null,
    text: String(v.review.text || '') });
  return out;
}

/** Plan documents (GET …/plan `docs`) as sections to show: `[{key, title?, text}]`. */
export function planDocs(docs) {
  if (!docs || typeof docs !== 'object') return [];
  const out = [];
  for (const k of ['proposal', 'design', 'tasks']) {
    if (typeof docs[k] === 'string' && docs[k].trim()) out.push({ key: k, text: docs[k] });
  }
  const specs = Array.isArray(docs.specs) ? docs.specs.filter(s => s && String(s.text || '').trim()) : [];
  if (specs.length) out.push({ key: 'specs', specs: specs.map(s => ({ path: String(s.path || ''), text: String(s.text) })) });
  return out;
}

/**
 * Auto caps usage from the session's `auto` (or `done.auto`):
 * `{calls, maxCalls, min, maxMin, failures, maxFailures, approved, pct}` or null.
 */
export function autoView(session, live) {
  const a = (live && live.auto) || (session && session.auto);
  if (!a || typeof a !== 'object') return null;
  const caps = a.caps || {};
  const used = a.used || {};
  const maxCalls = num(caps.llm_calls);
  const maxWall = num(caps.wall_s);
  const maxFailures = num(caps.failures);
  const calls = num(used.llm_calls);
  const wall = num(used.wall_s);
  const failures = num(used.failures);
  const pcts = [maxCalls ? calls / maxCalls : 0, maxWall ? wall / maxWall : 0, maxFailures ? failures / maxFailures : 0];
  return { calls, maxCalls, min: Math.floor(wall / 60), maxMin: Math.round(maxWall / 60), failures, maxFailures,
    approved: num(used.auto_approved), pct: Math.min(100, Math.round(Math.max(...pcts) * 100)) };
}

/** `checkpoint {task, commit, error?}` → chip text parts. */
export function checkpointText(c) {
  if (!c) return '';
  return [c.task ? String(c.task) : '', c.commit ? String(c.commit).slice(0, 7) : ''].filter(Boolean).join(' · ');
}

Object.assign(ERROR_KEYS, {
  'auto.cap_wall': 'tab.chat.code.err.cap_wall',
  'auto.cap_calls': 'tab.chat.code.err.cap_calls',
  'auto.cap_failures': 'tab.chat.code.err.cap_failures',
  'auto.paused_failures': 'tab.chat.code.err.paused',
  'code.auto_confirm': 'tab.chat.code.err.auto_confirm',
  'code.mode_full_auto': 'tab.chat.code.err.mode_full_auto',
  'code.openspec_consent': 'tab.chat.code.err.openspec_consent',
  'code.mode_busy': 'tab.chat.code.err.mode_busy',
  'code.plan_feedback': 'tab.chat.code.err.plan_feedback',
  'code.plan_state': 'tab.chat.code.err.plan_state',
  'code.plan_busy': 'tab.chat.code.err.plan_busy',
  'code.plan_none': 'tab.chat.code.err.plan_none',
});

// ── live activity (SPEC §90) ────────────────────────────────────────────────

let activityClock = () => Date.now();
/** Tests pin the clock the `activity` event is stamped with. */
export function setActivityClock(f) { activityClock = typeof f === 'function' ? f : () => Date.now(); }

/** Milliseconds spent in the phase at `nowMs` (server's `elapsed_ms` + this browser's time since). */
export function activityElapsed(a, nowMs) {
  if (!a) return 0;
  return Math.max(0, (Number(a.elapsed_ms) || 0) + Math.max(0, nowMs - (Number(a.receivedAt) || nowMs)));
}

/** `400` → `0.4 s`, `12300` → `12 s`, `75000` → `1:15`. */
export function fmtElapsed(ms) {
  const v = Math.max(0, Number(ms) || 0);
  if (v < 10000) return `${(Math.round(v / 100) / 10).toString()} s`;
  if (v < 60000) return `${Math.floor(v / 1000)} s`;
  return fmtDuration(v / 1000);
}

/** `950` → `950`, `1234` → `1.2k`, `15098` → `15k` (one decimal under 10k). */
export function fmtTok(n) {
  const v = Math.max(0, Number(n) || 0);
  if (v >= 1000 && v < 10000) return `${(Math.round(v / 100) / 10).toString()}k`;
  return fmtTokens(v);
}

export function fmtRate(tps) {
  const v = Number(tps) || 0;
  return `${v < 10 ? Math.round(v * 10) / 10 : Math.round(v)} tok/s`;
}

const ORB = { generating: 'speaking', model_error: 'error', retrying: 'error', tool: 'listening',
  queued: 'idle', waiting_turn: 'idle', model_busy: 'idle', waiting_approval: 'idle' };

/** The orb's mode for a phase: thinking while the model works, speaking while it writes. */
export function activityOrb(a) { return (a && ORB[a.phase]) || 'thinking'; }

/** The previous model call in one line: `↑15k (15k cache) · ↓193 · ttft 1.9 s · 59 tok/s`. */
export function lastCallText(l) {
  if (!l) return '';
  const out = [];
  if (Number.isFinite(l.prompt)) out.push(`↑${fmtTok(l.prompt)}${l.cached > 0 ? ` (${fmtTok(l.cached)} cache)` : ''}`);
  if (Number.isFinite(l.completion)) out.push(`↓${fmtTok(l.completion)}`);
  if (Number.isFinite(l.ttft_ms)) out.push(`ttft ${fmtElapsed(l.ttft_ms)}`);
  if (Number.isFinite(l.tps)) out.push(fmtRate(l.tps));
  return out.join(' · ');
}

/**
 * The live line as data: `{orb, title: {key, params}, elapsed, numbers: [string|{key, params}]}`.
 * Pure: the page translates the keys (`tab.chat.code.activity.<key>`).
 */
export function activityView(a, nowMs) {
  if (!a || !a.phase) return null;
  const l = a.llm || {};
  const elapsed = activityElapsed(a, nowMs);
  const nums = [];
  let title = { key: a.phase, params: {} };
  switch (a.phase) {
    case 'queued': {
      if (Number.isFinite(a.position) && a.position > 0) {
        title = { key: 'queued_pos', params: { n: a.position, total: Math.max(a.length || a.position, a.position) } };
      }
      const first = Array.isArray(a.ahead) && a.ahead[0];
      if (first) nums.push({ key: 'ahead_first', params: { who: first.own && first.title ? `«${first.title}»` : null, running: first.state === 'running' } });
      break;
    }
    case 'loading_model': title = { key: 'loading_model', params: { model: l.loading || l.upstream || l.model || '' } }; break;
    case 'waiting_turn': if (Number.isFinite(l.interactive)) nums.push({ key: 'turns', params: { n: l.interactive } }); break;
    case 'model_busy':
      if (l.slots) nums.push({ key: 'slots', params: { busy: l.slots.busy, total: l.slots.total } });
      break;
    case 'prefill': {
      const p = l.prefill || {};
      if (Number.isFinite(p.done)) nums.push(`${fmtTok(p.done)}${Number.isFinite(p.total) ? `/${p.estimated ? '~' : ''}${fmtTok(p.total)}` : ''} tok`);
      if (p.rate > 0) nums.push(fmtRate(p.rate));
      if (l.slots && l.slots.total > 1) nums.push({ key: 'slots', params: { busy: l.slots.busy, total: l.slots.total } });
      break;
    }
    case 'thinking':
    case 'generating': {
      if (Number.isFinite(l.tps)) nums.push(fmtRate(l.tps));
      const n = (Number(l.tokens) || 0) + (Number(l.think_tokens) || 0);
      if (n > 0) nums.push(`${fmtTok(n)} tok`);
      if (Number.isFinite(l.ttft_ms)) nums.push(`ttft ${fmtElapsed(l.ttft_ms)}`);
      break;
    }
    case 'tool':
      title = { key: 'tool', params: { tool: a.tool || '' } };
      if (a.args) nums.push(`$ ${a.args}`);
      break;
    case 'waiting_approval': if (a.args) nums.push(`$ ${a.args}`); break;
    case 'retrying': {
      title = { key: 'retrying', params: { n: a.attempt || 1, max: a.max || 1 } };
      const left = (Number(a.delay_ms) || 0) - elapsed;
      if (left > 0) nums.push({ key: 'retry_in', params: { t: fmtElapsed(left) } });
      if (a.error) nums.push(String(a.error));
      break;
    }
    case 'model_error': if (l.error && l.error.status) nums.push(`HTTP ${l.error.status}`); break;
    case 'processing': case 'requesting': case 'starting': case 'compacting':
      if (l.last) nums.push(lastCallText(l.last));
      break;
    default: title = { key: 'requesting', params: {} };
  }
  // SPEC §195: the headlines of a long reasoning (what the model is working on), the newest few
  const lines = Array.isArray(l.lines) ? l.lines.filter(x => typeof x === 'string' && x.trim()).slice(-4) : [];
  return { orb: activityOrb(a), title, elapsed: fmtElapsed(elapsed), numbers: nums.filter(Boolean), lines };
}

/**
 * Internet after a private read (SPEC §138): 'on' (allowed for the session),
 * 'guarded' (every outbound request asks), 'open' or null (nothing to say).
 * The live event wins over the session's last state.
 */
export function netState(session, live) {
  const n = (live && live.netAccess) || (session && session.net_access) || null;
  return n && ['on', 'guarded', 'open'].includes(n.state) ? n.state : null;
}

/** The welcome banner's facts (SPEC §90.3): what QuERI says at the top of a session. */
export function bannerFacts(session, t, live) {
  const s = session || {};
  return {
    net: netState(s, live),
    project: [s.repo || s.path, s.branch].filter(Boolean).join(' · ') || '—',
    model: sessionModelText(s, 'executor', t) || '—',
    planner: sessionModelText(s, 'planner', t) || null,
    fullAccess: !!s.full_access,
    hostTools: !!s.host_tools,
  };
}

// ── `!<command>`: owner-direct exec from the composer (SPEC §27.10) ────────
// Identical in spirit to Claude Code's own `!` convention. Recognised ONLY
// where the composer hands over the literal text the person just typed
// (code-ui.js's `send()`, the single internal choke point both the Code
// page's own composer and the unified chat's `.chat-input` funnel into) —
// never against a quoted/forwarded message, the model's own output, or
// anything replayed from history. The server (brain-assist, then
// code-runner) re-proves ownership on its own; this is only the client's
// half: whether to even try, and a fast, friendly refusal when not.

/**
 * The command of a `!<command>` composer message, or null for anything
 * else (including plain text that merely contains a `!` elsewhere — only a
 * LEADING `!` counts, same rule as Claude Code's own bash mode). An empty
 * command after the `!` (just "!" or "!   ") is also null: nothing to run.
 */
export function directExecCommand(text) {
  const v = String(text || '');
  if (!v.startsWith('!')) return null;
  const cmd = v.slice(1).trim();
  return cmd || null;
}

/**
 * The client-side half of the owner-only rule: a session with a `space_id`
 * (a work space) never even offers the bypass, no matter who is viewing it
 * or whether they are driving it — the owner's instruction (2026-11-12) was
 * that `!` is the account owner's alone. This is a courtesy (a fast,
 * friendly refusal with no round trip); brain-assist's `require_owner` is
 * the real, authoritative check and refuses it again independently.
 */
export function directExecAllowed(session) {
  return !!(session && !session.space_id);
}

// ── ERI Code in the chat's view (SPEC §91) ──────────────────────────────────
// ONE conversation view: a Code session opens in the chat (head, messages,
// composer) with Code's extras plugged in. Same rules as Android's CodeChat.kt.

const SID_RE = /^[A-Za-z0-9_-]{1,64}$/;

/** The ERI Code session behind a conversation of the chat's lists; null = not a Code conversation. */
export function sessionOfConversation(conv) {
  if (!conv || conv.category !== 'code' || !conv.code) return null;
  const sid = String(conv.code.session_id || '').trim();
  return SID_RE.test(sid) ? sid : null;
}

/** A turn's outcome worth a line under the answer (not `ok`, not a turn continued by the next one). */
export function outcomeShown(outcome) {
  return !!outcome && outcome !== 'ok' && outcome !== CONTINUED;
}

/**
 * The turns as the chat's messages (`{id, role, content, steps, streaming}`):
 * the person's message, then the answer — shown while it runs, or when it
 * has text, steps or an outcome to tell.
 */
export function chatMessages(sid, turns, active) {
  const out = [];
  const list = Array.isArray(turns) ? turns : [];
  list.forEach((tn, i) => {
    if (tn.user !== null && tn.user !== undefined) out.push({ id: `code-${sid}-${i}-u`, role: 'user', content: String(tn.user) });
    const running = tn.outcome === null && active && i === list.length - 1;
    if (running || String(tn.text || '').trim() || (tn.steps && tn.steps.length) || outcomeShown(tn.outcome)) {
      out.push({ id: `code-${sid}-${i}-a`, role: 'assistant', content: String(tn.text || ''), steps: tn.steps || [], streaming: running });
    }
  });
  return out;
}

/** The turn of a message built by `chatMessages`; null = not one of them. */
export function turnOf(id) {
  const m = /^code-.+-(\d+)-a$/.exec(String(id || ''));
  return m ? Number(m[1]) : null;
}

// ── PR & merge (SPEC §38–§39) ───────────────────────────────────────────────

/**
 * PR chip data from a session: `{number, url, label, tone}` or null.
 * Label is a string of keys and counts for i18n: e.g. "PR #12 · CI 9/10 · in attesa".
 * Tone: 'ok' (CI green/merged), 'warn' (CI pending), 'err' (CI failed), 'muted' (no CI).
 * @param {object} session - the code session object
 * @returns {object|null} PR chip data or null if no PR available
 */
export function prChip(session) {
  const pr = session && session.pr;
  if (!pr || !pr.number) return null;
  const ci = pr.ci || {};
  // «PR #12 · CI 9/10 · in attesa»: passed / total, whatever the state
  const ciLabel = ci.total ? `${ci.passed || 0}/${ci.total}` : null;
  const tone = { success: 'ok', failure: 'err', pending: 'warn' }[ci.state] || 'muted';
  let stateLabel;
  if (pr.merged) stateLabel = 'tab.chat.code.prs.merged';
  else if (pr.state === 'closed') stateLabel = 'tab.chat.code.prs.closed';
  else if (pr.merge_ready) stateLabel = 'tab.chat.code.prs.ready';
  else if (ci.state === 'failure') stateLabel = 'tab.chat.code.prs.ci_red';
  else stateLabel = 'tab.chat.code.prs.pending';
  const parts = [`PR #${pr.number}`];
  if (ciLabel) parts.push(`CI ${ciLabel}`);
  parts.push(stateLabel);
  return { number: pr.number, url: pr.url || '', label: parts,
    tone: pr.merged ? 'ok' : pr.state === 'closed' ? 'muted' : tone };
}

/**
 * Whether the session can be merged now.
 * @param {object} session - the code session object
 * @returns {boolean}
 */
export function canMerge(session) {
  const pr = session && session.pr;
  return !!(pr && pr.number && pr.merge_ready && !pr.merged);
}

/**
 * Whether the session can be extended (has Auto mode or a budget warning).
 * @param {object} session - the code session object
 * @param {object} live - the live state
 * @returns {boolean}
 */
export function canExtend(session, live) {
  return AUTO_MODES.has(codeModeOf(session, live)) || !!(live && live.budgetWarned);
}

/**
 * Budget warning message parts: key and params for i18n, or null.
 * E.g. `{key: 'tab.chat.code.budget_warn.wall', params: {remaining: 5}}` for 300 seconds.
 * @param {object} ev - a budget_warning event
 * @returns {object|null} i18n key and params, or null
 */
export function budgetWarningText(ev) {
  if (!ev || ev.type !== 'budget_warning') return null;
  const limit = String(ev.limit || '');
  const remaining = Number(ev.remaining) || 0;
  const unit = String(ev.unit || 's');
  let key = null;
  let params = {};
  if (limit.includes('wall')) {
    key = 'tab.chat.code.budget_warn.wall';
    params = { remaining: unit === 's' ? Math.ceil(remaining / 60) : remaining };
  } else if (limit.includes('calls')) {
    key = 'tab.chat.code.budget_warn.calls';
    params = { remaining };
  }
  return key ? { key, params } : null;
}

/**
 * Format a risky action for display: category + what + safety ref if available.
 * Returns array of strings: [categoryLabel, what, safetyRef] (filtered for non-empty).
 */
export function riskyActionDisplay(action) {
  if (!action || typeof action !== 'object') return [];
  const parts = [];
  if (action.category) parts.push(`tab.chat.code.risky.category.${String(action.category).replace(/_/g, '-')}`);
  if (action.what) parts.push(String(action.what));
  if (action.safety && (action.safety.ref || action.safety.sha)) {
    parts.push(`${action.safety.ref || action.safety.sha.slice(0, 7)}${action.safety.backup_tag ? ` [${action.safety.backup_tag}]` : ''}`);
  }
  return parts.filter(Boolean);
}

/**
 * Risky actions summary: returns {count, rows} where rows are riskyActionDisplay results.
 */
export function riskySummary(risky) {
  if (!Array.isArray(risky)) return null;
  const rows = risky.map(riskyActionDisplay).filter(r => r.length > 0);
  return rows.length > 0 ? { count: risky.length, rows } : null;
}

// ── the model of a session (SPEC §125) ──────────────────────────────────────
// Same picker as ERI Chat: one compact line «label · location tag» per model
// (variant rows folded into their base) and the one reasoning selector.

/**
 * The text of a reasoning option, with the chat selector's strings: «No
 * ragionamento», «Ragiona · Alto», «Ragiona». `t` = the i18n function.
 */
export function reasoningText(option, t, details) {
  if (!option || typeof t !== 'function') return '';
  const x = optionText(String(option), details);
  if (x.text) return x.text;
  if (!x.level) return t(x.key);
  const k = levelKey(x.level);
  return t(x.key, { level: k ? t(k) : x.level.charAt(0).toUpperCase() + x.level.slice(1) });
}

/** A `model_info` → «Qwen 3.8 27B · Ragiona · Alto» (only the label without `t` or reasoning). */
export function codeModelText(info, t) {
  if (!info || typeof info !== 'object') return '';
  const label = String(info.label || info.model || info.id || '');
  const r = info.reasoning ? reasoningText(info.reasoning, t) : '';
  return [label, r].filter(Boolean).join(' · ');
}

/** What a session shows for its executor / planner: `model_info`, else (older server) the raw id. */
export function sessionModelText(session, role, t) {
  const s = session || {};
  const info = role === 'planner' ? s.planner_model_info : s.model_info;
  if (info) return codeModelText(info, t);
  return String((role === 'planner' ? s.planner_model : s.model) || '');
}

/**
 * `GET /v1/code/models` → the choices of a role (`executor` / `planner`):
 * base rows only (a `variant_of` row is a thinking variant of another one),
 * each the chat picker's option (`rowOption`: key, label, location, paid, available, reason, cost, costNote, description…) plus
 * `{id, caps, start}`. `caps` = the reasoning caps (null = no reasoning selector).
 */
export function codeModelChoices(models, role) {
  const rows = Array.isArray(models) ? models : (models && models.results) || [];
  const out = [];
  for (const r of rows) {
    if (!r || !r.id || r.variant_of || !(r.code_roles || []).includes(role) || out.some(x => x.id === String(r.id))) continue;
    // an explicit empty `reasoning_options` = no reasoning (older servers: derived from the other caps)
    const caps = Array.isArray(r.reasoning_options) && !r.reasoning_options.length ? null : reasoningCaps(r);
    // the SAME option the chat's picker is made of (models.js `rowOption`), plus what a session needs: its id, caps and start
    out.push({ ...rowOption(r), id: String(r.id), label: String(r.label || r.id),
      caps: caps && caps.options.length ? caps : null, start: r.start_reasoning || null });
  }
  return out;
}

/** The reasoning option a NEW pick of `choice` starts from; null = no reasoning. */
export function startOption(choice) {
  const caps = choice && choice.caps;
  if (!caps) return null;
  return caps.options.includes(choice.start) ? choice.start : caps.start || caps.options[0] || null;
}

/** `option` when the choice offers it, else its start; null = no reasoning (omit the field). */
export function reasoningOf(choice, option) {
  const caps = choice && choice.caps;
  if (!caps) return null;
  return caps.options.includes(option) ? option : startOption(choice);
}

/**
 * A stored or default id (e.g. `defaults.code_executor`) → `{model, reasoning}`:
 * a variant row selects its base with the variant's reasoning; null = unknown id.
 */
export function resolveStoredChoice(models, id) {
  const rows = Array.isArray(models) ? models : (models && models.results) || [];
  const r = id ? rows.find(x => x && x.id === id) : null;
  if (!r) return null;
  if (r.variant_of && rows.some(x => x && x.id === r.variant_of)) {
    return { model: String(r.variant_of), reasoning: r.variant_reasoning || null };
  }
  return { model: String(r.id), reasoning: null };
}

/** The session's model now: `{model, reasoning}` from `model_info` (older server: the stored id). */
export function sessionChoice(session, models) {
  const s = session || {};
  const info = s.model_info;
  if (info && info.model) return { model: String(info.model), reasoning: info.reasoning || null };
  return resolveStoredChoice(models, s.model) || (s.model ? { model: String(s.model), reasoning: null } : null);
}

/** The model can be changed only between prompts: idle, not closed, not waiting for the phone. */
export function canChangeModel(session, live) {
  const st = effectiveStatus(session, live);
  return !!(session && session.id) && !isActive(session, live) && !CLOSED.has(st) && st !== 'pending_approval';
}

/**
 * `POST /v1/code/sessions/{id}/model`'s body: `{model?, reasoning?}` — `model`
 * only when it changes (omitted = keep it, only the reasoning changes); null =
 * nothing changes.
 */
export function modelChangeBody(current, model, reasoning) {
  const cur = current || {};
  const body = {};
  if (model && model !== cur.model) body.model = String(model);
  if (reasoning && (body.model || reasoning !== cur.reasoning)) body.reasoning = String(reasoning);
  return Object.keys(body).length ? body : null;
}

export const modelChangePath = id => `/v1/code/sessions/${encodeURIComponent(id)}/model`;
