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

function closeAll(except) {
  document.querySelectorAll('.mmenu-pop:not([hidden])').forEach(p => {
    if (p === except) return;
    p.hidden = true;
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
      return;
    }
    const opt = e.target.closest('[data-mmenu-opt]');
    if (opt && !opt.disabled) {
      const menu = opt.closest('[data-mmenu]');
      closeAll(null);
      menu.dispatchEvent(new CustomEvent('mmenu-pick', { bubbles: true, detail: { attr: menu.dataset.mmenu, key: opt.dataset.mmenuOpt } }));
      return;
    }
    closeAll(null);
  });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') closeAll(null); });
}

/**
 * `options`: `[{ key, label, location, available }]` (`key` '' is allowed: «Automatico»); `current`: the key shown.
 * Everything is escaped here; the result is markup.
 */
export function menuHtml({ attr, options, current, disabled = false, label = '', title = '', placeholder = '', down = false, t, escHtml }) {
  bindOnce();
  const list = Array.isArray(options) ? options : [];
  // `placeholder`: the button always says that (an action menu: «Secondo parere»), nothing is «current»
  const cur = placeholder ? null : (list.find(o => o.key === current) || list[0] || null);
  // an entry without a `location` (a «none» / «off» entry) has no tag
  const tag = o => (o && o.location ? tagHtml(o.location, { t, escHtml }) : '');
  let h = '<span class="mmenu' + (down ? ' mmenu--down' : '') + '" data-mmenu="' + escHtml(attr) + '">'
    + '<button type="button" class="chat-model-pick mmenu-btn" data-mmenu-toggle aria-haspopup="listbox" aria-expanded="false"'
    + ' aria-label="' + escHtml(label) + '" title="' + escHtml(title || label) + '"' + (disabled ? ' disabled' : '') + '>'
    + '<span class="mmenu-name">' + escHtml(placeholder || (cur ? (cur.button || cur.label) : '')) + '</span>' + tag(cur)
    + '<span class="mmenu-caret" aria-hidden="true">\u25be</span></button>'
    + '<div class="mmenu-pop" role="listbox" aria-label="' + escHtml(label) + '" hidden>';
  for (const o of list) {
    const on = !!cur && o.key === cur.key;
    h += '<button type="button" role="option" class="mmenu-opt' + (on ? ' is-cur' : '') + '" data-mmenu-opt="' + escHtml(o.key) + '"'
      + ' aria-selected="' + (on ? 'true' : 'false') + '"' + (o.available === false ? ' disabled' : '') + '>'
      + '<span class="mmenu-name">' + escHtml(o.label) + '</span>' + tag(o) + '</button>';
  }
  return h + '</div></span>';
}
