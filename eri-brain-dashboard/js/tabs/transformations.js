// SPDX-License-Identifier: MPL-2.0
/**
 * Impostazioni → Trasformazioni: reusable named prompts the owner applies to a document. Create, edit, switch off, delete; apply to a
 * document by its id (the RAG tab shows it) and read the stored results. Owner only: anyone else gets a plain explanation.
 */
import { api, errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import * as M from './transformations-model.js';

const note = text => '<div class="settings-note">' + escHtml(text) + '</div>';

const opt = (value, label, on, extra = '') => '<option value="' + escHtml(value) + '"' + (on ? ' selected' : '') + extra + '>' + escHtml(label) + '</option>';
const btn = (act, label, slug = '', extra = '') => '<button type="button" class="sb-btn' + (act === 'save' || act === 'apply' || act === 'new' ? ' primary' : '') + '" data-trf="' + act + '"'
  + (slug ? ' data-slug="' + escHtml(slug) + '"' : '') + extra + '>' + escHtml(label) + '</button>';
const row = (id, label, inner) => '<div class="settings-row settings-row--center"><label class="settings-key settings-key--auto" for="' + id + '">' + escHtml(label) + '</label>' + inner + '</div>';
const input = (id, value, extra = '') => '<input id="' + id + '" class="search-input" value="' + escHtml(value) + '"' + extra + '>';

function formHtml(f, isNew) {
  const kinds = M.KINDS.map(k => opt(k, t(`tab.sistema.trasf.kind.${k}`), f.kind === k)).join('');
  return '<div class="settings-section" data-trf-form><div class="settings-title">' + escHtml(t(isNew ? 'tab.sistema.trasf.new' : 'tab.sistema.trasf.edit')) + '</div>'
    + row('trf-name', t('tab.sistema.trasf.f.name'), input('trf-name', f.name, ' maxlength="80"'))
    + row('trf-slug', t('tab.sistema.trasf.f.slug'), input('trf-slug', f.slug, ' maxlength="40" spellcheck="false"' + (isNew ? '' : ' disabled')))
    + row('trf-desc', t('tab.sistema.trasf.f.description'), input('trf-desc', f.description, ' maxlength="200"'))
    + row('trf-kind', t('tab.sistema.trasf.f.kind'), '<select id="trf-kind" class="search-input set-select">' + kinds + '</select>')
    + '<div class="settings-row"><label class="settings-key settings-key--auto" for="trf-prompt">' + escHtml(t('tab.sistema.trasf.f.prompt')) + '</label>'
    + '<textarea id="trf-prompt" class="search-input trf-prompt" rows="8" spellcheck="false">' + escHtml(f.prompt) + '</textarea></div>'
    + note(t('tab.sistema.trasf.f.prompt_hint'))
    + '<div class="settings-row settings-row--center"><label class="set-inline-label"><input type="checkbox" id="trf-enabled"' + (f.enabled ? ' checked' : '') + '> '
    + escHtml(t('tab.sistema.trasf.f.enabled')) + '</label></div>'
    + '<div class="settings-row">' + btn('save', t('tab.sistema.trasf.save')) + btn('cancel', t('tab.sistema.trasf.cancel')) + '</div></div>';
}

function itemHtml(r) {
  const state = t(r.enabled ? 'tab.sistema.trasf.on' : 'tab.sistema.trasf.off');
  const kind = t(`tab.sistema.trasf.kind.${r.kind}`);
  const doc = 'trf-doc-' + r.slug;
  return '<div class="settings-section" data-trf-item="' + escHtml(r.slug) + '"><div class="settings-title">' + escHtml(r.name) + '</div>'
    + (r.description ? note(r.description) : '')
    + note([state, kind, t('tab.sistema.trasf.uses', { n: r.uses }), r.slug].join(' · '))
    + '<div class="settings-row settings-row--center"><label class="settings-key settings-key--auto" for="' + escHtml(doc) + '">' + escHtml(t('tab.sistema.trasf.doc')) + '</label>'
    + '<input id="' + escHtml(doc) + '" class="search-input" data-trf-doc spellcheck="false" placeholder="' + escHtml(t('tab.sistema.trasf.doc_ph')) + '">'
    + '<label class="set-inline-label"><input type="checkbox" data-trf-redo> ' + escHtml(t('tab.sistema.trasf.redo')) + '</label>'
    + btn('apply', t('tab.sistema.trasf.apply'), r.slug, r.enabled ? '' : ' disabled') + '</div>'
    + '<div data-trf-out aria-live="polite"></div>'
    + '<div class="settings-row">' + btn('edit', t('tab.sistema.trasf.edit'), r.slug)
    + btn('toggle', t(r.enabled ? 'tab.sistema.trasf.turn_off' : 'tab.sistema.trasf.turn_on'), r.slug)
    + btn('results', t('tab.sistema.trasf.results'), r.slug) + btn('delete', t('tab.sistema.trasf.delete'), r.slug) + '</div></div>';
}

/** A 504 is the proxy giving up on a long document: the server goes on and stores the result, so say that instead of «failed». */
const applyError = e => (e && e.status === 504 ? t('tab.sistema.trasf.slow') : t('tab.sistema.trasf.apply_error', { message: errMessage(e) }));

const outHtml = (text, kind, meta) => (meta ? note(meta) : '') + '<pre class="settings-note trf-out">' + escHtml(M.pretty(text, kind)) + '</pre>';

export async function renderTransformations(mount) {
  // a host element of its own: a re-draw replaces it, and the click listener below goes with it (no listener piles up on `mount`)
  const body = document.createElement('div');
  mount.replaceChildren(body);
  let rows;
  try {
    rows = M.normalize(await api('/v1/transformations/', { space: false }));
  } catch (e) {
    body.innerHTML = '<div class="empty settings-err">' + escHtml(M.notOwner(e) ? t('tab.sistema.trasf.owner_only') : t('tab.sistema.trasf.error', { message: errMessage(e) })) + '</div>';
    return;
  }
  const again = () => renderTransformations(mount);
  const find = slug => rows.find(r => r.slug === slug);
  body.innerHTML = note(t('tab.sistema.trasf.intro'))
    + '<div class="settings-row">' + btn('new', t('tab.sistema.trasf.new')) + '</div>'
    + '<div data-trf-slot></div>'
    + (rows.length ? rows.map(itemHtml).join('') : '<div class="empty">' + escHtml(t('tab.sistema.trasf.empty')) + '</div>');
  const slot = body.querySelector('[data-trf-slot]');

  const openForm = (f, isNew) => {
    slot.innerHTML = formHtml(f, isNew);
    const name = slot.querySelector('#trf-name'), slug = slot.querySelector('#trf-slug');
    if (isNew) name.addEventListener('input', () => { slug.value = M.slugOf(name.value); });
    name.focus();
    slot.querySelector('[data-trf=cancel]').addEventListener('click', () => { slot.innerHTML = ''; });
    slot.querySelector('[data-trf=save]').addEventListener('click', async () => {
      const form = { slug: slug.value, name: name.value, description: slot.querySelector('#trf-desc').value, kind: slot.querySelector('#trf-kind').value,
        prompt: slot.querySelector('#trf-prompt').value, enabled: slot.querySelector('#trf-enabled').checked };
      const bad = M.problem(form);
      if (bad) { toast(t(`tab.sistema.trasf.bad.${bad}`)); return; }
      if (isNew && find(form.slug)) { toast(t('tab.sistema.trasf.bad.exists')); return; }
      try { await api(`/v1/transformations/${encodeURIComponent(form.slug)}`, { method: 'PUT', body: M.body(form), space: false }); toast(t('tab.sistema.trasf.saved')); again(); } catch (e) { toast(errMessage(e)); }
    });
  };

  body.addEventListener('click', async ev => {
    const b = ev.target.closest('[data-trf]');
    if (!b || !body.contains(b) || b.closest('[data-trf-form]')) return;
    const act = b.dataset.trf, r = find(b.dataset.slug), item = b.closest('[data-trf-item]');
    if (act === 'new') { openForm({ slug: '', name: '', description: '', kind: 'text', prompt: '', enabled: true }, true); return; }
    if (!r) return;
    if (act === 'edit') { openForm(r, false); slot.scrollIntoView?.({ block: 'nearest' }); return; }
    if (act === 'toggle') {
      try { await api(`/v1/transformations/${encodeURIComponent(r.slug)}`, { method: 'PUT', body: M.body({ ...r, enabled: !r.enabled }), space: false }); again(); } catch (e) { toast(errMessage(e)); }
      return;
    }
    if (act === 'delete') {
      if (!confirm(t('tab.sistema.trasf.delete_confirm', { name: r.name }))) return;
      try { await api(`/v1/transformations/${encodeURIComponent(r.slug)}`, { method: 'DELETE', space: false }); toast(t('tab.sistema.trasf.deleted')); again(); } catch (e) { toast(errMessage(e)); }
      return;
    }
    const out = item.querySelector('[data-trf-out]');
    if (act === 'apply') {
      const doc = item.querySelector('[data-trf-doc]').value.trim();
      if (!doc) { toast(t('tab.sistema.trasf.doc_missing')); return; }
      out.innerHTML = note(t('tab.sistema.trasf.working'));
      try {
        const redo = item.querySelector('[data-trf-redo]').checked ? '&rifai=true' : '';
        const a = M.applied(await api(`/v1/transformations/${encodeURIComponent(r.slug)}/apply?doc_id=${encodeURIComponent(doc)}${redo}`, { method: 'POST', space: false }));
        out.innerHTML = outHtml(a.output, r.kind, t(a.cached ? 'tab.sistema.trasf.from_cache' : 'tab.sistema.trasf.fresh', { model: a.model }));
      } catch (e) { out.innerHTML = note(applyError(e)); }
      return;
    }
    if (act === 'results') {
      try {
        const list = ((await api(`/v1/transformations/${encodeURIComponent(r.slug)}/results?limit=20`, { space: false })) || {}).results || [];
        out.innerHTML = list.length ? list.map(x => '<div class="settings-section"><div class="settings-title">' + escHtml(String(x.doc_id)) + '</div>'
          + outHtml(x.output, r.kind, String(x.created_at || '').slice(0, 10)) + '</div>').join('') : note(t('tab.sistema.trasf.no_results'));
      } catch (e) { out.innerHTML = note(t('tab.sistema.trasf.error', { message: errMessage(e) })); }
    }
  });
}

/**
 * «Trasforma questo documento» for the document view of the RAG tab: the enabled transformations as a list, apply, read the result.
 * Draws nothing when there are none or the person is not the owner (the call is refused): the document view is not an error page.
 */
export async function mountApply(el, docId) {
  if (!el) return;
  let rows = [];
  try { rows = M.normalize(await api('/v1/transformations/', { space: false })).filter(r => r.enabled); } catch { rows = []; }
  if (!rows.length || !el.isConnected) { el.innerHTML = ''; return; }
  const opts = rows.map(r => opt(r.slug, r.name, false)).join('');
  el.innerHTML = '<div class="settings-row settings-row--center"><label class="settings-key settings-key--auto" for="rag-trf-sel">' + escHtml(t('tab.sistema.trasf.doc_apply')) + '</label>'
    + '<select id="rag-trf-sel" class="search-input set-select">' + opts + '</select>'
    + '<button type="button" class="sb-btn primary" data-trf-go>' + escHtml(t('tab.sistema.trasf.apply')) + '</button></div><div data-trf-out aria-live="polite"></div>';
  const out = el.querySelector('[data-trf-out]');
  el.querySelector('[data-trf-go]').addEventListener('click', async () => {
    const r = rows.find(x => x.slug === el.querySelector('#rag-trf-sel').value);
    if (!r) return;
    out.innerHTML = note(t('tab.sistema.trasf.working'));
    try {
      const a = M.applied(await api(`/v1/transformations/${encodeURIComponent(r.slug)}/apply?doc_id=${encodeURIComponent(docId)}`, { method: 'POST', space: false }));
      out.innerHTML = outHtml(a.output, r.kind, t(a.cached ? 'tab.sistema.trasf.from_cache' : 'tab.sistema.trasf.fresh', { model: a.model }));
    } catch (e) { out.innerHTML = note(applyError(e)); }
  });
}
