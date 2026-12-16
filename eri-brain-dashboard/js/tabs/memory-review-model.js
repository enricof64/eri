// SPDX-License-Identifier: MPL-2.0
/**
 * Memory provenance and review — the pure part of the «Memorie» tab
 * (docs/brain-assist/SPEC.md §166). No DOM, no fetch: what a fact's source
 * chip says, which badge it wears, which actions it offers. The Android app
 * reads the same `provenance` object from the same API.
 *
 * `provenance` is what eri-brain-api attaches to every memory:
 *   {kind: stated|document|conversation|imported|derived|scenario|unknown,
 *    said_by?, doc_id?, title?, page?, conversation_id?, confidence?,
 *    status: conflict|confirmed|unconfirmed, conflicts: [...], needs_review}
 */

const KINDS = new Set(['stated', 'document', 'conversation', 'imported', 'derived', 'scenario', 'unknown']);

/** The provenance of a memory, never null (an old server sends none: unknown). */
export function provOf(m) {
  const p = m && typeof m.provenance === 'object' && m.provenance ? m.provenance : {};
  const kind = KINDS.has(p.kind) ? p.kind : 'unknown';
  const conflicts = Array.isArray(p.conflicts) ? p.conflicts.filter(c => c && typeof c === 'object') : [];
  const status = conflicts.length ? 'conflict' : (p.confirmed_at ? 'confirmed' : 'unconfirmed');
  return { ...p, kind, conflicts, status };
}

/** A document title as stored (often URL-encoded from WebDAV paths), readable. */
export function docTitle(t, docId) {
  let s = String(t || '');
  if (!s && docId) s = String(docId).split('/').pop() || String(docId);
  try { s = decodeURIComponent(s); } catch { /* keep as is */ }
  return s;
}

/**
 * The source chip: `{key, params, open}` — `key` an i18n key under
 * tab.memorie.prov, `open` what a tap opens ({doc} / {conversation} / null).
 */
export function sourceChip(m) {
  const p = provOf(m);
  if (p.kind === 'document') {
    const title = docTitle(p.title, p.doc_id);
    const page = Number.isInteger(p.page) && p.page > 0 ? p.page : 0;
    return { key: page ? 'tab.memorie.prov.document_page' : 'tab.memorie.prov.document',
      params: { title: title || '—', page }, kind: p.kind,
      open: p.doc_id ? { doc: { docId: String(p.doc_id), title, page, quote: p.quote || '',
        source: String(p.source || ''), userId: String(m?.user_id || '') } } : null };
  }
  if (p.kind === 'conversation') {
    const who = p.said_by === 'assistant' ? 'assistant' : p.said_by === 'person' ? 'person' : 'unknown';
    return { key: `tab.memorie.prov.chat_${who}`, params: {}, kind: p.kind,
      open: p.conversation_id ? { conversation: String(p.conversation_id) } : null };
  }
  return { key: `tab.memorie.prov.${p.kind}`, params: {}, kind: p.kind, open: null };
}

/** The badge next to the chip: conflict, confirmed, to check (chat, unconfirmed) or none. */
export function badge(m) {
  const p = provOf(m);
  if (p.status === 'conflict') return 'conflict';
  if (p.status === 'confirmed') return 'confirmed';
  if (p.kind === 'conversation' && p.said_by !== 'person') return 'unconfirmed';
  if (isPastedImport(p)) return 'unconfirmed';
  return '';
}

/** Confidence as a percentage (distilled memories carry it), or ''. */
export function confidencePct(m) {
  const c = provOf(m).confidence;
  return typeof c === 'number' && c > 0 && c <= 1 ? Math.round(c * 100) : '';
}

/** What a pasted import collided with (SPEC §220): the live value it did not replace, or ''. */
export function collisionText(m) {
  const c = provOf(m).collides_with;
  return c && typeof c === 'object' ? String(c.text || '') : '';
}

/** The first open conflict as i18n params for «in conflitto con … p.N: dice …». */
export function conflictInfo(m) {
  const c = provOf(m).conflicts[0];
  if (!c) return null;
  const page = Number.isInteger(c.page) && c.page > 0 ? c.page : 0;
  return { title: docTitle(c.title, c.doc_id) || '—', page, mine: String(c.memory_value || ''),
    theirs: String(c.document_value || ''), docId: String(c.doc_id || ''), snippet: String(c.snippet || '') };
}

/** `via` values of facts that wait for «giusto» (eri-brain-api provenance.REVIEW_VIA): the pasted export
 *  (SPEC §220), the interview and the chat-export importers (SPEC §233, §234). */
export const REVIEW_VIA = ['export-prompt', 'onboarding-interview', 'chat-export'];

/** A fact from an import or the interview, kept for review until the person confirms it. */
export function isPastedImport(p) {
  return !!p && REVIEW_VIA.includes(p.via) && ['imported', 'stated', 'derived'].includes(p.kind);
}

/** Which review actions a row offers (Elimina and Correggi always). */
export function actions(m) {
  const p = provOf(m);
  return { confirm: p.status !== 'confirmed', useDocument: p.conflicts.length > 0,
    // «Vecchio» (SPEC §220): it was true once. Only for imported facts; the memory is retired, not deleted.
    outdated: isPastedImport(p) };
}

/** «Da rivedere» order: conflicts first, then the newest. */
export function sortReview(list) {
  const at = m => String(m?.updated_at || m?.created_at || '');
  return [...(Array.isArray(list) ? list : [])].sort((a, b) =>
    (provOf(b).status === 'conflict') - (provOf(a).status === 'conflict') || at(b).localeCompare(at(a)));
}

/** The memory after an action, without reloading the list. */
export function afterConfirm(m) {
  const p = provOf(m);
  return { ...m, provenance: { ...p, conflicts: [], status: 'confirmed', needs_review: false,
    confirmed_at: new Date().toISOString(), confirmations: (p.confirmations || 0) + 1 } };
}
