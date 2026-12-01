// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Sistema → Istanza: la parte pura (testata in tests/istanza.test.mjs).
 */

const BOOL = new Set(['stt_hints']);

/**
 * What to PATCH: only the fields that changed, never one the environment pins
 * (the server would keep using the env value anyway, and saving it would only
 * hide that). An emptied text field means "forget the saved value" (null), so
 * the field falls back to its default.
 *
 * @param {Record<string, {value:any, stored:any, source:string}>} fields  GET /v1/admin/instance → fields
 * @param {{key:string, value:string}[]} inputs  what the form holds
 */
export function collectChanges(fields, inputs) {
  const out = {};
  for (const { key, value } of inputs) {
    const f = fields[key];
    if (!f || f.source === 'env') continue;
    if (BOOL.has(key)) {
      const v = value === 'true';
      if (v !== f.value) out[key] = v;
      continue;
    }
    const v = String(value ?? '').trim();
    const before = f.stored == null ? '' : String(f.stored);
    if (v === before) continue;
    out[key] = v === '' ? null : v;
  }
  return out;
}
