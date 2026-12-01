// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Memory proposals — the pure part of «Proposte da documenti» in the «Memorie» tab
 * (docs/design/2026-11-29-memories-from-documents.md, B3). No DOM, no fetch.
 *
 * mem0-api `GET /v1/memory-proposals/queue` answers
 *   {budget: {daily, decided_today, remaining}, pending: {documents, proposals},
 *    documents: [{doc_id, title, source, proposals: [{id, fact, category, subject, subject_ref, evidence, reason}]}]}
 * A proposal is a fact a document suggests: it becomes a memory only when a person says yes.
 */

const REASONS = new Set(['sensitive_category', 'propose_document', 'third_party_fact', 'household_member']);

export function reasonKey(reason) {
  return `tab.memorie.proposals.reason.${REASONS.has(reason) ? reason : 'propose_document'}`;
}

/** A document title as stored (often URL-encoded from WebDAV paths), readable. */
export function docTitle(d) {
  let s = String((d && d.title) || '');
  if (!s && d && d.doc_id) s = String(d.doc_id).split('/').pop() || String(d.doc_id);
  try { s = decodeURIComponent(s); } catch { /* keep as is */ }
  return s;
}

/** Who a proposal is about: the owner needs no label, anybody else is named. */
export function aboutOf(p) {
  if (p && p.subject === 'third') return String(p.subject_ref || '').trim();
  return '';
}

/** The queue as the tab shows it: {documents, pending, remaining, done} (never throws on an old or odd answer). */
export function normalizeQueue(data) {
  const docs = Array.isArray(data && data.documents) ? data.documents.filter(d => d && Array.isArray(d.proposals) && d.proposals.length) : [];
  const b = (data && data.budget) || {};
  const pend = (data && data.pending) || {};
  return {
    documents: docs.map(d => ({ ...d, title: docTitle(d) })),
    remaining: Number.isFinite(b.remaining) ? b.remaining : docs.length,
    daily: Number.isFinite(b.daily) ? b.daily : 5,
    decidedToday: Number.isFinite(b.decided_today) ? b.decided_today : 0,
    pendingDocuments: Number.isFinite(pend.documents) ? pend.documents : docs.length,
    pendingProposals: Number.isFinite(pend.proposals) ? pend.proposals : docs.reduce((n, d) => n + d.proposals.length, 0),
  };
}

/** After a decision: the queue without those proposals (a document with none left disappears). */
export function withoutProposals(queue, ids) {
  const gone = new Set((ids || []).map(String));
  const documents = queue.documents
    .map(d => ({ ...d, proposals: d.proposals.filter(p => !gone.has(String(p.id))) }))
    .filter(d => d.proposals.length);
  const left = documents.reduce((n, d) => n + d.proposals.length, 0);
  return { ...queue, documents, pendingProposals: Math.max(0, queue.pendingProposals - (queue.documents.reduce((n, d) => n + d.proposals.length, 0) - left)) };
}

/** The «is this still true?» answer as the tab shows it: {cards, pending} (never throws on an old or odd answer). */
export function normalizeStale(data) {
  const cards = Array.isArray(data && data.results) ? data.results.filter(c => c && c.id && c.memory) : [];
  return { cards, pending: Number.isFinite(data && data.pending) ? data.pending : cards.length };
}
