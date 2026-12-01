// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The email composer card, drawn (SPEC §263). The state and the rules live in
 * mail-card.js (tested in node); this file builds the DOM with createElement and
 * `textContent` only — what the card shows came from the model or from a mail,
 * never from a template string.
 *
 * The chat re-renders its messages often. A message with a card carries an empty
 * `.mail-card-slot[data-mail-card]`; `mountMailCards(root, deps)` puts the live
 * card in it, keeping one controller (and so the person's edits and undo history)
 * per card id for as long as the page lives.
 *
 * Every call goes out `space: false`: a personal mailbox is never reached through a work space.
 *
 * The only thing that sends is the person's click on Send (and, with the menu,
 * «Save to drafts»): both call the server, which opens a 10-second window; nothing
 * here runs because of the card's text.
 */
import { MailDraft, PRESETS, cleanMailCard } from './mail-card.js';
import { icon } from '../icons.js';

const live = new Map();           // card id -> controller
const POLL_MS = 1000;

/** Test hook. */
export function _resetMailCards() {
  for (const c of live.values()) c.dispose();
  live.clear();
}

function el(tag, attrs = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === false || v == null) continue;
    if (k === 'class') n.className = v;
    else if (k === 'text') n.textContent = v;
    else if (k === 'html') n.innerHTML = v;      // only for icon(): a constant SVG/ligature span
    else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v === true ? '' : String(v));
  }
  for (const k of kids) if (k != null) n.append(k);
  return n;
}

const iconBtn = (name, label, onclick, extra = {}) =>
  el('button', { type: 'button', class: 'chat-icon mail-card-ico', 'aria-label': label, title: label, onclick, html: icon(name, { size: 18 }), ...extra });

class Controller {
  constructor(ref, deps) {
    this.ref = ref;
    this.id = encodeURIComponent(ref.id);       // `mc_` + hex: safe in a path
    this.deps = deps;
    this.model = null;
    this.root = el('section', { class: 'mail-card', 'data-state': 'loading' });
    this.menuOpen = false;
    this.timer = null;
    this.tick = null;
    this.loadFailed = false;
    this.disposed = false;
    this.focusKey = '';
    this.t = deps.t;
    this.load();
  }

  dispose() { this.disposed = true; clearTimeout(this.timer); clearInterval(this.tick); }

  async load() {
    try {
      const r = await this.deps.assist(`/v1/mail/cards/${this.id}`, { space: false });
      this.model = new MailDraft(r.card, this.ref.nonce);
      this.loadFailed = false;
    } catch (e) {
      this.loadFailed = true;
      this.error = this.errText(e);
    }
    this.render();
    this.afterState();
  }

  errText(e) {
    const code = e && e.code ? String(e.code) : '';
    if (code === 'mail.card_missing') return this.t('tab.chat.mail.err.gone');
    if (code === 'mail.rate') return this.t('tab.chat.mail.err.rate');
    if (code === 'mail.person_only') return this.t('tab.chat.mail.err.person');
    if (code === 'mail.mailbox') return this.t('tab.chat.mail.err.mailbox');
    return this.t('tab.chat.mail.err.generic', { message: String((e && e.message) || '').slice(0, 160) });
  }

  // ── server round trips ──────────────────────────────────────────────────

  async call(kind, fn) {
    const m = this.model;
    if (!m || m.busy) return;
    m.begin(kind);
    this.render();
    try { await fn(); } catch (e) { m.error = this.errText(e); } finally { m.end(); this.render(); this.afterState(); }
  }

  send(mode) {
    const m = this.model;
    this.closeMenu();
    if (!m.canSend || this.deps.readOnly()) return;
    this.call(mode === 'draft' ? 'saving' : 'sending', async () => {
      const r = await this.deps.assist(`/v1/mail/cards/${this.id}/send`, { body: m.sendBody(mode), space: false });
      m.fold(r.card, Date.now());
      if (mode === 'draft') m.result = r.card.result || '';
    });
  }

  undoSend() {
    this.call('undoing', async () => {
      const r = await this.deps.assist(`/v1/mail/cards/${this.id}/undo`, { body: { nonce: this.ref.nonce }, space: false });
      this.model.fold(r.card, Date.now());
    });
  }

  rewrite(instruction) {
    const m = this.model;
    const ins = String(instruction || '').trim();
    if (!ins || !m.editable) return;
    this.call('rewriting', async () => {
      const r = await this.deps.assist(`/v1/mail/cards/${this.id}/rewrite`, { body: m.rewriteBody(ins), space: false });
      m.applyRewrite(r);
    });
  }

  async refreshWarnings() {
    const m = this.model;
    if (!m || !m.editable) return;
    try {
      const r = await this.deps.assist(`/v1/mail/cards/${this.id}/check`,
        { body: { to: m.to, cc: m.cc, account: m.account }, space: false });
      m.warnings = Array.isArray(r.warnings) ? r.warnings : [];
      this.render();
    } catch { /* the warnings are advice: the server checks again on Send */ }
  }

  /** Polls while the server may still change the state, and counts down. */
  afterState() {
    clearTimeout(this.timer);
    clearInterval(this.tick);
    const m = this.model;
    if (!m || this.disposed) return;
    if (m.polling) {
      this.tick = setInterval(() => this.renderStatus(), 250);
      this.timer = setTimeout(async () => {
        try {
          const r = await this.deps.assist(`/v1/mail/cards/${this.id}`, { space: false });
          m.fold(r.card, Date.now());
        } catch { /* try again */ }
        this.render();
        this.afterState();
      }, POLL_MS);
    }
  }

  // ── drawing ─────────────────────────────────────────────────────────────

  render() {
    if (this.disposed) return;
    const t = this.t;
    const m = this.model;
    const active = document.activeElement;
    const key = active && this.root.contains(active) ? active.dataset.f || '' : '';
    const caret = key && 'selectionStart' in active ? [active.selectionStart, active.selectionEnd] : null;
    const r = this.root;
    this.rendering = true;
    r.replaceChildren();
    if (!m) {
      r.dataset.state = this.loadFailed ? 'error' : 'loading';
      r.append(el('div', { class: 'mail-card-top' }, el('span', { class: 'mail-card-title', text: t('tab.chat.mail.label') })),
        this.loadFailed ? el('p', { class: 'mail-card-err', role: 'alert', text: this.error }) : el('p', { class: 'chat-muted', text: '…' }));
      this.rendering = false;
      return;
    }
    r.dataset.state = m.state;
    r.setAttribute('aria-label', t('tab.chat.mail.label'));
    const editable = m.editable && !this.deps.readOnly();
    const dis = !editable;

    r.append(el('div', { class: 'mail-card-top' },
      el('span', { class: 'mail-card-title' }, el('span', { html: icon('mail', { size: 16 }) }),
        el('span', { text: t('tab.chat.mail.label') })),
      el('span', { class: 'mail-card-badge', 'data-s': m.state, text: t(`tab.chat.mail.state.${m.state}`) })));

    // From
    const from = m.fromOptions.length > 1
      ? el('select', { class: 'mail-card-input', 'data-f': 'from', 'aria-label': t('tab.chat.mail.from'), disabled: dis,
          onchange: ev => { m.setAccount(ev.target.value); this.refreshWarnings(); this.render(); } },
        ...m.fromOptions.map(o => el('option', { value: o.name, selected: o.name === m.account, text: o.email || o.name })))
      : el('span', { class: 'mail-card-from', text: m.fromEmail || m.account });
    r.append(el('div', { class: 'mail-card-row' }, el('label', { class: 'mail-card-lab', text: t('tab.chat.mail.from') }), from));

    const toRow = this.recipientsRow('to', t('tab.chat.mail.to'), editable);
    if (!(m.showCc || m.cc.length) && editable) {
      toRow.append(el('button', { type: 'button', class: 'mail-card-link', text: t('tab.chat.mail.add_cc'),
        onclick: () => { m.showCc = true; this.focusKey = 'cc'; this.render(); } }));
    }
    r.append(toRow);
    if (m.showCc || m.cc.length) r.append(this.recipientsRow('cc', t('tab.chat.mail.cc'), editable));

    r.append(el('div', { class: 'mail-card-row' },
      el('label', { class: 'mail-card-lab', for: `mc-sub-${m.id}`, text: t('tab.chat.mail.subject') }),
      el('input', { id: `mc-sub-${m.id}`, class: 'mail-card-input', 'data-f': 'subject', type: 'text', value: m.subject,
        maxlength: m.limits.subject, disabled: dis, autocomplete: 'off',
        oninput: ev => { m.setSubject(ev.target.value); this.refreshControls(); } })));

    const ta = el('textarea', { id: `mc-body-${m.id}`, class: 'mail-card-body', 'data-f': 'body', rows: 9, disabled: dis,
      'aria-label': t('tab.chat.mail.body'), maxlength: m.limits.body,
      oninput: ev => { m.setBody(ev.target.value); this.refreshControls(); } });
    ta.value = m.body;
    r.append(ta);

    // keyboard: Ctrl/Cmd+Z, Shift+Ctrl/Cmd+Z, Ctrl+Y use the card's own history
    r.onkeydown = ev => {
      const mod = ev.ctrlKey || ev.metaKey;
      if (mod && !ev.altKey && (ev.key === 'z' || ev.key === 'Z' || ev.key === 'y')) {
        const redo = ev.key === 'y' || ev.shiftKey;
        if (redo ? m.redo() : m.undo()) { ev.preventDefault(); this.render(); this.focusKey = 'body'; this.restoreFocus(); }
        else if (editable) ev.preventDefault();
      } else if (ev.key === 'Escape' && this.menuOpen) { this.closeMenu(); this.render(); }
    };

    if (editable) r.append(this.helpRow(editable));
    r.append(this.toolbar(editable), this.statusArea(), this.footer(editable));

    const restore = this.focusKey || key;
    this.focusKey = '';
    if (restore) {
      const f = r.querySelector(`[data-f="${restore}"]`);
      if (f) { f.focus(); if (caret && 'setSelectionRange' in f) try { f.setSelectionRange(caret[0], caret[1]); } catch { /* not a text field */ } }
    }
    this.rendering = false;
    this.refreshControls();
  }

  restoreFocus() {
    const f = this.root.querySelector(`[data-f="${this.focusKey}"]`);
    this.focusKey = '';
    if (f) f.focus();
  }

  recipientsRow(field, label, editable) {
    const m = this.model;
    const t = this.t;
    const chips = el('ul', { class: 'mail-card-chips', 'aria-label': label });
    for (const a of m[field]) {
      const w = m.warningFor(a);
      const why = w ? [w.new ? t('tab.chat.mail.warn_new') : '', w.external ? t('tab.chat.mail.warn_external') : ''].filter(Boolean).join(' · ') : '';
      chips.append(el('li', { class: 'mail-card-chip' + (w ? ' mail-card-chip--warn' : ''), title: why || false },
        w ? el('span', { class: 'mail-card-warnmark', 'aria-hidden': 'true', text: '!' }) : null,
        el('span', { text: a }),
        w ? el('span', { class: 'mail-card-sr', text: ' — ' + why }) : null,
        editable ? el('button', { type: 'button', class: 'mail-card-x', 'aria-label': t('tab.chat.mail.remove', { address: a }),
          onclick: () => { m.removeRecipient(field, a); this.refreshWarnings(); this.focusKey = field; this.render(); },
          html: icon('close', { size: 14 }) }) : null));
    }
    const commit = (input, force) => {
      if (this.rendering) return;          // removing a focused field fires blur: never re-enter
      const v = input.value;
      if (!v.trim() || (!force && !/[,;\s]$/.test(v))) return;
      const res = m.addRecipients(field, v);
      input.value = res.bad.join(' ');
      m.error = res.bad.length ? t('tab.chat.mail.err.address') : (res.over ? t('tab.chat.mail.err.toomany') : '');
      if (res.added.length) this.refreshWarnings();
      this.focusKey = field;
      this.render();
    };
    const input = editable ? el('input', { class: 'mail-card-add', 'data-f': field, type: 'email', autocomplete: 'off',
      'aria-label': label, placeholder: t('tab.chat.mail.add_address'),
      oninput: ev => commit(ev.target, false),
      onblur: ev => commit(ev.target, true),
      onkeydown: ev => {
        if (ev.key === 'Enter') { ev.preventDefault(); ev.stopPropagation(); commit(ev.target, true); }
        else if (ev.key === 'Backspace' && !ev.target.value && m[field].length) {
          m.removeRecipient(field, m[field][m[field].length - 1]); this.focusKey = field; this.render();
        }
      } }) : null;
    return el('div', { class: 'mail-card-row' }, el('span', { class: 'mail-card-lab', text: label }),
      el('div', { class: 'mail-card-recipients' }, chips, input));
  }

  helpRow(editable) {
    const t = this.t;
    const inp = el('input', { class: 'mail-card-input mail-card-help-in', 'data-f': 'help', type: 'text', maxlength: 300,
      'aria-label': t('tab.chat.mail.help'), placeholder: t('tab.chat.mail.help_hint'), disabled: !editable,
      onkeydown: ev => { if (ev.key === 'Enter') { ev.preventDefault(); this.rewrite(ev.target.value); } } });
    return el('div', { class: 'mail-card-help' },
      el('span', { class: 'mail-card-help-lab', html: icon('auto_awesome', { size: 15 }) }),
      el('span', { class: 'mail-card-help-title', text: t('tab.chat.mail.help') }),
      ...PRESETS.map(p => el('button', { type: 'button', class: 'mail-card-chipbtn', disabled: !editable,
        onclick: () => this.rewrite(p.instruction), text: t(`tab.chat.mail.preset.${p.key}`) })),
      inp,
      el('button', { type: 'button', class: 'btn mail-card-rewrite', disabled: !editable, text: t('tab.chat.mail.help_go'),
        onclick: () => this.rewrite(inp.value) }));
  }

  toolbar(editable) {
    const m = this.model;
    const t = this.t;
    return el('div', { class: 'mail-card-tools', role: 'toolbar', 'aria-label': t('tab.chat.mail.tools') },
      iconBtn('undo', t('tab.chat.mail.undo_edit'), () => { if (m.undo()) this.render(); }, { 'data-k': 'undo', disabled: !(editable && m.canUndo) }),
      iconBtn('redo', t('tab.chat.mail.redo_edit'), () => { if (m.redo()) this.render(); }, { 'data-k': 'redo', disabled: !(editable && m.canRedo) }),
      iconBtn('content_copy', t('tab.chat.mail.copy'), async () => {
        try { await navigator.clipboard.writeText(m.copyText()); this.deps.toast(t('tab.chat.mail.copied')); } catch { /* no clipboard */ }
      }));
  }

  statusArea() {
    const m = this.model;
    const t = this.t;
    const box = el('div', { class: 'mail-card-status', 'aria-live': 'polite' });
    if (m.state === 'sending') {
      box.append(el('span', { class: 'mail-card-count', 'data-k': 'count', text: t('tab.chat.mail.sending', { n: m.secondsLeft() }) }),
        el('button', { type: 'button', class: 'btn mail-card-undo', 'data-f': 'undo-send', disabled: !!m.busy,
          text: t('tab.chat.mail.undo_send'), onclick: () => this.undoSend() }),
        el('small', { class: 'chat-muted chat-muted--s', text: t('tab.chat.mail.sending_note') }));
    } else if (m.state === 'sent') {
      box.append(el('span', { class: 'mail-card-ok', text: t('tab.chat.mail.sent') }), el('small', { class: 'chat-muted chat-muted--s', text: m.result }));
      if (m.undoRefused) box.append(el('small', { class: 'chat-muted chat-muted--s', text: t('tab.chat.mail.too_late') }));
    } else if (m.state === 'unknown') {
      box.append(el('span', { class: 'mail-card-err', role: 'alert', text: t('tab.chat.mail.unknown') }));
    } else if (m.state === 'undone') {
      box.append(el('span', { text: t('tab.chat.mail.undone') }));
    } else if (m.state === 'failed') {
      box.append(el('span', { class: 'mail-card-err', role: 'alert', text: t('tab.chat.mail.failed') + ' ' + m.result }));
    } else if (m.result) {
      box.append(el('span', { class: 'mail-card-ok', text: /Draft/i.test(m.result) ? t('tab.chat.mail.saved') : t('tab.chat.mail.note') }));
    }
    if (m.error) box.append(el('span', { class: 'mail-card-err', role: 'alert', text: m.error }));
    return box;
  }

  footer(editable) {
    const m = this.model;
    const t = this.t;
    const foot = el('div', { class: 'mail-card-foot' });
    if (m.hasWarnings && editable) foot.append(el('small', { class: 'mail-card-warn', text: t('tab.chat.mail.warn_summary') }));
    if (!editable) return foot;
    const prob = m.problem();
    const menu = el('div', { class: 'mail-card-menu', role: 'menu', hidden: !this.menuOpen, 'aria-label': t('tab.chat.mail.send_menu') },
      el('button', { type: 'button', role: 'menuitem', class: 'mail-card-mitem', 'data-f': 'm-now', disabled: !!prob, text: t('tab.chat.mail.send_now'),
        onclick: () => this.send('now') }),
      el('button', { type: 'button', role: 'menuitem', class: 'mail-card-mitem', 'data-f': 'm-draft', disabled: !!prob, text: t('tab.chat.mail.save_draft'),
        onclick: () => this.send('draft') }));
    const caret = el('button', { type: 'button', class: 'btn btn--primary mail-card-caret', 'data-f': 'caret', 'data-k': 'caret',
      'aria-haspopup': 'menu', 'aria-expanded': String(this.menuOpen), 'aria-label': t('tab.chat.mail.send_menu'), disabled: !!prob,
      html: icon('expand_more', { size: 18 }),
      onclick: () => { this.menuOpen = !this.menuOpen; this.focusKey = this.menuOpen ? 'm-now' : 'caret'; this.render(); },
      onkeydown: ev => { if (ev.key === 'ArrowDown') { ev.preventDefault(); this.menuOpen = true; this.focusKey = 'm-now'; this.render(); } } });
    menu.onkeydown = ev => {
      const items = [...menu.querySelectorAll('[role=menuitem]:not(:disabled)')];
      const i = items.indexOf(document.activeElement);
      if (ev.key === 'ArrowDown') { ev.preventDefault(); (items[i + 1] || items[0]).focus(); }
      else if (ev.key === 'ArrowUp') { ev.preventDefault(); (items[i - 1] || items[items.length - 1]).focus(); }
    };
    foot.append(el('div', { class: 'mail-card-send' },
      el('button', { type: 'button', class: 'btn btn--primary mail-card-sendbtn', 'data-f': 'send', 'data-k': 'send', disabled: !!prob,
        title: prob ? t(`tab.chat.mail.err.${prob}`) : false, onclick: () => this.send('now') },
        el('span', { html: icon('send', { size: 16 }) }), el('span', { text: t('tab.chat.mail.send') })),
      caret, menu));
    return foot;
  }

  closeMenu() { this.menuOpen = false; }

  /** Cheap updates that must not rebuild the DOM (the person is typing). */
  refreshControls() {
    const m = this.model;
    if (!m) return;
    const prob = m.problem();
    const set = (k, off) => { const b = this.root.querySelector(`[data-k="${k}"]`); if (b) b.disabled = !!off; };
    const editable = m.editable && !this.deps.readOnly();
    set('send', !editable || prob); set('caret', !editable || prob);
    set('undo', !(editable && m.canUndo)); set('redo', !(editable && m.canRedo));
    const send = this.root.querySelector('[data-k="send"]');
    if (send) { if (prob) send.title = this.t(`tab.chat.mail.err.${prob}`); else send.removeAttribute('title'); }
  }

  renderStatus() {
    const c = this.root.querySelector('[data-k="count"]');
    if (c && this.model) c.textContent = this.t('tab.chat.mail.sending', { n: this.model.secondsLeft() });
  }
}

/**
 * Mount every `.mail-card-slot` under `root`. `deps`: `{assist, t, toast, readOnly}`.
 * Safe to call after every render: a card already alive is moved back into its slot.
 */
export function mountMailCards(root, deps) {
  if (!root || !root.querySelectorAll) return;
  for (const slot of root.querySelectorAll('.mail-card-slot[data-mail-card]')) {
    const ref = cleanMailCard({ id: slot.dataset.mailCard, nonce: slot.dataset.nonce });
    if (!ref) continue;
    let c = live.get(ref.id);
    if (!c) { c = new Controller(ref, deps); live.set(ref.id, c); }
    c.deps = deps;
    if (slot.firstElementChild !== c.root) slot.replaceChildren(c.root);
  }
}
