// SPDX-License-Identifier: MPL-2.0
/**
 * Beliefs — the pure part of «Cosa penso di te» in the «Memorie» tab (SPEC 807 M4). No DOM, no fetch.
 *
 * eri-brain-api `GET /v1/beliefs?user_id=` answers `{status: 'ok'|'disabled', items: [{id, belief_key, text, confidence,
 * evidence_ids, label, user_id}]}`. A belief is an INFERENCE the nightly reflect step made from what is already stored: never
 * a fact. Only a person's «sì» turns it into an ordinary confirmed fact; «no» archives it and the same idea is not proposed again.
 */

const num = v => { const x = Number(v); return Number.isFinite(x) ? x : 0; };

/** `{enabled, items}`; `disabled` (the switch is off) and any odd answer give no items, never an error. */
export function normalize(raw) {
  const r = raw && typeof raw === 'object' ? raw : {};
  const enabled = r.status === 'ok';
  const items = enabled && Array.isArray(r.items) ? r.items.filter(i => i && typeof i === 'object' && i.id && String(i.text || '').trim())
    .map(i => ({
      id: String(i.id), key: String(i.belief_key || ''), text: String(i.text).trim(),
      confidence: Math.min(1, Math.max(0, num(i.confidence))),
      evidence: Array.isArray(i.evidence_ids) ? i.evidence_ids.length : 0,
    })) : [];
  // the least sure last: the first ones are those worth a quick yes
  items.sort((a, b) => b.confidence - a.confidence || a.key.localeCompare(b.key));
  return { enabled, items };
}

/** How sure ERI is, in three words (a number would pretend a precision it does not have). */
export function level(confidence) {
  const c = num(confidence);
  return c >= 0.65 ? 'high' : c >= 0.4 ? 'mid' : 'low';
}

/** The list without a belief that was just decided. */
export const without = (view, id) => ({ ...view, items: view.items.filter(i => i.id !== id) });
