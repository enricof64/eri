// SPDX-License-Identifier: MPL-2.0
/**
 * Possible duplicates among the contacts, with the REASON for each, and the hint for a test or placeholder card.
 *
 * Pure functions (no DOM, no fetch). The list rows (`GET /v1/crm/contacts`) carry the name, first and last name, nickname,
 * job and company; the phone numbers come from `GET /v1/crm/phone-index` (one entry per number). Nothing is ever merged
 * from here: a person looks at a group, picks the card that stays and confirms (a preview first).
 *
 * Reasons, strongest first:
 *   same_phone     the two cards share a phone number (compared on the last nine digits)
 *   same_name      the same words in the name, whatever the case, accents or order
 *   nickname_name  a card named by one word («Nova») and another whose nickname is that word
 */

const fold = (s) => String(s == null ? '' : s).normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();
const words = (s) => fold(s).split(/[^\p{L}\p{N}]+/u).filter(Boolean);
const nameKey = (p) => words(p.name || p.complete_name || `${p.first_name || ''} ${p.last_name || ''}`).sort().join(' ');

/** The part of a phone number that identifies it across `+33…`, `0033…` and national forms: its last nine digits (7 at least). */
export function phoneKey(raw) {
  const d = String(raw || '').replace(/\D/g, '');
  return d.length >= 7 ? d.slice(-9) : '';
}

export const REASONS = ['same_phone', 'same_name', 'nickname_name'];

/** Words that make a card look like a test or a placeholder (a hint only: the person decides). */
const PLACEHOLDER = /^(test|tests|prova|prove|demo|sample|esempio|exemple|placeholder|dummy|xxx+|asdf|qwerty|unknown|sconosciuto)$/u;

/** Does this card look like a test or placeholder record? `{test: 'Test Nova'}`-like names, or a name that is only such a word. */
export function looksLikePlaceholder(p) {
  const w = words(p && (p.name || p.complete_name || `${p.first_name || ''} ${p.last_name || ''}`));
  if (!w.length) return false;
  return w.length <= 3 && w.some((x) => PLACEHOLDER.test(x));
}

/**
 * @param people  list rows
 * @param phones  entries of the phone index: [{contact_id, phone}]
 * @returns [{members: [row], reasons: [code], ids: [id]}] — strongest groups first
 */
export function duplicateCandidates(people, phones = []) {
  const rows = (people || []).filter((p) => p && p.id != null);
  const byId = new Map(rows.map((p) => [String(p.id), p]));
  const parent = new Map(rows.map((p) => [String(p.id), String(p.id)]));
  const find = (x) => { while (parent.get(x) !== x) { parent.set(x, parent.get(parent.get(x))); x = parent.get(x); } return x; };
  const pairs = new Map();      // "a|b" -> Set(reason)
  const link = (a, b, why) => {
    a = String(a); b = String(b);
    if (a === b || !byId.has(a) || !byId.has(b)) return;
    const k = Number(a) < Number(b) ? `${a}|${b}` : `${b}|${a}`;
    if (!pairs.has(k)) pairs.set(k, new Set());
    pairs.get(k).add(why);
    parent.set(find(a), find(b));
  };
  const bucket = (keyOf, why) => {
    const m = new Map();
    for (const p of rows) { const k = keyOf(p); if (!k) continue; if (!m.has(k)) m.set(k, []); m.get(k).push(String(p.id)); }
    for (const ids of m.values()) for (let i = 1; i < ids.length; i++) link(ids[0], ids[i], why);
  };
  bucket(nameKey, 'same_name');
  // phones: several numbers per card; two cards sharing one number
  const byPhone = new Map();
  for (const e of phones || []) {
    const k = phoneKey(e.phone); const id = String(e.contact_id);
    if (!k || !byId.has(id)) continue;
    if (!byPhone.has(k)) byPhone.set(k, new Set());
    byPhone.get(k).add(id);
  }
  for (const set of byPhone.values()) { const ids = [...set]; for (let i = 1; i < ids.length; i++) link(ids[0], ids[i], 'same_phone'); }
  // a one-word card named like another card's nickname
  const nick = new Map();
  for (const p of rows) { const k = fold(p.nickname).trim(); if (k) { if (!nick.has(k)) nick.set(k, []); nick.get(k).push(String(p.id)); } }
  for (const p of rows) {
    const w = words(p.name || p.complete_name);
    if (w.length !== 1) continue;
    for (const other of nick.get(w[0]) || []) link(p.id, other, 'nickname_name');
  }
  const groups = new Map();
  for (const p of rows) { const r = find(String(p.id)); if (!groups.has(r)) groups.set(r, []); groups.get(r).push(p); }
  const out = [];
  for (const members of groups.values()) {
    if (members.length < 2) continue;
    const ids = new Set(members.map((m) => String(m.id)));
    const reasons = new Set();
    for (const [k, rs] of pairs) { const [a, b] = k.split('|'); if (ids.has(a) && ids.has(b)) rs.forEach((r) => reasons.add(r)); }
    members.sort((a, b) => richness(b) - richness(a) || Number(a.id) - Number(b.id));
    out.push({ members, ids: members.map((m) => m.id), reasons: REASONS.filter((r) => reasons.has(r)) });
  }
  return out.sort((a, b) => REASONS.indexOf(a.reasons[0]) - REASONS.indexOf(b.reasons[0]) || String(a.members[0].name).localeCompare(String(b.members[0].name)));
}

/** How much a row says: the card that says most is the default survivor. */
export function richness(p) {
  return words(p.name).length * 2 + (p.last_name ? 2 : 0) + (p.job ? 1 : 0) + (p.company ? 1 : 0) + (p.description ? 1 : 0) + (p.nickname ? 0.5 : 0);
}

/** Ids of every card that is in some candidate group (the rows get a «possible duplicate» mark). */
export function duplicateIdSet(groups) {
  const s = new Set();
  for (const g of groups || []) for (const m of g.members) s.add(String(m.id));
  return s;
}

/** Side by side: the same fields of two contact details (`GET /v1/crm/contacts/{id}`), each flagged `same` when equal. Values only; the views escape. */
export function compareDetails(a, b) {
  const get = (d) => {
    const c = (d && d.contact) || {};
    const fields = (d && d.fields) || [];
    const by = (re) => fields.filter((f) => re.test(String(f.type || f.label || ''))).map((f) => String(f.value || '').trim()).filter(Boolean);
    return {
      name: String(c.complete_name || '').replace(/\s*\([^)]*\)\s*$/u, '') || [c.first_name, c.last_name].filter(Boolean).join(' '),
      nickname: String(c.nickname || ''),
      birthday: String(c.information && c.information.dates && c.information.dates.birthdate && c.information.dates.birthdate.date || '').slice(0, 10),
      job: [c.information && c.information.career && c.information.career.job, c.information && c.information.career && c.information.career.company].filter(Boolean).join(', '),
      phones: by(/phone|tel/i),
      emails: by(/mail/i),
      addresses: ((d && d.addresses) || []).map((x) => [x.street, x.postal_code, x.city, x.country].filter(Boolean).join(' ')).filter(Boolean),
      notes: Array.isArray(d && d.notes) ? d.notes.length : 0,
      tags: ((d && d.tags) || []).map(String),
    };
  };
  const x = get(a); const y = get(b);
  const same = (k) => JSON.stringify(x[k]) === JSON.stringify(y[k]);
  return ['name', 'nickname', 'birthday', 'job', 'phones', 'emails', 'addresses', 'notes', 'tags'].map((k) => ({ key: k, keep: x[k], drop: y[k], same: same(k) }));
}
