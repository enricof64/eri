// SPDX-License-Identifier: MPL-2.0
/**
 * The contact form (new and edit) as pure functions: what the fields show for a contact, and what a save sends.
 *
 * The edit button used to open a form whose first lines read two names that nothing defined, so the click threw before
 * the dialog was built. These functions are the one place that turns a contact into form values and a form into a PATCH
 * body; they have tests, so the form cannot lose a field in silence again.
 *
 * `PATCH /v1/crm/contacts/{id}` writes the names, the nickname, the birthday, the description, the organisation and title, and
 * the WHOLE lists of phones, e-mails and addresses (a list replaces the stored one; `[]` clears it). A save sends ONLY what
 * changed: an untouched field is never rewritten, and an emptied text is sent as an empty string (the service clears a
 * nickname, a description, a birthday, an organisation on `""`; `null` is dropped on the way and would change nothing).
 * A list is typed one entry per line; an address is `street; city; postal code; country`.
 */

const str = (v) => (v == null ? '' : String(v));

/** The form's starting values for a contact (`c` is the `contact` object of `GET /v1/crm/contacts/{id}`). */
export function formValues(c, extra = {}) {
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
  const career = (x.information && x.information.career) || {};
  return { first, last, nickname: str(x.nickname).trim(), birthdate: /^\d{4}-\d{2}-\d{2}$/.test(bd) ? bd : '', description: str(x.description).trim(),
    org: str(x.company || career.company).trim(), title: str(x.job || career.job).trim(),
    phones: lines(extra.phones), emails: lines(extra.emails), addresses: (extra.addresses || []).map(addressLine).filter(Boolean) };
}

const lines = (v) => (Array.isArray(v) ? v : []).map((x) => str(x).trim()).filter(Boolean);

/** `GET /v1/crm/contacts/{id}`: the values of the `fields` of one type (`phone`, `email`). */
export function fieldValues(detail, type) {
  return ((detail && detail.fields) || []).filter((f) => String(f.type || '').toLowerCase() === type).map((f) => str(f.value).trim()).filter(Boolean);
}

/** One address as the form's line: `street; city; postal code; country`. */
export function addressLine(a) {
  const x = a || {};
  const country = x.country && typeof x.country === 'object' ? x.country.name : x.country;
  const parts = [x.street, x.city, x.postal_code, country].map((v) => str(v).trim());
  return parts.some(Boolean) ? parts.join('; ') : '';
}

/** The line back to what the service takes. */
export function parseAddress(line) {
  const [street = '', city = '', postal = '', country = ''] = str(line).split(';').map((v) => v.trim());
  return { street, city, postal_code: postal, country };
}

/** What the person typed, trimmed. */
export function readForm(raw) {
  const r = raw || {};
  const list = (v) => (Array.isArray(v) ? v : str(v).split('\n')).map((x) => str(x).trim()).filter(Boolean);
  return { first: str(r.first).trim(), last: str(r.last).trim(), nickname: str(r.nickname).trim(), birthdate: str(r.birthdate).trim(), description: str(r.description).trim(),
    org: str(r.org).trim(), title: str(r.title).trim(), phones: list(r.phones), emails: list(r.emails), addresses: list(r.addresses) };
}

/** The refusal to show before sending, or `''`. */
export function problem(v) { return v.first ? '' : 'name_required'; }

/** The PATCH body of an edit: only the fields that changed. `{}` when nothing did (nothing is sent). */
export function patchBody(before, after) {
  const map = [['first', 'first_name'], ['last', 'last_name'], ['nickname', 'nickname'], ['birthdate', 'birthdate'], ['description', 'description'], ['org', 'organisation'], ['title', 'title']];
  const out = {};
  for (const [k, field] of map) if (str(before[k]) !== str(after[k])) out[field] = after[k];
  for (const k of ['phones', 'emails']) if (JSON.stringify(before[k] || []) !== JSON.stringify(after[k] || [])) out[k] = after[k] || [];
  if (JSON.stringify(before.addresses || []) !== JSON.stringify(after.addresses || [])) out.addresses = (after.addresses || []).map(parseAddress);
  return out;
}

/** The POST body of a new contact: filled fields only, plus the first e-mail and phone. */
export function createBody(v, extra = {}) {
  const out = { first_name: v.first };
  if (v.last) out.last_name = v.last;
  if (v.nickname) out.nickname = v.nickname;
  if (v.birthdate) out.birthdate = v.birthdate;
  if (v.description) out.description = v.description;
  if (v.org) out.organisation = v.org;
  if (v.title) out.title = v.title;
  if (extra.email) out.email = String(extra.email).trim();
  if (extra.phone) out.phone = String(extra.phone).trim();
  return out;
}
