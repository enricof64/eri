// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Impostazioni → I miei collegamenti → «Mappa: sfondo» (SPEC §825).
 *
 * Everyone: choose the basemap of the Map tab (none / own server / the provider the administrator approved),
 * with the privacy sentence of each. Administrators (dashboard login only): the external provider form: URL
 * template or style URL, API key, attribution (required), max zoom, the default for people who did not
 * choose, and a «Load a sample tile» test.
 *
 * The API key is typed once, sent once and never shown again: the server seals it and returns only
 * `has_key`. The tiles of an external provider are fetched by THIS server, not by the browser, so the key
 * never reaches the page.
 */
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import { assist } from '../chat/client.js';
import { KINDS, MODES, modeLabelKey, privacyKey, providerBody } from './map-basemap-model.js';

const errText = e => (e && (e.message || e.code)) || '';
const NO_SPACE = { space: false };      // the basemap is the person's own, never a work space's

function option(value, label, selected) {
  return `<option value="${escHtml(value)}"${selected ? ' selected' : ''}>${escHtml(label)}</option>`;
}

function personHtml(cfg) {
  const choices = (cfg.choices || []).filter(m => MODES.includes(m));
  const current = cfg.choice || cfg.mode;
  const priv = privacyKey(cfg.mode, cfg.provider);
  const optionsHtml = choices.map(m => option(m, t(modeLabelKey(m)), m === current)).join('');
  const defaultOptionHtml = option('', t('tab.mappa.basemap.mode_default'), !cfg.choice);
  const pickerHtml = choices.length
    ? `<label class="settings-note">${escHtml(t('tab.mappa.basemap.label'))}
         <select data-map="me" aria-label="${escHtml(t('tab.mappa.basemap.label'))}">
           ${defaultOptionHtml}${optionsHtml}
         </select></label>`
    : `<div class="settings-note">${escHtml(t('tab.mappa.basemap.choice_locked'))}</div>`;
  const fallbackHtml = cfg.fallback ? `<div class="settings-note">${escHtml(t(`tab.mappa.basemap.fallback_${cfg.fallback}`))}</div>` : '';
  return `${pickerHtml}
    <div class="settings-note" data-map-privacy>${escHtml(t(priv.key, priv.params))}</div>${fallbackHtml}
    <div class="settings-note">${escHtml(t('tab.mappa.basemap.privacy_all'))}</div>`;
}

function adminHtml(cfg) {
  const p = (cfg.admin && cfg.admin.provider) || null;
  const kind = (p && p.kind) || 'raster_url';
  const kindsHtml = KINDS.map(k => option(k, t(`tab.mappa.basemap.kind_${k}`), k === kind)).join('');
  const modesHtml = MODES.map(m => option(m, t(modeLabelKey(m)), m === cfg.default_mode)).join('');
  const keyNote = p && p.has_key ? t('tab.mappa.basemap.key_saved') : t('tab.mappa.basemap.key_none');
  const clearKeyHtml = p && p.has_key
    ? `<label><input type="checkbox" name="clearKey"> ${escHtml(t('tab.mappa.basemap.key_remove'))}</label>` : '';
  const field = (name, label, value, attrsHtml = '') => `
        <label class="settings-note">${escHtml(label)}
          <input class="search-input" name="${escHtml(name)}" value="${escHtml(value)}" ${attrsHtml}></label>`;
  const removeHtml = p ? `<button class="btn btn-sm" data-map="remove">${escHtml(t('tab.mappa.basemap.remove'))}</button>
        <button class="btn btn-sm" data-map="test">${escHtml(t('tab.mappa.basemap.test'))}</button>` : '';
  return `
    <div class="settings-row" style="display:block" data-map-admin>
      <div class="settings-strong">${escHtml(t('tab.mappa.basemap.provider_title'))}</div>
      <p class="settings-note">${escHtml(t('tab.mappa.basemap.provider_intro'))}</p>
      <div class="set-form-row">
        <label class="settings-note">${escHtml(t('tab.mappa.basemap.kind'))}
          <select name="kind">${kindsHtml}</select></label>
        ${field('url', t('tab.mappa.basemap.url'), (p && p.url) || '', 'type="url" maxlength="1000" spellcheck="false" autocomplete="off"')}
        ${field('key', t('tab.mappa.basemap.key'), '', 'type="password" autocomplete="off" spellcheck="false" maxlength="400"')}
        ${field('key_param', t('tab.mappa.basemap.key_param'), (p && p.key_param) || 'key', 'maxlength="32"')}
        ${field('attribution', t('tab.mappa.basemap.attribution'), (p && p.attribution) || '', 'maxlength="200" required')}
        ${field('label', t('tab.mappa.basemap.provider_label'), (p && p.label) || '', 'maxlength="60"')}
        ${field('max_zoom', t('tab.mappa.basemap.max_zoom'), String((p && p.max_zoom) || 19), 'type="number" min="1" max="22"')}
      </div>
      <div class="settings-note">${escHtml(keyNote)}
        ${clearKeyHtml}</div>
      <div class="settings-note">${escHtml(t('tab.mappa.basemap.key_server_side'))}</div>
      <div class="set-form-row">
        <label class="settings-note">${escHtml(t('tab.mappa.basemap.default_mode'))}
          <select name="default_mode">${modesHtml}</select></label>
        <label class="settings-note"><input type="checkbox" name="allow_person_choice"${cfg.allow_person_choice ? ' checked' : ''}>
          ${escHtml(t('tab.mappa.basemap.allow_choice'))}</label>
      </div>
      <div class="set-form-row">
        <button class="btn btn-primary btn-sm" data-map="save">${escHtml(t('tab.mappa.basemap.save'))}</button>
        ${removeHtml}
      </div>
      <div class="settings-note" data-map-result role="status"></div>
      <div class="settings-note">${escHtml(t('tab.mappa.basemap.licence_note'))}</div>
    </div>`;
}

function readForm(box) {
  const v = n => (box.querySelector(`[name="${n}"]`) || {}).value || '';
  const on = n => !!(box.querySelector(`[name="${n}"]`) || {}).checked;
  return { kind: v('kind'), url: v('url'), key: v('key'), key_param: v('key_param'), attribution: v('attribution'),
    label: v('label'), max_zoom: v('max_zoom'), default_mode: v('default_mode'), allow_person_choice: on('allow_person_choice'),
    clearKey: on('clearKey') };
}

export async function renderMapBasemap(el) {
  if (!el) return;
  let cfg;
  try {
    cfg = await assist('/v1/map/basemap', NO_SPACE);
  } catch {
    el.innerHTML = '';              // an older server without the endpoint: nothing to configure
    return;
  }
  const adminBlockHtml = cfg.admin ? adminHtml(cfg) : '';
  const bodyHtml = personHtml(cfg) + adminBlockHtml;
  el.innerHTML = `
    <div class="settings-section">
      <div class="settings-title">${escHtml(t('tab.mappa.basemap.settings_title'))}</div>
      <p class="settings-note">${escHtml(t('tab.mappa.basemap.settings_intro'))}</p>
      ${bodyHtml}
    </div>`;

  el.onchange = async e => {
    const sel = e.target.closest('[data-map="me"]');
    if (!sel) return;
    try {
      await assist('/v1/map/basemap/me', { method: 'PUT', body: { mode: sel.value || null }, ...NO_SPACE });
      toast(t('tab.mappa.basemap.saved'));
    } catch (err) {
      toast(t('tab.mappa.basemap.error', { message: errText(err) }));
    }
    await renderMapBasemap(el);
  };

  el.onclick = async e => {
    const b = e.target.closest('[data-map]');
    if (!b || b.dataset.map === 'me') return;
    const box = el.querySelector('[data-map-admin]');
    const out = el.querySelector('[data-map-result]');
    b.disabled = true;
    try {
      if (b.dataset.map === 'save') {
        const hasKey = !!(cfg.admin && cfg.admin.provider && cfg.admin.provider.has_key);
        const r = providerBody(readForm(box), { hasKey });
        if (r.error) { out.textContent = t(r.error); return; }
        await assist('/v1/map/basemap/provider', { method: 'PUT', body: r.body, ...NO_SPACE });
        toast(t('tab.mappa.basemap.saved'));
        await renderMapBasemap(el);
      } else if (b.dataset.map === 'remove') {
        if (!confirm(t('tab.mappa.basemap.remove_confirm'))) return;
        await assist('/v1/map/basemap/provider', { method: 'DELETE', ...NO_SPACE });
        toast(t('tab.mappa.basemap.removed'));
        await renderMapBasemap(el);
      } else if (b.dataset.map === 'test') {
        out.textContent = t('tab.mappa.basemap.testing');
        const r = await assist('/v1/map/basemap/test', { method: 'POST', ...NO_SPACE });
        out.textContent = r.ok ? t('tab.mappa.basemap.test_ok', { bytes: r.bytes }) : t('tab.mappa.basemap.test_failed', { error: r.error || r.status });
      }
    } catch (err) {
      const msg = t('tab.mappa.basemap.error', { message: errText(err) });
      if (out) out.textContent = msg; else toast(msg);
    } finally {
      b.disabled = false;
    }
  };
}
