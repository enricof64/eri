// SPDX-License-Identifier: MPL-2.0
/**
 * Reviewing what an import left to look at: the notes that came in as «to review» (withheld from search and the assistant until a
 * person decides) and the import review items a person can dismiss. Pure logic, no DOM and no fetch: the controller is note-review.js.
 *
 * The routes are a person's own acts (`/v1/pim/note-review...`, `/v1/pim/import-review/dismiss`): an agent never calls them, and a
 * bulk action is always shown its count first (a dry run) and needs a second click, which carries that count back (`expect_count`).
 */

export const ACTIONS = ['confirm', 'keep_private'];

/** Why a part stays out of sight: the service is off for this server, or this is not a person's own personal space. */
export function hiddenError(err) {
  if (!err) return false;
  const m = String(err.message || '');
  return (err.status === 404) || (err.status === 503) || (err.status === 403 && /^pim\./.test(m)) || err.status === 501;
}

/** The request body for an action. `target`: {ids: [..]} | {person: 3} | {all: true}. `extra`: {dry_run, expect_count}. */
export function actionBody(action, target, user, extra = {}) {
  if (!ACTIONS.includes(action)) throw new Error('review.bad_action');
  const b = { action, user_id: user };
  if (target && Array.isArray(target.ids)) b.note_ids = target.ids.map(Number);
  else if (target && target.person != null) b.person_id = Number(target.person);
  else b.all = true;
  if (extra.dry_run) b.dry_run = true;
  if (extra.expect_count != null) b.expect_count = Number(extra.expect_count);
  return b;
}

export function dismissBody(user, person, extra = {}) {
  const b = { code: 'crm_only_contact', user_id: user };
  if (person != null) b.person_id = Number(person);
  if (extra.dry_run) b.dry_run = true;
  if (extra.expect_count != null) b.expect_count = Number(extra.expect_count);
  return b;
}

/** The notes of a response, as the views want them. */
export function notesOf(r) {
  return ((r && r.notes) || []).map((n) => ({ id: Number(n.id), personId: Number(n.person_id), person: String(n.person_name || ''), body: String(n.body || ''), createdAt: String(n.created_at || '') }));
}

/** Import review items of a response that a person can dismiss. */
export function dismissable(r) {
  return ((r && r.import_reviews) || []).filter((x) => x && x.dismissable !== false && (x.code || 'crm_only_contact') === 'crm_only_contact');
}

/** How many «crm_only_contact» items the summary counts. */
export function importCount(summary) {
  const row = ((summary && summary.import_reviews) || []).find((x) => x.code === 'crm_only_contact' && x.dismissable !== false);
  return row ? Number(row.count) || 0 : 0;
}

/**
 * The two-click rule for a bulk action. `armed` is null or {key, count}. A first click on `key` asks for the count (the caller runs a
 * dry run) and arms it; a click on the same armed key runs it; any other click disarms. Returns {run: bool, arm: bool}.
 */
export function clickBulk(armed, key) {
  if (armed && armed.key === key) return { run: true, arm: false };
  return { run: false, arm: true };
}
