// SPDX-License-Identifier: MPL-2.0
/**
 * «Messages and mail in the timeline» (roadmap C2 ingest): the person's own switches for what the ingest may read, on the contacts
 * tab. Everything is off until the person turns it on, each source and the day summaries are separate choices, and what is kept is
 * said in plain words next to them. `PUT /v1/people-ingest/prefs` is the only write.
 *
 * `bodyOf`, `view` and `prefsHtml` are pure (tests/people-ingest-prefs.test.mjs); `mountIngestPrefs` is the thin controller.
 */
import { escHtml } from './views.js';

export const SOURCES = ['messaging', 'mail'];

/** What the service answered, with safe defaults for what it left out. */
export function view(p) {
  const w = (p && p.window) || {};
  return {
    enabled: !!(p && p.enabled), summaries: !!(p && p.summaries),
    sources: Object.fromEntries(SOURCES.map((s) => [s, !!(p && p.sources && p.sources[s])])),
    windowDays: Number.isInteger(p && p.window_days) ? p.window_days : 14,
    min: Number.isInteger(w.min) ? w.min : 1, max: Number.isInteger(w.max) ? w.max : 60,
  };
}

/** The write for the form, or null when the number of days is outside what the service accepts. */
export function bodyOf(form, p) {
  const v = view(p);
  const days = typeof form.window_days === 'string' && form.window_days.trim() !== '' ? Number(form.window_days) : form.window_days;
  if (!Number.isInteger(days) || days < v.min || days > v.max) return null;
  return { enabled: !!form.enabled, summaries: !!form.summaries, window_days: days, sources: Object.fromEntries(SOURCES.map((s) => [s, !!(form.sources || {})[s]])) };
}

const codeOf = (err) => String((err && (err.code || err.message)) || '');
/** The refusals worth saying in words. */
export function errorKey(err) {
  const c = codeOf(err);
  if (c === 'people_ingest.person_only') return 'tab.crm.ing_err_person';
  if (c === 'people_ingest.space_not_allowed') return 'tab.crm.ing_err_space';
  if (/^people_ingest\.(window|sources)$/.test(c)) return 'tab.crm.ing_err_values';
  return '';
}
/** Not on this server, or not for this session (a work space, a service token): the block is not drawn. */
export const absent = (err) => !!err && (err.status === 404 || (err.status === 403 && /^people_ingest\.(person_only|space_not_allowed)$/.test(codeOf(err))));

const chk = (name, on, label) => {
  const checked = on;
  return `<label class="cr-merge-opt"><input type="checkbox" name="${escHtml(name)}"${checked ? ' checked' : ''}> <span>${escHtml(label)}</span></label>`;
};

/** `v`: {prefs (the service's answer), error, notice, busy}. */
export function prefsHtml(h, v) {
  const p = view(v.prefs);
  const srcHtml = SOURCES.map((s) => chk(`src-${s}`, p.sources[s], h.t(`tab.crm.ing_src_${s}`))).join('');
  const saveHtml = '<button type="button" class="cr-btn cr-btn--pri" data-ing="save" data-submit' + (v.busy ? ' disabled' : '') + '>' + escHtml(h.t('tab.crm.pim_save')) + '</button>';
  const noticeHtml = v.notice ? `<p class="cr-hint" role="status">${escHtml(v.notice)}</p>` : '';
  const errHtml = v.error ? `<p class="cr-none" role="alert">${escHtml(v.error)}</p>` : '';
  const enabledHtml = chk('enabled', p.enabled, h.t('tab.crm.ing_enabled'));
  const sumHtml = chk('summaries', p.summaries, h.t('tab.crm.ing_summaries'));
  return `<details class="cr-block cr-pim cr-ing" id="cr-ing"><summary>${escHtml(h.t('tab.crm.ing_title'))}</summary>
    <p class="cr-hint">${escHtml(h.t('tab.crm.ing_hint'))}</p>
    <form class="cr-pim-form" data-ing-form aria-label="${escHtml(h.t('tab.crm.ing_title'))}">
      ${enabledHtml}
      <fieldset class="cr-merge-grp"><legend>${escHtml(h.t('tab.crm.ing_sources'))}</legend>${srcHtml}</fieldset>
      <label>${escHtml(h.t('tab.crm.ing_window'))}<input type="number" name="window_days" min="${escHtml(p.min)}" max="${escHtml(p.max)}" value="${escHtml(p.windowDays)}" required></label>
      ${sumHtml}
      <p class="cr-hint">${escHtml(h.t('tab.crm.ing_summaries_hint'))}</p>
      <div class="cr-pim-formacts">${saveHtml}</div></form>${noticeHtml}${errHtml}</details>`;
}

function formOf(host) {
  const f = host.querySelector('[data-ing-form]');
  const val = (n) => { const el = f && f.querySelector(`[name="${n}"]`); return el; };
  const on = (n) => !!(val(n) && val(n).checked);
  return { enabled: on('enabled'), summaries: on('summaries'), window_days: val('window_days') ? val('window_days').value : '', sources: Object.fromEntries(SOURCES.map((s) => [s, on(`src-${s}`)])) };
}

/**
 * @param host  the element that holds it (hidden while the feature is absent)
 * @param o     {source, h}
 */
export function mountIngestPrefs(host, o) {
  const { source: src, h } = o;
  const st = { prefs: null, error: '', notice: '', busy: false, open: false };
  const draw = () => {
    host.hidden = !st.prefs;
    host.innerHTML = st.prefs ? prefsHtml(h, st) : '';
    const d = host.querySelector('details');
    if (d && st.open) d.open = true;
  };
  async function load() {
    try { st.prefs = await src.ingestPrefs(); st.error = ''; } catch (e) { st.prefs = null; if (!absent(e)) { st.prefs = {}; st.error = errText(e); } }
    draw();
  }
  const errText = (e) => { const k = errorKey(e); return k ? h.t(k) : h.err(e); };
  const onClick = async (e) => {
    const b = e.target.closest('[data-ing="save"]');
    if (!b || !host.contains(b)) return;
    e.preventDefault();
    st.open = true;
    const body = bodyOf(formOf(host), st.prefs);
    if (!body) { st.error = h.t('tab.crm.ing_err_values'); st.notice = ''; draw(); return; }
    st.busy = true; st.error = ''; st.notice = ''; draw();
    try { st.prefs = await src.putIngestPrefs(body); st.notice = h.t('tab.crm.ing_saved'); } catch (err) { st.error = errText(err); }
    st.busy = false; draw();
  };
  const onSubmit = (e) => { if (e.target.closest('[data-ing-form]')) { e.preventDefault(); const sub = host.querySelector('[data-submit]'); if (sub) sub.click(); } };
  host.hidden = true;
  host.addEventListener('click', onClick);
  host.addEventListener('submit', onSubmit);
  load();
  return { reload: load, destroy() { host.removeEventListener('click', onClick); host.removeEventListener('submit', onSubmit); } };
}
