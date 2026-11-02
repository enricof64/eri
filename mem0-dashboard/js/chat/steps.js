/**
 * Step timeline of an answer (SPEC §23): pure helpers, no DOM — unit-tested in
 * node (mem0-dashboard/tests/steps.test.mjs).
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
 *   {type:'loop', key, tool, count}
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
      rows.push({ type: 'loop', key, tool: String(s.tool || ''), count: Number(s.count) || 0 });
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
