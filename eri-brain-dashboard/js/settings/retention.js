// SPDX-License-Identifier: MPL-2.0
/** Impostazioni → Conservazione dei dati grezzi (SPEC §822): one row per class of raw data. */
import { api, errMessage } from '../api.js';
import { assist } from '../chat/client.js';
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import { mountSaveBar } from '../savebar.js';
import { getMe, sect } from './core.js';
import { renderInstanceFields } from './instance-fields.js';
import { normalizeRetention, parseDays, withCallsPreview, MAX_DAYS } from './retention-model.js';

function previewLine(c) {
  const p = c.preview;
  if (!p) return '';
  return `<div class="settings-note" data-retention-preview="${escHtml(c.id)}">` + escHtml([
    t('tab.sistema.retention.would_delete', { n: p.eligible }),
    p.undistilled ? t('tab.sistema.retention.waiting', { n: p.undistilled }) : '',
    p.kept ? t('tab.sistema.retention.kept', { n: p.kept }) : '',
  ].filter(Boolean).join(' ')) + '</div>';
}

function classRow(c) {
  return `<div class="settings-row settings-row--center">`
    + `<label class="settings-key settings-key--auto" for="ret-${escHtml(c.id)}">`
    + escHtml(t('tab.sistema.retention.keep_for', { what: t(`tab.sistema.retention.what.${c.id}`) })) + '</label>'
    + `<input id="ret-${escHtml(c.id)}" class="search-input" style="max-width:90px" type="number" min="0" max="${escHtml(MAX_DAYS)}" step="1"`
    + ` value="${escHtml(c.days)}" data-retention="${escHtml(c.id)}" aria-describedby="ret-${escHtml(c.id)}-hint">`
    + `<span class="settings-note">${escHtml(t('tab.sistema.retention.days'))}</span></div>`
    + `<div class="settings-note" id="ret-${escHtml(c.id)}-hint">${escHtml(t(`tab.sistema.retention.class_hint.${c.id}`))}</div>`
    + previewLine(c);
}

export async function renderRetention(body) {
  let model;
  try {
    model = normalizeRetention(await api('/v1/retention?preview=true'));
  } catch (e) {
    body.innerHTML = `<div class="empty settings-err">${escHtml(t('tab.sistema.retention.error', { message: errMessage(e) }))}</div>`;
    return;
  }
  try { model = withCallsPreview(model, await assist('/v1/calls/retention/preview')); } catch { /* the calls count stays unknown */ }

  const note = key => `<div class="settings-note">${escHtml(t(key))}</div>`;
  const modeNote = model.mode === 'off' ? note('tab.sistema.retention.mode_off')
    : model.mode === 'dry_run' ? note('tab.sistema.retention.mode_dry_run') : '';
  body.innerHTML = sect(t('tab.sistema.retention.title'),
    note('tab.sistema.retention.intro') + model.classes.map(classRow).join('')
    + note('tab.sistema.retention.zero') + modeNote + note('tab.sistema.retention.who') + note('tab.sistema.retention.backups')
    + `<div class="settings-row"><button class="btn btn-sm" data-retention-refresh>${escHtml(t('tab.sistema.retention.preview_btn'))}</button></div>`);

  // Administrators: the GLOBAL operational windows (not per person), through the shared instance editor.
  if ((await getMe()).is_admin) {
    const box = document.createElement('div');
    box.dataset.retentionWindows = '';
    body.appendChild(box);
    await renderInstanceFields(box, {
      page: 'retention',
      before: '<div class="settings-note">' + escHtml(t('tab.sistema.retention.windows_note')) + '</div>',
    });
  }

  body.querySelector('[data-retention-refresh]')?.addEventListener('click', () => renderRetention(body));
  // One «Save» bar for the whole page: it appears only while a number differs from the stored one.
  const fields = [...body.querySelectorAll('[data-retention]')];
  const read = () => Object.fromEntries(fields.map(el => [el.dataset.retention, el.value.trim()]));
  const bar = mountSaveBar(body, read(), {
    onCancel: saved => fields.forEach(el => { el.value = saved[el.dataset.retention]; }),
    onSave: async draft => {
      const changes = Object.entries(draft).filter(([id, v]) => v !== String(bar.state.saved[id]));
      // validate everything first: a bad field must not leave the others half-saved
      const parsed = changes.map(([id, v]) => [id, parseDays(v)]);
      if (parsed.some(([, days]) => days === null)) throw new Error(t('tab.sistema.retention.invalid', { max: MAX_DAYS }));
      for (const [id, days] of parsed) await api('/v1/retention', { method: 'PUT', body: { class: id, days } });
      toast(t('tab.sistema.retention.saved'));
      renderRetention(body);          // the server's view, with the new preview
    },
  });
  fields.forEach(el => el.addEventListener('input', () => bar.edit(read())));
}
