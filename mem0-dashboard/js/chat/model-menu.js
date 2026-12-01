// SPDX-License-Identifier: AGPL-3.0-only
/**
 * A model picker whose entries carry a coloured tag of where the model runs (SPEC §197): «API» (lilac),
 * «locale» on the owner's server (blue), «telefono» on a device (green). A native <select> cannot draw a tag, so
 * this is a small listbox: a button with the current model and its tag, a popup with every entry.
 *
 * `menuHtml` returns the markup; a pick is announced as a bubbling `mmenu-pick` event
 * (`detail: { attr, key }`) that the page listens for, so each page keeps its own handler. The open/close
 * behaviour (toggle, outside click, Escape) is one document-level listener, installed once.
 */

const KEYS = {
  api: 'tab.chat.models.location.api',
  server: 'tab.chat.models.location.server',
  local: 'tab.chat.models.location.local',
};

/** The tag of one location (`api` | `server` | `local`); anything else reads as the owner's server. */
export function tagHtml(location, { t, escHtml }) {
  const k = Object.prototype.hasOwnProperty.call(KEYS, location) ? location : 'server';
  return '<span class="mtag mtag--' + k + '">' + escHtml(t(KEYS[k])) + '</span>';
}

let bound = false;

/** Shows `key` as the current entry of a menu right away (button text and tag, `is-cur`, `aria-selected`). */
export function setCurrent(menu, key) {
  const opts = [...menu.querySelectorAll('[data-mmenu-opt]')];
  const hit = opts.find(o => o.dataset.mmenuOpt === key);
  if (!hit) return;
  opts.forEach(o => {
    const on = o === hit;
    o.classList.toggle('is-cur', on);
    o.setAttribute('aria-selected', String(on));
  });
  const btn = menu.querySelector('[data-mmenu-toggle]');
  if (!btn) return;
  btn.querySelector('.mmenu-name').textContent = hit.dataset.button || hit.dataset.label || '';
  btn.querySelectorAll('.mtag').forEach(x => x.remove());
  const tag = hit.querySelector('.mtag');
  if (tag) btn.querySelector('.mmenu-caret').before(tag.cloneNode(true));
}

function closeAll(except, { focus = false } = {}) {
  document.querySelectorAll('.mmenu-pop:not([hidden])').forEach(p => {
    if (p === except) return;
    p.hidden = true;
    if (focus && p.parentElement) { const f = p.parentElement.querySelector('[data-mmenu-toggle]'); if (f) f.focus(); }
    const b = p.parentElement && p.parentElement.querySelector('[data-mmenu-toggle]');
    if (b) b.setAttribute('aria-expanded', 'false');
  });
}

function bindOnce() {
  if (bound || typeof document === 'undefined') return;
  bound = true;
  document.addEventListener('click', e => {
    const tg = e.target.closest('[data-mmenu-toggle]');
    if (tg) {
      const pop = tg.parentElement.querySelector('.mmenu-pop');
      const opening = pop.hidden;
      closeAll(pop);
      pop.hidden = !opening;
      tg.setAttribute('aria-expanded', String(opening));
      // opened from the keyboard (detail 0): put the focus on the current entry, so the arrows work at once
      if (opening && e.detail === 0) focusOpt(pop, 'cur');
      return;
    }
    const opt = e.target.closest('[data-mmenu-opt]');
    if (opt && !opt.disabled) {
      const menu = opt.closest('[data-mmenu]');
      const key = opt.dataset.mmenuOpt;
      closeAll(null, { focus: true });
      setCurrent(menu, key);
      // a menu that stands in for a form field (a hidden input): the field changes, and says so
      const field = menu.querySelector('input[type="hidden"]');
      if (field) {
        field.value = key;
        field.dispatchEvent(new Event('change', { bubbles: true }));
      }
      menu.dispatchEvent(new CustomEvent('mmenu-pick', { bubbles: true, detail: { attr: menu.dataset.mmenu, key } }));
      return;
    }
    closeAll(null);
  });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') { closeAll(null, { focus: true }); return; }
    // listbox keys, on the toggle (opens) and inside an open popup (moves)
    const menu = e.target.closest && e.target.closest('[data-mmenu]');
    if (!menu) return;
    const pop = menu.querySelector('.mmenu-pop');
    if (!pop) return;
    const onToggle = !!e.target.closest('[data-mmenu-toggle]');
    if (onToggle && (e.key === 'ArrowDown' || e.key === 'ArrowUp') && !e.target.disabled) {
      e.preventDefault();
      closeAll(pop);
      pop.hidden = false;
      menu.querySelector('[data-mmenu-toggle]').setAttribute('aria-expanded', 'true');
      focusOpt(pop, 'cur');
    } else if (!onToggle && !pop.hidden) {
      const k = { ArrowDown: 'next', ArrowUp: 'prev', Home: 'first', End: 'last' }[e.key];
      if (k) { e.preventDefault(); focusOpt(pop, k); }
      else if (e.key === 'Tab') closeAll(null);
    }
  });
}

/** Moves the focus inside a popup: `cur` (the selected entry), `first`, `last`, `next`, `prev`; skips disabled ones. */
function focusOpt(pop, where) {
  const opts = [...pop.querySelectorAll('[data-mmenu-opt]:not(:disabled)')];
  if (!opts.length) return;
  const i = opts.indexOf(document.activeElement);
  const cur = opts.findIndex(o => o.classList.contains('is-cur'));
  const at = { cur: cur < 0 ? 0 : cur, first: 0, last: opts.length - 1,
    next: Math.min(opts.length - 1, i + 1), prev: Math.max(0, i < 0 ? 0 : i - 1) }[where];
  opts[at].focus();
}

/**
 * `options`: `[{ key, label, location, available, price? }]` (`price`: `{text, aria, title}` from `priceLine`) (`key` '' is allowed: «Automatico»); `current`: the key shown.
 * Everything is escaped here; the result is markup.
 */
export function menuHtml({ attr, options, current, disabled = false, label = '', title = '', placeholder = '', down = false,
  inputName = '', inputPref = '', btnClass = '', t, escHtml }) {
  bindOnce();
  const list = Array.isArray(options) ? options : [];
  // `placeholder`: the button always says that (an action menu: «Secondo parere»), nothing is «current»
  const cur = placeholder ? null : (list.find(o => o.key === current) || list[0] || null);
  // an entry without a `location` (a «none» / «off» entry) has no tag
  const tag = o => (o && o.location ? tagHtml(o.location, { t, escHtml }) : '');
  let h = '<span class="mmenu' + (down ? ' mmenu--down' : '') + '" data-mmenu="' + escHtml(attr) + '">'
    // the value of the menu as a form field (the page reads it with FormData, or listens for its change)
    + (inputName || inputPref
      ? '<input type="hidden"' + (inputName ? ' name="' + escHtml(inputName) + '"' : '')
        + (inputPref ? ' data-pref="' + escHtml(inputPref) + '"' : '') + ' value="' + escHtml(cur ? cur.key : '') + '">' : '')
    + '<button type="button" class="chat-model-pick mmenu-btn' + (btnClass ? ' ' + escHtml(btnClass) : '') + '" data-mmenu-toggle aria-haspopup="listbox" aria-expanded="false"'
    + ' aria-label="' + escHtml(label) + '" title="' + escHtml(title || label) + '"' + (disabled ? ' disabled' : '') + '>'
    + '<span class="mmenu-name">' + escHtml(placeholder || (cur ? (cur.button || cur.label) : '')) + '</span>' + tag(cur)
    + '<span class="mmenu-caret" aria-hidden="true">\u25be</span></button>'
    + '<div class="mmenu-pop" role="listbox" aria-label="' + escHtml(label) + '" hidden>';
  for (const o of list) {
    const on = !!cur && o.key === cur.key;
    h += '<button type="button" role="option" class="mmenu-opt' + (on ? ' is-cur' : '') + '" data-mmenu-opt="' + escHtml(o.key) + '"'
      + ' data-label="' + escHtml(o.label) + '"' + (o.button ? ' data-button="' + escHtml(o.button) + '"' : '')
      + ' aria-selected="' + (on ? 'true' : 'false') + '"' + (o.available === false ? ' disabled' : '')
      + (o.price && o.price.title ? ' title="' + escHtml(o.price.title) + '"' : '') + '>'
      + (o.price
        // the price sits under the name in small secondary text; screen readers get the full spoken form instead
        ? '<span class="mmenu-text"><span class="mmenu-name">' + escHtml(o.label) + '</span>'
          + '<span class="mmenu-price" aria-hidden="true">' + escHtml(o.price.text) + '</span>'
          + '<span class="visually-hidden">' + escHtml(o.price.aria) + '</span></span>'
        : '<span class="mmenu-name">' + escHtml(o.label) + '</span>')
      + tag(o) + '</button>';
  }
  return h + '</div></span>';
}
