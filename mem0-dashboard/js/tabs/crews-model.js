// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Crews (SPEC §854): the pure part of the section: normalising what the server sends, turning the editor's draft into the
 * request body, and the labels of a run. No DOM, no network: tests/crews.test.mjs. The server is the judge of every rule
 * (caps, levels, confirmation); this only keeps the form from sending what it knows is wrong.
 */
export const KINDS = ['chat', 'coding', 'remote'];
export const LEVELS = ['classic', 'plan', 'semi_auto', 'full_auto'];
export const FLOWS = ['pipeline', 'fanout', 'review_loop'];
export const MAX_SLOTS = 10;
export const NAME = 'crews.name';          // the one i18n key of the section's name (SPEC §854)

/** Is the section off on this server? (`crews.off` is a 404 from every route.) */
export const isOff = e => !!e && (e.status === 404 || e.code === 'crews.off');

const str = v => (typeof v === 'string' ? v : '');
const arr = v => (Array.isArray(v) ? v : []);

export function normalizeCrew(c) {
  c = c && typeof c === 'object' ? c : {};
  const ac = c.auto_confirm && typeof c.auto_confirm === 'object' ? c.auto_confirm : {};
  return {
    id: str(c.id), name: str(c.name), description: str(c.description), project_id: c.project_id || null,
    autonomy: LEVELS.includes(c.autonomy) ? c.autonomy : 'classic',
    lead: normalizeSlot(c.lead, true),
    slots: arr(c.slots).map(s => normalizeSlot(s)),
    flow: { type: FLOWS.includes(c.flow?.type) ? c.flow.type : 'pipeline', steps: arr(c.flow?.steps).map(String), max_rounds: Number(c.flow?.max_rounds) || 2 },
    max_parallel: Number(c.max_parallel) || 2,
    autoConfirm: { needed: !!ac.needed, confirmed: !!ac.confirmed, by: ac.by || '', at: Number(ac.at) || 0 },
  };
}

export function normalizeSlot(s, lead = false) {
  s = s && typeof s === 'object' ? s : {};
  return {
    id: lead ? 'lead' : str(s.id), kind: KINDS.includes(s.kind) ? s.kind : 'chat', agent: str(s.agent), model: str(s.model),
    role: str(s.role), consent: LEVELS.includes(s.consent) ? s.consent : '', human_gate: s.human_gate === true, escalate: s.escalate === true,
    machine: str(s.machine), opt_in: s.opt_in === true,
  };
}

/** A fresh member row for the editor, with an id not used yet. */
export function newSlot(slots) {
  const used = new Set(arr(slots).map(s => s.id));
  let i = 1;
  while (used.has(`member${i}`)) i += 1;
  return normalizeSlot({ id: `member${i}`, kind: 'chat' });
}

/** The request body of the editor's draft (what `POST/PATCH /v1/crews` takes): empty overrides are left out. */
export function toBody(d) {
  const slot = (s, lead) => {
    const o = { id: s.id, kind: lead ? 'chat' : s.kind, role: s.role || '' };
    if (s.agent) o.agent = s.agent;
    if (s.model) o.model = s.model;
    if (!lead && s.consent && (s.kind !== 'chat' || s.consent === 'classic')) o.consent = s.consent;   // a chat member takes only classic
    if (!lead && s.human_gate) o.human_gate = true;
    if (!lead && s.escalate) o.escalate = true;
    if (!lead && s.kind === 'remote') { o.opt_in = s.opt_in === true; o.machine = s.machine; }
    return o;
  };
  const ids = d.slots.map(s => s.id);
  const steps = d.flow.steps.filter(x => ids.includes(x));
  return {
    name: d.name.trim(), description: d.description || '', autonomy: d.autonomy, max_parallel: d.max_parallel,
    lead: slot(d.lead, true), slots: d.slots.map(s => slot(s, false)),
    flow: { type: d.flow.type, steps, ...(d.flow.type === 'review_loop' ? { max_rounds: d.flow.max_rounds } : {}) },
    ...(d.project_id ? { project_id: d.project_id } : {}),
  };
}

/** What the form can say is wrong before it asks the server: [] when nothing. Keys are i18n keys of `tab.crews.err.*`. */
export function problems(d) {
  const out = [];
  if (!d.name.trim()) out.push('name');
  if (!d.slots.length) out.push('no_members');
  if (d.slots.length > MAX_SLOTS) out.push('cap');
  if (!d.lead.agent) out.push('lead_agent');
  if (d.slots.some(s => s.kind === 'chat' && !s.agent)) out.push('member_agent');
  if (d.slots.some(s => s.kind === 'remote' && (!s.machine || !s.opt_in))) out.push('remote');
  if (!d.flow.steps.length) out.push('flow_steps');
  if (d.flow.type === 'review_loop' && d.flow.steps.length < 2) out.push('loop_steps');
  return out;
}

/** The flow's steps follow the members: a removed member leaves the flow, a new one is not added by itself. */
export function removeSlot(d, id) {
  return { ...d, slots: d.slots.filter(s => s.id !== id), flow: { ...d.flow, steps: d.flow.steps.filter(x => x !== id) } };
}

/** Does saving this draft over `before` change what a confirmation covers? (a hint only: the server decides) */
export function mayNeedConfirm(d) {
  return d.slots.some(s => ['coding', 'remote'].includes(s.kind) && ['semi_auto', 'full_auto'].includes(s.consent || d.autonomy));
}

export const STATE_TONE = { waiting: 'muted', running: 'info', awaiting_human: 'warn', done: 'ok', failed: 'err', rejected: 'err' };

/** The run view's rows, in the order of the crew (lead last), from `GET /v1/crews/runs/{job}`. */
export function runRows(crew, view) {
  const slots = (view && view.progress && view.progress.slots) || {};
  const ids = [...crew.slots.map(s => s.id), 'lead'];
  return ids.map(id => {
    const st = slots[id] || {};
    return { id, state: st.state || 'waiting', steps: Number(st.steps) || 0, text: str(st.text) };
  });
}

/** What the person wrote directly to a member of this run, from the run view (SPEC §854.13). */
export const directOf = view => ((view && view.progress && view.progress.direct) || []).filter(d => d && d.slot);

/** Does the run wait for a person after this member? (SPEC §854.11: the level classic implies it; `human_gate` is the explicit flag) */
export function gated(d, s) {
  if (s.human_gate) return true;
  if (s.kind === 'chat') return s.consent === 'classic';
  return (s.consent || d.autonomy) === 'classic';
}

export const finished = view => !!view && !!view.job && ['done', 'failed'].includes(view.job.status);
export const gateOf = view => (view && view.gate_open && view.progress && view.progress.gate) || null;
