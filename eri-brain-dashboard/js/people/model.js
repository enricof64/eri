// SPDX-License-Identifier: MPL-2.0
/**
 * Pure model of the people screens on the native PIM backend (contacts C1-C4): the relations tree, the timeline, the commitments,
 * the list filters, the duplicate finder. No DOM, no fetch, no i18n: the views draw what this returns.
 * Shapes are the ones of `/v1/pim/...` (docs/dev/eri-pim-roadmap.md). Fictional data in the tests.
 */
import { parseIso, isoOf } from '../tabs/crm-heat-model.js';

/** The relation types, in the order the picker offers them (same codes as `pim.relation_type`). */
export const REL_TYPES = ['partner', 'spouse', 'parent', 'child', 'sibling', 'grandparent', 'grandchild', 'uncle_aunt', 'nibling', 'cousin',
  'parent_in_law', 'child_in_law', 'sibling_in_law', 'friend', 'colleague', 'neighbour', 'acquaintance', 'other'];
/** Types that may carry a side (the service refuses it elsewhere). */
export const SIDED = new Set(['grandparent', 'uncle_aunt', 'cousin']);
export const SIDES = ['maternal', 'paternal'];
const FAMILY = new Set(['partner', 'spouse', 'parent', 'child', 'sibling', 'grandparent', 'grandchild', 'uncle_aunt', 'nibling', 'cousin',
  'parent_in_law', 'child_in_law', 'sibling_in_law']);
export const SOURCES = ['manual', 'call_note', 'call_transcript', 'messaging', 'mail', 'photo', 'import'];
export const IX_KINDS = ['call', 'message', 'mail', 'meeting', 'event', 'note', 'photo'];

export const isFamily = (code) => FAMILY.has(code);
export const sidedOk = (code) => SIDED.has(code);

/** An error of the service that means «this part is not switched on»: the panel hides, it does not complain. */
export function featureOff(err) {
  if (!err) return false;
  const m = String(err.message || '');
  return (err.status === 404 && /^pim\.[a-z_]*(disabled|api_off)$/.test(m)) || (err.status === 403 && m === 'pim.space_not_allowed');
}

/** The person is not in the PIM store (contacts from another CRM, ids that do not match): the part stays quietly empty. */
export const notHere = (err) => !!err && err.status === 404;

/** A request body for a relation written from the person's page: «other is `type` of this person». */
export function relationBody(selfId, form) {
  const type = REL_TYPES.includes(form.type) ? form.type : '';
  const other = Number(form.other);
  if (!type || !Number.isInteger(other) || other <= 0 || other === Number(selfId)) return null;
  const body = { person_id: other, other_id: Number(selfId), type };
  if (sidedOk(type) && SIDES.includes(form.side)) body.side = form.side;
  return body;
}

/**
 * The tree of a person (`GET .../people/{id}/tree`) as the page shows it: confirmed relations in two groups (family, then the
 * rest), the proposals to confirm on their own, and the relations between the people around them.
 * Each entry keeps `person_id`, `name`, `is`, `side`, `source`, `scope`.
 */
export function treeView(tree) {
  const rel = (tree && Array.isArray(tree.relations)) ? tree.relations : [];
  const around = (tree && Array.isArray(tree.among_others)) ? tree.among_others : [];
  const byName = (a, b) => String(a.name || '').localeCompare(String(b.name || ''), undefined, { sensitivity: 'base' });
  const order = (a, b) => REL_TYPES.indexOf(a.is) - REL_TYPES.indexOf(b.is) || byName(a, b);
  const confirmed = rel.filter((r) => r.source !== 'proposed');
  return {
    isMe: !!(tree && tree.is_me),
    family: confirmed.filter((r) => isFamily(r.is)).sort(order),
    others: confirmed.filter((r) => !isFamily(r.is)).sort(order),
    proposed: rel.filter((r) => r.source === 'proposed').sort(order),
    around: around.filter((r) => r.source !== 'proposed'),
    aroundProposed: around.filter((r) => r.source === 'proposed'),
    empty: !rel.length && !around.length,
  };
}

/** A «between other people» sentence is two names and a type: `{a, rel, b}` for the translation to order. */
export const aroundParts = (e) => ({ a: e.person_name || '', rel: e.type, b: e.other_name || '', side: e.side || '' });

/** Commitments by what the person has to do about them: to confirm, mine, theirs, closed. `today` is an ISO date. */
export function commitmentsView(list, today) {
  const rows = Array.isArray(list) ? list : [];
  const due = (c) => (parseIso(c.due) ? c.due : '');
  const state = (c) => {
    const dd = due(c);
    if (!dd || c.status !== 'open') return 'none';
    if (dd < today) return 'overdue';
    return daysBetween(today, dd) <= 2 ? 'soon' : 'later';
  };
  const byDue = (a, b) => (due(a) || '9999') .localeCompare(due(b) || '9999') || a.id - b.id;
  const withState = (c) => ({ ...c, dueState: state(c) });
  const open = rows.filter((c) => c.status === 'open').map(withState).sort(byDue);
  return {
    proposed: rows.filter((c) => c.status === 'proposed').map(withState),
    mine: open.filter((c) => c.direction === 'owed_by_me'),
    theirs: open.filter((c) => c.direction === 'owed_to_me'),
    closed: rows.filter((c) => c.status === 'done' || c.status === 'dismissed').map(withState).slice(0, 10),
    openCount: open.length,
  };
}

export function daysBetween(a, b) {
  const x = parseIso(a), y = parseIso(b);
  return x && y ? Math.round((y - x) / 86400000) : NaN;
}

/** The timeline: newest first, grouped by month, optionally narrowed by channel and kind. */
export function timelineView(items, { source = '', kind = '' } = {}) {
  const at = (r) => String(r.occurred_at || r.date || '');
  const rows = (Array.isArray(items) ? items : [])
    .filter((r) => (!source || r.source === source) && (!kind || r.kind === kind))
    .sort((a, b) => at(b).localeCompare(at(a)) || b.id - a.id);
  const groups = [];
  for (const r of rows) {
    const m = String(r.date || at(r)).slice(0, 7);
    if (!groups.length || groups[groups.length - 1].month !== m) groups.push({ month: m, items: [] });
    groups[groups.length - 1].items.push(r);
  }
  return { groups, total: rows.length };
}

export const IX_PAGE = 100;
/** The rows whose `description` is a short summary meant to be read on the timeline (a transcript or an import never is). */
export const TEXT_SOURCES = ['manual', 'call_note', 'messaging', 'mail'];
/** The rows the person may edit or clear the summary of: the ones the ingest wrote. */
export const EDITABLE_TEXT = ['messaging', 'mail'];
const COUNTS = /^×(\d{1,6}) \(↓(\d{1,6}) ↑(\d{1,6})\)$/;

/** `×12 (↓8 ↑4)`, the counts line the ingest writes, as numbers; anything else (a note, a call) is null. */
export function ixCounts(summary) {
  const m = COUNTS.exec(String(summary || '').trim());
  return m ? { n: Number(m[1]), in: Number(m[2]), out: Number(m[3]) } : null;
}

const clip = (v, n) => { const t = String(v || '').replace(/\s+/g, ' ').trim(); return t.length > n ? `${t.slice(0, n - 1)}…` : t; };

/** What one timeline row shows: the kind, the counts when it is a day of messages or mails, a title when it is anything else, and the
 *  short text (never a raw body: a transcript or an imported row shows none). */
export function entryView(r) {
  const counts = ixCounts(r.summary);
  return {
    id: r.id, kind: r.kind, source: r.source, date: r.date, counts,
    title: counts ? '' : clip(r.summary, 500),
    text: TEXT_SOURCES.includes(r.source) ? clip(r.description, 320) : '',
    editable: EDITABLE_TEXT.includes(r.source),
  };
}

/** Rows of two pages, newest page first, each id once. */
export function mergeById(a, b) {
  const seen = new Set();
  return [...(a || []), ...(b || [])].filter((r) => (seen.has(r.id) ? false : (seen.add(r.id), true)));
}

/** The date the next page starts from (the oldest loaded one; the server's `to` is inclusive, the merge drops the repeats). */
export function oldestDay(items) {
  let o = '';
  for (const r of items || []) { const d = String(r.date || ''); if (d && (!o || d < o)) o = d; }
  return o;
}

/** A body for a new timeline entry written by hand. `date` defaults to today; an empty summary is no entry. */
export function interactionBody(form, today) {
  const summary = String(form.summary || '').trim().slice(0, 500);
  if (!summary) return null;
  const date = parseIso(form.date) ? form.date : today;
  return { summary, kind: IX_KINDS.includes(form.kind) ? form.kind : 'note', source: 'manual', date };
}

export function commitmentBody(form) {
  const text = String(form.text || '').trim();
  if (!text) return null;
  const body = { text, direction: form.direction === 'owed_to_me' ? 'owed_to_me' : 'owed_by_me', status: 'open' };
  if (parseIso(form.due)) body.due = form.due;
  return body;
}

/** The next occurrence of the birthday and of every reminder, nearest first. `today` is an ISO date. */
export function upcomingDates(detail, today) {
  const year = Number(String(today).slice(0, 4));
  const out = [];
  const bd = detail && detail.contact && detail.contact.information && detail.contact.information.dates
    && detail.contact.information.dates.birthdate && detail.contact.information.dates.birthdate.date;
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(bd || ''));
  if (m) {
    let day = `${year}-${m[2]}-${m[3]}`;
    if (!parseIso(day)) day = '';           // 29 February in a year without one
    if (day && day < today) day = `${year + 1}-${m[2]}-${m[3]}`;
    if (parseIso(day)) out.push({ type: 'birthday', day, label: '', turns: Number(day.slice(0, 4)) - Number(m[1]), yearKnown: m[1] !== '0000' && Number(m[1]) > 1000 });
  }
  for (const r of (detail && detail.reminders) || []) {
    const day = String(r.next_expected_date || r.initial_date || '').slice(0, 10);
    if (parseIso(day) && day >= today) out.push({ type: 'reminder', day, label: r.title || '' });
  }
  return out.sort((a, b) => a.day.localeCompare(b.day)).map((x) => ({ ...x, inDays: daysBetween(today, x.day) }));
}

// ── the list ─────────────────────────────────────────────────────────────────

const fold = (s) => String(s || '').normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();

/** The people list narrowed and ordered. `flags` are sets of person ids from other calls (open commitments, proposals to confirm). */
export function filterPeople(people, { query = '', company = '', only = '', sort = 'name' } = {}, flags = {}) {
  const q = fold(query).trim();
  const out = (Array.isArray(people) ? people : []).filter((p) => {
    if (company && String(p.company || '') !== company) return false;
    if (only && !(flags[only] && flags[only].has(Number(p.id)))) return false;
    if (!q) return true;
    return fold([p.name, p.job, p.company, p.description].join(' ')).includes(q);
  });
  const byName = (a, b) => String(a.name || '').localeCompare(String(b.name || ''), undefined, { sensitivity: 'base' });
  if (sort === 'recent') out.sort((a, b) => String(b.last_updated || '').localeCompare(String(a.last_updated || '')) || byName(a, b));
  else out.sort(byName);
  return out;
}

export const companiesOf = (people) => [...new Set((people || []).map((p) => String(p.company || '')).filter(Boolean))]
  .sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' }));

/** Groups of people who look like the same person: same name once accents, case and word order are ignored. */
export function duplicateGroups(people) {
  const by = new Map();
  for (const p of people || []) {
    const key = fold(p.name).split(/[^\p{L}\p{N}]+/u).filter(Boolean).sort().join(' ');
    if (!key) continue;
    if (!by.has(key)) by.set(key, []);
    by.get(key).push(p);
  }
  return [...by.values()].filter((g) => g.length > 1);
}

/** What a merge would do, in counts, for the confirmation: `keep` stays, `drop` is folded into it. */
export function mergePlan(keep, drop, counts = {}) {
  if (!keep || !drop || Number(keep.id) === Number(drop.id)) return null;
  return { keep: keep.id, drop: drop.id, interactions: Number(counts.interactions) || 0, commitments: Number(counts.commitments) || 0, relations: Number(counts.relations) || 0 };
}

export { isoOf, parseIso };

/** The inverse of every type («A is parent of B» reads «B is child of A»). Kept equal to shared/pim-golden/relations/types.json by a test. */
export const INVERSE = { partner: 'partner', spouse: 'spouse', parent: 'child', child: 'parent', sibling: 'sibling', grandparent: 'grandchild',
  grandchild: 'grandparent', uncle_aunt: 'nibling', nibling: 'uncle_aunt', cousin: 'cousin', parent_in_law: 'child_in_law',
  child_in_law: 'parent_in_law', sibling_in_law: 'sibling_in_law', friend: 'friend', colleague: 'colleague', neighbour: 'neighbour',
  acquaintance: 'acquaintance', other: 'other' };

/** The id of the stored relation that says «a is `type` of b» (written either way round), or null. `rows` is `GET /v1/pim/relations`. */
export function findRelationId(rows, a, type, b) {
  const inv = INVERSE[type];
  const r = (Array.isArray(rows) ? rows : []).find((x) => (Number(x.person_id) === Number(a) && Number(x.other_id) === Number(b) && x.type === type)
    || (Number(x.person_id) === Number(b) && Number(x.other_id) === Number(a) && x.type === inv));
  return r && r.id != null ? r.id : null;
}
