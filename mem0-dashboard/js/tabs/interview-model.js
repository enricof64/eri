// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The interview «Conosciamoci» (SPEC §233): the pure part of the page. No DOM, no fetch:
 * tests/interview.test.mjs runs it.
 *
 * The server owns the flow (a fixed bank of questions, the stop rules, the validation); this
 * module only decides what the page SHOWS and what it SENDS:
 *   - the body of an answer (text, or the closed choices of the style question) and of the
 *     read-back (the person's choices and edits; never an item);
 *   - which choices an item offers: the server says (`item.choices`), the page does not widen it;
 *   - when the Oggi card offers «resume» (the SERVER writes the status row; the page mirrors nothing).
 * Nothing here is rendered unescaped: every text is data.
 */

export const ANSWER_MAX = 2000;
export const CHOICES = ['right', 'later', 'wrong'];

/** Is a question of the closed-choice kind (the page shows pairs, not a text box)? */
export function isChoice(q) {
  return !!q && q.kind === 'choice' && Array.isArray(q.pairs);
}

/** Text answer: trimmed, cut to what the server accepts; null when empty. */
export function answerBody(d, text) {
  const s = String(text || '').trim().slice(0, ANSWER_MAX);
  if (!s) return null;
  return { answer: s, seq: Number.isInteger(d?.seq) ? d.seq : undefined };
}

/** Choice answer: one option per pair, all pairs; null until complete. */
export function choiceBody(d, q, picks) {
  if (!isChoice(q)) return null;
  const out = {};
  for (const p of q.pairs) {
    const v = picks?.[p.id];
    if (!p.options.some(o => o.id === v)) return null;
    out[p.id] = v;
  }
  return { choices: out, seq: Number.isInteger(d?.seq) ? d.seq : undefined };
}

export function skipBody(d) {
  return { skip: true, seq: Number.isInteger(d?.seq) ? d.seq : undefined };
}

/** The choices an item offers: the server's list, filtered to the known ones. */
export function choicesFor(item) {
  const list = Array.isArray(item?.choices) ? item.choices : [];
  return CHOICES.filter(c => list.includes(c));
}

/** The read-back request: only known ids, only choices the item offers, only non-empty edits. */
export function confirmBody(readback, decisions, edits, seq) {
  const items = readback?.items || [];
  const byId = new Map(items.map(i => [i.id, i]));
  const dec = {};
  for (const [id, v] of Object.entries(decisions || {})) {
    const it = byId.get(id);
    if (it && choicesFor(it).includes(v)) dec[id] = v;
  }
  for (const it of items) {                 // an item left unmarked is not saved: say so explicitly
    if (!(it.id in dec) && choicesFor(it).includes('wrong')) dec[it.id] = 'wrong';
  }
  const ed = {};
  for (const [id, v] of Object.entries(edits || {})) {
    const s = String(v || '').trim();
    if (byId.has(id) && s && s !== byId.get(id).text) ed[id] = s.slice(0, 400);
  }
  return { decisions: dec, edits: ed, seq: Number.isInteger(seq) ? seq : undefined };
}

/** Counts for the confirm button: how many will be saved, how many dropped. */
export function tally(readback, decisions) {
  const t = { save: 0, review: 0, drop: 0 };
  for (const it of readback?.items || []) {
    const v = decisions?.[it.id];
    if (v === 'right') t.save += 1;
    else if (v === 'later') t.review += 1;
    else t.drop += 1;
  }
  return t;
}

/** «3 / 9» for the progress line; the total grows with the follow-ups. */
export function progress(d) {
  const asked = Number(d?.asked) || 0;
  const total = (Number(d?.core_total) || 0) + (Number(d?.followups) || 0);
  return { asked, total, ratio: total ? Math.min(1, asked / total) : 0 };
}

/** i18n key of a server error code; unknown codes fall back to the generic one. */
export function errorKey(err) {
  const code = String(err?.code || err?.error?.code || '');
  const known = ['onboarding.stale', 'onboarding.paused', 'onboarding.wrong_phase', 'onboarding.model_not_local',
    'onboarding.llm_budget', 'onboarding.edit_rejected', 'onboarding.edit_empty', 'onboarding.shared_account',
    'onboarding.personal_only', 'onboarding.bad_choice', 'onboarding.empty_answer', 'onboarding.no_interview'];
  return known.includes(code) ? `tab.sistema.interview.error.${code.split('.')[1]}` : 'tab.sistema.interview.error.generic';
}

/** Oggi card: an interview was started and not finished (it may have saved memories already, so
 *  the brain is no longer «empty»). */
export function showResume(onb) {
  const s = onb && typeof onb === 'object' ? onb : null;
  return !!s && (s.status === 'paused' || s.status === 'running')
    && !!s.interview && s.interview.phase !== 'done';
}

/** Oggi card: an empty brain whose onboarding is new offers the interview next to the import. */
export function offerInterview(onb) {
  return !!onb && onb.known === true && onb.first_run === true && onb.status === 'new';
}
