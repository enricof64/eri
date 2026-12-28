// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Files page, "Admin" section (shown only where `GET /v1/files/stats` answers: it is the administrator's): the server's counters,
 * the anomalies of the open space (things the index did not do itself) with "accept", and the settings of public links.
 * The server decides everything; every interpolation goes through escHtml; labels through t().
 */
import { t } from '../i18n.js';
import { escHtml, toast } from '../ui.js';
import * as A from './admin-model.js';

async function call(url, opts = {}) {
  try {
    const r = await fetch(url, { ...opts, headers: { ...(opts.body ? { 'Content-Type': 'application/json' } : {}) } });
    const body = r.status === 204 ? null : await r.json().catch(() => null);
    return { ok: r.ok, status: r.status, body };
  } catch { return { ok: false, status: 0, body: null }; }
}

/** Whether the person is the administrator of the Files server (the stats route is 403 for anybody else). */
export async function probe() { const r = await call(A.STATS_URL); return r.ok; }

/** `space` is the open space (`{ name, writable }`). Returns `{ destroy, reload }`. */
export function mountAdmin(host, space) {
  const S = { dead: false, seq: 0, anomalies: [], view: null };
  host.innerHTML = `<div class="ef-sh">
    <p class="ef-err" id="ef-ad-err" role="alert" hidden></p>
    <section class="ef-sh-block" aria-labelledby="ef-ad-h-st"><h2 id="ef-ad-h-st">${escHtml(t('tab.files.ad_stats'))}</h2><div id="ef-ad-st" aria-live="polite"></div></section>
    <section class="ef-sh-block" aria-labelledby="ef-ad-h-an"><h2 id="ef-ad-h-an">${escHtml(t('tab.files.ad_anomalies', { space: space?.name || '' }))}</h2>
      <p class="ef-note">${escHtml(t('tab.files.ad_anomalies_note'))}</p><div id="ef-ad-an" aria-live="polite"></div></section>
    <section class="ef-sh-block" aria-labelledby="ef-ad-h-ls"><h2 id="ef-ad-h-ls">${escHtml(t('tab.files.ad_links'))}</h2>
      <p class="ef-note">${escHtml(t('tab.files.ad_links_note'))}</p><div id="ef-ad-ls" aria-live="polite"></div></section></div>`;
  const $ = id => host.querySelector(`#${id}`);
  const say = key => { const e = $('ef-ad-err'); e.hidden = !key; e.textContent = key ? t(key) : ''; };
  const note = key => `<div class="ef-empty">${escHtml(t(key))}</div>`;

  function drawStats(r) {
    if (!r.ok) { $('ef-ad-st').innerHTML = note(A.errorKey(r.status)); return; }
    const s = A.readStats(r.body);
    const cellsHtml = s.counters.map(c => `<div class="ef-stat"><dt>${escHtml(t(`tab.files.ad_stat_${c.key}`, null, c.key))}</dt><dd>${escHtml(String(c.value))}</dd></div>`).join('');
    const jobsHtml = s.jobs.map(j => `<li class="ef-meta">${escHtml(`${j.stage} · ${j.state} · ${j.count}`)}</li>`).join('');
    $('ef-ad-st').innerHTML = `<dl class="ef-stats">${cellsHtml}</dl>${s.jobs.length ? `<h3>${escHtml(t('tab.files.ad_jobs'))}</h3><ul class="ef-list">${jobsHtml}</ul>` : ''}`;
  }

  function drawAnomalies() {
    if (!S.anomalies.length) { $('ef-ad-an').innerHTML = note('tab.files.ad_anomalies_none'); return; }
    const canAccept = space?.writable === true;
    const rowsHtml = S.anomalies.map(a => `<li class="ef-row"><div class="ef-row-main"><span class="ef-name">${escHtml(t(`tab.files.ad_kind_${a.kind}`, null, a.kind))}</span>
        <span class="ef-meta">${escHtml(A.stamp(a.ts))}</span></div>
      <div class="ef-path">${escHtml(a.path)}</div>${a.detail ? `<div class="ef-meta">${escHtml(a.detail)}</div>` : ''}
      ${canAccept ? `<div class="ef-acts"><button type="button" data-accept="${escHtml(String(a.id))}">${escHtml(t('tab.files.ad_accept'))}</button></div>` : ''}</li>`).join('');
    $('ef-ad-an').innerHTML = `<ul class="ef-list">${rowsHtml}</ul>`;
  }

  function drawSettings(r) {
    if (r.status === 404) { S.view = null; $('ef-ad-ls').innerHTML = note('tab.files.ad_links_off'); return; }
    if (!r.ok) { S.view = null; $('ef-ad-ls').innerHTML = note(A.errorKey(r.status)); return; }
    const view = S.view = A.readSettings(r.body);
    const rowsHtml = A.FIELDS.map(f => {
      const now = view.effective[f.key], env = view.environment[f.key];
      const label = t(`tab.files.ad_set_${f.key}`);
      const hint = t('tab.files.ad_default', { value: String(env) });
      const resetHtml = A.hasStored(view, f.key) ? `<button type="button" data-reset="${escHtml(f.key)}">${escHtml(t('tab.files.ad_use_default'))}</button>` : '';
      let inputHtml;
      if (f.kind === 'int') {
        const [lo, hi] = A.rangeOf(f.key, view.ceilings);
        inputHtml = `<input type="number" inputmode="numeric" id="ef-ad-f-${escHtml(f.key)}" data-field="${escHtml(f.key)}" min="${escHtml(String(lo))}" max="${escHtml(String(hi))}" step="1" value="${escHtml(String(now ?? ''))}">`;
      } else if (f.kind === 'scan') {
        inputHtml = `<input type="checkbox" id="ef-ad-f-scan" data-field="scan"${now === true ? ' checked' : ''}${env === true ? ' disabled' : ''}>`;
      } else {
        const optsHtml = f.choices.map(c => `<option value="${escHtml(c)}"${c === now ? ' selected' : ''}>${escHtml(t(`tab.files.ad_choice_${c}`))}</option>`).join('');
        inputHtml = `<select id="ef-ad-f-${escHtml(f.key)}" data-field="${escHtml(f.key)}">${optsHtml}</select>`;
      }
      return `<div class="ef-fld"><label for="ef-ad-f-${escHtml(f.key)}">${escHtml(label)}</label>${inputHtml}<span class="ef-meta">${escHtml(hint)}</span>${resetHtml}</div>`;
    }).join('');
    $('ef-ad-ls').innerHTML = `<form id="ef-ad-form" class="ef-pp-form">${rowsHtml}<p class="ef-note">${escHtml(t('tab.files.ad_scan_note'))}</p>
      <p class="ef-err" id="ef-ad-ferr" role="alert" hidden></p>
      <div class="ef-acts"><button type="submit">${escHtml(t('tab.files.ad_save'))}</button><button type="button" data-reset-all>${escHtml(t('tab.files.ad_reset_all'))}</button></div></form>`;
  }

  async function load() {
    const my = ++S.seq;
    for (const id of ['ef-ad-st', 'ef-ad-an', 'ef-ad-ls']) $(id).innerHTML = note('tab.files.loading');
    const [st, an, ls] = await Promise.all([call(A.STATS_URL), space?.name ? call(A.anomaliesUrl(space.name)) : { ok: true, body: null }, call(A.LINK_SETTINGS_URL)]);
    if (S.dead || my !== S.seq) return;
    drawStats(st);
    if (an.ok) { S.anomalies = A.readAnomalies(an.body); drawAnomalies(); } else $('ef-ad-an').innerHTML = note(A.errorKey(an.status));
    drawSettings(ls);
  }

  async function save(patch) {
    const r = await call(A.LINK_SETTINGS_URL, { method: 'PATCH', body: JSON.stringify(patch) });
    if (!r.ok) { say(A.errorKey(r.status)); return; }
    say(null); toast(t('tab.files.ad_saved')); load();
  }

  host.addEventListener('submit', e => {
    if (!e.target.closest?.('#ef-ad-form') || !S.view) return;
    e.preventDefault();
    const form = {};
    for (const el of host.querySelectorAll?.('#ef-ad-form [data-field]') || []) form[el.dataset.field] = el.type === 'checkbox' ? el.checked : el.value;
    const patch = A.buildPatch(form, S.view);
    if (!Object.keys(patch).length) { toast(t('tab.files.ad_nothing')); return; }
    const bad = A.problem(patch, S.view);
    const box = $('ef-ad-ferr');
    if (bad) { box.hidden = false; box.textContent = t(`tab.files.ad_bad_${bad.code}`, { field: t(`tab.files.ad_set_${bad.field}`) }); return; }
    box.hidden = true;
    save(patch);
  });
  host.addEventListener('click', async e => {
    const acc = e.target.closest('button[data-accept]');
    if (acc) {
      acc.disabled = true;
      const r = await call(A.acceptUrl(space.name, acc.dataset.accept), { method: 'POST' });
      if (!r.ok) { acc.disabled = false; say(A.errorKey(r.status)); return; }
      say(null); toast(t('tab.files.ad_accepted')); load(); return;
    }
    const rs = e.target.closest('button[data-reset]');
    if (rs) { save({ [rs.dataset.reset]: null }); return; }
    if (e.target.closest('button[data-reset-all]')) {
      const r = await call(A.LINK_SETTINGS_URL, { method: 'DELETE' });
      if (!r.ok) { say(A.errorKey(r.status)); return; }
      say(null); toast(t('tab.files.ad_saved')); load();
    }
  });
  load();
  return { destroy() { S.dead = true; }, reload: load };
}
