// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail M9, slice 5: reply templates in settings. A short list of named texts with three variables the server fills in
 * (`{{name}}`, `{{date}}`, `{{me}}`). The list and the form are here; inserting a template into a draft waits for the web composer.
 * `st.templates = { enabled, loading, error, list, form }`; the section is offered only when the server has templates switched on.
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';

export const blankTemplates = () => ({ enabled: false, loading: false, error: '', list: [], form: null });
export const blankForm = () => ({ id: '', name: '', subject: '', body: '' });

export function templatesPageHtml(h, tp) {
  const headHtml = `<div class="ma-set-head"><h2>${escHtml(h.t('mail.app.set.nav.templates'))}</h2></div>`;
  if (!tp.enabled) return headHtml + `<p class="ma-muted">${escHtml(h.t('mail.app.tpl.off'))}</p>`;
  if (tp.loading) return headHtml + `<p class="ma-muted" role="status">${escHtml(h.t('mail.app.tpl.loading'))}</p>`;
  const errHtml = tp.error ? `<p class="ma-banner" role="alert">${icon('warning')}<span>${escHtml(h.t(`mail.app.tpl.err.${['template_limit', 'template_name', 'template_body', 'template_subject'].includes(tp.error) ? tp.error : 'generic'}`))}</span></p>` : '';
  const rowsHtml = tp.list.map(x => `<li class="ma-tpl" data-tpl-row="${escHtml(x.id)}"><div><b>${escHtml(x.name)}</b><p class="ma-muted">${escHtml(x.subject || h.t('mail.app.tpl.no_subject'))}</p></div>` +
    `<div><button type="button" class="ma-btn" data-tpl="edit" data-id="${escHtml(x.id)}">${escHtml(h.t('mail.app.tpl.edit'))}</button> ` +
    `<button type="button" class="ma-btn" data-tpl="delete" data-id="${escHtml(x.id)}">${escHtml(h.t('mail.app.tpl.delete'))}</button></div></li>`).join('');
  const f = tp.form;
  const formHtml = f ? `<form class="ma-tplform" data-tpl-form data-id="${escHtml(f.id)}">` +
    `<label class="ma-field"><span>${escHtml(h.t('mail.app.tpl.name'))}</span><input type="text" data-f="name" maxlength="80" required value="${escHtml(f.name)}"></label>` +
    `<label class="ma-field"><span>${escHtml(h.t('mail.app.tpl.subject'))}</span><input type="text" data-f="subject" maxlength="200" value="${escHtml(f.subject)}"></label>` +
    `<label class="ma-field"><span>${escHtml(h.t('mail.app.tpl.body'))}</span><textarea data-f="body" rows="8" maxlength="8000" required>${escHtml(f.body)}</textarea></label>` +
    `<p class="ma-muted">${escHtml(h.t('mail.app.tpl.vars', { name: '{{name}}', date: '{{date}}', me: '{{me}}' }))}</p>` +
    `<p><button type="submit" class="ma-btn ma-primary">${escHtml(h.t('mail.app.tpl.save'))}</button> <button type="button" class="ma-btn" data-tpl="cancel">${escHtml(h.t('mail.app.tpl.cancel'))}</button></p></form>`
    : `<p><button type="button" class="ma-btn ma-primary" data-tpl="new">${icon('add')}<span>${escHtml(h.t('mail.app.tpl.new'))}</span></button></p>`;
  const listHtml = tp.list.length ? `<ul class="ma-tpl-list">${rowsHtml}</ul>` : `<p class="ma-muted">${escHtml(h.t('mail.app.tpl.none'))}</p>`;
  return `${headHtml}<p class="ma-muted">${escHtml(h.t('mail.app.tpl.intro'))}</p>${errHtml}${listHtml}${formHtml}<p class="ma-muted">${escHtml(h.t('mail.app.tpl.insert_later'))}</p>`;
}

/** Wire the page's controls; `paint` repaints, `ask` confirms a delete. Returns `{ load, click, submit }`. */
export function createTemplates({ st, source, paint, confirm, h }) {
  const code = e => String((e && (e.code || (e.data && e.data.error && e.data.error.code))) || '').replace(/^mail\./, '');
  async function load() {
    const tp = st.templates;
    if (!source.templates) { tp.enabled = false; return; }
    try { const d = await source.templates.list(); tp.enabled = true; tp.list = d.templates || []; tp.error = ''; }
    catch { tp.enabled = false; }                                           // 404 «not enabled», or no answer: the section is not offered
  }
  function click(el) {
    const a = el.dataset && el.dataset.tpl;
    if (!a) return false;
    const tp = st.templates;
    if (a === 'new') { tp.form = blankForm(); paint(); }
    else if (a === 'cancel') { tp.form = null; tp.error = ''; paint(); }
    else if (a === 'edit') { const x = tp.list.find(y => y.id === el.dataset.id); if (x) { tp.form = { id: x.id, name: x.name, subject: x.subject, body: x.body }; paint(); } }
    else if (a === 'delete') {
      if (!confirm(h.t('mail.app.tpl.delete_confirm'))) return true;
      source.templates.remove(el.dataset.id).then(() => load()).then(() => paint()).catch(e => { tp.error = code(e); paint(); });
    }
    return true;
  }
  async function submit(form) {
    const tp = st.templates;
    const g = n => form.querySelector(`[data-f="${n}"]`).value;
    const body = { name: g('name'), subject: g('subject'), body: g('body') };
    try { await source.templates.save(body, form.dataset.id || ''); tp.form = null; tp.error = ''; await load(); }
    catch (e) { tp.error = code(e); }
    paint();
  }
  return { load, click, submit };
}
