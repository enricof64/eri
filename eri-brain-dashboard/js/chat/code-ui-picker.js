// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Code's model control: the chat's picker (`composer-menus.js` `modelPickerHtml`), not a second one. A pill with the model's
 * name, its tag and its reasoning state opens the same popover as the chat's composer: the sliders card, «Local» and «Cloud API»
 * with the person's pins, the «More models» list. What differs from the chat is the catalog's `surface` data (no Style slider, no
 * on-device model, no «automatic» row) and a prefix on the `data-act`s (`cmp-`), so the click is answered here and never by the
 * chat page that may host this one. Pure markup + the open/closed state; the actions live in code-ui-events.js.
 */
import * as CM from './composer-menus.js';
import { tagHtml } from './model-menu.js';
import { catalogSurface, priceLine } from './models.js';
import { togglePin } from './model-pins.js';
import { icon } from '../ui.js';
import { M, cfg, escHtml, lang, t } from './code-ui-state.js';

/** The prefix of the picker's `data-act`s inside ERI Code. */
export const PREFIX = 'cmp-';

/** What the `code` surface does with the catalog (the server's `surface` block, else the defaults). */
export const surface = () => catalogSurface(M.codeModels, 'code');

/** The person's pinned cloud models: the SAME list as the chat's picker (`pinned_models` of the chat preferences). */
export async function loadPins() {
  try {
    const d = await cfg.assist('/v1/app/chat/prefs');
    M.pins = Array.isArray(d && d.pinned_models) ? d.pinned_models : null;
  } catch { /* the pins stay as they were: the group falls back to «none pinned» */ }
}

/** Pins or unpins a cloud model: shown at once, saved on the server, put back if that fails. */
export async function pin(key, choices, repaint) {
  const cloud = (choices || []).filter(o => o.location === 'api').map(o => o.key);
  if (!key || !cloud.includes(key)) return;
  const before = M.pins;
  M.pins = togglePin(cloud, before, key);
  repaint();
  try {
    const d = await cfg.assist('/v1/app/chat/prefs', { method: 'PUT', body: { pinned_models: M.pins } });
    M.pins = Array.isArray(d && d.pinned_models) ? d.pinned_models : M.pins;
  } catch (e) {
    M.pins = before;
    cfg.toast(cfg.errorText ? cfg.errorText(e) : String(e && e.message || e));
  }
  repaint();
}

/**
 * One model control. `tg`: `{id: 'session'|'executor'|'planner', choices, current, effort, disabled, none?, label}`:
 * `choices` = codeModelChoices rows (+ a shown-not-pickable one), `current` = the model's id ('' = none), `effort` = the reasoning
 * option in force, `none` = {label, help} for «No planner», `label` = the control's accessible name.
 */
export function pillHtml(tg) {
  const surf = surface();
  const cur = (tg.choices || []).find(o => o.key === tg.current) || null;
  const caps = cur && cur.caps ? cur.caps : null;
  const open = !!(M.picker && M.picker.id === tg.id);
  const name = cur ? cur.label : (tg.none ? tg.none.label : '');
  const mark = CM.pillMark({ caps, effort: tg.effort, t });
  const dotCls = tg.effort === 'off' ? 'chat-pill-dot is-off' : 'chat-pill-dot';
  const markHtml = mark ? `<span class="chat-pill-mark" title="${escHtml(t('tab.chat.pick.effort'))}"><span class="${escHtml(dotCls)}" aria-hidden="true"></span>${escHtml(mark)}</span>` : '';
  const tag = cur ? tagHtml(cur.location, { t, escHtml }) : '';
  let h = '<span class="chat-mpick-wrap code-mpick"><button type="button" class="chat-pill chat-pill--model" data-code-act="mp-open"'
    + ` data-mp="${escHtml(tg.id)}" aria-haspopup="dialog" aria-expanded="${escHtml(String(open))}"`
    + ` aria-label="${escHtml(tg.label || t('tab.chat.models.label'))}: ${escHtml(name)}${mark ? ', ' + escHtml(t('tab.chat.reason_select.pill', { state: mark })) : ''}"`
    + `${escHtml(tg.disabled ? ' disabled' : '')}><span class="chat-pill-name">${escHtml(name)}</span>`
    + tag + markHtml
    + '<span class="mmenu-caret" aria-hidden="true">▾</span></button>';
  if (open) {
    h += `<div class="mpick-scrim" data-act="${escHtml(PREFIX)}pop-close"></div><div class="mpick-pop">`
      + CM.modelPickerHtml({ screen: 'model', options: tg.choices, current: tg.current || '', caps, effort: tg.effort, moreOpen: !!M.pickerMore,
        lang: lang(), t, escHtml, icon, price: o => priceLine(o, lang(), t), spaceScoped: !!(M.codeModels && M.codeModels.space_scoped),
        pins: M.pins, canPin: true, p: PREFIX, surface: surf, none: tg.none || null })
      + '</div>';
  }
  return h + '</span>';
}
