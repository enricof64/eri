// SPDX-License-Identifier: MPL-2.0
/**
 * The data SOURCE of the people screens: one interface, two backends.
 *
 *   · live: `/v1/pim/...` through the Brain's pass-through (off, 404 `pim.api_off`, unless the server has `PIM_API=on`), and the
 *     photo routes `/v1/people/...`. The people list and the card stay on `/v1/crm/...` (the tab reads them itself).
 *   · demo: invented people, in memory, only on localhost with `?people-demo=1` (never in production).
 *
 * Every method is async. The live calls go through `call(path, {method, body})`, injected so tests need no network.
 */
import * as D from './demo-data.js';
import { addDays, localToday } from './dates.js';
import { INVERSE, REL_TYPES, featureOff } from './model.js';
import { parseIso, isoOf } from '../tabs/crm-heat-model.js';

export function demoAllowed(loc = (typeof location !== 'undefined' ? location : null)) {
  if (!loc) return false;
  return /^(localhost|127\.0\.0\.1|\[::1\])$/.test(loc.hostname) && /[?&]people-demo=1\b/.test(loc.search || '');
}

const qs = (o) => { const p = new URLSearchParams(); for (const [k, v] of Object.entries(o)) if (v !== undefined && v !== null && v !== '') p.set(k, String(v)); const s = p.toString(); return s ? `?${s}` : ''; };

// ── live ─────────────────────────────────────────────────────────────────────

export function liveSource({ call, user, assist }) {
  const pim = (path, params, opts) => call(`/v1/pim${path}${qs({ ...params, user_id: user() })}`, opts || {});
  const body = (b) => ({ ...b, user_id: user() });
  return {
    mode: 'live',
    capabilities: { merge: true, eventPeople: false },
    /** What the service answers for each switch: 'on', 'off' (that switch is off), 'api_off' (the Brain's `PIM_API` is off) or 'error'. One read each. */
    async features() {
      const probe = async (path) => {
        try { await pim(path, {}); return 'on'; } catch (e) {
          if (e && e.status === 404 && /^pim\.api_off$/.test(String(e.message || ''))) return 'api_off';
          return featureOff(e) ? 'off' : 'error';
        }
      };
      const [relations, interactions] = await Promise.all([probe('/relations'), probe('/commitments')]);
      return { relations, interactions };
    },
    /** True when ANY part answers: a part that is off disappears alone, the others stay (the page used to hide everything when only relations was off). */
    async available() { const f = await this.features(); return f.relations === 'on' || f.interactions === 'on'; },
    tree: (id) => pim(`/people/${id}/tree`),
    relations: (scope) => pim('/relations', { scope }),
    suggestions: (id) => pim('/relations/suggestions', { person_id: id }),
    propose: () => pim('/relations/suggestions', {}, { method: 'POST', body: body({}) }),
    addRelation: (b) => pim('/relations', {}, { method: 'POST', body: body(b) }),
    confirmRelation: (id) => pim(`/relations/${id}`, {}, { method: 'PATCH', body: body({}) }),
    removeRelation: (id) => pim(`/relations/${id}`, {}, { method: 'DELETE' }),
    interactions: (id, f = {}) => pim(`/people/${id}/interactions`, { source: f.source, kind: f.kind, to: f.to, limit: 100 }),
    /** Edits the short text of an entry (an empty text clears it: the person's words from then on). */
    setInteractionText: (id, text) => pim(`/interactions/${id}`, {}, { method: 'PATCH', body: body({ description: String(text || '').slice(0, 300) }) }),
    addInteraction: (id, b) => pim(`/people/${id}/interactions`, {}, { method: 'POST', body: body(b) }),
    commitments: (id) => pim(`/people/${id}/commitments`),
    allCommitments: (status) => pim('/commitments', { status }),
    addCommitment: (id, b) => pim(`/people/${id}/commitments`, {}, { method: 'POST', body: body(b) }),
    setCommitment: (id, patch) => pim(`/commitments/${id}`, {}, { method: 'PATCH', body: body(patch) }),
    heat: (id, year, kinds) => pim(`/people/${id}/heatmap`, { year, kind: (kinds || []).join(',') }),
    photoLinks: (id) => pim(`/people/${id}/photo-links`),
    /** «This is me»: marks the contact as the owner (`on`, a POST: the pass-through has no PUT) or clears the mark. A person's act; the server moves a previous mark. */
    setSelf: (id, on) => pim(`/people/${id}/self`, {}, { method: on ? 'POST' : 'DELETE' }),
    photos: (id) => call(`/v1/people/${id}/photos${qs({ limit: 12, user_id: user() })}`, {}),
    /** The named people of the photo library (id and name only), to pick the one this contact is. */
    photoCandidates: (name) => call(`/v1/people/photos/candidates${qs({ name, user_id: user() })}`, {}),
    photoLink: (id, providerPersonId) => call(`/v1/people/${id}/photo-link`, { method: 'POST', body: body({ provider_person_id: providerPersonId }) }),
    photoUnlink: (linkId) => call(`/v1/people/photo-links/${linkId}${qs({ user_id: user() })}`, { method: 'DELETE' }),
    /** Counts the days of photos together (counts only) so the heatmap shows them. */
    photoSync: (id) => call(`/v1/people/${id}/photos/sync`, { method: 'POST', body: body({}) }),
    /** The addresses the interactions ingest could not match with certainty: the person decides (brain-assist, personal). */
    toConfirm: () => (assist ? assist('/v1/people-ingest/candidates') : Promise.resolve({ candidates: [] })),
    confirmCandidate: (cid, personId) => assist(`/v1/people-ingest/candidates/${cid}/confirm`, { method: 'POST', body: { person_id: Number(personId) } }),
    dismissCandidate: (cid) => assist(`/v1/people-ingest/candidates/${cid}/dismiss`, { method: 'POST' }),
    /** The short summary of a person (roadmap C6, eri-brain-api; the writes are a signed-in person's). `lang`: the page's language. */
    summary: (id) => call(`/v1/people/${id}/summary${qs({ user_id: user() })}`, {}),
    putSummary: (id, b) => call(`/v1/people/${id}/summary`, { method: 'PUT', body: body(b) }),
    deleteSummary: (id) => call(`/v1/people/${id}/summary${qs({ user_id: user() })}`, { method: 'DELETE' }),
    regenerateSummary: (id, b) => call(`/v1/people/${id}/summary/regenerate`, { method: 'POST', body: body(b) }),
    /** What the ingest may read (brain-assist, the person's own: off until they turn it on). */
    ingestPrefs: () => (assist ? assist('/v1/people-ingest/prefs') : Promise.reject(Object.assign(new Error('people_ingest.person_only'), { status: 403 }))),
    putIngestPrefs: (b) => assist('/v1/people-ingest/prefs', { method: 'PUT', body: b }),
    /** Proposals about people (roadmap C3), brain-assist, the person's own data: the settings, what was proposed, and the two answers. */
    proactivePrefs: () => (assist ? assist('/v1/people-proactive/prefs') : Promise.reject(Object.assign(new Error('people_proactive.person_only'), { status: 403 }))),
    putProactivePrefs: (b) => assist('/v1/people-proactive/prefs', { method: 'PUT', body: b }),
    proactiveProposals: () => (assist ? assist('/v1/people-proactive/proposals') : Promise.resolve({ proposals: [] })),
    dismissProposal: (pid) => assist(`/v1/people-proactive/proposals/${pid}/dismiss`, { method: 'POST' }),
    snoozeProposal: (pid, days) => assist(`/v1/people-proactive/proposals/${pid}/snooze`, { method: 'POST', body: { days } }),
    /** Two cards of one person become one. Without `confirm` it is a PREVIEW (`dry_run: true`: what would move and what would be dropped); nothing changes. */
    merge: (keepId, dropId, { confirm = false } = {}) => pim('/people/merge', {}, { method: 'POST', body: body({ winner_id: Number(keepId), loser_id: Number(dropId), confirm: !!confirm }) }),
  };
}

// ── demo ─────────────────────────────────────────────────────────────────────

const nope = (status, message) => Object.assign(new Error(message), { status });

export function demoSource({ today = localToday() } = {}) {
  let people = D.people(today);
  let rels = D.relations();
  let ix = D.interactions(today);
  let cm = D.commitments(today);
  const links = D.PHOTO_LINKS.map((x) => ({ ...x }));
  const candidates = D.CANDIDATES.map((x) => ({ ...x, suggested: x.suggested.map((y) => ({ ...y })) }));
  let seq = 1000;
  const sums = { 4: { text: 'Dora is your grandmother on your mother side. She calls on Sundays and loves tea.', pinned: false, generated_at: `${today}T08:00:00Z`, edited_at: null, origin: 'machine' } };
  const ing = { enabled: false, sources: { messaging: false, mail: false }, window_days: 14, summaries: false };
  const pro = { enabled: true, quiet_start: '21:00', quiet_end: '08:00', max_per_day: 2, birthday_lead_days: 3, people: { 4: { cadence_days: 30, kinds: ['birthday', 'silence'] } } };
  const proposals = [{ id: '0123456789abcdef', person_id: 4, kind: 'silence', day: addDays(today, -1), state: 'sent', notification_id: '' },
    { id: 'fedcba9876543210', person_id: 4, kind: 'birthday', day: addDays(today, -40), state: 'dismissed', notification_id: '' }];
  const person = (id) => people.find((p) => p.id === Number(id));
  const nameOf = (id) => (person(id) || {}).name || '';
  const ego = D.ME;
  const edge = (r) => ({ id: r.id, person_id: r.person_id, other_id: r.other_id, type: r.type, inverse: INVERSE[r.type], side: r.side, term_gender: null,
    source: r.source, scope: (r.person_id === ego || r.other_id === ego) ? 'mine' : 'others', person_name: nameOf(r.person_id), other_name: nameOf(r.other_id) });
  const need = (id) => { if (!person(id)) throw nope(404, 'not found'); };
  let me = null;

  /** «A is parent of C» proposals from «A partner of B» and «B parent of C» (accepted rows only), not already there. */
  function suggest() {
    const acc = rels.filter((r) => r.source !== 'proposed');
    const parents = []; // [parent, child]
    for (const r of acc) { if (r.type === 'parent') parents.push([r.person_id, r.other_id]); if (r.type === 'child') parents.push([r.other_id, r.person_id]); }
    const out = [];
    for (const r of acc.filter((x) => x.type === 'partner' || x.type === 'spouse')) {
      for (const [a, b] of [[r.person_id, r.other_id], [r.other_id, r.person_id]]) {
        for (const [par, child] of parents) {
          if (par !== b || child === a) continue;
          const exists = rels.some((x) => (x.type === 'parent' && x.person_id === a && x.other_id === child) || (x.type === 'child' && x.person_id === child && x.other_id === a));
          if (!exists && !out.some((o) => o.person_id === a && o.other_id === child)) out.push({ id: null, person_id: a, other_id: child, type: 'parent', side: null, source: 'proposed', why: 'partner_of_a_parent', via_person_id: b });
        }
      }
    }
    return out.map((o) => ({ ...edge({ ...o, id: null }), source: 'proposed', why: o.why, via_person_id: o.via_person_id }));
  }

  function treeOf(id) {
    need(id);
    const x = Number(id);
    const readings = [];
    for (const r of rels) { readings.push({ ...r, from: r.person_id, to: r.other_id, code: r.type }); readings.push({ ...r, from: r.other_id, to: r.person_id, code: INVERSE[r.type] }); }
    const relations = readings.filter((r) => r.to === x).map((r) => ({ person_id: r.from, name: nameOf(r.from), is: r.code, of: x, side: r.side, term_gender: null,
      source: r.source, scope: (r.from === ego || r.to === ego) ? 'mine' : 'others', link: `/v1/pim/people/${r.from}/tree` }))
      .sort((a, b) => a.person_id - b.person_id);
    const near = new Set(relations.map((r) => r.person_id));
    const seen = new Set();
    const among = rels.filter((r) => r.person_id !== x && r.other_id !== x && near.has(r.person_id) && near.has(r.other_id)).filter((r) => { const k = `${r.person_id}-${r.other_id}-${r.type}`; if (seen.has(k)) return false; seen.add(k); return true; }).map(edge);
    return { person_id: x, is_me: x === ego, relations, among_others: among };
  }

  function heatOf(id, year, kinds) {
    need(id);
    const want = new Set(kinds || []);
    const byDay = new Map();
    const bump = (day, kind) => { if (want.size && !want.has(kind)) return; const m = byDay.get(day) || {}; m[kind] = (m[kind] || 0) + 1; byDay.set(day, m); };
    for (const r of ix.filter((i) => i.person_id === Number(id) && i.source !== 'photo')) bump(r.date, r.kind);
    if (links.some((l) => l.person_id === Number(id))) for (const p of D.photos(today)) bump(p.taken_at.slice(0, 10), 'photo');
    const all = [...byDay.entries()].map(([day, counts]) => { const w = Object.values(counts).reduce((a, b) => a + b, 0); return { day, counts, weight: w, level: w >= 5 ? 4 : w >= 3 ? 3 : w >= 2 ? 2 : 1 }; })
      .sort((a, b) => a.day.localeCompare(b.day));
    const set = new Set(all.map((d) => d.day));
    let streak = 0; let cur = set.has(today) ? today : addDays(today, -1);
    while (set.has(cur)) { streak++; cur = addDays(cur, -1); }
    let longest = 0, run = 0, prev = '';
    for (const d of all) { run = prev && addDays(prev, 1) === d.day ? run + 1 : 1; longest = Math.max(longest, run); prev = d.day; }
    const past = all.filter((d) => d.day <= today);
    const last = past.length ? past[past.length - 1].day : null;
    return { person_id: Number(id), year, kinds: [...want], days: all.filter((d) => d.day.startsWith(`${year}-`)),
      summary: { last_contact: last, days_since: last ? Math.round((parseIso(today) - parseIso(last)) / 86400000) : null, current_streak: streak, longest_streak: longest, days_with_contact: past.length, total: past.reduce((a, d) => a + d.weight, 0) } };
  }

  const contactDetail = (id) => {
    need(id);
    const p = person(id);
    return { contact: { id: p.id, first_name: p.first_name, last_name: p.last_name, complete_name: p.name, description: p.description, nickname: null,
      information: { dates: { birthdate: { date: p.birthdate || null } }, career: { job: p.job, company: p.company } } },
    fields: [], addresses: [], activities: [], notes: [], notes_error: false, reminders: p.id === 4 ? D.reminders(today) : [], tags: [] };
  };

  return {
    mode: 'demo',
    today,
    capabilities: { merge: true, eventPeople: true },
    async available() { return true; },
    async features() { return { relations: 'on', interactions: 'on' }; },
    async contacts() { return { contacts: people.map(({ birthdate, ...p }) => p), total: people.length }; },
    async contact(id) { return contactDetail(id); },
    async tree(id) { return treeOf(id); },
    async relations(scope) { return { ego, relations: rels.map(edge).filter((e) => !scope || scope === 'all' || e.scope === scope) }; },
    async suggestions(id) { const x = Number(id); return { suggestions: suggest().filter((s) => !x || s.person_id === x || s.other_id === x) }; },
    async propose() {
      const list = suggest();
      for (const s of list) rels.push({ id: ++seq, person_id: s.person_id, other_id: s.other_id, type: s.type, side: null, source: 'proposed' });
      return { proposed: list.length, relations: list };
    },
    async addRelation(b) {
      if (!REL_TYPES.includes(b.type)) throw nope(422, 'pim.unknown_relation_type');
      if (b.person_id === b.other_id) throw nope(422, 'pim.relation_to_self');
      const dup = rels.some((r) => (r.person_id === b.person_id && r.other_id === b.other_id && r.type === b.type) || (r.person_id === b.other_id && r.other_id === b.person_id && r.type === INVERSE[b.type]));
      if (dup) throw nope(409, 'pim.relation_exists');
      const row = { id: ++seq, person_id: b.person_id, other_id: b.other_id, type: b.type, side: b.side || null, source: 'manual' };
      rels.push(row);
      return edge(row);
    },
    async confirmRelation(id) { const r = rels.find((x) => x.id === Number(id)); if (!r) throw nope(404, 'not found'); r.source = 'manual'; return edge(r); },
    async removeRelation(id) { const n = rels.length; rels = rels.filter((x) => x.id !== Number(id)); if (n === rels.length) throw nope(404, 'not found'); return { deleted: 1 }; },
    async interactions(id, f = {}) {
      need(id);
      const rows = ix.filter((i) => i.person_id === Number(id) && (!f.source || i.source === f.source) && (!f.kind || i.kind === f.kind) && (!f.to || i.date <= f.to))
        .sort((a, b) => b.date.localeCompare(a.date) || b.id - a.id);
      return { person_id: Number(id), interactions: f.limit ? rows.slice(0, f.limit) : rows };
    },
    async setInteractionText(id, text) { const r = ix.find((x) => x.id === Number(id)); if (!r) throw nope(404, 'not found'); r.description = String(text || '').slice(0, 300); return r; },
    async addInteraction(id, b) { need(id); const row = { id: ++seq, person_id: Number(id), summary: b.summary, description: b.description || '', date: b.date || today, occurred_at: null, kind: b.kind || 'note', source: b.source || 'manual', external_ref: null, recording_consent: null }; ix.push(row); return { ...row, created: true }; },
    async commitments(id) { need(id); return { commitments: cm.filter((c) => c.person_id === Number(id)) }; },
    async allCommitments(status) { return { commitments: cm.filter((c) => !status || c.status === status) }; },
    async addCommitment(id, b) { need(id); const row = { id: ++seq, person_id: Number(id), interaction_id: null, text: b.text, direction: b.direction, due: b.due || null, status: b.status || 'open', source: 'manual', needs_confirmation: false }; cm.push(row); return row; },
    async setCommitment(id, patch) {
      const c = cm.find((x) => x.id === Number(id));
      if (!c) throw nope(404, 'not found');
      if (patch.status === 'proposed') throw nope(409, 'pim.bad_transition');
      Object.assign(c, patch.status ? { status: patch.status, needs_confirmation: false } : {}, patch.text ? { text: patch.text } : {}, 'due' in patch ? { due: patch.due } : {});
      return c;
    },
    heat: async (id, year, kinds) => heatOf(id, year, kinds),
    async photoLinks(id) { return { links: links.filter((l) => l.person_id === Number(id)) }; },
    async photoCandidates(name) {
      const all = D.PHOTO_PEOPLE;
      const q = String(name || '').trim().toLowerCase();
      return { people: q ? all.filter((x) => x.name.toLowerCase().includes(q)) : all };
    },
    async photoLink(id, providerPersonId) {
      need(id);
      if (links.some((l) => l.provider_person_id === providerPersonId)) throw nope(409, 'pim.photo_person_taken');
      const row = { id: ++seq, person_id: Number(id), provider: 'photo-service', provider_account: 'demo', provider_person_id: providerPersonId, linked_by: 'demo', created_at: today + 'T09:00:00Z' };
      links.push(row);
      return { ...row, created: true };
    },
    async photoUnlink(linkId) { const n = links.length; const i = links.findIndex((l) => l.id === Number(linkId)); if (i < 0) throw nope(404, 'not found'); links.splice(i, 1); return { deleted: n - links.length }; },
    async photoSync() { return { photos: 3, days: 3 }; },
    async toConfirm() { return { candidates: candidates.map((c) => ({ ...c })) }; },
    async confirmCandidate(cid, personId) {
      const i = candidates.findIndex((c) => c.id === cid);
      if (i < 0) throw nope(404, 'people_ingest.not_found');
      candidates.splice(i, 1);
      return { id: cid, state: 'linked', person_id: Number(personId) };
    },
    async dismissCandidate(cid) { const i = candidates.findIndex((c) => c.id === cid); if (i < 0) throw nope(404, 'people_ingest.not_found'); candidates.splice(i, 1); return { id: cid, state: 'dismissed' }; },
    async summary(id) { need(id); return { person_id: Number(id), ...(sums[Number(id)] || { text: null, pinned: false, generated_at: null, edited_at: null, origin: null }) }; },
    async putSummary(id, b) {
      need(id);
      const cur = sums[Number(id)];
      if (typeof b.text === 'string' && b.text.trim()) sums[Number(id)] = { text: b.text.trim(), pinned: b.pinned !== false, generated_at: null, edited_at: `${today}T09:00:00Z`, origin: 'owner' };
      else if (b.pinned === false && cur) sums[Number(id)] = { ...cur, pinned: false };
      else throw nope(422, 'send a text or pinned');
      return this.summary(id);
    },
    async deleteSummary(id) { need(id); const had = !!sums[Number(id)]; delete sums[Number(id)]; return { person_id: Number(id), deleted: had }; },
    async regenerateSummary(id) {
      need(id);
      if (Number(id) === ego) return { person_id: Number(id), status: 'skipped', reason: 'self', ...(await this.summary(id)) };
      if (sums[Number(id)] && sums[Number(id)].pinned) return { person_id: Number(id), status: 'pinned', ...(await this.summary(id)) };
      sums[Number(id)] = { text: `${nameOf(id)} is someone you know. Invented summary for the demo.`, pinned: false, generated_at: `${today}T09:00:00Z`, edited_at: null, origin: 'machine' };
      return { person_id: Number(id), status: 'generated', ...(await this.summary(id)) };
    },
    async ingestPrefs() { return { ...ing, sources: { ...ing.sources }, sources_available: ['messaging', 'mail'], window: { min: 1, max: 60 } }; },
    async putIngestPrefs(b) { Object.assign(ing, { ...b, sources: { ...ing.sources, ...(b.sources || {}) } }); return this.ingestPrefs(); },
    async proactivePrefs() { return { ...pro, people: { ...pro.people }, defaults: {}, kinds: ['birthday', 'commitment', 'silence'], limits: { max_per_day: { min: 1, max: 2 }, birthday_lead_days: { min: 1, max: 14 } }, cadence: { min: 7, max: 365, default: 60 } }; },
    async putProactivePrefs(b) {
      const { people: ppl, ...rest } = b;
      Object.assign(pro, rest);
      for (const [k, v] of Object.entries(ppl || {})) { if (v === null) delete pro.people[k]; else pro.people[k] = { ...v }; }
      return this.proactivePrefs();
    },
    async proactiveProposals() { return { proposals: proposals.map((x) => ({ ...x })) }; },
    async dismissProposal(pid) { const r = proposals.find((x) => x.id === pid); if (!r) throw nope(404, 'people_proactive.not_found'); r.state = 'dismissed'; return { id: pid, state: 'dismissed' }; },
    async snoozeProposal(pid) { const r = proposals.find((x) => x.id === pid); if (!r) throw nope(404, 'people_proactive.not_found'); r.state = 'snoozed'; return { id: pid, state: 'snoozed' }; },
    async setSelf(id, on) { need(id); me = on ? Number(id) : null; return { person_id: Number(id), is_self: on && me === Number(id) }; },
    async photos(id) {
      const linked = links.some((l) => l.person_id === Number(id));
      return { person_id: Number(id), with: null, linked, assets: linked ? D.photos(today) : [], more: false };
    },
    /** Folds `drop` into `keep`: its timeline, commitments and relations move, then the card goes. Demo only: no such route yet. */
    async merge(keepId, dropId, { confirm = true } = {}) {
      need(keepId); need(dropId);
      if (Number(keepId) === Number(dropId)) throw nope(422, 'merge.same');
      const k = Number(keepId), x = Number(dropId);
      if (!confirm) return { dry_run: true, merged: false, winner_id: k, loser_id: x, moved: { interactions: ix.filter((i) => i.person_id === x).length, commitments: cm.filter((c) => c.person_id === x).length,
        relations: rels.filter((r) => r.person_id === x || r.other_id === x).length, notes: 0, tags: 0 }, dropped: {}, card: { phones_added: 0, emails_added: 0 }, undo: { supported: false } };
      ix.forEach((i) => { if (i.person_id === x) i.person_id = k; });
      cm.forEach((c) => { if (c.person_id === x) c.person_id = k; });
      rels = rels.map((r) => ({ ...r, person_id: r.person_id === x ? k : r.person_id, other_id: r.other_id === x ? k : r.other_id })).filter((r) => r.person_id !== r.other_id)
        .filter((r, i, a) => a.findIndex((y) => y.person_id === r.person_id && y.other_id === r.other_id && y.type === r.type) === i);
      people = people.filter((p) => p.id !== x);
      return { merged: k, dropped: x };
    },
  };
}

export function createSource({ demo = false, call, user = () => '', assist } = {}) {
  return demo ? demoSource() : liveSource({ call, user, assist });
}
export { isoOf };
