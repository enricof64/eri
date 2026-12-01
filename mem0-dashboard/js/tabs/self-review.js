// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Impostazioni → Chat: «Revisione settimanale di ERI» (SPEC §168). Mode,
 * day and time, the latest review, «Prova adesso» (a dry run) and the eval
 * cases proposed from real failures, each added with one tap. Web-first:
 * the apps have no copy of this section. Pure logic in js/chat/self-review.js.
 */
import { assist } from '../chat/client.js';
import { errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { t, d } from '../i18n.js';
import { REVIEW_PATH, MODES, settingsPatch, evalCasePath, reviewView } from '../chat/self-review.js';

export async function renderSelfReview(el, sect) {
  let v;
  try {
    v = reviewView(await assist(REVIEW_PATH, { space: false }));
  } catch (e) {
    el.innerHTML = `<div class="empty settings-err">${escHtml(t('tab.sistema.selfreview.error', { message: errMessage(e) }))}</div>`;
    return;
  }
  const option = (value, label, sel) => `<option value="${escHtml(value)}"${sel ? ' selected' : ''}>${escHtml(label)}</option>`;
  const select = (id, field, label, opts) => `
    <div class="settings-row settings-row--center">
      <label class="settings-key settings-key--auto" for="${escHtml(id)}">${escHtml(label)}</label>
      <select id="${escHtml(id)}" data-sr="${escHtml(field)}" class="search-input set-select">` + opts + `</select>
    </div>`;
  const modes = MODES.map(m => option(m, t(`tab.sistema.selfreview.mode.${m}`), v.mode === m)).join('');
  const days = [0, 1, 2, 3, 4, 5, 6].map(i => option(String(i), t(`tab.sistema.selfreview.day.${i}`), v.day === i)).join('');
  const latest = v.latest
    ? `<div class="settings-note">${escHtml(t('tab.sistema.selfreview.latest', { when: d(new Date(v.latest.at * 1000)), mode: t(`tab.sistema.selfreview.mode.${v.latest.mode === 'on' ? 'on' : 'dry_run'}`) }))}
        ${escHtml(v.latest.digest || t('tab.sistema.selfreview.nothing'))}</div>`
      + (v.latest.problems.length ? '<ul class="settings-note">' + v.latest.problems.map(p => `<li>${escHtml(p.title)} · ${escHtml(t('tab.sistema.selfreview.count', { count: p.count }))}${p.ticket ? ' · ' + escHtml(p.ticket) : ''}</li>`).join('') + '</ul>' : '')
    : `<div class="settings-note">${escHtml(t('tab.sistema.selfreview.never'))}</div>`;
  const cases = v.evalCases.length
    ? `<div class="settings-title">${escHtml(t('tab.sistema.selfreview.cases_title'))}</div>` + v.evalCases.map(c => `
      <div class="settings-row settings-row--center">
        <span class="settings-val">«${escHtml(c.question)}» → ${escHtml(c.numbers.join(', '))}</span>
        <button type="button" class="btn btn--primary" data-case="${escHtml(c.id)}" data-decision="approve">${escHtml(t('tab.sistema.selfreview.approve'))}</button>
        <button type="button" class="btn" data-case="${escHtml(c.id)}" data-decision="reject">${escHtml(t('tab.sistema.selfreview.reject'))}</button>
      </div>`).join('') : '';
  el.innerHTML = sect(t('tab.sistema.selfreview.title'),
    `<div class="settings-note">${escHtml(t('tab.sistema.selfreview.intro'))}</div>`
    + select('sr-mode', 'mode', t('tab.sistema.selfreview.mode_label'), modes)
    + select('sr-day', 'day', t('tab.sistema.selfreview.day_label'), days)
    + `<div class="settings-row settings-row--center"><label class="settings-key settings-key--auto" for="sr-time">${escHtml(t('tab.sistema.selfreview.time_label'))}</label>
       <input id="sr-time" type="time" data-sr="time" class="search-input" value="${escHtml(v.time)}"></div>`
    + latest
    + `<div class="settings-row"><button type="button" class="btn" data-sr-run${v.running ? ' disabled' : ''}>${escHtml(t(v.running ? 'tab.sistema.selfreview.running' : 'tab.sistema.selfreview.run'))}</button></div>`
    + cases);

  const again = () => renderSelfReview(el, sect);
  el.querySelectorAll('[data-sr]').forEach(x => x.addEventListener('change', async () => {
    try {
      await assist(`${REVIEW_PATH}/settings`, { method: 'PUT', body: settingsPatch(x.dataset.sr, x.value), space: false });
      toast(t('tab.sistema.selfreview.saved'));
    } catch (e) { toast(errMessage(e)); }
    again();
  }));
  el.querySelector('[data-sr-run]')?.addEventListener('click', async () => {
    try {
      await assist(`${REVIEW_PATH}/run`, { method: 'POST', body: { dry_run: true }, space: false });
      toast(t('tab.sistema.selfreview.started'));
    } catch (e) { toast(errMessage(e)); }
    again();
  });
  el.querySelectorAll('[data-case]').forEach(b => b.addEventListener('click', async () => {
    try {
      await assist(evalCasePath(b.dataset.case), { method: 'POST', body: { decision: b.dataset.decision }, space: false });
      toast(t(b.dataset.decision === 'approve' ? 'tab.sistema.selfreview.approved' : 'tab.sistema.selfreview.rejected'));
    } catch (e) { toast(errMessage(e)); }
    again();
  }));
}
