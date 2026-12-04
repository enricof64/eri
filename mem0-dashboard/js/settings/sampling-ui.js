// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The «Sampling» section of a model (SPEC §842), the same for a local model and an API model: the vendor's recommended
 * temperature next to ours (thinking / not thinking), the range, «adjustable», Save and «Reset to vendor».
 * `save(id, body)` / `reset(id, how)` talk to the server; this module only draws and reads the inputs.
 */
import { t } from '../i18n.js';
import { escHtml } from '../ui.js';
import { normalizeSampling, samplingBody, vendorLine } from './sampling-model.js';

const k = key => t(`tab.sistema.models.sampling.${key}`);

/** The section of one model; '' when the server sent no record. `withRange`: local models edit min/max. */
export function samplingHtml(id, raw, { withRange = true } = {}) {
  const r = normalizeSampling(raw);
  if (!r) return '';
  const num = (name, v) => `<input type="text" inputmode="decimal" size="4" data-samp="${escHtml(name)}" value="${escHtml(String(v))}" aria-label="${escHtml(k('f_' + name))}">`;
  const vendor = vendorLine(r);
  const vendorHtml = escHtml(vendor || k('no_vendor'));
  const thinkingHtml = num('default_thinking', r.defaultThinking);
  const nothinkHtml = num('default_nothink', r.defaultNothink);
  const minHtml = num('min', r.min);
  const maxHtml = num('max', r.max);
  const rangeHtml = withRange
    ? `<span>${escHtml(k('f_min'))}</span>${minHtml}<span>${escHtml(k('f_max'))}</span>${maxHtml}`
    : `<span>${escHtml(k('f_range'))}</span><span class="mono">${escHtml(`${r.min} - ${r.max}`)}</span>`;
  const resetVendorHtml = vendor ? `<button class="btn" type="button" data-samp-reset="vendor">${escHtml(k('reset_vendor'))}</button>` : '';
  const resetDefaultHtml = r.stored ? `<button class="btn" type="button" data-samp-reset="default">${escHtml(k('reset_default'))}</button>` : '';
  return `<div class="paid-sampling" data-sampling-model="${escHtml(id)}">
    <strong>${escHtml(k('title'))}</strong>
    <div class="settings-note">${escHtml(k('hint'))}</div>
    <div class="paid-sampling-grid">
      <span>${escHtml(k('f_vendor'))}</span><span class="mono">${vendorHtml}</span>
      <span>${escHtml(k('f_default_thinking'))}</span>${thinkingHtml}
      <span>${escHtml(k('f_default_nothink'))}</span>${nothinkHtml}
      ${rangeHtml}
    </div>
    <label class="settings-note"><input type="checkbox" data-samp-adjustable${r.adjustable ? ' checked' : ''}> ${escHtml(k('adjustable'))}</label>
    <div class="paid-sampling-actions">
      <button class="sb-btn" type="button" data-samp-save>${escHtml(t('common.save'))}</button>${resetVendorHtml}${resetDefaultHtml}
    </div></div>`;
}

/** Wires every section under `host`. `send(id, {sampling}|{reset})` PATCHes the model; throws → shown by the caller's toast. */
export function mountSampling(host, send, { withRange = true, onError, onDone } = {}) {
  host.querySelectorAll('[data-sampling-model]').forEach(box => {
    const id = box.dataset.samplingModel;
    const run = async body => {
      try { await send(id, body); if (onDone) await onDone(); } catch (e) { if (onError) onError(e); }
    };
    box.querySelector('[data-samp-save]')?.addEventListener('click', () => {
      const values = { adjustable: box.querySelector('[data-samp-adjustable]').checked };
      box.querySelectorAll('[data-samp]').forEach(i => { values[i.dataset.samp] = i.value; });
      let body;
      try { body = samplingBody(values, { withRange }); } catch (e) { if (onError) onError(new Error(k('bad_number'))); return; }
      run({ sampling: body });
    });
    box.querySelectorAll('[data-samp-reset]').forEach(b => b.addEventListener('click', () => run({ reset: b.dataset.sampReset })));
  });
}
