// SPDX-License-Identifier: MPL-2.0
/**
 * The person's own name for their assistant: the pure part (no DOM, no fetch).
 *
 * The server is the authority: `clean_assistant_name` (packages/brain_core/assistant_name.py) validates on
 * write and on read, and PUT /v1/me/assistant-name answers 422 with a stable code for a rejected name. This
 * module only mirrors the SHAPE rules (charset, length, one letter) so the form can say what is wrong before
 * the round trip; the reserved-name list lives on the server only, so it cannot drift: the server's answer
 * is mapped to a message by `errorKey`.
 *
 * The name is untrusted text: render it with `isolateName()` of ./assistant.js (the one bidi isolator) and escape it for HTML as always.
 */
import { DEFAULT_ASSISTANT_NAME } from './assistant.js';

export const DEFAULT_NAME = DEFAULT_ASSISTANT_NAME;
export const MAX_LEN = 24;

const CHARSET = /^[\p{L}\p{M}\p{N} '’-]+$/u;
const HAS_LETTER = /\p{L}/u;

/**
 * Shape check of what the person typed. Returns `{ ok: true, name }` (NFC, trimmed, inner spaces collapsed)
 * or `{ ok: false, reason }` with reason = empty | too_long | charset | no_letter.
 */
export function check(raw) {
  const name = String(raw ?? '').normalize('NFC').replace(/ {2,}/g, ' ').trim();
  if (!name) return { ok: false, reason: 'empty' };
  if ([...name].length > MAX_LEN) return { ok: false, reason: 'too_long' };
  if (!CHARSET.test(name)) return { ok: false, reason: 'charset' };
  if (!HAS_LETTER.test(name)) return { ok: false, reason: 'no_letter' };
  return { ok: true, name };
}

/** i18n key of the message for a shape reason or a server code. Unknown things get the generic one. */
export function reasonKey(reason) {
  const known = ['empty', 'too_long', 'charset', 'no_letter', 'reserved', 'invalid', 'unavailable'];
  return `assistantname.err.${known.includes(reason) ? reason : 'generic'}`;
}

/**
 * Maps a failed PUT (an AssistError: `status`, `code`) to a reason understood by `reasonKey`. The server
 * answers 422 with `assistant_name.<invalid_chars|too_long|no_letter|reserved|empty|invalid_type>`.
 */
export function reasonFromError(err) {
  const status = Number(err && err.status);
  const code = String((err && err.code) || '').toLowerCase();
  if (status === 404 || status === 405 || status === 501) return 'unavailable';
  if (status === 422 || status === 400) {
    const why = code.replace(/^assistant_name[._]/, '');
    return { invalid_chars: 'charset', too_long: 'too_long', no_letter: 'no_letter', reserved: 'reserved', empty: 'empty' }[why] || 'invalid';
  }
  return 'generic';
}

/** Does this /v1/me answer come from a server that knows per-person assistant names? */
export const supported = me => !!me && typeof me === 'object' && Object.hasOwn(me, 'assistant_name_source');

/** `user` | `instance` | `default`; anything else counts as `default`. */
export const sourceOf = me => (me && ['user', 'instance'].includes(me.assistant_name_source) ? me.assistant_name_source : 'default');

/** The name to show: the resolved one from /v1/me, else the product default. */
export const currentName = me => String((me && me.assistant_name) || '').trim() || DEFAULT_NAME;

/** The PUT body: a name, or null to go back to the instance default. */
export const putBody = name => ({ name: name == null ? null : name });
