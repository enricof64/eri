// SPDX-License-Identifier: AGPL-3.0-only
/** Settings → Models → «Background jobs»: the model and the thinking option of each background job (SPEC 840).
 *  Everything is decided on the server (brain-assist `/v1/models/jobs`); this page only edits. */
import { errMessage } from '../api.js';
import { assist } from '../chat/client.js';
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import * as JM from './job-models-model.js';

const tt = (k, p) => t(`tab.sistema.models.${k}`, p);
const optLabel = o => o.text || (o.level ? t(o.key, { level: o.level }) : t(o.key));

const effText = (doc, eff) => {
  const d = JM.describeEffective(doc.models, eff);
  return d.option ? `${d.model} / ${optLabel(d.option)}` : d.model;
};

function modelSelectHtml(job, doc, isDefault) {
  const g = JM.groupModels(doc.models, job, doc.cloudForPrivate);
  const opt = m => `<option value="${escHtml(m.id)}"${m.id === job.model ? ' selected' : ''}${m.available ? '' : ' disabled'}>${escHtml(m.label)}</option>`;
  const group = (label, rows) => {
    const optsHtml = rows.map(opt).join('');
    return rows.length ? `<optgroup label="${escHtml(label)}">${optsHtml}</optgroup>` : '';
  };
  // a saved model that is no longer offered stays visible as such (the job runs on the built-in default meanwhile)
  const goneHtml = job.model !== JM.DEFAULT && ![...g.local, ...g.api].some(m => m.id === job.model)
    ? `<option value="${escHtml(job.model)}" selected>${escHtml(job.model)}</option>` : '';
  const groupsHtml = group(tt('jobs_group_local'), g.local) + group(tt('jobs_group_api'), g.api);
  const first = isDefault
    ? tt('jobs_builtin', { model: job.builtinModel || '-' })
    : tt('jobs_use_default', { current: effText(doc, doc.defaultRow.effective) });
  return `<select data-job-model aria-label="${escHtml(tt('jobs_col_model'))}">
    <option value="default"${job.model === JM.DEFAULT ? ' selected' : ''}>${escHtml(first)}</option>
    ${goneHtml}${groupsHtml}</select>`;
}

function thinkingSelectHtml(job, doc, modelId) {
  const model = doc.models.find(m => m.id === modelId);
  const c = JM.thinkingChoices(model);
  if (!c.show) return `<span class="settings-dim" data-job-thinking>${escHtml(modelId === JM.DEFAULT ? tt('jobs_thinking_unchanged') : '-')}</span>`;
  const def = c.options.find(o => o.id === c.defaultId);
  const shown = JM.shownOption(job, c);
  const defaultText = def ? tt('jobs_thinking_default', { option: optLabel(def) }) : tt('jobs_thinking_model_default');
  const optionsHtml = c.options.map(o => `<option value="${escHtml(o.id)}"${o.id === shown ? ' selected' : ''}>${escHtml(optLabel(o))}</option>`).join('');
  return `<select data-job-thinking aria-label="${escHtml(tt('jobs_col_thinking'))}">
    <option value=""${shown === '' ? ' selected' : ''}>${escHtml(defaultText)}</option>${optionsHtml}</select>`;
}

function rowHtml(job, doc, isDefault) {
  const e = job.effective;
  const stateChip = e.blocked ? 'set-chip--warn' : e.source === 'stored' ? 'set-chip--ok' : 'set-chip--beta';
  const stateKey = e.blocked ? 'jobs_blocked' : e.source === 'stored' ? 'jobs_state_chosen' : e.source === 'inherited' ? 'jobs_state_inherited' : 'jobs_state_default';
  const stateText = tt(stateKey);
  const publicHtml = isDefault || job.private ? '' : `<span class="set-chip">${escHtml(tt('jobs_public'))}</span>`;
  const nameText = isDefault ? tt('jobs_default_name') : tt('job.' + job.id);
  const descText = isDefault ? tt('jobs_default_desc') : tt('job.' + job.id + '_desc');
  const currentHtml = job.inherits ? `<div class="settings-dim mono">${escHtml(tt('jobs_current', { current: effText(doc, e) }))}</div>` : '';
  const selectHtml = modelSelectHtml(job, doc, isDefault);
  const thinkingHtml = thinkingSelectHtml(job, doc, job.model);
  return `<tr data-job="${escHtml(job.id)}"${isDefault ? ' data-default-row' : ''}>
    <td><strong>${escHtml(nameText)}</strong> ${publicHtml}
      <div class="settings-dim">${escHtml(descText)}</div>${currentHtml}</td>
    <td>${selectHtml}</td>
    <td data-job-thinking-cell>${thinkingHtml}</td>
    <td><span class="set-chip ${escHtml(stateChip)}">${escHtml(stateText)}</span>
      <span class="set-chip set-chip--warn" data-job-dirty hidden>${escHtml(tt('jobs_unsaved'))}</span></td>
    <td><button class="sb-btn" type="button" data-job-save>${escHtml(t('common.save'))}</button></td></tr>`;
}

export async function renderJobModels(host) {
  if (!host) return;
  let doc;
  try {
    doc = JM.normalize(await assist('/v1/models/jobs'));
  } catch (e) {
    const forbidden = e && e.status === 403;
    host.innerHTML = `<div class="settings-note" role="alert">${escHtml(forbidden ? tt('jobs_forbidden') : tt('jobs_error', { message: errMessage(e) }))}</div>`
      + (forbidden ? '' : `<button class="sb-btn" type="button" data-job-retry>${escHtml(tt('jobs_retry'))}</button>`);
    const retry = host.querySelector('[data-job-retry]');
    if (retry) retry.addEventListener('click', () => renderJobModels(host));
    return;
  }
  const rowsHtml = rowHtml(doc.defaultRow, doc, true) + doc.jobs.map(j => rowHtml(j, doc, false)).join('');
  host.innerHTML = `<div class="settings-note">${escHtml(tt('jobs_note'))}</div>
    <div class="set-scroll"><table class="set-table" id="job-models-table">
      <caption class="visually-hidden">${escHtml(tt('jobs_caption'))}</caption>
      <tr><th scope="col">${escHtml(tt('jobs_col_job'))}</th><th scope="col">${escHtml(tt('jobs_col_model'))}</th><th scope="col">${escHtml(tt('jobs_col_thinking'))}</th>
          <th scope="col">${escHtml(tt('jobs_col_state'))}</th><th scope="col"><span class="visually-hidden">${escHtml(t('common.save'))}</span></th></tr>
      ${rowsHtml}</table></div>
    <div><button class="sb-btn" type="button" data-job-save-all disabled>${escHtml(tt('jobs_save_all'))}</button></div>
    <div class="settings-note">${escHtml(tt('jobs_thinking_note'))}</div>`;
  const jobOf = tr => tr.hasAttribute('data-default-row') ? doc.defaultRow : doc.jobs.find(j => j.id === tr.dataset.job);
  const rows = () => [...host.querySelectorAll('tr[data-job]')];
  const values = tr => ({
    model: tr.querySelector('[data-job-model]').value,
    reasoning: (tr.querySelector('select[data-job-thinking]') || { value: '' }).value,
  });
  const rowDirty = tr => {
    const { model, reasoning } = values(tr);
    const m = doc.models.find(x => x.id === model);
    return JM.isDirty(jobOf(tr), model, reasoning, m ? JM.thinkingChoices(m) : null);
  };
  const guard = e => { e.preventDefault(); e.returnValue = tt('jobs_leave_warning'); };
  const refresh = () => {
    let any = false;
    rows().forEach(tr => {
      const dirty = rowDirty(tr);
      any = any || dirty;
      tr.querySelector('[data-job-dirty]').hidden = !dirty;
    });
    const all = host.querySelector('[data-job-save-all]');
    if (all) all.disabled = !any;
    window.removeEventListener('beforeunload', guard);
    if (any) window.addEventListener('beforeunload', guard);
  };
  const save = async tr => {
    const job = jobOf(tr);
    const { model, reasoning } = values(tr);
    await assist(`/v1/models/jobs/${encodeURIComponent(job.id)}`, { method: 'PUT', body: JM.putBody(model, reasoning) });
    job.model = model || JM.DEFAULT;               // the row is no longer dirty; the chips are redrawn on the next load
    job.reasoning = model && model !== JM.DEFAULT ? reasoning : '';
  };
  host.querySelectorAll('select[data-job-model]').forEach(sel => sel.addEventListener('change', () => {
    const tr = sel.closest('tr');
    // the thinking select is redrawn from the NEW model's own options; a stale option is shown as the model's default
    tr.querySelector('[data-job-thinking-cell]').innerHTML = thinkingSelectHtml({ ...jobOf(tr), reasoning: '' }, doc, sel.value);
    tr.querySelector('select[data-job-thinking]')?.addEventListener('change', refresh);
    refresh();
  }));
  host.querySelectorAll('select[data-job-thinking]').forEach(sel => sel.addEventListener('change', refresh));
  const done = async () => { window.removeEventListener('beforeunload', guard); toast(tt('jobs_saved')); await renderJobModels(host); };
  host.querySelectorAll('[data-job-save]').forEach(btn => btn.addEventListener('click', async () => {
    btn.disabled = true;
    try {
      await save(btn.closest('tr'));
      // other rows with unsaved edits survive only if we do not redraw: redraw just when nothing else is pending
      const others = rows().some(tr => tr !== btn.closest('tr') && rowDirty(tr));
      if (others) { toast(tt('jobs_saved')); btn.disabled = false; refresh(); }
      else await done();
    } catch (e) {
      toast(errMessage(e));
      btn.disabled = false;
    }
  }));
  const allBtn = host.querySelector('[data-job-save-all]');
  if (allBtn) allBtn.addEventListener('click', async () => {
    allBtn.disabled = true;
    try {
      for (const tr of rows().filter(rowDirty)) await save(tr);
      await done();
    } catch (e) {
      toast(errMessage(e));
      refresh();
    }
  });
}
