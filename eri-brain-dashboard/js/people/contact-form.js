// SPDX-License-Identifier: MPL-2.0
/**
 * The contact form (new and edit) as pure functions: what the fields show for a contact, and what a save sends.
 *
 * The edit button used to open a form whose first lines read two names that nothing defined, so the click threw before
 * the dialog was built. These functions are the one place that turns a contact into form values and a form into a PATCH
 * body; they have tests, so the form cannot lose a field in silence again.
 *
 * `PATCH /v1/crm/contacts/{id}` writes the names, the nickname, the birthday and the description (the service leaves
 * phones, e-mails, addresses, organisation and title alone). A save sends ONLY what changed: an untouched field is never
 * rewritten, and an emptied one is sent as an empty string (the service clears a nickname, a description or a birthday
 * on `""`; `null` is dropped on the way and would change nothing).
 */

const str = (v) => (v == null ? '' : String(v));

/** The form's starting values for a contact (`c` is the `contact` object of `GET /v1/crm/contacts/{id}`). */
export function formValues(c) {
  const x = c || {};
  let first = str(x.first_name).trim();
  let last = str(x.last_name).trim();
  if (!first && !last) {
    // only the composed name is known: «First Last (Nickname)» -> first token, then the rest
    const parts = str(x.complete_name || x.name).replace(/\s*\([^)]*\)\s*$/u, '').trim().split(/\s+/).filter(Boolean);
    first = parts.shift() || '';
    last = parts.join(' ');
  }
  const bd = str(x.birthdate || (x.information && x.information.dates && x.information.dates.birthdate && x.information.dates.birthdate.date)).slice(0, 10);
  return { first, last, nickname: str(x.nickname).trim(), birthdate: /^\d{4}-\d{2}-\d{2}$/.test(bd) ? bd : '', description: str(x.description).trim() };
}

/** What the person typed, trimmed. */
export function readForm(raw) {
  const r = raw || {};
  return { first: str(r.first).trim(), last: str(r.last).trim(), nickname: str(r.nickname).trim(), birthdate: str(r.birthdate).trim(), description: str(r.description).trim() };
}

/** The refusal to show before sending, or `''`. */
export function problem(v) { return v.first ? '' : 'name_required'; }

/** The PATCH body of an edit: only the fields that changed. `{}` when nothing did (nothing is sent). */
export function patchBody(before, after) {
  const map = [['first', 'first_name'], ['last', 'last_name'], ['nickname', 'nickname'], ['birthdate', 'birthdate'], ['description', 'description']];
  const out = {};
  for (const [k, field] of map) if (str(before[k]) !== str(after[k])) out[field] = after[k];
  return out;
}

/** The POST body of a new contact: filled fields only, plus the first e-mail and phone. */
export function createBody(v, extra = {}) {
  const out = { first_name: v.first };
  if (v.last) out.last_name = v.last;
  if (v.nickname) out.nickname = v.nickname;
  if (v.birthdate) out.birthdate = v.birthdate;
  if (v.description) out.description = v.description;
  if (extra.email) out.email = String(extra.email).trim();
  if (extra.phone) out.phone = String(extra.phone).trim();
  return out;
}
