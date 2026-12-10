// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The secure setup card, drawn (docs/design/2026-11-17-conversational-setup.md §9-§11; SPEC §838).
 * The rules live in secret-card.js (tested in node); this file builds the DOM with createElement and `textContent`
 * only: what the card shows (connector name, labels, help) came from the server's connector catalogue, never from the
 * model's text.
 *
 * What it never does: put a typed value in storage, in an attribute other than the input's own value, in a URL, in
 * the console or in the message list. Secret fields are `type=password`, `autocomplete=new-password`; their text is
 * cleared as soon as the request has left. A card with an outcome asks the chat to send the follow-up turn ONCE
 * (`deps.report(cardId)`): the server writes the note the model reads from its own row.
 */
import { cleanSecretCard, formState, missingField, outcomeKey, safeDocs, saveBody } from './secret-card.js';

const live = new Map();           // card id -> controller (one per card for as long as the page lives)

/** Test hook. */
export function _resetSecretCards() { live.clear(); }

function el(tag, attrs = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === false || v == null) continue;
    if (k === 'class') n.className = v;
    else if (k === 'text') n.textContent = v;
    else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v === true ? '' : String(v));
  }
  for (const c of kids) if (c) n.append(c);
  return n;
}

class Controller {
  constructor(ref, deps) {
    this.ref = ref; this.deps = deps; this.view = null; this.busy = false; this.reported = false;
    this.root = el('div', { class: 'secret-card', role: 'group' });
    this.load();
  }

  get t() { return this.deps.t; }

  async load() {
    try {
      const r = await this.deps.assist(`/v1/secret-cards/${this.ref.id}`, { space: false });
      this.view = r.card;
    } catch { this.view = null; }
    this.render();             // a card loaded already finished (page reload) never asks for a follow-up turn
  }

  values() {
    const out = {};
    for (const i of this.root.querySelectorAll('input[data-key]')) out[i.dataset.key] = i.value;
    return out;
  }

  clearSecrets() {
    for (const i of this.root.querySelectorAll('input[data-secret="1"]')) i.value = '';
  }

  async save() {
    if (this.busy || !this.view) return;
    const vals = this.values();
    if (missingField(this.view, vals)) { this.note = this.t('tab.chat.secret.missing'); this.render(); return; }
    const body = saveBody(this.ref.nonce, vals);
    this.busy = true; this.note = '';
    this.clearSecrets();                           // gone from the page the moment it is in the request body
    this.render();
    try {
      const r = await this.deps.assist(`/v1/secret-cards/${this.ref.id}/save`, { body, space: false });
      this.view = r.card;
    } catch (e) {
      this.note = this.t('tab.chat.secret.error');
    }
    body.values = {};
    this.busy = false;
    this.render();
    this.maybeReport();
  }

  async cancel() {
    if (this.busy) return;
    this.busy = true;
    try {
      const r = await this.deps.assist(`/v1/secret-cards/${this.ref.id}/cancel`, { body: { nonce: this.ref.nonce }, space: false });
      this.view = r.card;
    } catch { this.note = this.t('tab.chat.secret.error'); }
    this.busy = false;
    this.render();
    this.maybeReport();
  }

  /** A finished card tells the chat once: the follow-up turn carries only the card id. */
  maybeReport() {
    const st = formState(this.view);
    if (this.reported || !this.view || this.view.kind === 'share_result' || !(st.final || (this.view.outcome && !st.open))) return;
    this.reported = true;
    this.deps.report(this.ref.id);
  }

  /** SPEC §863: the finished link and its password, shown to the person only (copy buttons; textContent only). The
   *  server hands them out ONCE: a reload shows the «ask me for my links» line instead. */
  renderResult(v) {
    const t = this.t;
    if (v.reveal && !this.reveal) this.reveal = v.reveal;
    const r = this.reveal;
    this.root.append(el('div', { class: 'secret-card-head' }, el('strong', { text: t('tab.chat.share.result.title') })));
    if (!r) { this.root.append(el('p', { class: 'secret-card-msg', text: t('tab.chat.share.result.gone') })); return; }
    const row = (label, value, mono) => el('div', { class: 'chat-share-result-row' },
      el('span', { class: 'chat-share-result-label', text: label }),
      el('code', { class: 'chat-share-result-value', text: value }),
      el('button', { type: 'button', class: 'btn', text: t('tab.chat.share.result.copy'),
        onclick: ev => { navigator.clipboard?.writeText(value).then(() => { ev.target.textContent = t('tab.chat.share.result.copied'); }, () => {}); } }));
    this.root.append(row(t('tab.chat.share.result.link'), r.link));
    if (r.password) this.root.append(row(t('tab.chat.share.result.password'), r.password));
    this.root.append(el('p', { class: 'secret-card-msg', text: t('tab.chat.share.result.hint', { n: r.days || 0 }) }));
  }

  render() {
    const t = this.t, v = this.view, st = formState(v);
    const keep = new Map([...this.root.querySelectorAll('input[data-key]')].map(i => [i.dataset.key, i.value]));
    this.root.replaceChildren();
    if (!v) { this.root.append(el('p', { class: 'secret-card-msg', text: t('tab.chat.secret.unavailable') })); return; }
    // The trusted header: built here from the server's own view, never from model text.
    this.root.append(el('div', { class: 'secret-card-head' },
      el('strong', { text: t('tab.chat.secret.title', { name: v.label || v.connector }) }),
      el('span', { class: 'secret-card-lock', text: t('tab.chat.secret.private') })));
    if (v.kind === 'share_result') { this.renderResult(v); return; }
    const docs = safeDocs(v.docs);
    if (docs) this.root.append(el('a', { class: 'secret-card-docs', href: docs, target: '_blank', rel: 'noopener noreferrer', text: t('tab.chat.secret.where') }));
    if (st.readonly) this.root.append(el('p', { class: 'secret-card-msg', text: t('tab.chat.secret.outcome.readonly') }));
    const form = el('form', { class: 'secret-card-form', autocomplete: 'off' });
    form.addEventListener('submit', ev => { ev.preventDefault(); this.save(); });
    if (!st.final) for (const f of v.fields || []) {
      const id = `sc-${this.ref.id}-${f.key}`;
      const secret = !!f.secret;
      const input = el('input', {
        id, 'data-key': f.key, 'data-secret': secret ? '1' : '0',
        type: secret ? 'password' : (f.type === 'url' ? 'url' : 'text'),
        autocomplete: secret ? 'new-password' : 'off', autocapitalize: 'off', spellcheck: 'false',
        placeholder: secret && f.is_set ? t('tab.chat.secret.keep') : (f.placeholder || ''),
        required: !!f.required && !(secret && f.is_set), disabled: this.busy || !st.open,
      });
      input.value = keep.has(f.key) && !secret ? keep.get(f.key) : (secret ? '' : (f.value || ''));
      form.append(el('label', { for: id, class: 'secret-card-field' },
        el('span', { text: f.label || f.key }), input,
        f.help ? el('small', { text: f.help }) : null));
    }
    if (!st.final) form.append(el('div', { class: 'secret-card-actions' },
      el('button', { type: 'submit', class: 'btn btn--primary', disabled: this.busy || !st.open, text: t('tab.chat.secret.save') }),
      el('button', { type: 'button', class: 'btn', disabled: this.busy || !(st.open || st.readonly), onclick: () => this.cancel(), text: t('tab.chat.secret.cancel') })));
    this.root.append(form);
    const key = outcomeKey(v);
    const line = this.note || (key ? t(`tab.chat.secret.outcome.${key}`, { count: v.outcome?.count ?? '' }) : '');
    if (line) this.root.append(el('p', { class: 'secret-card-msg', role: 'status', text: line }));
  }
}

/** Mount every `.secret-card-slot` under `root`. `deps`: `{assist, t, report}`. Safe after every render. */
export function mountSecretCards(root, deps) {
  if (!root || !root.querySelectorAll) return;
  for (const slot of root.querySelectorAll('.secret-card-slot[data-secret-card]')) {
    const ref = cleanSecretCard({ id: slot.dataset.secretCard, nonce: slot.dataset.nonce });
    if (!ref) continue;
    let c = live.get(ref.id);
    if (!c) { c = new Controller(ref, deps); live.set(ref.id, c); }
    c.deps = deps;
    if (slot.firstElementChild !== c.root) slot.replaceChildren(c.root);
  }
}
