// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), the shell: sidebar (destinations, accounts, sync state), top bar (search, density, split, hide,
 * theme, palette), the main area with its list and reading regions, the shortcut sheet and the command palette. `embed`
 * is the ONE parameter that changes the shell when the client lives inside the Brain: no sidebar of its own (a select
 * replaces it) and no brand; list and reading are the same code. Builders are pure; `mountPalette` needs a document.
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';
import { rank, move } from '../finance-app/palette.js';
import { FOLDERS, navFor } from './router.js';
import { KEY_SHEET } from './keys.js';
import { DENSITIES, SPLITS } from './prefs.js';

function navHtml(h, route, counts) {
  const on = navFor(route);
  const itemsHtml = FOLDERS.map(f => {
    const cur = f.id === on;
    const n = counts[f.id];
    return `<li><a class="ma-nav-link" href="${escHtml(h.href(f.id))}"${cur ? ' aria-current="page"' : ''}>${icon(f.icon, { fill: cur })}<span>${escHtml(h.t(`mail.app.nav.${f.id}`))}</span>${n ? `<b class="ma-count">${Number(n)}</b>` : ''}</a></li>`;
  }).join('');
  const extraHtml = [['agents', 'smart_toy'], ['settings', 'settings'], ['legacy', 'history']].map(([id, ic]) =>
    `<li><a class="ma-nav-link" href="${escHtml(h.href(id, id === 'settings' ? 'accounts' : ''))}"${on === id ? ' aria-current="page"' : ''}>${icon(ic)}<span>${escHtml(h.t(`mail.app.nav.${id}`))}</span></a></li>`).join('');
  return `<ul class="ma-nav">${itemsHtml}</ul><ul class="ma-nav ma-nav-2">${extraHtml}</ul>`;
}

function seg(h, name, values, current, labelKey) {
  return `<div class="ma-seg" role="group" aria-label="${escHtml(h.t(labelKey))}">${values.map(v =>
    `<button type="button" data-pref="${name}" data-value="${v}" aria-pressed="${current === v}">${escHtml(h.t(`mail.app.${name}.${v}`))}</button>`).join('')}</div>`;
}

export function toolsHtml(h, prefs, themeChoice) {
  const themeLabelHtml = escHtml(h.t('mail.app.theme_label', { mode: h.t(`mail.app.theme_mode.${themeChoice}`) }));
  return seg(h, 'density', DENSITIES, prefs.density, 'mail.app.density.label') + seg(h, 'split', SPLITS, prefs.split, 'mail.app.split.label') +
    `<button type="button" class="ma-icon-btn" data-act="hide" aria-pressed="${String(!!prefs.hidden)}" aria-label="${escHtml(h.t('mail.app.hide'))}" title="${escHtml(h.t('mail.app.hide'))}">${icon(prefs.hidden ? 'visibility_off' : 'visibility')}</button>` +
    `<button type="button" class="ma-icon-btn" data-act="theme" aria-label="${themeLabelHtml}" title="${themeLabelHtml}">${icon(themeChoice === 'dark' ? 'dark_mode' : 'light_mode')}</button>` +
    `<button type="button" class="ma-icon-btn" data-act="help" aria-haspopup="dialog" aria-label="${escHtml(h.t('mail.app.keys.title'))}" title="${escHtml(h.t('mail.app.keys.title'))}">${icon('keyboard_return')}</button>` +
    `<button type="button" class="ma-btn ma-pal-open" data-act="palette" aria-haspopup="dialog" aria-label="${escHtml(h.t('mail.app.palette.title'))}" aria-keyshortcuts="Control+K Meta+K">${icon('search')}<span>${escHtml(h.t('mail.app.palette.open'))}</span><kbd>Ctrl K</kbd></button>`;
}

export function helpHtml(h, prefs) {
  const colsHtml = KEY_SHEET.map(c => `<section><h3>${escHtml(h.t(`mail.app.keys.group.${c.group}`))}</h3><dl>${c.rows.map(([k, a]) =>
    `<div><dt><kbd>${escHtml(k)}</kbd></dt><dd>${escHtml(h.t(`mail.app.keys.${a}`))}</dd></div>`).join('')}</dl></section>`).join('');
  return `<div class="ma-modal" id="ma-help" hidden><div class="ma-modal-box" role="dialog" aria-modal="true" aria-labelledby="ma-help-t" tabindex="-1">` +
    `<div class="ma-modal-head"><h2 id="ma-help-t">${escHtml(h.t('mail.app.keys.title'))}</h2><button type="button" class="ma-icon-btn" data-act="help-close" aria-label="${escHtml(h.t('mail.app.close'))}">${icon('close')}</button></div>` +
    `<div class="ma-keys">${colsHtml}</div>` +
    `<label class="ma-switch"><input type="checkbox" data-pref-keys${prefs.keys ? ' checked' : ''}> <span>${escHtml(h.t('mail.app.keys.enable'))}</span></label>` +
    `<p class="ma-muted">${escHtml(h.t('mail.app.keys.note'))}</p></div></div>`;
}

function foldersHtml(h, route, counts, embed) {
  if (embed) return '';
  const sheetNavHtml = foldersSheetHtml(h, route, counts);
  return `<div class="ma-modal ma-sheet" id="ma-folders" hidden><div class="ma-modal-box ma-sheet-box" role="dialog" aria-modal="true" aria-labelledby="ma-folders-t" tabindex="-1">` +
    `<div class="ma-modal-head"><h2 id="ma-folders-t">${escHtml(h.t('mail.app.nav.folders'))}</h2><button type="button" class="ma-icon-btn" data-act="folders-close" aria-label="${escHtml(h.t('mail.app.close'))}">${icon('close')}</button></div>` +
    `<nav aria-label="${escHtml(h.t('mail.app.nav.label'))}" id="ma-folders-nav">${sheetNavHtml}</nav></div></div>`;
}

/** The whole shell around empty regions. `ctx.demo` adds the «invented mail» note. */
export function shellHtml(h, route, prefs, { themeChoice = 'auto', demo = false, embed = false, counts = {} } = {}) {
  const navListHtml = navHtml(h, route, counts);
  const toolbarHtml = toolsHtml(h, prefs, themeChoice);
  const sideHtml = embed ? '' :
    `<aside class="ma-side"><div class="ma-brand"><span class="ma-mark" aria-hidden="true"></span>${escHtml(h.t('mail.app.brand'))}</div>` +
    `<button type="button" class="ma-btn ma-compose" id="ma-compose-btn" data-act="compose" aria-disabled="true" title="${escHtml(h.t('mail.app.soon.compose.title'))}">${icon('edit')}<span>${escHtml(h.t('mail.app.compose'))}</span></button>` +
    `<nav aria-label="${escHtml(h.t('mail.app.nav.label'))}" id="ma-nav">${navListHtml}</nav>` +
    `<div class="ma-sync" id="ma-sync" role="status"></div></aside>`;
  const embedNavHtml = embed ? `<nav class="ma-embed-nav" aria-label="${escHtml(h.t('mail.app.nav.label'))}" id="ma-nav">${navListHtml}</nav>` : '';
  const tabItemsHtml = tabbarHtml(h, route);
  const tabsBarHtml = embed ? '' : `<nav class="ma-tabbar" aria-label="${escHtml(h.t('mail.app.nav.label'))}">${tabItemsHtml}</nav>`;
  return `<a class="ma-skip" href="#ma-main" data-skip>${escHtml(h.t('app.skip_to_content'))}</a>` +
    `<div class="ma-app${embed ? ' ma-embed' : ''}">${sideHtml}<div class="ma-col">` +
    `<header class="ma-top"><form class="ma-searchbox" role="search" data-search-form><label class="ma-sr" for="ma-q">${escHtml(h.t('mail.app.search.label'))}</label>${icon('search')}` +
    `<input id="ma-q" type="search" autocomplete="off" spellcheck="false" placeholder="${escHtml(h.t('mail.app.search.placeholder'))}" aria-keyshortcuts="/"></form>` +
    `<div class="ma-tools" id="ma-tools">${toolbarHtml}</div></header>` +
    (demo ? `<p class="ma-demo" role="note">${escHtml(h.t('mail.app.demo.notice'))}</p>` : '') + embedNavHtml +
    `<div class="ma-offline" id="ma-offline" role="status" hidden>${escHtml(h.t('mail.app.offline_bar'))}</div>` +
    `<main id="ma-main" tabindex="-1" data-split="${escHtml(prefs.split)}" data-density="${escHtml(prefs.density)}"></main></div>` +
    `${tabsBarHtml}</div>` +
    `<div class="ma-toast" id="ma-toast" role="status" aria-live="polite"></div>` + helpHtml(h, prefs) + foldersHtml(h, route, counts, embed) + `<div class="ma-modal" id="ma-linkpop" hidden></div>` +
    `<div class="ma-modal ma-pal" id="ma-pal" hidden><div class="ma-modal-box ma-pal-box" role="dialog" aria-modal="true" aria-label="${escHtml(h.t('mail.app.palette.title'))}">` +
    `<input id="ma-pal-q" type="text" role="combobox" aria-expanded="true" aria-controls="ma-pal-list" aria-autocomplete="list" autocomplete="off" spellcheck="false" placeholder="${escHtml(h.t('mail.app.palette.placeholder'))}" aria-label="${escHtml(h.t('mail.app.palette.placeholder'))}">` +
    `<ul id="ma-pal-list" role="listbox"></ul><p class="ma-muted ma-pal-hint">${escHtml(h.t('mail.app.palette.hint'))}</p></div></div>`;
}

/** Every destination the sidebar has, for the narrow screen: they live in a bottom sheet the «Folders» tab opens (the palette is not the only way in). */
export function foldersSheetHtml(h, route, counts = {}) {
  const on = navFor(route);
  const link = (id, ic, href, n) => `<li><a class="ma-nav-link" href="${escHtml(href)}"${on === id ? ' aria-current="page"' : ''}>${icon(ic)}<span>${escHtml(h.t(`mail.app.nav.${id}`))}</span>${n ? `<b class="ma-count">${Number(n)}</b>` : ''}</a></li>`;
  const mainHtml = FOLDERS.map(f => link(f.id, f.icon, h.href(f.id), counts[f.id])).join('');
  const extraHtml = [['agents', 'smart_toy', h.href('agents')], ['settings', 'settings', h.href('settings', 'accounts')], ['legacy', 'history', h.href('legacy')]].map(([id, ic, href]) => link(id, ic, href, 0)).join('');
  return `<ul class="ma-nav">${mainHtml}</ul><ul class="ma-nav ma-nav-2">${extraHtml}</ul>`;
}

function tabbarHtml(h, route) {
  const on = navFor(route);
  const tabs = [['inbox', 'inbox', h.href('inbox')], ['search', 'search', h.href('search')], ['new-senders', 'person_add', h.href('new-senders')], ['settings', 'settings', h.href('settings', 'accounts')]];
  const linksHtml = tabs.map(([id, ic, href]) => `<li><a class="ma-tab-link" href="${escHtml(href)}"${on === id ? ' aria-current="page"' : ''}>${icon(ic)}<span>${escHtml(h.t(`mail.app.nav.${id}`))}</span></a></li>`).join('');
  const folderOn = on !== 'inbox' && on !== 'search' && on !== 'new-senders' && on !== 'settings';
  const moreHtml = `<li><button type="button" class="ma-tab-link" data-act="folders" aria-haspopup="dialog" aria-controls="ma-folders"${folderOn ? ' aria-current="true"' : ''}>${icon('folder')}<span>${escHtml(h.t('mail.app.nav.folders'))}</span></button></li>`;
  return `<ul>${linksHtml}${moreHtml}</ul>`;
}

/** The palette's behaviour (same contract as the Finance one): `getItems()`, `onRun(id)`; ids are `ma-pal*`. */
export function mountPalette(doc, { getItems, onRun, emptyText }) {
  const box = doc.getElementById('ma-pal'), input = doc.getElementById('ma-pal-q'), list = doc.getElementById('ma-pal-list');
  let shown = [], sel = 0, opener = null;
  const paint = () => {
    list.innerHTML = shown.length
      ? shown.map((it, i) => `<li role="option" id="ma-pal-o${Number(i)}" data-i="${Number(i)}" aria-selected="${i === sel}"><span>${escHtml(it.label)}</span>${it.hint ? `<small>${escHtml(it.hint)}</small>` : ''}</li>`).join('')
      : `<li class="ma-pal-none" role="presentation">${escHtml(emptyText)}</li>`;
    input.setAttribute('aria-activedescendant', shown.length ? `ma-pal-o${sel}` : '');
    const cur = list.querySelector('[aria-selected="true"]');
    if (cur && cur.scrollIntoView) cur.scrollIntoView({ block: 'nearest' });
  };
  const filter = () => { shown = rank(getItems(), input.value).slice(0, 12); sel = 0; paint(); };
  const open = () => { opener = doc.activeElement; box.hidden = false; input.value = ''; filter(); input.focus(); };
  const close = () => { box.hidden = true; if (opener && opener.focus) opener.focus(); };
  const run = i => { const it = shown[i]; if (!it) return; close(); onRun(it.id); };
  input.addEventListener('input', filter);
  input.addEventListener('keydown', e => {
    if (e.key === 'ArrowDown') { e.preventDefault(); sel = move(sel, shown.length, 1); paint(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); sel = move(sel, shown.length, -1); paint(); }
    else if (e.key === 'Enter') { e.preventDefault(); run(sel); }
    else if (e.key === 'Escape') { e.preventDefault(); close(); }
    else if (e.key === 'Tab') e.preventDefault();
  });
  list.addEventListener('click', e => { const li = e.target.closest('[data-i]'); if (li) run(Number(li.dataset.i)); });
  box.addEventListener('mousedown', e => { if (e.target === box) close(); });
  return { open, close, isOpen: () => !box.hidden };
}
