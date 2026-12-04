// SPDX-License-Identifier: AGPL-3.0-only
/** Settings → Models → «Background jobs»: pure helpers (no DOM), unit-tested in tests/job-models-model.test.mjs.
 *  The thinking choices are the SERVER's (`reasoning_options_detail`, SPEC 839): no level name is written here. */
import { reasoningCaps, optionText } from '../chat/reasoning.js';

export const DEFAULT = 'default';
/** The id of the default of all jobs in `PUT /v1/models/jobs/{id}` (it is not a job). */
export const DEFAULT_ID = 'default';

function effective(e) {
  return {
    model: String((e && e.model) || ''),
    option: (e && e.option) || '',
    source: String((e && e.source) || 'default'),   // default (built-in) | inherited (the default of all jobs) | stored (own)
    blocked: !!(e && e.blocked),
  };
}

/** GET /v1/models/jobs → what the page draws; tolerant of a partial or missing document. */
export function normalize(raw) {
  const d = raw && typeof raw === 'object' ? raw : {};
  const jobs = (Array.isArray(d.jobs) ? d.jobs : []).filter(j => j && j.id).map(j => ({
    id: String(j.id),
    service: String(j.service || ''),
    private: j.data !== 'public',
    model: String(j.model || DEFAULT),
    reasoning: String(j.reasoning || ''),
    inherits: String(j.model || DEFAULT) === DEFAULT,
    effective: effective(j.effective),
  }));
  const models = (Array.isArray(d.models) ? d.models : []).filter(m => m && m.id).map(m => ({
    id: String(m.id), label: String(m.label || m.id), paid: !!m.paid, available: m.available !== false, row: m,
  }));
  const dd = d.default && typeof d.default === 'object' ? d.default : {};
  const defaultRow = {
    id: DEFAULT_ID, private: true,
    model: String(dd.model || DEFAULT), reasoning: String(dd.reasoning || ''),
    builtinModel: String(dd.builtin_model || ''),
    effective: effective(dd.effective),
  };
  return { jobs, models, defaultRow, cloudForPrivate: !!d.cloud_for_private };
}

/** The models a job may be given, in two groups. An API model is not offered for a job that reads personal text
 *  while the install allows only local models (the server refuses it too). */
export function groupModels(models, job, cloudForPrivate) {
  const local = models.filter(m => !m.paid);
  const api = job && job.private && !cloudForPrivate ? [] : models.filter(m => m.paid);
  return { local, api };
}

/** The thinking selector of a chosen model, from the server's own options:
 *  `{show, options: [{id, text?|key?, level?, isDefault}], defaultId}`. `id` '' = «the model's default». */
export function thinkingChoices(model) {
  const caps = model ? reasoningCaps(model.row) : null;
  if (!caps) return { show: false, options: [], defaultId: '' };
  const defaultId = caps.startOption || caps.start || '';
  const options = caps.options.map(id => ({ id, ...optionText(id, caps.details), isDefault: id === defaultId }));
  return { show: true, options, defaultId };
}

/** The value the select shows: the saved option when the model still offers it, else '' (its default). */
export function shownOption(job, choices) {
  return choices.options.some(o => o.id === job.reasoning) ? job.reasoning : '';
}

/** The PUT body of one job. «default» (or no model) forgets the choice; the thinking option only travels with a model. */
export function putBody(model, reasoning) {
  const m = !model || model === DEFAULT ? DEFAULT : String(model);
  return m === DEFAULT ? { model: DEFAULT } : { model: m, reasoning: String(reasoning || '') };
}

/** What a job runs on now, as words: `{model, option}` where `option` is `{text?|key?, level?}` of the server's wording
 *  (or null when the model has no thinking choice). Used for «default (current: model / level)». */
export function describeEffective(models, eff) {
  const m = models.find(x => x.id === eff.model);
  const c = m ? thinkingChoices(m) : { options: [] };
  const o = c.options.find(x => x.id === eff.option);
  return { model: m ? m.label : eff.model, option: o || null };
}

/** Has the row been edited since it was drawn? `model` / `reasoning` are the select values; a thinking choice only
 *  counts while a model is chosen (the default row-of-jobs has none). */
export function isDirty(job, model, reasoning, choices) {
  if ((model || DEFAULT) !== (job.model || DEFAULT)) return true;
  if ((model || DEFAULT) === DEFAULT) return false;
  const saved = choices && choices.show ? shownOption(job, choices) : String(job.reasoning || '');
  return String(reasoning || '') !== saved;
}
