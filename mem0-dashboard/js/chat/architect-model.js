// SPDX-License-Identifier: AGPL-3.0-only
/**
 * ERI Architect zone of the Studio — pure logic (docs/brain-assist/SPEC.md §814). No DOM, no network: tested in node
 * (tests/architect.test.mjs). The server decides who may use it: this module only reads what `GET /v1/builder/status`
 * says and keeps the conversation's bookkeeping.
 */
const NAME_RX = /^[a-z0-9][a-z0-9_-]{0,47}$/;

/** `GET /v1/builder/status` -> usable? A 404 (or anything without `available: true`) means «hidden». */
export const isAvailable = s => !!s && s.available === true;

/** A vault name from free text («My Notes key» -> `my-notes-key`); '' when nothing usable is left. */
export function secretSlug(text) {
  const s = String(text || '').toLowerCase().normalize('NFKD').replace(/[\u0300-\u036f]/g, '').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 48);
  return NAME_RX.test(s) ? s : '';
}

/** The reference the chat carries in place of a key. */
export const refOf = name => `{{secret:${name}}}`;

/** Inserts `ref` at the caret of `text` (end when the caret is unknown), with a space around it. */
export function insertRef(text, ref, caret) {
  const t = String(text || '');
  const at = Number.isInteger(caret) && caret >= 0 && caret <= t.length ? caret : t.length;
  const before = t.slice(0, at), after = t.slice(at);
  return before + (before && !/\s$/.test(before) ? ' ' : '') + ref + (after && !/^\s/.test(after) ? ' ' : '') + after;
}

/** The server moved a secret out of the text we sent: the bubble of that turn shows the reference version. */
export function applyRedaction(msgs, ev) {
  if (!ev || ev.type !== 'user_text_redacted' || typeof ev.text !== 'string') return msgs;
  const i = msgs.map(m => m.turnId).lastIndexOf(ev.turn_id);
  if (i < 0) return msgs;
  return msgs.map((m, k) => (k === i ? { ...m, text: ev.text, redacted: true } : m));
}

/** The first message of a session opened from an agent's page: the model learns what it is editing. */
export function targetNote(agent, text) {
  const name = String((agent && agent.name) || '').replace(/[«»\n]/g, ' ').slice(0, 80);
  return agent && agent.id ? `[I am editing my agent «${name}» (id ${agent.id}). Work on that agent only.]\n${text}` : text;
}

/** The most recent change that can still be undone, or null. */
export const lastUndoable = changes => (changes || []).find(c => c && c.undoable) || null;

/** Secret rows for display: name, reference, label, when it was last used (never a value; the API has none). */
export const secretRows = list => (list || []).map(s => ({
  name: String(s.name), ref: refOf(s.name), label: String(s.label || ''), used: (s.used_by || []).length,
  lastUsed: Number(s.last_used) || 0, created: Number(s.created) || 0,
}));

/** True for an installed catalogue/preset agent: «Restore original» applies. */
export const canRestoreOriginal = a => !!a && !!(a.hub || a.hub_ref || a.origin === 'hub');

/** A server error code -> i18n key suffix (`tab.chat.studio.arch.err.<x>`). */
export function errorKey(code) {
  const c = String(code || '');
  if (c === 'builder.changed') return 'changed';
  if (c === 'builder.nothing_to_undo') return 'nothing';
  if (c === 'builder.no_vault_key') return 'nokey';
  if (c === 'builder.secret_exists') return 'exists';
  if (c === 'builder.surface' || c === 'builder.not_found') return 'surface';
  return 'generic';
}
