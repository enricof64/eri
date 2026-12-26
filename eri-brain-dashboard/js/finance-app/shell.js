// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), the app shell: navigation (sidebar on a wide screen, tab bar on a phone), the toolbar
 * (person switch, hide amounts, theme, command palette) and the palette itself. The markup builders are pure; the
 * palette's DOM behaviour is `mountPalette`, which needs a document and is exercised by the browser smoke test.
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';
import { NAV, navFor } from './router.js';
import { rank, move } from './palette.js';

/** `short`: the phone's tab bar uses the short label when a section has one (`finance.app.nav.<id>_short`: «Budget» for «Budget e cassa»). */
const SHORT = new Set(['flows']);
function navLinksHtml(h, route, cls, short = false) {
  const on = navFor(route);
  return NAV.map(n => {
    const cur = n.id === on;
    const key = short && SHORT.has(n.id) ? `finance.app.nav.${n.id}_short` : `finance.app.nav.${n.id}`;
    return `<li><a class="${escHtml(cls)}" href="${escHtml(h.href(n.id))}"${cur ? ' aria-current="page"' : ''}>${icon(n.icon, { fill: cur })}<span>${escHtml(h.t(key))}</span></a></li>`;
  }).join('');
}

function toolsHtml(h, prefs, themeChoice) {
  const personHtml = ['me', 'family'].map(p =>
    `<button type="button" data-person="${escHtml(p)}" aria-pressed="${prefs.person === p}">${escHtml(h.t(`finance.app.person.${p}`))}</button>`).join('');
  
  const themeLabelHtml = escHtml(h.t('finance.app.theme_label', { mode: h.t(`finance.app.theme_mode.${themeChoice}`) }));
  return `<div class="fa-seg" role="group" aria-label="${escHtml(h.t('finance.app.person.label'))}">${personHtml}</div>` +
    `<button type="button" class="fa-icon-btn" data-act="hide" aria-pressed="${String(!!prefs.hidden)}" aria-label="${escHtml(h.t('finance.app.hide'))}" title="${escHtml(h.t('finance.app.hide'))}">${icon(prefs.hidden ? 'visibility_off' : 'visibility')}</button>` +
    `<button type="button" class="fa-icon-btn" data-act="theme" aria-label="${themeLabelHtml}" title="${themeLabelHtml}">${icon(themeChoice === 'dark' ? 'dark_mode' : 'light_mode')}</button>` +
    `<button type="button" class="fa-btn fa-pal-open" data-act="palette" aria-label="${escHtml(h.t('finance.app.palette.title'))}" aria-haspopup="dialog" aria-keyshortcuts="Control+K Meta+K">${icon('search')}<span>${escHtml(h.t('finance.app.palette.open'))}</span><kbd>Ctrl K</kbd></button>`;
}

/** The whole shell around an empty `<main id="fa-main">`. `demo` adds the "invented numbers" note. */
export function shellHtml(h, route, prefs, { themeChoice = 'auto', demo = false } = {}) {
  const sideLinksHtml = navLinksHtml(h, route, 'fa-nav-link');
  const tabLinksHtml = navLinksHtml(h, route, 'fa-tab-link', true);
  const toolbarHtml = toolsHtml(h, prefs, themeChoice);
  return `<a class="fa-skip" href="#fa-main" data-skip>${escHtml(h.t('app.skip_to_content'))}</a>` +
    `<div class="fa-app">` +
    `<aside class="fa-side"><div class="fa-brand"><span class="fa-mark" aria-hidden="true"></span>${escHtml(h.t('finance.app.brand'))}</div>` +
    `<nav aria-label="${escHtml(h.t('finance.app.nav.label'))}"><ul class="fa-nav">${sideLinksHtml}</ul></nav>` +
    `<p class="fa-side-note">${escHtml(h.t('finance.app.not_advice'))}</p></aside>` +
    `<div class="fa-col"><header class="fa-top"><h1 id="fa-title">${escHtml(h.t(`finance.app.nav.${navFor(route)}`))}</h1>` +
    `<div class="fa-tools" id="fa-tools">${toolbarHtml}</div></header>` +
    (demo ? `<p class="fa-demo" role="note">${escHtml(h.t('finance.demo.notice'))}</p>` : '') +
    `<main id="fa-main" tabindex="-1"></main></div>` +
    `<nav class="fa-tabbar" aria-label="${escHtml(h.t('finance.app.nav.label'))}"><ul>${tabLinksHtml}</ul></nav>` +
    `</div>` +
    `<div class="fa-pal" id="fa-pal" hidden><div class="fa-pal-box" role="dialog" aria-modal="true" aria-label="${escHtml(h.t('finance.app.palette.title'))}">` +
    `<input id="fa-pal-q" type="text" role="combobox" aria-expanded="true" aria-controls="fa-pal-list" aria-autocomplete="list" autocomplete="off" spellcheck="false" placeholder="${escHtml(h.t('finance.app.palette.placeholder'))}" aria-label="${escHtml(h.t('finance.app.palette.placeholder'))}">` +
    `<ul id="fa-pal-list" role="listbox"></ul><p class="fa-pal-hint">${escHtml(h.t('finance.app.palette.hint'))}</p></div></div>`;
}

/**
 * The palette's behaviour. `getItems()` → [{id, label, hint, keywords}] (read each time it opens: accounts may have
 * arrived since); `onRun(id)` runs the chosen command. Returns `{ open, close, isOpen }`.
 */
export function mountPalette(doc, { getItems, onRun, emptyText }) {
  const box = doc.getElementById('fa-pal');
  const input = doc.getElementById('fa-pal-q');
  const list = doc.getElementById('fa-pal-list');
  let shown = [];
  let sel = 0;
  let opener = null;

  function paint() {
    list.innerHTML = shown.length
      ? shown.map((it, i) => `<li role="option" id="fa-pal-o${Number(i)}" data-i="${Number(i)}" aria-selected="${i === sel}"><span>${escHtml(it.label)}</span>${it.hint ? `<small>${escHtml(it.hint)}</small>` : ''}</li>`).join('')
      : `<li class="fa-pal-none" role="presentation">${escHtml(emptyText)}</li>`;
    input.setAttribute('aria-activedescendant', shown.length ? `fa-pal-o${sel}` : '');
    const cur = list.querySelector('[aria-selected="true"]');
    if (cur && cur.scrollIntoView) cur.scrollIntoView({ block: 'nearest' });
  }
  function filter() { shown = rank(getItems(), input.value).slice(0, 12); sel = 0; paint(); }
  function open() {
    opener = doc.activeElement;
    box.hidden = false; input.value = ''; filter(); input.focus();
  }
  function close() {
    box.hidden = true;
    if (opener && opener.focus) opener.focus();
  }
  function run(i) { const it = shown[i]; if (!it) return; close(); onRun(it.id); }

  input.addEventListener('input', filter);
  input.addEventListener('keydown', e => {
    if (e.key === 'ArrowDown') { e.preventDefault(); sel = move(sel, shown.length, 1); paint(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); sel = move(sel, shown.length, -1); paint(); }
    else if (e.key === 'Enter') { e.preventDefault(); run(sel); }
    else if (e.key === 'Escape') { e.preventDefault(); close(); }
    else if (e.key === 'Tab') e.preventDefault();     // the dialog is one field: focus stays in it
  });
  list.addEventListener('click', e => { const li = e.target.closest('[data-i]'); if (li) run(Number(li.dataset.i)); });
  box.addEventListener('mousedown', e => { if (e.target === box) close(); });
  return { open, close, isOpen: () => !box.hidden };
}
