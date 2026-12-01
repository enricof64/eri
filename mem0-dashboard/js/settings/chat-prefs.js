// SPDX-License-Identifier: AGPL-3.0-only
/** Impostazioni → Chat: the person's chat preferences (the same ones ERI Chat shows). */
import { assist } from '../chat/client.js';
import { api, errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { menuHtml } from '../chat/model-menu.js';
import { t } from '../i18n.js';
import { hasWorkSpaces } from '../space-state.js';
import { levelChoices, modelChoices, normalizePrefs, prefsPatch, projectsSpaceChoices, samplingChoices } from '../tabs/chat-prefs-model.js';
import { feedbackProjectChoices } from '../chat/feedback.js';
import { renderSelfReview } from '../tabs/self-review.js';
import { projects as workProjects } from '../work/api.js';
import { sect } from './core.js';

// SPEC §199: «Stile del modello locale», one menu for the chat and one for ERI Code.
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
  // without the registry the two menus offer only the defaults
  let registry = null;
  try { registry = await assist('/v1/models/registry?use=chat'); } catch { /* menus: defaults only */ }
  // SPEC §199: the local model's sampling styles (chat / code); without them the menus are not shown
  let sampling = { profiles: [], defaults: {} };
  try { sampling = samplingChoices(await assist('/v1/app/chat/sampling')); } catch { /* no menus */ }
  // SPEC §126: where «Nuovo progetto» creates a project (only with a work space to choose)
  let spaceRows = [];
  // mem0-api: brain-assist has no /v1/spaces (the call always 404ed)
  try { spaceRows = (await api('/v1/spaces', { space: false })).spaces || []; } catch { /* no menu */ }
  // SPEC §152: the work projects a «Non va» report can become a ticket in
  const spaceProjects = await Promise.all(spaceRows
    .filter(sp => sp && sp.kind === 'work' && (sp.status || 'active') === 'active')
    .map(async sp => ({ space: sp, projects: await workProjects(sp.id).catch(() => []) })));

  const check = (field, label, on) => `
    <div class="settings-row settings-row--center"><label class="set-inline-label">
      <input type="checkbox" data-pref="${escHtml(field)}"${on ? ' checked' : ''}> ${escHtml(label)}
    </label></div>`;
  const option = (value, label, selected, disabled = false) =>
    `<option value="${escHtml(value)}"${selected ? ' selected' : ''}${disabled ? ' disabled' : ''}>${escHtml(label)}</option>`;
  const levelOpts = option('', t('tab.sistema.chatprefs.reasoning_level_default'), !prefs.reasoningLevel)
    + levelChoices(registry, prefs.defaultModel).map(l => option(l, l, prefs.reasoningLevel === l)).join('');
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
    // SPEC §131: «Modalità Lavoro» at start, for a device with no choice of its
    // own yet — only for a person with a work space
    + (hasWorkSpaces() ? check('work_mode', t('tab.sistema.chatprefs.work_mode_label'), prefs.workMode)
      + `<div class="settings-note">${escHtml(t('tab.sistema.chatprefs.work_mode_note'))}</div>` : '');
  const select = (id, field, label, opts) => `
    <div class="settings-row settings-row--center">
      <label class="settings-key settings-key--auto" for="${escHtml(id)}">${escHtml(label)}</label>
      <select id="${escHtml(id)}" data-pref="${escHtml(field)}" class="search-input set-select">` + opts + `</select>
    </div>`;
  const inner = `<div class="settings-note">${escHtml(t('tab.sistema.chatprefs.intro'))}</div>` + checks
    + select('chat-level', 'reasoning_level', t('tab.sistema.chatprefs.reasoning_level_label'), levelOpts)
    + select('chat-animations', 'animations', t('tab.sistema.chatprefs.animations_label'),
      ['playful', 'calm', 'off'].map(v => option(v, t(`tab.sistema.chatprefs.animations_${v}`), prefs.animations === v)).join(''))
    + '<div class="settings-row settings-row--center"><span class="settings-key settings-key--auto">'
      + escHtml(t('tab.sistema.chatprefs.default_model_label')) + '</span>' + modelMenu + '</div>'
    + samplingMenus(sampling, prefs, select, option, t)
    + (spaceOpts ? select('chat-projects-space', 'projects_space', t('tab.sistema.chatprefs.projects_space_label'), spaceOpts) : '')
    + (fbOpts ? select('chat-feedback-project', 'feedback_project', t('tab.sistema.chatprefs.feedback_project_label'), fbOpts)
      + `<div class="settings-note">${escHtml(t('tab.sistema.chatprefs.feedback_project_note'))}</div>` : '')
    + `<div class="settings-note">${escHtml(t('tab.sistema.chatprefs.note'))}</div>`;
  body.innerHTML = sect(t('tab.sistema.chatprefs.title'), inner) + '<div data-self-review></div>';
  // SPEC §168: the weekly review, next to the «Non va» project it writes to
  renderSelfReview(body.querySelector('[data-self-review]'), sect);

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
