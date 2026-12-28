// SPDX-License-Identifier: MPL-2.0
/** Impostazioni → Chat: the person's chat preferences (the same ones ERI Chat shows). */
import { assist } from '../chat/client.js';
import { normalizeLevel } from '../chat/reasoning.js';
import { api, errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { menuHtml } from '../chat/model-menu.js';
import { t, lang as uiLang } from '../i18n.js';
import { effectivePins, movePin, togglePin } from '../chat/model-pins.js';
import { CALL_GREETINGS, CONTENT_LANGUAGES, effectiveContentLanguage, levelChoices, modelChoices, normalizePrefs, prefsPatch, projectsSpaceChoices, samplingChoices } from '../tabs/chat-prefs-model.js';
import { feedbackProjectChoices } from '../chat/feedback.js';
import { renderSelfReview } from '../tabs/self-review.js';
import { projects as workProjects } from '../work/api.js';
import { sect } from './core.js';
import * as ST from '../style-model.js';

// SPEC §199: «Stile del modello locale», one menu for the chat and one for ERI Code.
// SPEC §73.3: «Modelli in cima» — the cloud models pinned to the top of the picker, in order (↑ ↓, star), then the others
function pinsBlock(registry, prefs, t) {
  const cloud = modelChoices(registry).filter(m => m.location === 'api');
  if (!cloud.length) return '';
  const ids = cloud.map(m => m.id);
  const pinned = effectivePins(ids, prefs.pinnedModels);
  const label = id => (cloud.find(m => m.id === id) || {}).label || id;
  const btn = (act, id, icHtml, text, disabled) => `<button type="button" class="chat-pin-btn" data-pin-act="${escHtml(act)}" data-id="${escHtml(id)}"`
    + ` aria-label="${escHtml(text)}" title="${escHtml(text)}"${disabled ? ' disabled' : ''}>${icHtml}</button>`;
  const row = (id, on, i) => `<li class="chat-pin-row">`
    + `<span class="chat-pin-name">${escHtml(label(id))}</span>`
    + (on ? btn('up', id, '↑', t('tab.sistema.chatprefs.pins_up', { model: label(id) }), i === 0)
      + btn('down', id, '↓', t('tab.sistema.chatprefs.pins_down', { model: label(id) }), i === pinned.length - 1) : '')
    + btn('toggle', id, on ? '★' : '☆', t(on ? 'tab.chat.pick.unpin' : 'tab.chat.pick.pin', { model: label(id) }), false) + '</li>';
  return `<div class="settings-row"><span class="settings-key settings-key--auto">${escHtml(t('tab.sistema.chatprefs.pins_title'))}</span></div>`
    + `<div class="settings-note">${escHtml(t('tab.sistema.chatprefs.pins_body'))}</div>`
    + `<ul class="chat-pin-list" data-pins>`
    + (pinned.length ? pinned.map((id, i) => row(id, true, i)).join('') : `<li class="settings-note">${escHtml(t('tab.sistema.chatprefs.pins_none'))}</li>`)
    + ids.filter(id => !pinned.includes(id)).map(id => row(id, false, 0)).join('') + '</ul>';
}

function samplingMenus(sampling, prefs, select, option, t) {
  if (!sampling.profiles.length) return '';
  const menu = (ctx, field, current, labelKey) => {
    // no profile chosen = the owner's per-surface setting (Settings > Models > Local models)
    const opts = option('', t('tab.sistema.chatprefs.sampling_owner'), !current)
      + sampling.profiles.map(p => option(p.id, p.label, current === p.id)).join('');
    return select('chat-sampling-' + ctx, field, t(labelKey), opts);
  };
  return menu('chat', 'sampling_chat', prefs.samplingChat, 'tab.sistema.chatprefs.sampling_chat_label')
    + menu('code', 'sampling_code', prefs.samplingCode, 'tab.sistema.chatprefs.sampling_code_label')
    + `<div class="settings-note">${escHtml(t('tab.sistema.chatprefs.sampling_note'))}</div>`;
}

// ── Chat preferences (SPEC §37.3): the same ones ERI Chat shows ─────────────
export async function renderChatPrefs(body) {
  let prefs;
  try {
    prefs = normalizePrefs(await assist('/v1/app/chat/prefs'));
  } catch (e) {
    body.innerHTML = `<div class="empty settings-err">${escHtml(t('tab.sistema.chatprefs.error', { message: errMessage(e) }))}</div>`;
    return;
  }
  // Language policy: a person who never chose gets their UI language, saved once so every job writes in it
  if (!prefs.contentLanguage) {
    const first = effectiveContentLanguage('', uiLang);
    try { prefs = normalizePrefs(await assist('/v1/app/chat/prefs', { method: 'PUT', body: prefsPatch('content_language', first) })); } catch { prefs.contentLanguage = first; }
  }
  // without the registry the two menus offer only the defaults
  let registry = null;
  try { registry = await assist('/v1/models/registry?use=chat'); } catch { /* menus: defaults only */ }
  // SPEC §199: the local model's sampling styles (chat / code); without them the menus are not shown
  let sampling = { profiles: [], defaults: {} };
  try { sampling = samplingChoices(await assist('/v1/app/chat/sampling')); } catch { /* no menus */ }
  // SPEC §126: where «Nuovo progetto» creates a project (only with a work space to choose)
  let spaceRows = [];
  // eri-brain-api: brain-assist has no /v1/spaces (the call always 404ed)
  try { spaceRows = (await api('/v1/spaces', { space: false })).spaces || []; } catch { /* no menu */ }
  // SPEC §152: the work projects a «Non va» report can become a ticket in
  const spaceProjects = await Promise.all(spaceRows
    .filter(sp => sp && sp.kind === 'work' && (sp.status || 'active') === 'active')
    .map(async sp => ({ space: sp, projects: await workProjects(sp.id).catch(() => []) })));

  // SPEC §831: «Response style», opt-in; the skill's per-person state (hidden when the server has no such skill)
  let styleData = null;
  try { styleData = await assist('/v1/skills'); } catch { /* the row is simply not shown */ }

  const check = (field, label, on) => `
    <div class="settings-row settings-row--center"><label class="set-inline-label">
      <input type="checkbox" data-pref="${escHtml(field)}"${on ? ' checked' : ''}> ${escHtml(label)}
    </label></div>`;
  const option = (value, label, selected, disabled = false) =>
    `<option value="${escHtml(value)}"${selected ? ' selected' : ''}${disabled ? ' disabled' : ''}>${escHtml(label)}</option>`;
  // SPEC §831: a saved level the model does not offer shows as «default» (the server resolves it the same way)
  const levels = levelChoices(registry, prefs.defaultModel);
  const savedLevel = normalizeLevel(levels, prefs.reasoningLevel);
  const levelOpts = option('', t('tab.sistema.chatprefs.reasoning_level_default'), !savedLevel)
    + levels.map(l => option(l, l, savedLevel === l)).join('');
  // SPEC §197: the default model with its coloured tag (the same menu as the chat's); the hidden field carries the value
  const modelMenu = menuHtml({
    attr: 'pref-model', inputPref: 'default_model', current: prefs.defaultModel || '', down: true,
    label: t('tab.sistema.chatprefs.default_model_label'), t, escHtml,
    options: modelChoices(registry).map(m => {
      const label = m.label === null ? t('tab.sistema.chatprefs.default_model_auto') : m.label;
      return { key: m.id, location: m.location || null, available: m.available,
        label: m.available ? label : t('tab.sistema.chatprefs.unavailable_model', { label }) };
    }),
  });
  const spaceOpts = projectsSpaceChoices(spaceRows).map(c => option(c.id,
    c.id === '' ? t('tab.sistema.chatprefs.projects_space_auto')
      : c.id === 'personal' ? t('tab.sistema.chatprefs.projects_space_personal') : c.label,
    prefs.projectsSpace === c.id)).join('');
  const fbChoices = feedbackProjectChoices(spaceProjects);
  const fbOpts = fbChoices.length > 1 || prefs.feedbackProject
    ? fbChoices.map(c => option(c.id, c.id === '' ? t('tab.sistema.chatprefs.feedback_project_none') : c.label,
      prefs.feedbackProject === c.id)).join('') : '';
  const checks = check('show_thinking', t('tab.sistema.chatprefs.thinking_label'), prefs.showThinking)
    + check('ironic_tone', t('tab.sistema.chatprefs.ironic_label'), prefs.ironicTone)
    + check('reasoning_default', t('tab.sistema.chatprefs.reasoning_default_label'), prefs.reasoningDefault)
    + check('board', t('tab.sistema.chatprefs.board_label'), prefs.board)
    + `<div class="settings-note">${escHtml(t('tab.sistema.chatprefs.board_note'))}</div>`;
  const select = (id, field, label, opts) => `
    <div class="settings-row settings-row--center">
      <label class="settings-key settings-key--auto" for="${escHtml(id)}">${escHtml(label)}</label>
      <select id="${escHtml(id)}" data-pref="${escHtml(field)}" class="search-input set-select">` + opts + `</select>
    </div>`;
  const styleRow = ST.styleAvailable(styleData)
    ? `<div class="settings-row settings-row--center"><label class="settings-key settings-key--auto" for="chat-style">${escHtml(t('tab.sistema.chatprefs.style_label'))}</label>`
      + `<select id="chat-style" data-style class="search-input set-select">`
      + ST.STYLES.map(v => option(v, t(`tab.sistema.chatprefs.style_${v}`), ST.currentStyle(styleData) === v)).join('')
      + `</select></div><div class="settings-note">${escHtml(t('tab.sistema.chatprefs.style_note'))}</div>` : '';
  const inner = `<div class="settings-note">${escHtml(t('tab.sistema.chatprefs.intro'))}</div>` + checks + styleRow
    + select('chat-level', 'reasoning_level', t('tab.sistema.chatprefs.reasoning_level_label'), levelOpts)
    + select('chat-content-language', 'content_language', t('tab.sistema.chatprefs.content_language_label'),
      CONTENT_LANGUAGES.map(v => option(v, t(`tab.sistema.chatprefs.content_language_${v}`), prefs.contentLanguage === v)).join(''))
    + `<div class="settings-note">${escHtml(t('tab.sistema.chatprefs.content_language_note'))}</div>`
    + select('chat-animations', 'animations', t('tab.sistema.chatprefs.animations_label'),
      ['playful', 'calm', 'off'].map(v => option(v, t(`tab.sistema.chatprefs.animations_${v}`), prefs.animations === v)).join(''))
    + select('chat-call-greeting', 'call_greeting', t('tab.sistema.chatprefs.greeting_label'),
      CALL_GREETINGS.map(v => option(v, t(`tab.sistema.chatprefs.greeting_${v}`), prefs.callGreeting === v)).join(''))
    + `<div class="settings-row settings-row--center"><label class="settings-key settings-key--auto" for="chat-call-greeting-phrase">${escHtml(t('tab.sistema.chatprefs.greeting_phrase_label'))}</label>`
      + `<input id="chat-call-greeting-phrase" data-pref="call_greeting_phrase" class="search-input" type="text" maxlength="80" value="${escHtml(prefs.callGreetingPhrase)}" placeholder="${escHtml(t('tab.sistema.chatprefs.greeting_phrase_placeholder'))}"></div>`
    + `<div class="settings-note">${escHtml(t('tab.sistema.chatprefs.greeting_note'))}</div>`
    + '<div class="settings-row settings-row--center"><span class="settings-key settings-key--auto">'
      + escHtml(t('tab.sistema.chatprefs.default_model_label')) + '</span>' + modelMenu + '</div>'
    + pinsBlock(registry, prefs, t)
    + samplingMenus(sampling, prefs, select, option, t)
    + (spaceOpts ? select('chat-projects-space', 'projects_space', t('tab.sistema.chatprefs.projects_space_label'), spaceOpts) : '')
    + (fbOpts ? select('chat-feedback-project', 'feedback_project', t('tab.sistema.chatprefs.feedback_project_label'), fbOpts)
      + `<div class="settings-note">${escHtml(t('tab.sistema.chatprefs.feedback_project_note'))}</div>` : '')
    + `<div class="settings-note">${escHtml(t('tab.sistema.chatprefs.note'))}</div>`;
  body.innerHTML = '<div data-assistant-name></div>' + sect(t('tab.sistema.chatprefs.title'), inner) + '<div data-self-review></div><div data-history-settings></div>';
  // the person's own name for their assistant (hidden when the server does not know it yet)
  import('../assistant-name-ui.js').then(m => m.mountAssistantName(body.querySelector('[data-assistant-name]'), { mode: 'settings' })).catch(() => {});
  // SPEC §168: the weekly review, next to the «Non va» project it writes to
  renderSelfReview(body.querySelector('[data-self-review]'), sect);
  // the history's retention, export and import (the same routes the apps use)
  import('./history-settings.js').then(m => m.mountHistorySettings(body.querySelector('[data-history-settings]'))).catch(() => {});

  body.querySelectorAll('[data-pin-act]').forEach(el => el.addEventListener('click', async () => {
    const ids = modelChoices(registry).filter(m => m.location === 'api').map(m => m.id);
    const id = el.dataset.id;
    const a = el.dataset.pinAct;
    const next = a === 'up' ? movePin(ids, prefs.pinnedModels, id, -1) : a === 'down' ? movePin(ids, prefs.pinnedModels, id, 1)
      : togglePin(ids, prefs.pinnedModels, id);
    try {
      await assist('/v1/app/chat/prefs', { method: 'PUT', body: prefsPatch('pinned_models', next) });
    } catch (e) {
      toast(errMessage(e));
    }
    renderChatPrefs(body);
  }));

  body.querySelector('[data-style]')?.addEventListener('change', async ev => {
    try {
      await assist(`/v1/skills/${ST.STYLE_SKILL}/state`, { method: 'PUT', body: ST.styleBody(ev.target.value) });
      toast(t('tab.sistema.chatprefs.saved'));
    } catch (e) {
      toast(errMessage(e));
    }
    renderChatPrefs(body);
  });

  body.querySelectorAll('[data-pref]').forEach(el => el.addEventListener('change', async () => {
    const field = el.dataset.pref;
    const value = el.type === 'checkbox' ? el.checked : el.value;
    try {
      await assist('/v1/app/chat/prefs', { method: 'PUT', body: prefsPatch(field, value) });
      toast(t('tab.sistema.chatprefs.saved'));
    } catch (e) {
      toast(errMessage(e));
    }
    renderChatPrefs(body);          // the server's view, also after a failure
  }));
}
