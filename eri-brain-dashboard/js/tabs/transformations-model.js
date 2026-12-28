// SPDX-License-Identifier: MPL-2.0
/**
 * Transformations — the pure part of Impostazioni → Trasformazioni (eri-brain-api `/v1/transformations`). A transformation is a named
 * prompt the owner applies to one document; the result is stored, so the same document is not paid for twice unless asked again.
 * `GET /v1/transformations/` answers `{results: [{slug, name, description, prompt, output_kind, enabled, applicazioni}]}`.
 * No DOM, no fetch.
 */
export const KINDS = ['text', 'json'];
export const SLUG = /^[a-z0-9][a-z0-9-]{1,39}$/;
export const PLACEHOLDER = '{text}';

export function normalize(raw) {
  const rows = raw && typeof raw === 'object' && Array.isArray(raw.results) ? raw.results : [];
  return rows.filter(r => r && typeof r === 'object' && r.slug).map(r => ({
    slug: String(r.slug), name: String(r.name || r.slug), description: String(r.description || ''), prompt: String(r.prompt || ''),
    kind: KINDS.includes(r.output_kind) ? r.output_kind : 'text', enabled: r.enabled !== false, uses: Math.max(0, Number(r.applicazioni) || 0),
  }));
}

/** The first thing wrong with a form, as an i18n key suffix, or '' when it can be sent. The server checks again. */
export function problem(f) {
  if (!SLUG.test(String(f.slug || ''))) return 'slug';
  if (!String(f.name || '').trim()) return 'name';
  if (!String(f.prompt || '').includes(PLACEHOLDER)) return 'placeholder';
  if (!KINDS.includes(f.kind)) return 'kind';
  return '';
}

/** The body of the PUT for a form (or for a toggle: pass the transformation with `enabled` changed). */
export const body = f => ({
  slug: String(f.slug).trim(), name: String(f.name).trim(), description: String(f.description || '').trim(),
  prompt: String(f.prompt), output_kind: f.kind, enabled: f.enabled !== false,
});

/** A slug proposed from a name: «Riassunto breve» → `riassunto-breve`. */
export const slugOf = name => String(name || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase()
  .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40);

/** A result as text to read: a JSON output is indented when it parses, otherwise shown as it is. */
export function pretty(output, kind) {
  const s = String(output == null ? '' : output);
  if (kind !== 'json') return s;
  try { return JSON.stringify(JSON.parse(s), null, 2); } catch { return s; }
}

/** The apply answer → what to show: `{output, cached, model}`. */
export const applied = r => ({ output: String((r && r.output) || ''), cached: !!(r && r.cached), model: String((r && r.model) || '') });

/** Is the refusal «not the owner» (only the owner of the install manages them)? */
export const notOwner = e => !!e && e.status === 403;
