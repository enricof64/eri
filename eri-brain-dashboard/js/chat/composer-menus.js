// SPDX-License-Identifier: MPL-2.0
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
import { OFF, ON, levelKey, pickLabel } from './reasoning.js';
import { styleText } from './style.js';
import { stepSliderHtml } from './pick-sliders.js';
import { effectivePins } from './model-pins.js';

/** What the picker marks «Recommended»: the model's own default (SPEC §828: off or a level, set where the model is
 * configured), else its recommended level, else the start option; '' = none known. */
export function recommended(caps) {
  if (!caps) return '';
  return caps.startOption || caps.defaultLevel || caps.start || '';
}

/** True when `cur` is a level the person chose, different from the recommended one (the model pill shows a mark). */
export function isCustomEffort(caps, cur) {
  if (!caps || !cur) return false;
  const rec = recommended(caps);
  return !!rec && cur !== rec;
}

/** An option's words in the selector: «No reasoning», «Reasoning», «High» (a level alone, the row says «Effort»). */
export function effortWord(option, t, caps) {
  const d = caps && caps.details && caps.details[option];
  if (d && d.label) return pickLabel(d.label, option);          // SPEC §831: the wording the server sent
  if (option === OFF) return t('tab.chat.reason_select.off');
  if (option === ON) return t('tab.chat.reason_select.on');
  const k = levelKey(option);
  return k ? t(k) : String(option).charAt(0).toUpperCase() + String(option).slice(1);
}

/**
 * The picker's groups: «Local» (the owner's server, `auto` included), «Cloud API» (the models the person pinned, in their
 * order, plus the selected one; none pinned = only the selected one) and «More» (the rest, server order).
 */
export function groupModels(options, currentKey, pins) {
  const list = Array.isArray(options) ? options : [];
  const local = list.filter(o => o.location !== 'api');
  const api = list.filter(o => o.location === 'api');
  const pinned = effectivePins(api.map(o => o.key), pins).map(k => api.find(o => o.key === k));
  const main = [...pinned, ...api.filter(o => o.key === currentKey && !pinned.includes(o))];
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

/** The pin star as inline SVG (the icon font subset has no star); filled when pinned. */
function starSvg(filled) {
  return '<svg viewBox="0 0 24 24" width="19" height="19" aria-hidden="true" focusable="false"><path d="M12 3.6l2.6 5.5 6 .8-4.4 4.2 1.1 6-5.3-2.9-5.3 2.9 1.1-6L3.4 9.9l6-.8z"'
    + ` fill="${filled ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/></svg>`;
}

/** One model row: name + tag + one-line description + price, and the check on the selected one. */
function modelRow(o, { current, lang, t, escHtml, price, icon, pins = null, p = '' }) {
  const on = o.key === current;
  const desc = describe(o, lang);
  const pr = price ? price(o) : null;
  const tagMarkHtml = o.auto || o.location ? tagHtml(o.auto ? 'server' : o.location, { t, escHtml }) : '';
  const checkHtml = on ? icon('check', { size: 18 }) : '';
  const rowHtml = `<button type="button" role="option" class="mpick-row${on ? ' is-cur' : ''}" data-act="${escHtml(p)}model-pick" data-key="${escHtml(o.key)}"`
    + ` aria-selected="${on ? 'true' : 'false'}"${o.available === false ? ' disabled' : ''}${pr && pr.title ? ` title="${escHtml(pr.title)}"` : ''}>`
    + '<span class="mpick-text">'
    + `<span class="mpick-name">${escHtml(o.label)}${tagMarkHtml}</span>`
    + (desc ? `<span class="mpick-desc">${escHtml(desc)}</span>` : '')
    + (pr ? `<span class="mpick-price" aria-hidden="true">${escHtml(pr.text)}</span><span class="visually-hidden">${escHtml(pr.aria)}</span>` : '')
    + (o.available === false && o.reason ? `<span class="mpick-desc">${escHtml(o.reason)}</span>` : '')
    + `</span><span class="mpick-chk" aria-hidden="true">${checkHtml}</span></button>`;
  // SPEC §73.3: a cloud row has a star that pins it to the top (`pins` = the pinned keys; null = no stars)
  if (!pins || o.location !== 'api') return rowHtml;
  const pinned = pins.includes(o.key);
  const starHtml = starSvg(pinned);
  const label = t(pinned ? 'tab.chat.pick.unpin' : 'tab.chat.pick.pin', { model: o.label });
  return `<div class="mpick-rw">${rowHtml}<button type="button" class="mpick-star${pinned ? ' is-on' : ''}" data-act="${escHtml(p)}model-pin" data-key="${escHtml(o.key)}"`
    + ` aria-pressed="${pinned ? 'true' : 'false'}" aria-label="${escHtml(label)}" title="${escHtml(label)}">${starHtml}</button></div>`;
}

/** The title bar of a sheet/popover: optional back arrow, title, close ✕. */
function headHtml({ title, back, t, escHtml, icon, p = '' }) {
  return '<div class="mpick-head">'
    + (back ? `<button type="button" class="mpick-x" data-act="${escHtml(p)}model-back" aria-label="${escHtml(t('tab.chat.pick.back'))}">${icon('arrow_back', { size: 18 })}</button>` : '')
    + `<h2 class="mpick-title">${escHtml(title)}</h2>`
    + `<button type="button" class="mpick-x" data-act="${escHtml(p)}pop-close" aria-label="${escHtml(t('tab.chat.pick.close'))}">${icon('close', { size: 18 })}</button></div>`;
}

/**
 * The model picker: THE one, for ERI Chat and ERI Code. `screen`: `model` (the list, with the sliders card) or `second` (the models
 * a second opinion can ask). `caps` = reasoning caps of whoever answers (null = no «Effort» row); `effort` the option in force.
 * `surface` = the catalog's `surface` block (which sliders, whether pins apply); `p` = a prefix for the `data-act`s, so a page that
 * hosts it next to the chat's own (ERI Code) answers only its own clicks; `none` = {label, help}: a first row meaning «nothing».
 */
export function modelPickerHtml({ screen = 'model', options, current, caps, effort, stale = '', style = null, styleStop = null, moreOpen, lang, t, escHtml, icon, price, secondCurrent = '', spaceScoped = false, pins, canPin = false, p = '', surface = null, none = null }) {
  if (screen === 'second') {
    const apis = (options || []).filter(o => !o.auto && o.paid && o.available);
    const rowsHtml = apis.map(o => modelRow(o, { current: secondCurrent, lang, t, escHtml, price, icon }).replace('data-act="model-pick"', 'data-act="second-pick"')).join('');
    const headerHtml = headHtml({ title: t('tab.chat.second.pick_title'), back: false, t, escHtml, icon });
    return `<div class="mpick" role="dialog" aria-label="${escHtml(t('tab.chat.second.label'))}">${headerHtml}`
      + `<div class="mpick-body"><div class="mpick-card" role="listbox">${rowsHtml}</div><p class="mpick-note">${escHtml(t('tab.chat.second.hint'))}</p></div></div>`;
  }
  // what the surface does with the ONE catalog (the server's `surface`, else the page's own defaults): data, not a second picker
  const sf = surface || {};
  const sliders = sf.sliders || {};
  if (sf.pins === false) canPin = false;
  if (sliders.style === false) style = null;
  if (sliders.reasoning === false) caps = null;
  const g = groupModels(options, current, pins);
  // stars (SPEC §73.3) only when the page can save pins; `pinKeys` = what is pinned now
  const pinKeys = canPin ? effectivePins((options || []).filter(o => o.location === 'api').map(o => o.key), pins) : null;
  const rows = list => list.map(o => modelRow(o, { current, lang, t, escHtml, price, icon, pins: pinKeys, p })).join('');
  const headerHtml = headHtml({ title: t('tab.chat.pick.title'), t, escHtml, icon, p });
  // a choice of «nothing» as the first row of «Local» (ERI Code's planner: «No planner»), like the chat's automatic row
  const noneHtml = none ? modelRow({ key: '', label: none.label, available: true, location: null, description: none.help || '' },
    { current, lang, t, escHtml, price: null, icon, p }) : '';
  const localHtml = noneHtml + rows(g.local); const mainHtml = rows(g.main); const moreHtml = rows(g.more);
  let h = `<div class="mpick" role="dialog" aria-label="${escHtml(t('tab.chat.pick.title'))}">${headerHtml}<div class="mpick-body">`;
  h += pickSlidersHtml({ caps, effort, stale, style, styleStop, t, escHtml, p });
  if (g.local.length || none) h += `<div class="mpick-grp">${escHtml(t('tab.chat.pick.group_local'))}</div><div class="mpick-card" role="listbox">${localHtml}</div>`;
  if (g.main.length || g.more.length) h += `<div class="mpick-grp">${escHtml(t('tab.chat.pick.group_api'))}</div>`;
  if (g.main.length) h += `<div class="mpick-card" role="listbox">${mainHtml}</div>`;
  if (g.more.length) {
    // nothing pinned (a new person): the list is not hidden behind a second tap
    moreOpen = moreOpen || !g.main.length;
    h += '<div class="mpick-card mpick-more"><button type="button" class="mpick-effort" data-act="' + p + 'model-more" aria-expanded="' + (moreOpen ? 'true' : 'false') + '">'
      + `<span class="mpick-k">${escHtml(t('tab.chat.pick.more'))}</span><span class="mpick-v">${escHtml(t('tab.chat.pick.more_count', { count: g.more.length }))}`
      + `${icon(moreOpen ? 'expand_more' : 'chevron_right', { size: 18 })}</span></button>`
      + (moreOpen ? `<div role="listbox">${moreHtml}</div>` : '') + '</div>';
  }
  if (g.main.length || g.more.length) h += `<p class="mpick-note">${escHtml(t('tab.chat.pick.api_note'))}</p>`;
  if (spaceScoped) h += `<p class="mpick-note">${escHtml(t('tab.chat.pick.space_note'))}</p>`;
  if (canPin && (g.main.length || g.more.length)) h += `<p class="mpick-note">${escHtml(t('tab.chat.pick.pin_note'))}</p>`;
  return h + '</div></div>';
}

/**
 * The picker's one compact card: the reasoning slider (only for a model that thinks) and the style slider (only when the
 * model's style is adjustable now), each a stepped `stepSliderHtml`. The stored/sent values are unchanged: a step is the
 * option id (`effort-pick`) or the style stop (`style-pick`), exactly what the rows used to carry.
 * `stale` = a saved level this model does not offer (the chat runs the model's default): said below the card.
 */
export function pickSlidersHtml({ caps, effort, stale = '', style = null, styleStop = null, t, escHtml, p = '' }) {
  const hasEffort = !!(caps && caps.options && caps.options.length);
  const hasStyle = !!(style && style.options && style.options.length);
  if (!hasEffort && !hasStyle) return '';
  const rec = recommended(caps);
  let h = '<div class="mpick-card mpick-sliders">';
  if (hasEffort) {
    h += stepSliderHtml({ id: 'effort', act: p + 'effort-slide', title: t('tab.chat.pick.effort'), options: caps.options,
      labels: caps.options.map(o => effortWord(o, t, caps)), current: effort, fallback: rec, recommended: rec || null, recLabel: t('tab.chat.pick.recommended') });
  }
  if (hasStyle) {
    const stops = [...style.options].sort((a, b) => a - b);      // most precise first
    h += stepSliderHtml({ id: 'style', act: p + 'style-slide', title: t('tab.chat.pick.style'), options: stops,
      labels: stops.map(o => styleText(style, o)), current: styleStop, fallback: style.start });
    h += `<p class="mpick-note">${escHtml(t('tab.chat.pick.style_note'))}</p>`;
  }
  h += '</div>';
  if (hasEffort && stale) h += `<p class="mpick-note" role="status">${escHtml(t('tab.chat.pick.effort_stale', { wanted: effortWord(stale, t, caps), used: effortWord(effort, t, caps) }))}</p>`;
  return h;
}

/** The pill's thinking state, ALWAYS shown for a model that can think: the level alone, «Off» / «Medium»; '' = no choice. */
export function pillMark({ caps, effort, t }) {
  if (!caps || !effort || !(caps.options || []).length) return '';
  return effortWord(effort, t, caps);
}

