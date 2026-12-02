// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Lavoro on the web — the pure rules (no DOM, no fetch, no imports), tested in
 * tests/work.test.mjs. The screens are js/tabs/{lavoro,progetti,ticket,altro}.js
 * and js/work/*-ui.js; the contracts are SPEC §58–§71.
 *
 * Nothing here invents a number: every count comes from an answer of the
 * server, and a section the server did not answer shows nothing.
 */

// ── tickets ─────────────────────────────────────────────────────────────────

/** Status categories (SPEC §58.2), in the order a board shows them. */
export const CATEGORIES = ['backlog', 'unstarted', 'started', 'review', 'done', 'cancelled'];
export const OPEN_CATEGORIES = ['backlog', 'unstarted', 'started', 'review'];
export const TYPES = ['task', 'bug', 'feature', 'chore', 'question'];
export const PRIORITIES = ['none', 'low', 'medium', 'high', 'urgent'];

/** The default workflow (brain_core.scopes.tickets.DEFAULT_WORKFLOW). */
export const DEFAULT_WORKFLOW = [
  { id: 'backlog', name: 'Backlog', category: 'backlog' },
  { id: 'todo', name: 'Da fare', category: 'unstarted' },
  { id: 'in_progress', name: 'In corso', category: 'started' },
  { id: 'in_review', name: 'In revisione', category: 'review' },
  { id: 'done', name: 'Fatto', category: 'done' },
  { id: 'cancelled', name: 'Annullato', category: 'cancelled' },
];

/** The dot's tone of a status category: the only colour a ticket row has. */
export function categoryTone(cat) {
  return { started: 'amber', review: 'lilac', done: 'aqua', cancelled: '', backlog: '', unstarted: 'ink' }[cat] ?? '';
}

export function priorityTone(p) {
  return p === 'urgent' ? 'rose' : p === 'high' ? 'amber' : '';
}

export const isOpen = tk => OPEN_CATEGORIES.includes(tk && tk.status_category);

/** Days from `today` (YYYY-MM-DD) to `due` (YYYY-MM-DD); null without a date. */
export function daysUntil(due, today) {
  if (!due || !today) return null;
  const a = Date.parse(String(due).slice(0, 10) + 'T00:00:00Z');
  const b = Date.parse(String(today).slice(0, 10) + 'T00:00:00Z');
  if (Number.isNaN(a) || Number.isNaN(b)) return null;
  return Math.round((a - b) / 86400000);
}

/**
 * How a due date reads: `{key, tone, days}` where `key` is a locale suffix
 * (`overdue`, `today`, `tomorrow`, `soon`, `date`) and the tone a dot tone.
 */
export function dueInfo(due, today) {
  const d = daysUntil(due, today);
  if (d === null) return null;
  if (d < 0) return { key: 'overdue', tone: 'rose', days: -d };
  if (d === 0) return { key: 'today', tone: 'rose', days: 0 };
  if (d === 1) return { key: 'tomorrow', tone: 'amber', days: 1 };
  if (d <= 6) return { key: 'soon', tone: '', days: d };
  return { key: 'date', tone: '', days: d };
}

const PRIO_RANK = { urgent: 0, high: 1, medium: 2, low: 3, none: 4 };

/** «Assegnati a me»: due first (earliest), then priority, then latest activity. */
export function sortTickets(list) {
  return [...(list || [])].sort((a, b) => {
    const da = a.due ? String(a.due).slice(0, 10) : '9999';
    const db = b.due ? String(b.due).slice(0, 10) : '9999';
    if (da !== db) return da < db ? -1 : 1;
    const pa = PRIO_RANK[a.priority] ?? 5, pb = PRIO_RANK[b.priority] ?? 5;
    if (pa !== pb) return pa - pb;
    return String(b.updated_at || '').localeCompare(String(a.updated_at || ''));
  });
}

/**
 * A board: one column per status of the workflow, in its order. Closed
 * statuses are left out unless `withClosed`. Tickets whose status is not in
 * the workflow (a status removed meanwhile) go to the first column of their
 * category, never lost.
 */
export function board(tickets, workflow, { withClosed = false } = {}) {
  const wf = (workflow && workflow.length ? workflow : DEFAULT_WORKFLOW)
    .filter(s => withClosed || OPEN_CATEGORIES.includes(s.category));
  const cols = wf.map(s => ({ ...s, items: [] }));
  for (const tk of tickets || []) {
    let col = cols.find(c => c.id === tk.status) || cols.find(c => c.category === tk.status_category);
    if (col) col.items.push(tk);
  }
  return cols;
}

/** Counts by category, from a list the server answered. */
export function countByCategory(tickets) {
  const out = {};
  for (const tk of tickets || []) out[tk.status_category] = (out[tk.status_category] || 0) + 1;
  return out;
}

/** Open tickets per project id. */
export function openByProject(tickets) {
  const out = {};
  for (const tk of tickets || []) if (isOpen(tk)) out[tk.project_id] = (out[tk.project_id] || 0) + 1;
  return out;
}

/**
 * The PATCH of an edit: only the fields that changed, plus the version read
 * (SPEC §58.3: `version` is required; a stale one answers 409).
 */
export function ticketPatch(before, after) {
  const out = {};
  for (const k of ['title', 'body', 'type', 'priority', 'assignee', 'due']) {
    if (!(k in after)) continue;
    let v = after[k];
    if (k === 'assignee' || k === 'due') v = v ? String(v) : null;
    const was = before[k] === undefined || before[k] === '' ? null : before[k];
    const now = v === '' ? null : v;
    if ((was === null ? null : String(was).slice(0, k === 'due' ? 10 : undefined)) !== now) out[k] = now;
  }
  // SPEC §778.3: the agent's extra instructions (only a server with the board sends the key)
  if ('agent_prompt' in after && 'agent_prompt' in before) {
    const was = before.agent_prompt || '';
    if (String(after.agent_prompt || '').trim() !== was) out.agent_prompt = String(after.agent_prompt || '').trim();
  }
  if ('labels' in after) {
    const a = [...(before.labels || [])].sort().join('\u0000');
    const b = [...(after.labels || [])].sort().join('\u0000');
    if (a !== b) out.labels = after.labels;
  }
  if (Object.keys(out).length) out.version = before.version;
  return out;
}

// ── ERI on a ticket (SPEC §85) ──────────────────────────────────────────────

/** ERI as an assignee and as the author of its replies: not a person. */
export const ERI = 'agent:eri';
export const isEri = who => who === ERI;

/** Session states after which ERI is no longer on the ticket. */
const ERI_ENDED = ['finished', 'discarded', 'denied', 'deleted', 'error'];

/**
 * What the drawer shows about ERI, from `GET …/tickets/{ref}/eri` (null = an
 * older server: nothing). `state`: `plan_ready` · `planning` · `working` ·
 * `idle` (a session on it) · `start` (the two actions) · `off` (with `reason`).
 */
export function eriView(st, ticketOpen) {
  if (!st) return null;
  const s = st.session;
  if (s && !ERI_ENDED.includes(s.status)) {
    const state = s.can_execute || s.plan_state === 'proposed' ? 'plan_ready'
      : s.session_mode === 'plan' && [null, undefined, 'exploring', 'revising'].includes(s.plan_state) ? 'planning'
        : s.working ? 'working' : 'idle';
    return { state, sessionId: s.can_open ? s.id || null : null, canExecute: !!s.can_execute };
  }
  if (!ticketOpen) return null;
  return st.available ? { state: 'start' } : { state: 'off', reason: st.reason || 'unavailable' };
}

/**
 * «Chiudi con PR»: what the person typed, cleaned (the server checks it is a
 * PR of the project's repo): a number (`12`, `#12`) or an https link to a pull
 * request; null otherwise.
 */
export function prInput(raw) {
  const v = String(raw || '').trim();
  if (/^#?\d{1,9}$/.test(v)) return /^#?0+$/.test(v) ? null : v.replace(/^#/, '');
  if (/^https?:\/\/[^\s/@]+\/[^\s/]+\/[^\s/]+\/pulls?\/\d{1,9}(\/\S*)?$/.test(v)) return v;
  return null;
}

/** Labels typed as «ios, paywall» → a clean list (the server re-validates). */
export function parseLabels(text) {
  return [...new Set(String(text || '').split(',').map(s => s.trim().toLowerCase()).filter(Boolean))].slice(0, 50);
}

/** A ticket reference that is safe in a path: tk_… id or KEY-12. */
export const TICKET_REF = /^(tk_[0-9A-HJKMNP-TV-Z]{26}|[A-Za-z][A-Za-z0-9]{1,9}-[0-9]{1,9})$/;
export const isTicketRef = r => TICKET_REF.test(String(r || ''));

// ── projects, repos and links ───────────────────────────────────────────────

/** `github.com/acme/app` from any URL form of a repo (https, ssh, .git). */
export function repoLabel(ref) {
  let s = String(ref || '').trim();
  const ssh = s.match(/^[^@\s]+@([^:\s]+):(.+)$/);
  if (ssh) s = `${ssh[1]}/${ssh[2]}`;
  s = s.replace(/^[a-z]+:\/\//i, '').replace(/^[^@/]+@/, '').replace(/\.git$/, '').replace(/\/+$/, '');
  return s;
}

/** The provider of a repo link: its meta, else guessed from the host. */
export function repoProvider(link) {
  const p = link && link.meta && link.meta.provider;
  if (p) return String(p);
  return /github\.com/i.test(String(link && link.ref)) ? 'github' : 'git';
}

/**
 * Primary and mirrors of a project's repos (SPEC §52): a repo link with
 * `role: primary`, or the only repo link when none is classified; mirrors are
 * `role: mirror`. Other unclassified repos are listed as `others`.
 */
export function repos(project) {
  const links = (project && project.links) || [];
  const all = links.filter(l => l.kind === 'repo');
  let primary = all.find(l => l.role === 'primary') || null;
  if (!primary && all.length === 1 && all[0].role !== 'mirror') primary = all[0];
  const mirrors = all.filter(l => l.role === 'mirror');
  const others = all.filter(l => l !== primary && l.role !== 'mirror');
  return { primary, mirrors, others };
}

export function linkOf(project, kind) {
  return ((project && project.links) || []).find(l => l.kind === kind) || null;
}

export function trackers(project) {
  return ((project && project.links) || []).filter(l => l.kind === 'tracker');
}

/** Two letters for a project's badge: its key, else its name's initials. */
export function badge(project) {
  const key = project && project.key;
  if (key) return String(key).slice(0, 3).toUpperCase();
  const words = String((project && project.name) || '?').split(/[\s_-]+/).filter(Boolean);
  return ((words[0] || '?')[0] + (words[1] ? words[1][0] : (words[0] || '')[1] || '')).toUpperCase();
}

/**
 * A project's color when set: a valid hex colour string (#rrggbb, lowercased),
 * else empty string.
 */
export function projectColor(project) {
  const color = project && project.color;
  if (color && /^#[0-9a-fA-F]{6}$/.test(String(color))) return String(color).toLowerCase();
  return '';
}

/** A folder path typed by a person → the form the server stores (SPEC §62). */
export function folderRef(kind, text) {
  const parts = String(text || '').split(/[\\/]+/).map(s => s.trim()).filter(Boolean);
  if (!parts.length || parts.some(p => p === '.' || p === '..')) return '';
  return kind === 'nextcloud_folder' ? '/' + parts.join('/') : parts.join('/');
}

// ── code ────────────────────────────────────────────────────────────────────

/** The state of CI from the latest run of the default branch (or any run). */
export function ciState(forge) {
  const runs = (forge && forge.ci) || [];
  if (!runs.length) return null;
  const branch = forge.repo && forge.repo.default_branch;
  const run = runs.find(r => branch && r.branch === branch) || runs[0];
  let state = 'running';
  if (run.status === 'completed' || run.conclusion) {
    state = ['success', 'skipped', 'neutral'].includes(run.conclusion) ? 'ok'
      : ['cancelled'].includes(run.conclusion) ? 'cancelled' : 'failed';
  }
  return { state, run, tone: state === 'ok' ? 'aqua' : state === 'failed' ? 'rose' : 'amber' };
}

/**
 * Pull requests waiting for review: open, not drafts, not opened by the
 * person (their forge logins come from «Account collegati», SPEC §68.3).
 */
export function prsToReview(forge, myLogins) {
  const mine = new Set((myLogins || []).map(s => String(s).toLowerCase()));
  return ((forge && forge.pulls) || []).filter(p => !p.draft && !mine.has(String(p.author || '').toLowerCase()));
}

/** The forge logins mapped to a person in the space. */
export function loginsOf(identities, userId) {
  return (identities || []).filter(i => i.user_id === userId).map(i => i.login);
}

// ── the tracker (SPEC §68–§70) ──────────────────────────────────────────────

/**
 * One line of state for a tracker: `syncing` (imported, not paused), `paused`
 * (with the reason code), `not_imported`, or `off` (the server switch).
 */
export function trackerState(tr, syncEnabled) {
  if (!syncEnabled) return { state: 'off', tone: '' };
  if (tr.paused_reason) return { state: 'paused', tone: 'amber', reason: tr.paused_reason };
  if (!tr.imported) return { state: 'not_imported', tone: '' };
  if (tr.last_error) return { state: 'error', tone: 'rose', reason: tr.last_error };
  return { state: 'syncing', tone: 'aqua' };
}

/** Webhook status (SPEC §70.3) → `{state, tone}`. */
export function webhookState(h) {
  if (!h || h.enabled === false) return { state: 'disabled', tone: '' };
  if (!h.configured) return { state: 'none', tone: '' };
  if (!h.installed) return { state: 'manual', tone: 'amber' };
  return { state: h.deliveries ? 'receiving' : 'installed', tone: 'aqua' };
}

// ── the agents' policy (SPEC §66.3) ─────────────────────────────────────────

export const POLICY_OPS = ['read', 'create', 'comment', 'claim', 'transition', 'close', 'edit_own',
  'edit_others', 'assign_others', 'link'];
export const POLICY_VALUES = ['allow', 'approve', 'deny'];

/** The values a select may offer for an operation (`read`: allow or deny). */
export const policyChoices = op => (op === 'read' ? ['allow', 'deny'] : POLICY_VALUES);

/** A policy edited in a form → the body of PUT …/agent-policy. */
export function policyBody(form) {
  const out = {};
  for (const op of POLICY_OPS) if (policyChoices(op).includes(form[op])) out[op] = form[op];
  const n = Math.round(Number(form.max_writes_10m));
  if (Number.isFinite(n) && n >= 0 && n <= 1000) out.max_writes_10m = n;
  return out;
}

// ── activity (SPEC §59.2 feed rows) ─────────────────────────────────────────

/**
 * An event of the ticket feed → `{kind, key, field}` for a locale string.
 * The log has field names and non-text values only (never a title or a
 * comment), so the line says what changed, not what it says.
 */
export function eventLine(e) {
  const diff = (e && e.diff) || {};
  const kind = String((e && e.kind) || '');
  if (kind === 'status' || ('status' in diff && kind === 'field')) return { kind: 'status', key: e.key, value: diff.status || '' };
  if (kind === 'field' && 'assignee' in diff) return { kind: 'assign', key: e.key, value: diff.assignee || '' };
  const known = ['created', 'field', 'comment', 'comment_edit', 'comment_delete', 'link', 'unlink', 'attach', 'detach',
    'sync_in', 'sync_out', 'sync_conflict'];
  return { kind: known.includes(kind) ? kind : 'other', key: e && e.key, value: '' };
}

/** The work of one space out of GET /v1/me/work (SPEC §59.2). */
export function workOf(meWork, spaceId) {
  return ((meWork && meWork.spaces) || []).find(x => x.space && x.space.id === spaceId) || null;
}

/** «Assegnati a me» rows: assigned plus due-soon, de-duplicated, sorted. */
export function myRows(work) {
  if (!work) return [];
  const seen = new Set();
  const out = [];
  for (const tk of [...(work.assigned || []), ...(work.due_soon || [])]) {
    if (seen.has(tk.id)) continue;
    seen.add(tk.id); out.push(tk);
  }
  return sortTickets(out);
}

// ── attachments (SPEC §61.2, §84) ───────────────────────────────────────────

/** The server's cap per file (TICKET_FILE_MAX_BYTES, default 20 MB). */
export const MAX_FILE_BYTES = 20 * 1024 * 1024;
const IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/gif', 'image/webp'];

/** A raster image the server can show in place (the stored, sniffed type). */
export const isImage = att => IMAGE_TYPES.includes(String((att && att.mime) || '').toLowerCase());

/** The ticket's own files, and each comment's, in upload order. */
export function splitAttachments(tk) {
  const own = [];
  const byComment = {};
  for (const a of (tk && tk.attachments) || []) {
    if (a.comment_id) (byComment[a.comment_id] = byComment[a.comment_id] || []).push(a);
    else own.push(a);
  }
  return { own, byComment };
}

/** Files to send and files refused for size (empty ones are dropped). */
export function checkFiles(files, max = MAX_FILE_BYTES) {
  const ok = [];
  const tooBig = [];
  for (const f of files || []) {
    if (!f || !f.size) continue;
    (f.size > max ? tooBig : ok).push(f);
  }
  return { ok, tooBig };
}

/** A pasted screenshot has no name: give it one with the time. */
export function pastedName(type, now = new Date()) {
  const ext = { 'image/png': 'png', 'image/jpeg': 'jpg', 'image/gif': 'gif', 'image/webp': 'webp' }[type] || 'bin';
  const p = n => String(n).padStart(2, '0');
  return `screenshot-${now.getFullYear()}${p(now.getMonth() + 1)}${p(now.getDate())}-${p(now.getHours())}${p(now.getMinutes())}${p(now.getSeconds())}.${ext}`;
}


// ── «Architettura» (issue #355) ─────────────────────────────────────────────

export const ARCH_LEVELS = ['services', 'modules', 'files'];

/**
 * Clean a scope path: trim, no leading/trailing '/', reject '..' and '.',
 * reject empty segments, reject chars outside [A-Za-z0-9_.@+/-].
 * Returns '' if invalid.
 */
export function archCleanScope(s) {
  const str = String(s || '').trim();
  if (!str) return '';
  if (str === '/' || str.includes('..') || str.includes('/.') || str.includes('./')) return '';
  const parts = str.replace(/^\/+/, '').replace(/\/+$/, '').split('/');
  if (parts.some(p => !p || !p.match(/^[A-Za-z0-9_.@+\-]+$/))) return '';
  return parts.join('/');
}

/**
 * Check if an event from a frame is a valid architecture message.
 * `frameWindow` is the iframe's contentWindow.
 */
export function archIsMessage(e, frameWindow) {
  if (e.source !== frameWindow) return false;
  const d = e.data;
  return d && typeof d === 'object' && d.eri === 'arch/1' && typeof d.type === 'string';
}

/**
 * A filename for exporting the architecture diagram.
 * `repo` is the project's repo name or 'architecture' if missing.
 * `level` is 'services', 'modules', or 'files'.
 * `scope` is a folder path (e.g. 'src/core') or '' for the whole tree.
 * `ext` is 'svg', 'png', or 'mmd'.
 * Result: e.g. 'acme-shop-modules-api_core.svg' (scope with '/' → '_', only [A-Za-z0-9._-]).
 */
export function archFileName(repo, level, scope, ext) {
  const r = String(repo || 'architecture').toLowerCase().replace(/[^a-z0-9_-]/g, '').slice(0, 64) || 'architecture';
  const lv = String(level).toLowerCase().replace(/[^a-z]/g, '') || 'diagram';
  const sc = scope ? String(scope).toLowerCase().replace(/\//g, '_').replace(/[^a-z0-9_-]/g, '').slice(0, 64) : '';
  const e = String(ext).toLowerCase().replace(/[^a-z]/g, '') || 'bin';
  const parts = [r, lv].filter(Boolean);
  if (sc) parts.push(sc);
  return `${parts.join('-')}.${e}`;
}

/**
 * Breadcrumb trail: an array of `{ level, scope, label }` entries for a path
 * through the scope hierarchy. Returns an array with each entry enriched with
 * a `last` boolean (true for the last item).
 */
export function archCrumbs(trail) {
  const arr = Array.isArray(trail) ? trail.slice() : [];
  return arr.map((item, i) => ({ ...item, last: i === arr.length - 1 }));
}

/**
 * Navigate to a detail's drill target, appending it to the trail.
 * `detail` should have `drill: { level, scope }` and `label`.
 * Returns the same trail unchanged if no drill exists.
 */
export function archDrill(trail, detail) {
  if (!detail || !detail.drill || !detail.drill.level) return trail;
  const t = Array.isArray(trail) ? trail.slice() : [];
  t.push({ level: detail.drill.level, scope: detail.drill.scope || '', label: detail.label || '' });
  return t;
}

/**
 * Plain object for rendering a node detail panel.
 * Input: `detail` from the API's `details[nodeId]`.
 * Output: `{ title, kind, description?, path?, facts: [[labelKey, value], ...],
 *          files?: [{path, nodes, description?}], more?: n, symbols?: [string],
 *          drill?: {level, scope} }`.
 * Facts depend on kind: service has image/ports/profiles/compose; others have nodes.
 * All text is in i18n keys, not translated.
 */
export function archNodeView(detail) {
  if (!detail) return {};
  const facts = [];
  if (detail.kind === 'service') {
    if (detail.image) facts.push(['tab.progetti.arch.facts.image', detail.image]);
    if (detail.ports && detail.ports.length) facts.push(['tab.progetti.arch.facts.ports', detail.ports.join(', ')]);
    if (detail.profiles && detail.profiles.length) facts.push(['tab.progetti.arch.facts.profiles', detail.profiles.join(', ')]);
    if (detail.compose && detail.compose.length) facts.push(['tab.progetti.arch.facts.compose', detail.compose.join(', ')]);
  } else if (detail.kind === 'file') {
    if (detail.nodes) facts.push(['tab.progetti.arch.facts.nodes', String(detail.nodes)]);
  } else {
    if (detail.nodes) facts.push(['tab.progetti.arch.facts.nodes', String(detail.nodes)]);
  }
  const files = (detail.files && Array.isArray(detail.files)) ? detail.files.slice() : [];
  const more = (detail.files_total || 0) - files.length;
  return {
    title: detail.label || '',
    kind: detail.kind || 'other',
    description: detail.description,
    path: detail.path,
    facts,
    ...(files.length && { files }),
    ...(more > 0 && { more }),
    ...(detail.symbols && detail.symbols.length && { symbols: detail.symbols }),
    ...(detail.drill && { drill: detail.drill })
  };
}

/**
 * The viewer page of the diagram, for a sandboxed iframe (and «Apri a tutta
 * pagina»): brain-assist renders it with the artifacts' mermaid renderer; the
 * space comes from the path, an iframe sends no X-Brain-Space.
 * Scope is only included in the URL when non-empty.
 */
export function archRenderUrl(sid, pid, level, { theme = 'light', lang = 'en', scope = '' } = {}) {
  const lv = ARCH_LEVELS.includes(level) ? level : 'services';
  const th = theme === 'dark' ? 'dark' : 'light';
  const lg = /^[a-z]{2}$/.test(lang) ? lang : 'en';
  const sc = archCleanScope(scope);
  const enc = encodeURIComponent;
  let url = `/assist/v1/app/spaces/${enc(sid)}/projects/${enc(pid)}/architecture/render?level=${lv}&theme=${th}&lang=${lg}`;
  if (sc) url += `&scope=${enc(sc)}`;
  return url;
}

/** «21 ottobre, 06:00» from an ISO instant ('' when there is none). */
export function archWhen(iso, lang = 'en', timeZone) {
  const at = Date.parse(iso || '');
  if (!Number.isFinite(at)) return '';
  return new Date(at).toLocaleString(lang, { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit',
    ...(timeZone ? { timeZone } : {}) });
}

/** The source files, short: «docker-compose.yml +3». */
export function archFiles(source) {
  const files = (source && Array.isArray(source.files)) ? source.files.filter(Boolean) : [];
  if (!files.length) return '';
  const main = files.find(f => /^(docker-)?compose\.ya?ml$/.test(f)) || files[0];
  return files.length === 1 ? main : `${main} +${files.length - 1}`;
}

// ── multi-space projects (PART A) ───────────────────────────────────────────

/**
 * Merge projects from multiple spaces into a single flat list.
 * `lists` is an array of `{ space: {id, name, kind, role}, projects: [...] }`.
 * Returns projects enriched with `_sid`, `_space`, `_role`, sorted by
 * `updated_at` descending then name.
 */
export function mergeProjects(lists) {
  const all = [];
  for (const item of lists || []) {
    if (!item || !Array.isArray(item.projects)) continue;
    const space = item.space || {};
    for (const p of item.projects) {
      all.push({ ...p, _sid: space.id || '', _space: space.name || '', _role: space.role || '' });
    }
  }
  return all.sort((a, b) => {
    const cmp = String(b.updated_at || '').localeCompare(String(a.updated_at || ''));
    return cmp !== 0 ? cmp : String(a.name || a.slug || '').localeCompare(String(b.name || b.slug || ''));
  });
}

/**
 * Whether to show the space label on project cards.
 * Returns true when more than one work space contributed to the list.
 */
export function showSpaceLabel(lists) {
  return Array.isArray(lists) && lists.length > 1;
}

/**
 * A personal space's id (`personal:<name>`), as space-state.js defines it —
 * duplicated here (this module takes no imports) rather than shared, since
 * it is a one-line format check.
 */
const PERSONAL_SID = /^personal:[a-z][a-z0-9_-]{0,63}$/;
export const isPersonalSid = sid => PERSONAL_SID.test(String(sid || ''));

/**
 * SPEC §130: what the «Ticket» tab offers on a personal project — tickets are
 * work-only. `defaultSpace` is `GET /v1/code/projects/space`'s `space` (or
 * null on failure); `spaces` is the person's full space list. Prefers the
 * default projects space when it is a work space; otherwise the first work
 * space; with none, a notice with no target to move to.
 */
export function ticketsNotice(defaultSpace, spaces) {
  const work = (spaces || []).filter(s => s && s.kind === 'work');
  let target = null;
  if (defaultSpace && defaultSpace.kind === 'work') {
    target = work.find(s => s.id === defaultSpace.id) || null;
  }
  if (!target) target = work[0] || null;
  return target ? { key: 'tab.progetti.tickets_move', target } : { key: 'tab.progetti.tickets_move_none', target: null };
}

/**
 * Parse a deep link to a project from location.search.
 * Returns {sid, pid} when both space and project params are valid Crockford base32 ids,
 * else null. IDs must be prefixed with 'ws_' and 'pr_' respectively and contain 26 base32 chars.
 */
export function projectLink(search) {
  if (!search || typeof search !== 'string') return null;
  const params = new URLSearchParams(search);
  const space = params.get('space') || '';
  const project = params.get('project') || '';
  // Validate Crockford base32: [0-9A-HJKMNP-TV-Z]
  const base32Re = /^[0-9A-HJKMNP-TV-Z]{26}$/;
  if (!space.startsWith('ws_') || !base32Re.test(space.slice(3))) return null;
  if (!project.startsWith('pr_') || !base32Re.test(project.slice(3))) return null;
  return { sid: space, pid: project };
}

// ── «Nuovo ticket»: the draft kept on dismiss (ticket #46) ───────────────────
// Closing the create dialog by mistake (back, outside tap, ✕) used to lose
// everything typed. Instead of a confirm-on-close prompt, the draft is kept
// on every change and offered back («Riprendi la bozza» / «Nuovo») the next
// time the dialog opens for the same person, space and project slot.

/** One slot per where the dialog was opened: the project it was fixed to, or the picker. */
export function draftKey(user, sid, projectId) {
  return `work-ticket-draft:${user || '-'}:${sid || '-'}:${projectId || 'picker'}`;
}

/** Nothing worth keeping: an empty title and body (the rest are just picker defaults). */
export function draftIsBlank(d) {
  return !d || (!String(d.title || '').trim() && !String(d.body || '').trim());
}

/** A draft read back from storage: a known shape with safe defaults, never throws on garbage JSON. */
export function parseDraft(json) {
  if (!json) return null;
  let d;
  try { d = JSON.parse(json); } catch { return null; }
  if (!d || typeof d !== 'object') return null;
  const draft = {
    project: typeof d.project === 'string' ? d.project : '',
    title: typeof d.title === 'string' ? d.title : '',
    body: typeof d.body === 'string' ? d.body : '',
    type: TYPES.includes(d.type) ? d.type : 'task',
    priority: PRIORITIES.includes(d.priority) ? d.priority : 'none',
    assignee: typeof d.assignee === 'string' ? d.assignee : '',
    due: typeof d.due === 'string' ? d.due : '',
    labels: typeof d.labels === 'string' ? d.labels : '',
  };
  return draftIsBlank(draft) ? null : draft;
}

// ── «Mappe» (SPEC §181): the project's code maps ────────────────────────────

export const MAPS_ACTIVE = ['queued', 'waiting', 'running'];

/** The map page for a sandboxed iframe and «Apri» (the space from the path). */
export function mapsViewUrl(sid, pid) {
  const enc = encodeURIComponent;
  return `/assist/v1/app/spaces/${enc(sid)}/projects/${enc(pid)}/maps/floorplan/view`;
}

/**
 * The tab's state from `GET …/maps`:
 * `phase` none | active | ready | failed | unavailable; the job's `state`,
 * `position` and `progress` while active; for a map, its short `commit`,
 * `behind` (null = unknown), `stale`; the last job's `error` when it failed
 * (a map may still be there); `action` generate | update | null.
 */
export function mapsState(d) {
  const st = (d && d.status) || null;
  const meta = (d && d.meta) || null;
  const active = !!st && MAPS_ACTIVE.includes(st.state);
  const failed = !!st && st.state === 'failed';
  let phase = 'none';
  if (active) phase = 'active';
  else if (meta) phase = 'ready';
  else if (failed) phase = 'failed';
  else if (d && d.available === false) phase = 'unavailable';
  const behind = d && Number.isInteger(d.behind) ? d.behind : null;
  return {
    phase,
    state: st ? st.state : '',
    position: active && Number.isInteger(st.position) ? st.position : null,
    progress: active ? st.progress || null : null,
    // SPEC §181 decision 9: the local model translating what came out in English
    translating: active && st.translating && Number.isInteger(st.translating.total) ? st.translating : null,
    error: failed ? String(st.error || 'error') : '',
    commit: meta && meta.commit ? String(meta.commit).slice(0, 7) : '',
    behind,
    stale: behind !== null && behind > 0,
    reason: (d && d.reason) || '',
    action: d && d.can_generate && !active ? (meta ? 'update' : 'generate') : null,
  };
}

/** «12 min» / «1 h 5 min» from seconds ('' when unknown). */
export function mapsDuration(sec) {
  const s = Number(sec);
  if (!Number.isFinite(s) || s <= 0) return '';
  const m = Math.max(1, Math.round(s / 60));
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ''}`;
}

/** «1,2 M» / «850 k» / «900» tokens. */
export function mapsTokens(n, lang = 'en') {
  const v = Number(n);
  if (!Number.isFinite(v) || v <= 0) return '';
  const f = x => x.toLocaleString(lang, { maximumFractionDigits: 1 });
  if (v >= 1e6) return `${f(v / 1e6)} M`;
  if (v >= 1e3) return `${f(Math.round(v / 1e3))} k`;
  return String(Math.round(v));
}

/** SPEC §181 decision 9: the languages a map can be written in. */
export const MAPS_LANGUAGES = ['it', 'en', 'fr', 'es', 'de'];

/**
 * The person's choice for the next run, from the server's `choices`
 * (GET …/maps, or GET …/maps/options for a new project) and what they
 * picked so far (`picked` {model, language}, may be empty):
 * `model` local | cloud (cloud only while available), `language` (picked,
 * else the project's last, else the UI language when offered, else the
 * first), `cloud` {available, reason, label}.
 */
export function mapsChoice(choices, uiLang, picked = {}) {
  const c = choices || {};
  const models = Array.isArray(c.models) ? c.models : [{ id: 'local', available: true }];
  const cloudOpt = models.find(m => m && m.id === 'cloud') || { id: 'cloud', available: false, reason: 'no_key' };
  const cloud = { available: !!cloudOpt.available, reason: cloudOpt.available ? '' : (cloudOpt.reason || 'no_key'),
    label: cloudOpt.label || '' };
  const langs = (Array.isArray(c.languages) && c.languages.length ? c.languages : MAPS_LANGUAGES)
    .filter(l => MAPS_LANGUAGES.includes(l));
  const want = (picked && picked.model) || c.default_model || 'local';
  const model = want === 'cloud' && cloud.available ? 'cloud' : 'local';
  const ui = String(uiLang || '').slice(0, 2).toLowerCase();
  const language = [picked && picked.language, c.language, ui].find(l => l && langs.includes(l)) || langs[0] || 'it';
  return { model, language, languages: langs, cloud };
}

/** The body of «Genera / Aggiorna» for a choice. */
export function mapsGenerateBody(choice, tool = 'floorplan') {
  const ch = choice || {};
  const body = { tool, model: ch.model === 'cloud' ? 'cloud' : 'local' };
  if (ch.language && MAPS_LANGUAGES.includes(ch.language)) body.language = ch.language;
  return body;
}

/**
 * P2 (SPEC §181.15): the automatic refresh as the tab shows it, from
 * `GET …/maps` (`auto`, `can_auto`, `choices`): `show` (the person may
 * change it), `enabled`, `model` local | cloud, `cloudAvailable` (the
 * space's Claude key, not under the local policy), `due` (the next run's
 * time, ms, when one is scheduled), `last` (why the last automatic run
 * started: merge | weekly | first), `error` (the poll's last problem).
 */
export function mapsAutoView(d) {
  const a = (d && d.auto) || {};
  const st = a.state || {};
  const cloudOpt = ((d && d.choices && d.choices.models) || []).find(m => m && m.id === 'cloud');
  const last = String(st.last_reason || '').replace(/^auto:/, '');
  return {
    show: !!(d && d.can_auto),
    enabled: !!a.enabled,
    model: a.model === 'cloud' ? 'cloud' : 'local',
    cloudAvailable: !!(cloudOpt && cloudOpt.available),
    by: a.by || '',
    due: Number.isFinite(st.due_at) && st.due_at > 0 ? Math.round(st.due_at * 1000) : null,
    last: ['merge', 'weekly', 'first'].includes(last) ? last : '',
    error: st.error ? String(st.error) : '',
  };
}

/** The body of `PUT …/maps/auto`: on/off and the model (cloud only when asked). */
export function mapsAutoBody(enabled, cloud = false) {
  return enabled ? { auto: true, model: cloud ? 'cloud' : 'local' } : { auto: false };
}

/** SPEC §181.16: why a cloud run ran on the local model (`meta.cloud_fallback`, `run.cloud_fallback`). */
export const MAPS_FALLBACKS = ['budget.project_over', 'budget.project_paused', 'models.budget_exceeded',
  'models.unavailable', 'policy', 'assist_down'];

/**
 * SPEC §181.16: what the maps cost the project this month, from `GET …/maps`
 * (`budget`): `show` once a run is recorded or the project is over budget,
 * `tokens`, `runs`, `seconds`, `amount` with its `currency` (paid models
 * only, else null), `blocked` (the project is over its budget: a cloud run
 * goes local; '' otherwise), `paused` (over with the hard stop).
 */
export function mapsBudgetView(d) {
  const b = (d && d.budget) || {};
  const n = v => (Number.isFinite(Number(v)) && Number(v) > 0 ? Number(v) : 0);
  const blocked = ['budget.project_over', 'budget.project_paused'].includes(b.cloud_blocked) ? b.cloud_blocked : '';
  const runs = Math.round(n(b.runs));
  const amount = n(b.amount);
  return {
    show: runs > 0 || !!blocked,
    tokens: Math.round(n(b.tokens)),
    runs,
    seconds: n(b.seconds),
    amount: amount && b.currency ? amount : null,
    currency: amount && b.currency ? String(b.currency) : '',
    blocked,
    paused: blocked === 'budget.project_paused',
  };
}

/** The known reason a cloud run went local ('' = none or unknown). */
export function mapsFallback(code) {
  return MAPS_FALLBACKS.includes(code) ? code : (code ? 'other' : '');
}

// ── P4 (SPEC §181.17): Archify's diagrams on demand ─────────────────────────

/** Archify's native diagram types (the server's DIAGRAM_TYPES). */
export const DIAGRAM_TYPES = ['architecture', 'workflow', 'sequence', 'dataflow', 'lifecycle', 'erd', 'class', 'tree',
  'timeline', 'waterfall'];

/** One diagram's page for a sandboxed iframe and «Apri» (the space from the path). */
export function diagramViewUrl(sid, pid, slug) {
  const enc = encodeURIComponent;
  return `/assist/v1/app/spaces/${enc(sid)}/projects/${enc(pid)}/maps/archify/${enc(slug)}/view`;
}

/**
 * The diagrams part of `GET …/maps`: `list` (newest first: slug, title, type,
 * short commit, generated_at, model, cloud, language, fallback), the current
 * or last diagram job (`job.phase` active | failed | done | ''), whether the
 * person may draw (`canDraw`) and whether the project is full (`full`).
 */
export function diagramsState(d) {
  const rows = Array.isArray(d && d.diagrams) ? d.diagrams : [];
  const list = rows.filter(m => m && typeof m.slug === 'string').map(m => ({
    slug: m.slug,
    title: String(m.title || m.question || m.slug),
    type: DIAGRAM_TYPES.includes(m.type) ? m.type : '',
    commit: m.commit ? String(m.commit).slice(0, 7) : '',
    generatedAt: m.generated_at || '',
    model: m.model || '',
    cloud: !!m.cloud,
    language: MAPS_LANGUAGES.includes(m.language) ? m.language : '',
    question: m.question || '',
    fallback: mapsFallback(m.cloud_fallback),
  }));
  const st = (d && d.diagram_status) || null;
  const state = st ? String(st.state || '') : '';
  const phase = MAPS_ACTIVE.includes(state) ? 'active' : state === 'failed' ? 'failed' : state === 'done' ? 'done' : '';
  const max = Number.isInteger(d && d.diagrams_max) ? d.diagrams_max : 0;
  return {
    list,
    canDraw: !!(d && d.can_draw) && phase !== 'active',
    full: max > 0 && list.length >= max,
    job: {
      phase,
      state,
      position: phase === 'active' && Number.isInteger(st.position) ? st.position : null,
      calls: phase === 'active' && st.progress ? st.progress.llm_calls || 0 : null,
      checking: phase === 'active' && !!st.checking,
      question: st ? String(st.question || '') : '',
      error: phase === 'failed' ? String(st.error || 'error') : '',
    },
  };
}

/** The body of «Nuovo diagramma»: the question, the type ('' = Archify chooses), the model and the language. */
export function diagramBody(question, type, choice) {
  const body = { question: String(question || '').trim() };
  if (DIAGRAM_TYPES.includes(type)) body.type = type;
  const ch = choice || {};
  body.model = ch.model === 'cloud' ? 'cloud' : 'local';
  if (ch.language && MAPS_LANGUAGES.includes(ch.language)) body.language = ch.language;
  return body;
}

// The project page's tabs follow the project's links. The server derives `capabilities` ONCE
// (brain_core.scopes.spaces.project_capabilities) and sends it on every project; clients only read it.
// Base tabs (overview, files, notes, documents, chat, members, wiki) are always offered; unknown = all.
const CODE_TABS = { ticket: 'tickets', codice: 'code', mappe: 'maps', architettura: 'architecture' };
export const tabOffered = (key, caps) => !caps || !CODE_TABS[key] || !!caps[CODE_TABS[key]];

/** The project home's section cards: every offered section but the home itself (panoramica), in order. */
export const homeSections = keys => keys.filter(k => k !== 'panoramica');
