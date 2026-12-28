// SPDX-License-Identifier: MPL-2.0
/**
 * The short summary of a person (roadmap C6), the pure part: what the service answers turned into what the screen draws, the bodies
 * of the writes, and the words for the refusals. No DOM, no fetch (tests/people-summary.test.mjs).
 *
 * The text is written by a local model from the CRM data (origin `machine`) or by the owner (origin `owner`, always pinned: a
 * regeneration never touches it). A machine text is data about a third party, shown as such and never as the owner's words.
 */
export const MAX_TEXT = 700;

/** What the card of a person shows of the answer: the text (or nothing), who wrote it, and whether the job may rewrite it. */
export function view(r) {
  const text = r && typeof r.text === 'string' ? r.text.trim() : '';
  if (!text) return { has: false, text: '', pinned: false, owner: false, generatedAt: '', editedAt: '' };
  return { has: true, text, pinned: !!r.pinned, owner: r.origin === 'owner', generatedAt: r.generated_at || '', editedAt: r.edited_at || '' };
}

/** The owner's own text, or null when it is empty or too long (an empty text is an erase: that is the delete button). */
export function writeBody(text) {
  const v = String(text == null ? '' : text).trim();
  return v && v.length <= MAX_TEXT ? { text: v } : null;
}

/** Gives the text back to the job: it may be regenerated again. */
export const unpinBody = () => ({ pinned: false });

/** `regenerate`: the language of the page, and `force` (a regeneration the person asked for does not stop at «nothing changed»). */
export const regenBody = (lang) => ({ lang: String(lang || 'en').slice(0, 12), force: true });

/** What a regeneration said, as a catalog key: `generated`, `unchanged`, `pinned`, `skipped` (self, or nothing to say). */
export function regenKey(res) {
  const st = res && res.status;
  if (st === 'skipped') return res.reason === 'self' ? 'tab.crm.sum_r_self' : 'tab.crm.sum_r_nothing';
  return ['generated', 'unchanged', 'pinned'].includes(st) ? `tab.crm.sum_r_${st}` : '';
}

const codeOf = (err) => String((err && (err.code || err.message)) || '');

/** The refusals worth saying in words (the others print the server's own message). */
export function errorKey(err) {
  const c = codeOf(err);
  if (c === 'people.person_required') return 'tab.crm.sum_err_person';
  if (c === 'people.pim_required') return 'tab.crm.sum_err_pim';
  if (c === 'people.model_failed') return 'tab.crm.sum_err_model';
  return '';
}

/** The whole feature is off (`people.summary_off`, 404) or this server does not have it: the block is not drawn at all. */
export const off = (err) => !!err && err.status === 404;
