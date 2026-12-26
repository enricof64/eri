// SPDX-License-Identifier: MPL-2.0
/**
 * Lavoro's calls, in one place (SPEC §49–§71).
 *
 * - eri-brain-api through `/api/` (spaces, projects, links, tickets, docs, «my
 *   work», sync identities and held comments): the person's own identity,
 *   the space named in the path.
 * - brain-assist through `/assist/v1/app/spaces/ws_…/…` (hub, «Codice», folder
 *   check, tracker, attachments, agents' policy): those routes act in the
 *   space of the request, so they always carry `X-Brain-Space` for the path's
 *   space. nginx lets through only these paths (nginx.conf).
 *
 * Errors keep the server's status, code and detail (a 409 on a stale ticket
 * carries `detail.current`, SPEC §58.3).
 */
import { assist } from '../chat/client.js';

const enc = encodeURIComponent;

export class WorkError extends Error {
  constructor(status, code, message, detail) {
    super(message || code || `HTTP ${status}`);
    this.status = status; this.code = code || ''; this.detail = detail;
  }
}

/** eri-brain-api, with the space of the path as the selector (SPEC §50.1). */
async function mem(sid, path, { method, body, headers = {} } = {}) {
  const h = { ...headers };
  if (sid) h['X-Brain-Space'] = sid;
  if (body !== undefined) h['Content-Type'] = 'application/json';
  let res;
  try {
    res = await fetch('/api' + path, { method: method || (body !== undefined ? 'POST' : 'GET'), headers: h,
      body: body !== undefined ? JSON.stringify(body) : undefined, credentials: 'same-origin', cache: 'no-store' });
  } catch (e) { throw new WorkError(0, 'network', e.message); }
  if (!res.ok) {
    let d = null;
    try { d = await res.json(); } catch { /* not JSON */ }
    const detail = d && d.detail;
    const code = res.headers.get('X-Error-Code') || (detail && typeof detail === 'object' && detail.code) || '';
    const msg = typeof detail === 'string' ? detail : (detail && detail.message) || '';
    throw new WorkError(res.status, code, msg, detail);
  }
  return res.status === 204 ? null : res.json();
}

/** brain-assist's app routes, in the space of the path. */
async function app(sid, path, opts = {}) {
  // The path's space is also the request's selector (SPEC §131: there is no
  // active space to borrow it from); the server refuses a space the person is
  // not in (404 space.not_found).
  try {
    return await assist(`/v1/app/spaces/${enc(sid)}${path}`, { ...opts, spaceId: sid });
  } catch (e) {
    throw new WorkError(e.status || 0, e.code || '', e.message, null);
  }
}

const qs = params => {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params || {})) if (v !== undefined && v !== null && v !== '') p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : '';
};

const S = sid => `/v1/spaces/${enc(sid)}`;

// ── eri-brain-api ────────────────────────────────────────────────────────────────
export const spaceInfo = sid => mem(sid, S(sid));
export const projects = sid => mem(sid, `${S(sid)}/projects`).then(d => d.projects || []);
export const project = (sid, pid) => mem(sid, `${S(sid)}/projects/${enc(pid)}`);
export const createProject = (sid, body) => mem(sid, `${S(sid)}/projects`, { body });
export const patchProject = (sid, pid, body) => mem(sid, `${S(sid)}/projects/${enc(pid)}`, { method: 'PATCH', body });
export const addLink = (sid, pid, link) => mem(sid, `${S(sid)}/projects/${enc(pid)}/links`, { body: link });
export const removeLink = (sid, pid, kind, ref) =>
  mem(sid, `${S(sid)}/projects/${enc(pid)}/links${qs({ kind, ref })}`, { method: 'DELETE' });
// Project faces (SPEC §846): what the project is (code, launch, ...); setting them applies each template once
export const facesCatalog = () => mem('', '/v1/project-faces');
export const projectFaces = (sid, pid) => mem(sid, `${S(sid)}/projects/${enc(pid)}/faces`);
export const setProjectFaces = (sid, pid, faces) => mem(sid, `${S(sid)}/projects/${enc(pid)}/faces`, { method: 'PUT', body: { faces } });
export const members = sid => mem(sid, `${S(sid)}/members`).then(d => d.members || []);
export const projectMembers = (sid, pid) => mem(sid, `${S(sid)}/projects/${enc(pid)}/members`).then(d => d.members || []);

export const tickets = (sid, params) => mem(sid, `${S(sid)}/tickets${qs(params)}`);
export const ticket = (sid, ref) => mem(sid, `${S(sid)}/tickets/${enc(ref)}`);
export const createTicket = (sid, pid, body, idemKey) =>
  mem(sid, `${S(sid)}/projects/${enc(pid)}/tickets`, { body, headers: idemKey ? { 'Idempotency-Key': idemKey } : {} });
export const patchTicket = (sid, ref, patch) => mem(sid, `${S(sid)}/tickets/${enc(ref)}`, { method: 'PATCH', body: patch });
export const transition = (sid, ref, status, version) =>
  mem(sid, `${S(sid)}/tickets/${enc(ref)}/transition`, { body: version ? { status, version } : { status } });
// SPEC §778: the project board and the atomic move (status + order). Never starts an agent.
export const board = (sid, pid, params) => mem(sid, `${S(sid)}/projects/${enc(pid)}/board${qs(params)}`);
export const moveTicket = (sid, ref, body, version) =>
  mem(sid, `${S(sid)}/tickets/${enc(ref)}/move`, { body: version ? { ...body, version } : body });
// Quarantine of external tracker text (0043): what waits for the owner, and the decision.
export const quarantine = sid => mem(sid, `${S(sid)}/quarantine`);
export const quarantineDecide = (sid, id, action) =>
  mem(sid, `${S(sid)}/quarantine/${enc(id)}/${action === 'approve' ? 'approve' : 'dismiss'}`, { method: 'POST', body: {} });
export const deleteTicket = (sid, ref) => mem(sid, `${S(sid)}/tickets/${enc(ref)}`, { method: 'DELETE' });
export const comment = (sid, ref, body) => mem(sid, `${S(sid)}/tickets/${enc(ref)}/comments`, { body: { body } });
export const editComment = (sid, ref, cid, body) =>
  mem(sid, `${S(sid)}/tickets/${enc(ref)}/comments/${enc(cid)}`, { method: 'PATCH', body: { body } });
export const deleteComment = (sid, ref, cid) =>
  mem(sid, `${S(sid)}/tickets/${enc(ref)}/comments/${enc(cid)}`, { method: 'DELETE' });
export const events = (sid, ref) => mem(sid, `${S(sid)}/tickets/${enc(ref)}/events`).then(d => d.events || []);
export const workflow = (sid, pid) => mem(sid, `${S(sid)}/projects/${enc(pid)}/workflow`).then(d => d.statuses || []);
export const docs = (sid, pid, kind) => mem(sid, `${S(sid)}/projects/${enc(pid)}/docs${qs({ kind })}`);
export const doc = (sid, pid, id) => mem(sid, `${S(sid)}/projects/${enc(pid)}/docs/${enc(id)}`);
export const meWork = () => mem('', '/v1/me/work');
export const held = sid => mem(sid, `${S(sid)}/sync/held`).then(d => d.held || []);
export const publish = (sid, cid) => mem(sid, `${S(sid)}/sync/comments/${enc(cid)}/publish`, { body: {} });
export const identities = sid => mem(sid, `${S(sid)}/sync/identities`).then(d => d.identities || []);
export const setIdentity = (sid, provider, login, userId) =>
  mem(sid, `${S(sid)}/sync/identities/${enc(provider)}/${enc(login)}`, { method: 'PUT', body: { user_id: userId } });
export const deleteIdentity = (sid, provider, login) =>
  mem(sid, `${S(sid)}/sync/identities/${enc(provider)}/${enc(login)}`, { method: 'DELETE' });

// ── brain-assist ────────────────────────────────────────────────────────────
const P = pid => `/projects/${enc(pid)}`;
export const hub = (sid, pid) => app(sid, `${P(pid)}/hub`);
export const code = (sid, pid) => app(sid, `${P(pid)}/code`);
// SPEC §86: the local forks of the project's repo, and their cleanup
export const forks = (sid, pid, fresh) => app(sid, `${P(pid)}/forks${qs({ fresh: fresh ? 'true' : '' })}`);
export const cleanForks = (sid, pid, paths) => app(sid, `${P(pid)}/forks/cleanup`, { body: { paths: paths || [] } });
// SPEC §87: the fork graph (laid out on the server) and one commit
export const forksGraph = (sid, pid, include, limit) => app(sid, `${P(pid)}/forks/graph${qs({ include, limit })}`);
/** Issue #355: the project's architecture diagram (Mermaid), `level` services | modules | files. Scope optional. */
export const architecture = (sid, pid, level, scope) => app(sid, `${P(pid)}/architecture${qs({ level, ...(scope ? { scope } : {}) })}`);
/** SPEC §181: the project's code maps (state), and «Genera / Aggiorna» (queues a job now). */
export const maps = (sid, pid) => app(sid, `${P(pid)}/maps`);
export const mapsSettings = (sid, pid, body) => app(sid, `${P(pid)}/maps/settings`, { method: 'PUT', body });
/** SPEC §181.15: the automatic refresh when work lands on the default branch (opt-in per project). */
export const mapsAuto = (sid, pid, body) => app(sid, `${P(pid)}/maps/auto`, { method: 'PUT', body });
export const mapsGenerate = (sid, pid, body = { tool: 'floorplan' }) => app(sid, `${P(pid)}/maps/generate`, { body });
/** SPEC §181.17: «Nuovo diagramma» (one Archify diagram, queued) and deleting one. */
export const mapsDiagram = (sid, pid, body) => app(sid, `${P(pid)}/maps/archify`, { body });
export const mapsDiagramDelete = (sid, pid, slug) => app(sid, `${P(pid)}/maps/archify/${enc(slug)}`, { method: 'DELETE' });
/** SPEC §181 decision 9: what a NEW project's map could run on (the space's Claude model, the languages). */
export const mapsOptions = sid => assist(`/v1/app/spaces/${enc(sid)}/maps/options`, { spaceId: sid });
export const forksCommit = (sid, pid, sha) => app(sid, `${P(pid)}/forks/commit${qs({ sha })}`);
export const linkCheck = (sid, pid, kind, ref) => app(sid, `${P(pid)}/links/check${qs({ kind, ref })}`);
export const tracker = (sid, pid) => app(sid, `${P(pid)}/tracker`);
export const trackerPreview = (sid, pid, ref) => app(sid, `${P(pid)}/tracker/preview${qs({ ref })}`);
export const trackerImport = (sid, pid, ref) => app(sid, `${P(pid)}/tracker/import`, { body: ref ? { ref } : {} });
export const webhook = (sid, pid, ref) => app(sid, `${P(pid)}/tracker/webhook${qs({ ref })}`);
export const webhookCreate = (sid, pid, ref) => app(sid, `${P(pid)}/tracker/webhook${qs({ ref })}`, { body: {} });
export const webhookTest = (sid, pid, ref) => app(sid, `${P(pid)}/tracker/webhook/test${qs({ ref })}`, { body: {} });
export const webhookDelete = (sid, pid, ref) => app(sid, `${P(pid)}/tracker/webhook${qs({ ref })}`, { method: 'DELETE' });
export const policy = sid => app(sid, '/agent-policy');
export const putPolicy = (sid, pol) => app(sid, '/agent-policy', { method: 'PUT', body: { policy: pol } });
// SPEC §85: ERI on a ticket — «Prepara un piano» / «Fai lavorare ERI», «Esegui il piano», «Chiudi con PR»
export const eri = (sid, ref) => app(sid, `/tickets/${enc(ref)}/eri`);
// `force`: «Avvia comunque» after a 409 board.blocked_by (SPEC §778.4); the second tap is deliberate
export const startEri = (sid, ref, plan, force) =>
  app(sid, `/tickets/${enc(ref)}/eri`, { body: force ? { plan: !!plan, force: true } : { plan: !!plan } });
export const executePlan = (sid, ref) => app(sid, `/tickets/${enc(ref)}/eri/execute`, { body: {} });
export const closeWithPr = (sid, ref, pr, status) =>
  app(sid, `/tickets/${enc(ref)}/close-with-pr`, { body: status ? { pr, status } : { pr } });
export const deleteAttachment = (sid, aid) => app(sid, `/attachments/${enc(aid)}`, { method: 'DELETE' });

/**
 * Upload: multipart `file` (SPEC §61.2), the space's header like the rest.
 * `commentId`: the file belongs to that comment (one of the person's own).
 */
export async function uploadAttachment(sid, ref, file, commentId) {
  const fd = new FormData();
  fd.append('file', file, file.name || 'file');
  if (commentId) fd.append('comment_id', commentId);
  const res = await fetch(`/assist/v1/app/spaces/${enc(sid)}/tickets/${enc(ref)}/attachments`, {
    method: 'POST', body: fd, headers: { 'X-Brain-Space': sid }, credentials: 'same-origin' });
  if (!res.ok) {
    let d = null;
    try { d = await res.json(); } catch { /* not JSON */ }
    throw new WorkError(res.status, d?.error?.code || '', d?.error?.message || '');
  }
  return res.json();
}

/**
 * Download: the route needs the space header, which a plain link cannot send,
 * so the bytes come through fetch and leave as a blob with the stored name.
 */
export async function downloadAttachment(sid, att) {
  const res = await fetch(`/assist/v1/app/spaces/${enc(sid)}/attachments/${enc(att.id)}`, {
    headers: { 'X-Brain-Space': sid }, credentials: 'same-origin', cache: 'no-store' });
  if (!res.ok) throw new WorkError(res.status, '', '');
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement('a');
  a.href = url; a.download = att.name || att.id;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

/**
 * An image attachment as a blob URL for a thumbnail or the full view (SPEC §84:
 * `?inline=1` returns the image type only when the file's bytes are a raster
 * image). The caller revokes the URL when the drawer closes.
 */
export async function attachmentImageUrl(sid, aid) {
  const res = await fetch(`/assist/v1/app/spaces/${enc(sid)}/attachments/${enc(aid)}?inline=1`, {
    headers: { 'X-Brain-Space': sid }, credentials: 'same-origin', cache: 'no-store' });
  if (!res.ok) throw new WorkError(res.status, '', '');
  const type = (res.headers.get('Content-Type') || '').split(';')[0].trim();
  if (!/^image\/(png|jpeg|gif|webp)$/.test(type)) throw new WorkError(415, 'not_an_image', '');
  return URL.createObjectURL(await res.blob());
}

// ── the person's settings (brain-assist, personal) ──────────────────────────
export const agendaPrefs = () => assist('/v1/agenda/prefs', { space: false });
export const putAgendaPrefs = body => assist('/v1/agenda/prefs', { method: 'PUT', body, space: false });
export const spaceConnections = sid => assist(`/v1/code/connections?space_id=${enc(sid)}`, { space: false });
// SPEC §126/§130: the person's default projects space («Nuovo progetto», and
// where the «Ticket» tab of a personal project offers to move it).
export const defaultProjectsSpace = () => assist('/v1/code/projects/space', { space: false });
