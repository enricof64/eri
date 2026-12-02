// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The composer's menus (SPEC §722): the «+» menu, the model picker with its «Effort» row, and the effort levels.
 * Pure markup builders (no DOM, no page state): the page passes what it knows and keeps the open/closed state;
 * tests/composer-menus.test.mjs covers them with `node --test`. A click is a `data-act` the page handles.
 *
 * Why: Deep Search and Second opinion are no longer permanent pills under the field (they live in «+», and only
 * show a removable pill while on), and the reasoning level is no longer a pill of its own: it is the «Effort» row of
 * the model picker, plus a small mark on the model pill when it is not the recommended level.
 */
import { tagHtml } from './model-menu.js';
import { OFF, ON, levelKey } from './reasoning.js';

/** How many API models stay in the main «Cloud API» group; the others go under «More models». */
export const MAIN_API = 3;

/** The level the server recommends for a model's caps: its default level, else the start option; '' = none known. */
export function recommended(caps) {
  if (!caps) return '';
  return caps.defaultLevel || caps.start || '';
}

/** True when `cur` is a level the person chose, different from the recommended one (the model pill shows a mark). */
export function isCustomEffort(caps, cur) {
  if (!caps || !cur) return false;
  const rec = recommended(caps);
  return !!rec && cur !== rec;
}

/** An option's words in the selector: «No reasoning», «Reasoning», «High» (a level alone, the row says «Effort»). */
export function effortWord(option, t) {
  if (option === OFF) return t('tab.chat.reason_select.off');
  if (option === ON) return t('tab.chat.reason_select.on');
  const k = levelKey(option);
  return k ? t(k) : String(option).charAt(0).toUpperCase() + String(option).slice(1);
}

/**
 * The picker's groups: «Local» (the owner's server, `auto` included), «Cloud API» (the first MAIN_API, plus the
 * selected one) and «More» (the rest). Order is the server's.
 */
export function groupModels(options, currentKey) {
  const list = Array.isArray(options) ? options : [];
  const local = list.filter(o => o.location !== 'api');
  const api = list.filter(o => o.location === 'api');
  const main = api.filter((o, i) => i < MAIN_API || o.key === currentKey);
  const more = api.filter(o => !main.includes(o));
  return { local, main, more };
}

/** The description of a registry row in the page's language (`description: {it, en}` or a plain string), '' if none. */
export function describe(o, lang) {
  const d = o && o.description;
  if (!d) return '';
  if (typeof d === 'string') return d;
  return String(d[lang] || d.en || '');
}

/** The «+» menu. `items`: only what the page offers now. */
export function plusMenuHtml({ t, escHtml, icon, items }) {
  const row = (act, ic, label, { on = false, sub = '', disabled = false } = {}) =>
    `<button type="button" class="cmenu-item${on ? ' is-on' : ''}" role="menuitem" data-act="${escHtml(act)}"${disabled ? ' disabled' : ''}>`
    + `<span class="cmenu-ic" aria-hidden="true">${icon(ic, { size: 19 })}</span><span class="cmenu-lbl">${escHtml(label)}</span>`
    + (sub ? `<span class="cmenu-sub">${escHtml(sub)}</span>` : '')
    + (on ? `<span class="cmenu-chk" aria-hidden="true">${icon('check', { size: 17 })}</span>` : '') + '</button>';
  let h = `<div class="cmenu chat-plus-menu" role="menu" aria-label="${escHtml(t('tab.chat.plus.label'))}">`;
  if (items.attach) h += row('attach', 'attach_file', t('tab.chat.attach'), { disabled: items.attach.disabled });
  if (items.folder) h += row('link-folder', 'folder_open', t('tab.chat.pf.link_chat'), { disabled: items.folder.disabled });
  if (items.image || items.deep || items.second) h += '<hr class="cmenu-sep">';
  if (items.image) h += row('image-mode', 'image', t(items.image.on ? 'tab.chat.image.remove' : 'tab.chat.image.toggle'), { on: items.image.on, disabled: items.image.disabled });
  if (items.deep) h += row('deep-research', 'travel_explore', t('tab.chat.deep_research.toggle'), { on: items.deep.on, disabled: items.deep.disabled });
  if (items.second) h += row('second-open', 'lightbulb', t('tab.chat.second.label'), { on: items.second.on, sub: items.second.label || '', disabled: items.second.disabled });
  return h + '</div>';
}

/** One model row: name + tag + one-line description + price, and the check on the selected one. */
function modelRow(o, { current, lang, t, escHtml, price, icon }) {
  const on = o.key === current;
  const desc = describe(o, lang);
  const pr = price ? price(o) : null;
  const tagMarkHtml = tagHtml(o.auto ? 'server' : o.location, { t, escHtml });
  const checkHtml = on ? icon('check', { size: 18 }) : '';
  return `<button type="button" role="option" class="mpick-row${on ? ' is-cur' : ''}" data-act="model-pick" data-key="${escHtml(o.key)}"`
    + ` aria-selected="${on ? 'true' : 'false'}"${o.available === false ? ' disabled' : ''}${pr && pr.title ? ` title="${escHtml(pr.title)}"` : ''}>`
    + '<span class="mpick-text">'
    + `<span class="mpick-name">${escHtml(o.label)}${tagMarkHtml}</span>`
    + (desc ? `<span class="mpick-desc">${escHtml(desc)}</span>` : '')
    + (pr ? `<span class="mpick-price" aria-hidden="true">${escHtml(pr.text)}</span><span class="visually-hidden">${escHtml(pr.aria)}</span>` : '')
    + (o.available === false && o.reason ? `<span class="mpick-desc">${escHtml(o.reason)}</span>` : '')
    + `</span><span class="mpick-chk" aria-hidden="true">${checkHtml}</span></button>`;
}

/** The title bar of a sheet/popover: optional back arrow, title, close ✕. */
function headHtml({ title, back, t, escHtml, icon }) {
  return '<div class="mpick-head">'
    + (back ? `<button type="button" class="mpick-x" data-act="model-back" aria-label="${escHtml(t('tab.chat.pick.back'))}">${icon('arrow_back', { size: 18 })}</button>` : '')
    + `<h2 class="mpick-title">${escHtml(title)}</h2>`
    + `<button type="button" class="mpick-x" data-act="pop-close" aria-label="${escHtml(t('tab.chat.pick.close'))}">${icon('close', { size: 18 })}</button></div>`;
}

/**
 * The model picker. `screen`: `model` (the list) or `effort` (the levels) or `second` (the models a second opinion can
 * ask). `caps` = reasoning caps of whoever answers (null = no «Effort» row); `effort` the option in force.
 */
export function modelPickerHtml({ screen = 'model', options, current, caps, effort, moreOpen, lang, t, escHtml, icon, price, secondCurrent = '', spaceScoped = false }) {
  if (screen === 'effort') return effortHtml({ caps, effort, t, escHtml, icon });
  if (screen === 'second') {
    const apis = (options || []).filter(o => !o.auto && o.paid && o.available);
    const rowsHtml = apis.map(o => modelRow(o, { current: secondCurrent, lang, t, escHtml, price, icon }).replace('data-act="model-pick"', 'data-act="second-pick"')).join('');
    const headerHtml = headHtml({ title: t('tab.chat.second.pick_title'), back: false, t, escHtml, icon });
    return `<div class="mpick" role="dialog" aria-label="${escHtml(t('tab.chat.second.label'))}">${headerHtml}`
      + `<div class="mpick-body"><div class="mpick-card" role="listbox">${rowsHtml}</div><p class="mpick-note">${escHtml(t('tab.chat.second.hint'))}</p></div></div>`;
  }
  const g = groupModels(options, current);
  const rows = list => list.map(o => modelRow(o, { current, lang, t, escHtml, price, icon })).join('');
  const headerHtml = headHtml({ title: t('tab.chat.pick.title'), t, escHtml, icon });
  const localHtml = rows(g.local); const mainHtml = rows(g.main); const moreHtml = rows(g.more);
  let h = `<div class="mpick" role="dialog" aria-label="${escHtml(t('tab.chat.pick.title'))}">${headerHtml}<div class="mpick-body">`;
  if (caps && caps.options.length) {
    const rec = recommended(caps);
    h += '<div class="mpick-card"><button type="button" class="mpick-effort" data-act="effort-open">'
      + `<span class="mpick-k">${escHtml(t('tab.chat.pick.effort'))}</span><span class="mpick-v">`
      + (effort === rec ? `<span class="mpick-rec">${escHtml(t('tab.chat.pick.recommended'))}</span> ` : '')
      + `${escHtml(effortWord(effort, t))}${icon('chevron_right', { size: 18 })}</span></button></div>`;
  }
  if (g.local.length) h += `<div class="mpick-grp">${escHtml(t('tab.chat.pick.group_local'))}</div><div class="mpick-card" role="listbox">${localHtml}</div>`;
  if (g.main.length) h += `<div class="mpick-grp">${escHtml(t('tab.chat.pick.group_api'))}</div><div class="mpick-card" role="listbox">${mainHtml}</div>`;
  if (g.more.length) {
    h += '<div class="mpick-card mpick-more"><button type="button" class="mpick-effort" data-act="model-more" aria-expanded="' + (moreOpen ? 'true' : 'false') + '">'
      + `<span class="mpick-k">${escHtml(t('tab.chat.pick.more'))}</span><span class="mpick-v">${escHtml(t('tab.chat.pick.more_count', { count: g.more.length }))}`
      + `${icon(moreOpen ? 'expand_more' : 'chevron_right', { size: 18 })}</span></button>`
      + (moreOpen ? `<div role="listbox">${moreHtml}</div>` : '') + '</div>';
  }
  if (g.main.length || g.more.length) h += `<p class="mpick-note">${escHtml(t('tab.chat.pick.api_note'))}</p>`;
  if (spaceScoped) h += `<p class="mpick-note">${escHtml(t('tab.chat.pick.space_note'))}</p>`;
  return h + '</div></div>';
}

/** The levels of the model, with the recommended one marked and a line saying whose levels they are. */
function effortHtml({ caps, effort, t, escHtml, icon }) {
  const rec = recommended(caps);
  const rowsHtml = (caps ? caps.options : []).map(o => {
    const on = o === effort;
    return `<button type="button" role="option" class="mpick-row${on ? ' is-cur' : ''}" data-act="effort-pick" data-opt="${escHtml(o)}" aria-selected="${on ? 'true' : 'false'}">`
      + `<span class="mpick-text"><span class="mpick-name">${escHtml(effortWord(o, t))}${o === rec ? `<span class="mpick-recbadge">${escHtml(t('tab.chat.pick.recommended'))}</span>` : ''}</span></span>`
      + `<span class="mpick-chk" aria-hidden="true">${on ? icon('check', { size: 18 }) : ''}</span></button>`;
  }).join('');
  const headerHtml = headHtml({ title: t('tab.chat.pick.effort'), back: true, t, escHtml, icon });
  return `<div class="mpick" role="dialog" aria-label="${escHtml(t('tab.chat.pick.effort'))}">${headerHtml}`
    + `<div class="mpick-body"><div class="mpick-card" role="listbox">${rowsHtml}</div><p class="mpick-note">${escHtml(t('tab.chat.pick.effort_note'))}</p></div></div>`;
}

/** The pill's thinking state, ALWAYS shown for a model that can think: the level alone, «Off» / «Medium»; '' = no choice. */
export function pillMark({ caps, effort, t }) {
  if (!caps || !effort || !(caps.options || []).length) return '';
  return effortWord(effort, t);
}

