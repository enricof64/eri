// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The project-secret card of an ERI Code session (docs/design/2026-11-17-conversational-setup.md §13.2).
 *
 * The model asked for a variable (`request_project_secret`); the runner emitted `secret_pending` with a NAME and a purpose,
 * never a value. This card is where the PERSON types the value: it goes to `/v1/code/sessions/{id}/secrets/{request}` (brain-assist,
 * then code-runner's sealed store and scrubber), never into the chat and never to the model.
 *
 * The header is built here, from the server's own words and constants, never from model text: where the value will be stored,
 * and that the model cannot read it. The purpose line IS model text: shown as plain text only.
 * No storage, no logging, no innerHTML; the field is cleared as soon as the request has left.
 */
const live = new Map();           // request id -> controller (the log repaints often; the typed text must survive that)

/** Test hook. */
export function _resetCodeSecrets() { live.clear(); }

function el(tag, attrs = {}, text = '') {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === false || v == null) continue;
    if (k === 'class') n.className = v; else if (k.startsWith('on')) n.addEventListener(k.slice(2), v); else n.setAttribute(k, v === true ? '' : String(v));
  }
  if (text) n.textContent = text;
  return n;
}

class Card {
  constructor(ref, deps) {
    this.ref = ref; this.deps = deps; this.busy = false; this.note = ''; this.done = false;
    this.input = el('input', { type: 'password', autocomplete: 'new-password', autocapitalize: 'off', spellcheck: 'false',
      id: `cs-${ref.rid}`, 'aria-label': ref.name });
    this.root = el('form', { class: 'secret-card code-secret', role: 'group', autocomplete: 'off' });
    this.root.addEventListener('submit', ev => { ev.preventDefault(); this.send(false); });
    this.render();
  }

  render() {
    const t = this.deps.t, r = this.ref;
    this.root.replaceChildren(
      el('div', { class: 'secret-card-head' },
        el('strong', {}, t('tab.chat.code.secret.title', { name: r.name })),
        el('span', { class: 'secret-card-lock' }, t('tab.chat.code.secret.where', { project: r.project || '…' }))),
      r.purpose ? el('p', { class: 'secret-card-msg' }, r.purpose) : null,
      el('label', { class: 'secret-card-field', for: this.input.id }, el('span', {}, t('tab.chat.code.secret.value')), this.input),
      el('div', { class: 'secret-card-actions' },
        el('button', { type: 'submit', class: 'btn btn--primary', disabled: this.busy }, t('tab.chat.code.secret.save')),
        el('button', { type: 'button', class: 'btn', disabled: this.busy, onclick: () => this.send(true) }, t('tab.chat.code.secret.cancel'))),
      this.note ? el('p', { class: 'secret-card-msg', role: 'status' }, this.note) : null);
  }

  async send(cancel) {
    if (this.busy || this.done) return;
    const value = cancel ? '' : this.input.value;
    if (!cancel && !value.trim()) { this.note = this.deps.t('tab.chat.code.secret.empty'); this.render(); return; }
    this.busy = true; this.note = '';
    this.input.value = '';                                   // gone from the page the moment it is in the request body
    this.render();
    try {
      await this.deps.assist(`/v1/code/sessions/${encodeURIComponent(this.ref.sid)}/secrets/${this.ref.rid}`,
        { body: cancel ? { cancel: true } : { value }, space: false });
      this.done = true;                                      // the runner's `secret_resolved` event removes the card
    } catch {
      this.note = this.deps.t('tab.chat.code.secret.error');
    }
    this.busy = false;
    this.render();
  }
}

/** Mount every `.code-secret-slot` under `root`. `deps`: `{assist, t}`. Safe after every repaint. */
export function mountCodeSecrets(root, deps) {
  if (!root || !root.querySelectorAll) return;
  const seen = new Set();
  for (const slot of root.querySelectorAll('.code-secret-slot[data-rid]')) {
    const ref = { sid: slot.dataset.sid || '', rid: slot.dataset.rid || '', name: slot.dataset.name || '',
      purpose: slot.dataset.purpose || '', project: slot.dataset.project || '' };
    if (!/^[0-9a-f]{32}$/.test(ref.rid) || !/^[A-Z][A-Z0-9_]{1,63}$/.test(ref.name) || !ref.sid) continue;
    seen.add(ref.rid);
    let c = live.get(ref.rid);
    if (!c) { c = new Card(ref, deps); live.set(ref.rid, c); }
    c.deps = deps;
    if (slot.firstElementChild !== c.root) slot.replaceChildren(c.root);
  }
  for (const rid of [...live.keys()]) if (!seen.has(rid)) live.delete(rid);      // a resolved card: its field is dropped with it
}
