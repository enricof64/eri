// SPDX-License-Identifier: AGPL-3.0-only
// Contacts tab, «Fatti dai messaggi» (SPEC §190.4): the view model of one contact's fact notes.
// Pure: no DOM, no fetch. The server (brain-assist, owner in a personal context) marks a fact note
// with `fact: {fact_id, tags, source, date, manual, text}`; ordinary notes have no `fact`.

export const SUB_TAGS = ['salute', 'legale', 'famiglia', 'denaro', 'intimo', 'indirizzo'];

/** Split a contact's notes into fact cards and ordinary notes, newest first. */
export function splitNotes(notes) {
  const facts = [], plain = [];
  for (const n of Array.isArray(notes) ? notes : []) {
    if (n && n.fact && n.fact.fact_id) {
      facts.push({
        noteId: n.id, factId: n.fact.fact_id, text: String(n.fact.text || ''),
        tags: Array.isArray(n.fact.tags) ? n.fact.tags.filter(x => typeof x === 'string') : [],
        source: String(n.fact.source || ''), date: String(n.fact.date || ''), manual: !!n.fact.manual,
        sensitive: Array.isArray(n.fact.tags) && n.fact.tags.includes('sensibile'),
      });
    } else if (n) {
      plain.push(n);
    }
  }
  facts.sort((a, b) => (b.date || '').localeCompare(a.date || ''));
  return { facts, plain };
}

/** `all` | `sensitive`. */
export function filterFacts(facts, mode) {
  return mode === 'sensitive' ? facts.filter(f => f.sensitive) : facts;
}

/** The tags the edit box sends: lower case, no `#`, only sane words, unique. */
export function parseTags(input) {
  const out = [];
  for (const w of String(input || '').toLowerCase().split(/[\s,]+/)) {
    const t = w.replace(/^#/, '');
    if (/^[a-z0-9_-]{2,24}$/.test(t) && !out.includes(t)) out.push(t);
  }
  return out.slice(0, 12);
}

/** Layers of an audit with hits left, for the message after a delete. */
export function auditLeft(audit) {
  return Object.entries((audit && audit.hits) || {}).filter(([, n]) => n > 0).map(([k]) => k);
}
