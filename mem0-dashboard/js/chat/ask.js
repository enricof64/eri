// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Question cards of the web chat (docs/brain-assist/SPEC.md §22) — the pure
 * part, covered by tests/ask.test.mjs. No DOM here.
 *
 * The assistant ends a turn with `ask_user`: its message carries
 * `ask: {id, questions:[{title, question, options:[{label, description}],
 * allow_other, multi}]}`. The person answers with the NEXT turn: a `text`
 * message with `ask_answer: {ask_id, answers:[{title, selected, other}]}`.
 * The server rewrites the user message from the structured answer; the text
 * built here uses the same format, so the optimistic bubble matches what is
 * stored (`Title: label, label, other`, `Title: —` when nothing was picked).
 *
 * Because the questions live on the stored message, the card can still be
 * answered after a reload: it is answerable while it is the LAST message of
 * the loaded branch, in a writable conversation, with no turn running.
 */

const MAX_QUESTIONS = 8;
const MAX_OPTIONS = 6;

/** A well-formed ask from the network, or null. Labels are kept as given. */
export function cleanAsk(raw) {
  if (!raw || typeof raw !== 'object' || typeof raw.id !== 'string' || !raw.id) return null;
  const questions = (Array.isArray(raw.questions) ? raw.questions : []).slice(0, MAX_QUESTIONS)
    .filter(q => q && typeof q === 'object' && String(q.question || '').trim())
    .map((q, i) => ({
      title: String(q.title || '').trim() || String(i + 1),
      question: String(q.question).trim(),
      options: (Array.isArray(q.options) ? q.options : []).slice(0, MAX_OPTIONS)
        .filter(o => o && String(o.label || '').trim())
        .map(o => ({ label: String(o.label).trim(), description: String(o.description || '').trim() })),
      allowOther: q.allow_other !== false,
      multi: !!q.multi,
    }));
  return questions.length ? { id: raw.id, questions } : null;
}

/**
 * The message whose card can be answered now, or null: the last message of
 * the branch, an assistant message with a valid ask, writable, not busy.
 */
export function answerable(messages, { readOnly = false, busy = false } = {}) {
  if (readOnly || busy || !Array.isArray(messages) || !messages.length) return null;
  const last = messages[messages.length - 1];
  if (!last || last.role !== 'assistant' || last.local) return null;
  return cleanAsk(last.ask) ? last : null;
}

/** The id of the ask a later user message answered (null if none). */
export function answeredBy(messages, askId) {
  return (messages || []).find(m => m.role === 'user' && m.ask_answer && m.ask_answer.ask_id === askId) || null;
}

/** What the person picked, question by question, and which page is shown. */
export class AskDraft {
  constructor(ask) {
    this.ask = ask;
    this.page = 0;
    this.picks = ask.questions.map(() => new Set());
    this.otherOn = ask.questions.map(() => false);
    this.other = ask.questions.map(() => '');
  }

  get total() { return this.ask.questions.length; }
  get isFirst() { return this.page === 0; }
  get isLast() { return this.page >= this.total - 1; }
  get question() { return this.ask.questions[this.page]; }

  /** Picks or unpicks `label` on question `qi` (radio: one at a time, "Other" off). */
  toggle(qi, label) {
    const q = this.ask.questions[qi];
    if (!q || !q.options.some(o => o.label === label)) return false;
    const set = this.picks[qi];
    if (q.multi) {
      if (set.has(label)) set.delete(label); else set.add(label);
    } else {
      const was = set.has(label);
      set.clear();
      if (!was) set.add(label);
      this.otherOn[qi] = false;
    }
    return true;
  }

  /** The "Other" choice on/off (radio: it replaces the picked option). */
  toggleOther(qi, on = !this.otherOn[qi]) {
    const q = this.ask.questions[qi];
    if (!q || !q.allowOther) return false;
    this.otherOn[qi] = !!on;
    if (on && !q.multi) this.picks[qi].clear();
    return true;
  }

  /** Free text of "Other": typing turns the choice on. */
  setOther(qi, text) {
    const q = this.ask.questions[qi];
    if (!q || !q.allowOther) return false;
    this.other[qi] = String(text || '');
    if (this.other[qi].trim() && !this.otherOn[qi]) this.toggleOther(qi, true);
    return true;
  }

  picked(qi, label) { return this.picks[qi]?.has(label) || false; }

  /** Something chosen on question `qi` (an empty "Other" does not count). */
  hasAnswer(qi) {
    return this.picks[qi].size > 0 || (this.otherOn[qi] && !!this.other[qi].trim());
  }

  next() { if (this.isLast) return false; this.page += 1; return true; }
  prev() { if (this.isFirst) return false; this.page -= 1; return true; }

  /** The structured answer for the `text` message. */
  answer() {
    return {
      ask_id: this.ask.id,
      answers: this.ask.questions.map((q, i) => ({
        title: q.title,
        // in the options' order, not the click order
        selected: q.options.map(o => o.label).filter(l => this.picks[i].has(l)),
        other: this.otherOn[i] ? this.other[i].trim() : '',
      })),
    };
  }
}

/** The user message for an answer: the server's format, line by line. */
export function answerText(answer) {
  if (!answer) return '';
  if (answer.cancelled) return '(I skipped your questions.)';
  return (answer.answers || []).map(a => {
    const picked = (a.selected || []).filter(Boolean);
    if (a.other) picked.push(a.other);
    return `${a.title || '?'}: ${picked.length ? picked.join(', ') : '—'}`;
  }).join('\n');
}
