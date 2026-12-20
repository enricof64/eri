// SPDX-License-Identifier: MPL-2.0
/**
 * Step timeline of an answer (SPEC §23): pure helpers, no DOM — unit-tested in
 * node (eri-brain-dashboard/tests/steps.test.mjs).
 *
 * Steps arrive live as `{type:"step", turn_id, step}` and are stored on the
 * assistant message as `steps`. A step with a known `id` replaces the earlier
 * one (a tool goes running → ok). Kinds: reasoning, tool, text, loop_detected,
 * and from ERI Code's session modes (§25.16) task (one plan task) and
 * auto_approved (an approval Auto mode granted by itself, or a read-only
 * command that needed none), compaction (the engine condensed its context: a
 * divider in the transcript), permission_mode (the person switched it, §25.17),
 * model (the person changed the session's model between prompts, §125),
 * shared_file (ERI Code's agent handed the person a file: a «Scarica» card, §137),
 * net_access (internet allowed for the session after a private read, or revoked, §138),
 * code_task (an ERI Code session started from the chat: a card with its state, §144).
 */

const KINDS = new Set(['reasoning', 'tool', 'text', 'loop_detected', 'task', 'auto_approved', 'compaction',
  'permission_mode', 'model', 'shared_file', 'net_access', 'code_task']);

/** `list` with `step` added, or replacing the step with the same id. */
export function applyStep(list, step) {
  if (!step || typeof step !== 'object' || !KINDS.has(step.kind)) return list;
  const i = step.id ? list.findIndex(s => s.id === step.id) : -1;
  if (i < 0) return list.concat([step]);
  const out = list.slice();
  out[i] = step;
  return out;
}

/**
 * `list` with `delta` appended to the text of the reasoning step `id`
 * (SPEC §37.2, `reasoning_delta`); unchanged (same array) when there is none.
 */
export function applyReasoningDelta(list, id, delta) {
  const d = String(delta ?? '');
  const i = id ? list.findIndex(s => s && s.id === id && s.kind === 'reasoning') : -1;
  if (i < 0 || !d) return list;
  const out = list.slice();
  out[i] = { ...out[i], text: String(out[i].text || '') + d };
  return out;
}

/**
 * Rows of the condensed timeline, in order of occurrence. Consecutive calls
 * of the same tool become one row with a count (`calls` keeps each call).
 *   {type:'reasoning', key, ms, text, running}
 *   {type:'tool', key, name, count, calls, error, running, ms}
 *   {type:'text', key, text}
 *   {type:'loop', key, tool, count, reason}
 *   {type:'task', key, task, text, status, ms, error}     (task: the plan task id, "1.2")
 *   {type:'auto', key, tool, args, reason, readonly}   (readonly: «auto (sola lettura)», §27.8)
 *   {type:'perm', key, mode}                           (the permission mode was switched, §25.17)
 *   {type:'model', key, model, text, mode}             (the model was changed, §125; mode = reasoning option)
 *   {type:'compaction', key, reason, status, before, after, error, errorCode}
 *   {type:'shared', key, name, size, mime, note, session, fileId}   (a file to download, §137)
 *   {type:'net', key, state}                           (internet for the session: on | off, §138)
 *   {type:'codetask', key, state, project, task, mode, session, space, url}   (an ERI Code session, §144)
 */
export function groupSteps(steps) {
  const rows = [];
  for (const s of Array.isArray(steps) ? steps : []) {
    if (!s || !KINDS.has(s.kind)) continue;
    const key = String(s.id || rows.length);
    if (s.kind === 'tool') {
      const prev = rows[rows.length - 1];
      if (prev && prev.type === 'tool' && prev.name === s.name) {
        prev.calls.push(s);
        prev.count += 1;
        prev.error = prev.error || s.status === 'error';
        prev.running = prev.running || s.status === 'running';
        prev.ms += Number(s.ms) || 0;
        continue;
      }
      rows.push({ type: 'tool', key, name: String(s.name || ''), count: 1, calls: [s],
                  error: s.status === 'error', running: s.status === 'running',
                  ms: Number(s.ms) || 0 });
    } else if (s.kind === 'reasoning') {
      rows.push({ type: 'reasoning', key, ms: Number(s.ms) || 0, text: String(s.text || ''),
                  running: s.status === 'running' });
    } else if (s.kind === 'task') {
      rows.push({ type: 'task', key, task: String(s.name || ''), text: String(s.text || ''),
                  status: s.status === 'running' || s.status === 'error' ? s.status : 'ok',
                  ms: Number(s.ms) || 0, error: s.error ? String(s.error) : '' });
    } else if (s.kind === 'auto_approved') {
      rows.push({ type: 'auto', key, tool: String(s.name || s.tool || ''), args: String(s.args || ''),
                  reason: String(s.text || ''), ...(s.readonly === true ? { readonly: true } : {}) });
    } else if (s.kind === 'permission_mode') {
      rows.push({ type: 'perm', key, mode: String(s.mode || '') });
    } else if (s.kind === 'model') {
      rows.push({ type: 'model', key, model: String(s.name || ''), text: String(s.text || s.name || ''),
                  mode: s.mode ? String(s.mode) : '' });
    } else if (s.kind === 'compaction') {
      rows.push({ type: 'compaction', key, reason: String(s.reason || ''),
                  status: s.status === 'running' || s.status === 'error' ? s.status : 'ok',
                  before: Number.isFinite(Number(s.before)) && s.before !== null ? Number(s.before) : null,
                  after: Number.isFinite(Number(s.after)) && s.after !== null ? Number(s.after) : null,
                  error: s.error ? String(s.error) : '', errorCode: s.error_code ? String(s.error_code) : '' });
    } else if (s.kind === 'shared_file') {
      if (!/^[0-9a-f]{12}$/.test(String(s.file_id || ''))) continue;
      rows.push({ type: 'shared', key, name: String(s.name || ''),
                  size: Number.isFinite(Number(s.size)) && s.size !== null ? Number(s.size) : null,
                  mime: String(s.mime || ''), note: String(s.note || ''), session: String(s.session || ''),
                  fileId: String(s.file_id) });
    } else if (s.kind === 'code_task') {
      const ct = codeTaskRow(s);
      if (ct) rows.push({ ...ct, key });
    } else if (s.kind === 'net_access') {
      rows.push({ type: 'net', key, state: s.state === 'on' ? 'on' : 'off' });
    } else if (s.kind === 'text') {
      if (String(s.text || '').trim()) rows.push({ type: 'text', key, text: String(s.text) });
    } else {
      rows.push({ type: 'loop', key, tool: String(s.tool || ''), count: Number(s.count) || 0, reason: String(s.reason || '') });
    }
  }
  return rows;
}

/** Seconds for "thought for N s": at least 1, rounded. */
export function thoughtSeconds(ms) {
  return Math.max(1, Math.round((Number(ms) || 0) / 1000));
}

/** Duration of one call: "350 ms" / "1.2 s". */
export function fmtMs(ms) {
  const n = Number(ms);
  if (!Number.isFinite(n) || n <= 0) return '';
  return n < 1000 ? `${Math.round(n)} ms` : `${(n / 1000).toFixed(1)} s`;
}

/** A tool name people can read when no translation exists: `update_task` → "update task". */
export function prettyTool(name) {
  return String(name || '').replace(/^mcp__/, '').replace(/[_.-]+/g, ' ').trim();
}

/**
 * Download link of a shared file (SPEC §137): a plain link (the browser
 * streams it to disk; the same-origin session authenticates it), with
 * `?space=` for a work-space session (a link cannot send X-Brain-Space).
 * '' when the row has no session.
 */
export function sharedFileUrl(base, row, spaceId = '') {
  if (!row || !/^[A-Za-z0-9_-]{1,64}$/.test(String(row.session || ''))
      || !/^[0-9a-f]{12}$/.test(String(row.fileId || ''))) return '';
  const q = spaceId && /^ws_[0-9A-Za-z]{26}$/.test(String(spaceId)) ? `?space=${encodeURIComponent(spaceId)}` : '';
  return `${base}/v1/code/sessions/${encodeURIComponent(row.session)}/shared/${row.fileId}${q}`;
}

/** A size people read: "512 B", "84 KB", "12.3 MB", "1.20 GB"; '' when unknown. */
export function fmtBytes(n) {
  if (n === null || n === undefined || n === '') return '';
  const b = Number(n);
  if (!Number.isFinite(b) || b < 0) return '';
  if (b < 1024) return `${b} B`;
  if (b < 1024 ** 2) return `${Math.round(b / 1024)} KB`;
  if (b < 1024 ** 3) return `${(b / 1024 ** 2).toFixed(1)} MB`;
  return `${(b / 1024 ** 3).toFixed(2)} GB`;
}

export const CODE_TASK_STATES = ['approval', 'running', 'done', 'failed', 'denied', 'expired', 'cancelled'];

/**
 * An ERI Code session started from the chat (SPEC §144), as the card shows it;
 * null when the step is malformed. `session` only when it is a session id,
 * `url` only an https link (its PR).
 */
export function codeTaskRow(s) {
  if (!s || s.kind !== 'code_task' || !CODE_TASK_STATES.includes(s.state)) return null;
  const session = /^[A-Za-z0-9_-]{1,64}$/.test(String(s.session || '')) ? String(s.session) : '';
  const url = /^https:\/\/\S+$/.test(String(s.url || '')) ? String(s.url) : '';
  const space = /^ws_[0-9A-Za-z]{26}$/.test(String(s.space || '')) ? String(s.space) : '';
  return { type: 'codetask', state: s.state, project: String(s.name || ''), task: String(s.text || ''),
           mode: String(s.mode || ''), session, space, url };
}

// ── what ERI is doing right now (SPEC §153.2) ───────────────────────────────

/** Rows that stay visible as cards: never folded into «N passaggi». */
const CARD_ROWS = new Set(['shared', 'codetask']);

/** True for a row that is a card under the answer (a shared file, an ERI Code session). */
export function isCardRow(r) { return !!r && CARD_ROWS.has(r.type); }

/** True for a `consult_agent` row (SPEC §117): its card stays visible, never folded into «N steps». */
export function isConsultRow(r) { return !!r && r.type === 'tool' && r.name === 'consult_agent'; }

/**
 * What a running consult is doing, for the live line: the agent's name and the specialist's own
 * current call («read_file · offset=22987»), not the question ERI passed it. Null when `step` is
 * not a running consult.
 */
export function consultNow(step) {
  if (!step || step.name !== 'consult_agent' || step.status !== 'running') return null;
  const calls = (Array.isArray(step.sub) ? step.sub : []).filter(x => x && x.name);
  const cur = [...calls].reverse().find(x => x.status === 'running') || calls[calls.length - 1];
  return {
    agent: String(step.agent || '').trim(), calls: calls.length,
    sub: cur ? String(cur.name) : '', subDetail: cur ? (cur.detail ? String(cur.detail) : argsHint(cur.args)) : '',
    question: argsHint(step.args),
  };
}

/**
 * The few words of a tool's arguments a person reads: the query, the file's
 * name, the page's domain. `args` is the server's summary (`k=v k2=v2`, §23).
 */
export function argsHint(args) {
  const s = String(args || '');
  const kv = {};
  for (const m of s.matchAll(/(\w+)=(.*?)(?=\s\w+=|$)/g)) kv[m[1]] = m[2].trim().replace(/^['"]|['"]$/g, '');
  for (const k of ['query', 'q', 'question', 'goal', 'title', 'name', 'path', 'url', 'fields']) {
    const v = kv[k];
    if (!v) continue;
    if (k === 'path') return v.replace(/\/+$/, '').split('/').pop() || v;
    if (k === 'url') { try { return new URL(v).hostname.replace(/^www\./, ''); } catch { return v; } }
    return v.length > 60 ? v.slice(0, 59) + '…' : v;
  }
  return '';
}

/**
 * The live line of a turn: what ERI is doing now. `statusFresh` = the
 * server's `status` text arrived after the last step (the extraction's
 * «Estrazione in corso: 3/7…»), so it says more than the running step.
 *   {kind:'status', text} | {kind:'tool', tool, detail} | {kind:'think', detail}
 *   | {kind:'write'} | {kind:'wait'}
 * `tool` is the tool's name: the page translates `tab.chat.now.tool.<name>`.
 */
export function nowLine(steps, { status = '', statusFresh = false, writing = false } = {}) {
  const list = Array.isArray(steps) ? steps : [];
  if (status && statusFresh) return { kind: 'status', text: String(status) };
  const run = [...list].reverse().find(s => s && s.status === 'running' && (s.kind === 'tool' || s.kind === 'reasoning'));
  if (run && run.kind === 'tool') {
    const c = consultNow(run);
    if (c) return { kind: 'consult', tool: 'consult_agent', agent: c.agent, sub: c.sub, detail: c.subDetail, question: c.question };
    return { kind: 'tool', tool: String(run.name || ''), detail: run.detail ? String(run.detail) : argsHint(run.args) };
  }
  if (run) {
    const lines = String(run.text || '').split('\n').map(x => x.trim()).filter(Boolean);
    const last = lines.length ? lines[lines.length - 1] : '';
    return { kind: 'think', detail: last.length > 90 ? '…' + last.slice(last.length - 89) : last };
  }
  if (writing) return { kind: 'write' };
  if (status) return { kind: 'status', text: String(status) };
  return { kind: 'wait' };
}

/**
 * The «N passaggi · 2m 10s» line (redesign v1, as the phone's pill): every
 * call counts, cards and condensation dividers do not. `totalMs` = the turn's
 * own time (`timings.total`, or the live elapsed); else the steps' sum.
 */
export function stepsSummary(steps, totalMs = null) {
  const shown = (Array.isArray(steps) ? steps : []).filter(s => s && KINDS.has(s.kind)
    && !['compaction', 'shared_file', 'code_task', 'permission_mode', 'model', 'net_access'].includes(s.kind)
    && (s.kind !== 'text' || String(s.text || '').trim()));
  const ms = Number(totalMs) > 0 ? Number(totalMs) : shown.reduce((a, s) => a + (Number(s.ms) || 0), 0);
  return { count: shown.length, ms, running: shown.some(s => s.status === 'running') };
}

/** A turn's length: `8 s`, `59 s`, `2m 10s`, `1h 05m`; '' when unknown. */
export function fmtTurn(ms) {
  const v = Number(ms);
  if (!Number.isFinite(v) || v <= 0) return '';
  const s = Math.max(1, Math.round(v / 1000));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, '0')}s`;
  return `${Math.floor(s / 3600)}h ${String(Math.floor((s % 3600) / 60)).padStart(2, '0')}m`;
}

// ── the turn timeline (SPEC §312.5) ─────────────────────────────────────────

const NOT_WORK = new Set(['text', 'reasoning', 'compaction', 'shared_file', 'code_task', 'permission_mode', 'model', 'net_access']);

/**
 * How a turn is laid out. Position decides, not meaning (a model may narrate in plain text):
 *   - `texts`: the interim assistant text (`kind:"text"`, written before a tool call), in order,
 *     shown INLINE as normal message text;
 *   - `thinking`: every reasoning step merged into ONE «Thinking» expander, collapsed by default;
 *   - `work`: the tool calls (and the other rows) behind ONE compact «N steps» row, consecutive
 *     calls of one tool as «Name (16)»; `count`, `ms`, `running`, and `current` (the running
 *     step's tool and detail) for the live line;
 *   - `progress`: a running tool's `progress_list` display, kept visible (never folded);
 *   - `consults`: the `consult_agent` rows (SPEC §117), one card per consulted agent, never folded;
 *   - `cards`: shared files, ERI Code sessions (rows that stay as cards).
 * The final answer is not a step: the caller shows it below, prominent. A reload feeds the same
 * stored steps, so history looks like live.
 */
export function timelineModel(steps, { totalMs = null } = {}) {
  const list = Array.isArray(steps) ? steps : [];
  const rows = groupSteps(list);
  const texts = rows.filter(r => r.type === 'text');
  const reasoning = rows.filter(r => r.type === 'reasoning');
  const cards = rows.filter(isCardRow);
  // SPEC §117: a consulted agent is a card of its own, visible while it works and after (it used to hide
  // inside the collapsed «1 step so far · agent» fold, with only «Asking an agent…» on the live line)
  const consults = rows.filter(isConsultRow);
  const work = rows.filter(r => r.type !== 'text' && r.type !== 'reasoning' && !isCardRow(r) && !isConsultRow(r));
  const real = list.filter(s => s && KINDS.has(s.kind) && !NOT_WORK.has(s.kind));
  const running = [...real].reverse().find(s => s.status === 'running');
  const ms = Number(totalMs) > 0 ? Number(totalMs) : real.reduce((a, s) => a + (Number(s.ms) || 0), 0);
  const progress = list.filter(s => s && s.kind === 'tool' && s.display && s.display.type === 'progress_list')
    .map(s => ({ key: String(s.id || ''), display: s.display }));
  return {
    texts,
    thinking: reasoning.length ? {
      rows: reasoning, count: reasoning.length,
      ms: reasoning.reduce((a, r) => a + (Number(r.ms) || 0), 0),
      running: reasoning.some(r => r.running),
    } : null,
    // the fold holds the other tools; a turn whose only work is a consult has no fold (the card says it all)
    work: work.length ? {
      rows: work, count: real.length, ms, running: !!running,
      current: running ? { tool: String(running.name || ''), detail: running.detail ? String(running.detail) : argsHint(running.args),
                           ...(running.name === 'consult_agent' && running.agent ? { agent: String(running.agent) } : {}) } : null,
    } : null,
    progress,
    consults,
    cards,
  };
}
