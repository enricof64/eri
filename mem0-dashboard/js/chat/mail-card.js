// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The email composer card of the web chat (SPEC §263) — the pure part, covered by
 * tests/mail-card.test.mjs. No DOM here.
 *
 * ERI never sends from a person's own mailbox: `mail_send` stores a card and the
 * chat shows it editable. The SEND is the person's click: `POST
 * /v1/mail/cards/{id}/send` starts a 10-second window (`sending`), `…/undo` stops
 * it, and the message leaves only when the window ends. The server owns the
 * truth (`state`); this model keeps the person's EDITS (fields, undo/redo) and
 * folds the server's view over them.
 *
 *   draft ──Send──▶ sending ──window ends──▶ sent | failed | unknown
 *     ▲                │
 *     └─── undone ◀────┘ (Undo)
 *
 * What a card holds is what the model wrote and the person typed: nothing in it
 * runs anything. The nonce (from the message the card came with) is the client's
 * proof that this click is a person's.
 */

export const STATES = ['draft', 'sending', 'sent', 'undone', 'failed', 'unknown'];
export const EDITABLE = new Set(['draft', 'undone', 'failed']);
export const TERMINAL = new Set(['sent', 'unknown']);
export const MAX_RECIPIENTS = 20;
export const MAX_SUBJECT = 200;
export const MAX_BODY = 8000;
export const HISTORY_MAX = 60;

// The rewrite presets: the label is translated, the instruction is what ERI is asked.
export const PRESETS = [
  { key: 'shorter', instruction: 'Make it shorter, keep every fact.' },
  { key: 'formal', instruction: 'Make it more formal.' },
  { key: 'english', instruction: 'Translate it to English.' },
];

const ADDR = /^[^\s@<>(),;:"[\]\\]+@[^\s@<>(),;:"[\]\\]+\.[^\s@<>(),;:"[\]\\]+$/;
const CTRL = /[\r\n\0]/;

/** `{id, nonce}` of a message's card, or null. */
export function cleanMailCard(raw) {
  if (!raw || typeof raw !== 'object') return null;
  const id = String(raw.id || '');
  const nonce = String(raw.nonce || '');
  if (!/^mc_[0-9a-f]{32}$/.test(id) || !/^[0-9a-f]{8,64}$/.test(nonce)) return null;
  return { id, nonce };
}

/** True when `a` can be an e-mail address (the server decides in the end). */
export function validAddress(a) {
  const s = String(a || '').trim();
  return s.length > 0 && s.length <= 254 && !CTRL.test(s) && ADDR.test(s);
}

/** Addresses typed or pasted in one go ("a@x.org, b@y.org"): `{ok, bad}`. */
export function parseAddresses(text) {
  const ok = [];
  const bad = [];
  for (const part of String(text || '').split(/[,;\s]+/)) {
    const p = part.trim().replace(/^<|>$/g, '');
    if (!p) continue;
    (validAddress(p) ? ok : bad).push(p);
  }
  return { ok, bad };
}

const sameAddr = (a, b) => a.toLowerCase() === b.toLowerCase();
const snap = d => JSON.stringify({ to: d.to, cc: d.cc, subject: d.subject, body: d.body });

export class MailDraft {
  /** `card`: the server's view of the card; `nonce`: from the message. */
  constructor(card, nonce) {
    this.id = card.id;
    this.nonce = nonce;
    this.state = 'draft';
    this.attempt = 0;
    this.account = '';
    this.fromOptions = [];
    this.warnings = [];
    this.result = '';
    this.undoRefused = '';
    this.deadline = 0;            // client clock (ms) when the window ends
    this.windowS = 10;
    this.limits = { recipients: MAX_RECIPIENTS, subject: MAX_SUBJECT, body: MAX_BODY };
    this.to = [];
    this.cc = [];
    this.showCc = false;
    this.subject = '';
    this.body = '';
    this.reply = false;
    this.past = [];
    this.future = [];
    this.lastKind = '';
    this.busy = '';               // '' | 'sending' | 'saving' | 'rewriting' | 'undoing'
    this.error = '';
    this.fold(card, 0, true);
  }

  // ── what the server says ────────────────────────────────────────────────

  /**
   * Fold the server's view in. The person's edits are kept while the card is
   * editable (a poll must not eat what they are typing); the fields come from
   * the server when it is not (the text that was actually sent) or on first load.
   */
  fold(card, nowMs = Date.now(), first = false) {
    this.state = STATES.includes(card.state) ? card.state : 'draft';
    this.attempt = Number(card.attempt) || 0;
    this.result = String(card.result || '');
    this.undoRefused = String(card.undo_refused || '');
    this.windowS = Number(card.window_s) || this.windowS;
    if (card.limits) this.limits = { ...this.limits, ...card.limits };
    if (Array.isArray(card.from_options)) this.fromOptions = card.from_options;
    if (Array.isArray(card.warnings)) this.warnings = card.warnings;
    this.reply = !!card.reply;
    if (this.state === 'sending') {
      this.deadline = nowMs + Math.max(0, Number(card.undo_left_s) || 0) * 1000;
    } else this.deadline = 0;
    if (first || !EDITABLE.has(this.state) || !this.account) this.account = String(card.account || this.account);
    if (first || !EDITABLE.has(this.state)) {
      this.to = (card.to || []).map(String);
      this.cc = (card.cc || []).map(String);
      this.showCc = this.cc.length > 0;
      this.subject = String(card.subject || '');
      this.body = String(card.body || '');
    }
  }

  get editable() { return EDITABLE.has(this.state) && !this.busy; }
  get terminal() { return TERMINAL.has(this.state); }
  get fromEmail() { return (this.fromOptions.find(o => o.name === this.account) || {}).email || ''; }

  /** Seconds left in the undo window (0 when none). */
  secondsLeft(nowMs = Date.now()) {
    return this.state === 'sending' ? Math.max(0, Math.ceil((this.deadline - nowMs) / 1000)) : 0;
  }

  warningFor(addr) {
    const w = this.warnings.find(x => sameAddr(x.address, addr));
    return w ? { new: !!w.new, external: !!w.external } : null;
  }

  // ── edits (each one is undoable) ────────────────────────────────────────

  /** One undo step. `kind` merges a run of typing in the same field into one step. */
  checkpoint(kind = '') {
    const s = snap(this);
    if (kind && kind === this.lastKind && this.past.length) { this.future = []; return; }
    if (this.past.length && this.past[this.past.length - 1] === s) return;
    this.past.push(s);
    if (this.past.length > HISTORY_MAX) this.past.shift();
    this.future = [];
    this.lastKind = kind;
  }

  setSubject(v) {
    if (!this.editable) return false;
    v = String(v).replace(/[\r\n]+/g, ' ').slice(0, this.limits.subject);
    if (v === this.subject) return false;
    this.checkpoint('subject');
    this.subject = v;
    return true;
  }

  setBody(v) {
    if (!this.editable) return false;
    v = String(v).replace(/\r\n?/g, '\n').slice(0, this.limits.body);
    if (v === this.body) return false;
    this.checkpoint('body');
    this.body = v;
    return true;
  }

  /** Adds the addresses in `text` to `field` ('to' | 'cc'); returns `{added, bad, over}`. */
  addRecipients(field, text) {
    const res = { added: [], bad: [], over: false };
    if (!this.editable || (field !== 'to' && field !== 'cc')) return res;
    const { ok, bad } = parseAddresses(text);
    res.bad = bad;
    const all = () => this.to.concat(this.cc);
    const fresh = [];
    for (const a of ok) {
      if (all().concat(fresh).some(x => sameAddr(x, a))) continue;
      if (all().length + fresh.length >= this.limits.recipients) { res.over = true; break; }
      fresh.push(a);
    }
    if (fresh.length) {
      this.checkpoint();
      this.lastKind = '';
      this[field] = this[field].concat(fresh);
      res.added = fresh;
    }
    return res;
  }

  removeRecipient(field, addr) {
    if (!this.editable || (field !== 'to' && field !== 'cc')) return false;
    const next = this[field].filter(x => !sameAddr(x, addr));
    if (next.length === this[field].length) return false;
    this.checkpoint();
    this.lastKind = '';
    this[field] = next;
    return true;
  }

  setAccount(name) {
    if (!this.editable || !this.fromOptions.some(o => o.name === name) || name === this.account) return false;
    this.account = name;
    return true;
  }

  /** «Help me write» replaced the text: one undo step. */
  applyRewrite(r) {
    if (!this.editable && this.busy !== 'rewriting') return false;
    this.checkpoint();
    this.lastKind = '';
    if (typeof r.subject === 'string' && r.subject.trim()) this.subject = r.subject.replace(/[\r\n]+/g, ' ').slice(0, this.limits.subject);
    if (typeof r.body === 'string') this.body = r.body.slice(0, this.limits.body);
    return true;
  }

  get canUndo() { return this.editable && this.past.length > 0; }
  get canRedo() { return this.editable && this.future.length > 0; }

  _restore(s) {
    const d = JSON.parse(s);
    this.to = d.to; this.cc = d.cc; this.subject = d.subject; this.body = d.body;
    this.showCc = this.showCc || this.cc.length > 0;
  }

  undo() {
    if (!this.canUndo) return false;
    this.future.push(snap(this));
    this._restore(this.past.pop());
    this.lastKind = '';
    return true;
  }

  redo() {
    if (!this.canRedo) return false;
    this.past.push(snap(this));
    this._restore(this.future.pop());
    this.lastKind = '';
    return true;
  }

  // ── what can be sent ────────────────────────────────────────────────────

  /** The reason the card cannot be sent now, or '' (a key of `tab.chat.mail.err.*`). */
  problem() {
    if (!this.to.length) return 'recipient';
    if (this.to.concat(this.cc).length > this.limits.recipients) return 'toomany';
    if (!String(this.body).trim()) return 'body';
    if (this.body.length > this.limits.body) return 'body_long';
    if (this.subject.length > this.limits.subject || CTRL.test(this.subject)) return 'subject';
    if (!this.account) return 'mailbox';
    return '';
  }

  get canSend() { return this.editable && !this.problem(); }

  /** The body of `POST …/send` (the server validates everything again). */
  sendBody(mode = 'now') {
    return {
      nonce: this.nonce, mode, account: this.account,
      fields: { to: this.to.slice(), cc: this.cc.slice(), subject: this.subject, body: this.body },
    };
  }

  /** The body of `POST …/rewrite`. */
  rewriteBody(instruction) {
    return { instruction: String(instruction || '').slice(0, 300),
             fields: { to: this.to.slice(), cc: this.cc.slice(), subject: this.subject, body: this.body } };
  }

  /** Plain text for «Copy». */
  copyText() {
    const head = [`${this.fromEmail ? 'From: ' + this.fromEmail + '\n' : ''}To: ${this.to.join(', ')}`];
    if (this.cc.length) head.push(`Cc: ${this.cc.join(', ')}`);
    head.push(`Subject: ${this.subject}`);
    return head.join('\n') + '\n\n' + this.body;
  }

  /** Does the person have a reason to look twice (a new or external recipient)? */
  get hasWarnings() {
    return this.to.concat(this.cc).some(a => this.warningFor(a));
  }

  /** The poll should go on while the server may still change the state. */
  get polling() { return this.state === 'sending'; }

  // ── the person's clicks, as state changes (the UI calls the endpoints) ──

  /** Send or Save was clicked: no second click until the answer. */
  begin(kind) { this.busy = kind; this.error = ''; }
  end() { this.busy = ''; }
}
