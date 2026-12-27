// SPDX-License-Identifier: MPL-2.0
/**
 * "Import vCard": bring the contacts of a vCard file (exported from any contacts app) into the address book.
 *
 * The flow is always preview first: the file is read in the browser, its image lines are dropped (no picture is sent and none
 * is stored), the server judges every card (`POST /v1/crm/import`, dry run) and this dialog shows the counts, who is a
 * duplicate of whom and why, and what cannot be read. NOTHING is written until the person presses the confirm button, and the
 * server decides again at that moment (a second import of the same file adds nothing).
 *
 * The model functions are pure; `openImport` draws a dialog with the `modal` it is given, so a test needs no document.
 */

const IMAGE_PROPS = /^(?:[A-Za-z0-9-]+\.)?(PHOTO|LOGO|SOUND|KEY)(?=[;:])/i;

/** The file text without the image properties (and their folded continuation lines). A card keeps everything else. */
export function stripImages(text) {
  const out = [];
  let skipping = false;
  for (const line of String(text || '').split(/\r?\n/)) {
    if (/^[ \t]/.test(line)) { if (!skipping) out.push(line); continue; }   // a continuation of the line before
    skipping = IMAGE_PROPS.test(line);
    if (!skipping) out.push(line);
  }
  return out.join('\r\n');
}

/** How many cards a file seems to hold (a count to show before anything is sent). */
export function cardCount(text) {
  return (String(text || '').match(/^BEGIN:VCARD\s*$/gim) || []).length;
}

export const STATUS_KEYS = ['new', 'duplicate', 'repeat_in_file', 'invalid', 'group'];

const escHtml = (v) => String(v).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/** What a row says, in words of the active language: `t(key, vars)`. */
export function rowText(t, r) {
  const name = r.name || t('tab.crm.imp_unnamed');
  switch (r.status) {
    case 'duplicate': return t('tab.crm.imp_row_duplicate', { name, other: (r.matches && r.matches.name) || '', by: t(`tab.crm.imp_by_${r.by || 'name'}`) });
    case 'repeat_in_file': return t('tab.crm.imp_row_repeat', { name, by: t(`tab.crm.imp_by_${r.by || 'name'}`) });
    case 'invalid': return t('tab.crm.imp_row_invalid', { name, reason: t(`tab.crm.imp_reason_${r.reason || 'not_a_card'}`) });
    case 'group': return t('tab.crm.imp_row_group', { name });
    default: return t('tab.crm.imp_row_new', { name });
  }
}

/** The counts and the rows of a server answer as HTML (every value escaped). */
export function previewHtml(t, p) {
  const counts = [['new', p.new], ['duplicate', p.duplicates], ['repeat_in_file', p.repeats_in_file], ['invalid', p.invalid], ['group', p.groups]]
    .map(([k, n]) => `<li><strong>${escHtml(n || 0)}</strong> ${escHtml(t(`tab.crm.imp_count_${k}`))}</li>`).join('');
  const rows = (p.preview || []).filter((r) => r.status !== 'new').map((r) => `<li>${escHtml(rowText(t, r))}</li>`).join('');
  const more = p.preview_truncated ? `<p class="cr-hint">${escHtml(t('tab.crm.imp_truncated'))}</p>` : '';
  return '<ul class="cr-imp-counts">' + counts + '</ul>' + (rows ? '<ul class="cr-imp-rows">' + rows + '</ul>' : '') + more;
}

/** The body of the two calls (preview and apply): the same text, the person, and whether to write. */
export const requestBody = (user, vcf, apply) => ({ user_id: user, vcf, apply: !!apply });

export const IMPORT_PATH = '/v1/crm/import';

/**
 * Open the dialog. `h` = {t, user(), call(path, opts), toast, modal(html) -> element, err?, done?}.
 * `file` (optional) skips the picker: a File or anything with `text()`.
 */
export function openImport(h, file) {
  const t = h.t;
  const bk = h.modal(`
    <h2 class="cr-modal-title">${escHtml(t('tab.crm.imp_title'))}</h2>
    <div class="cr-modal-col">
      <p class="cr-hint">${escHtml(t('tab.crm.imp_hint'))}</p>
      <input type="file" id="cr-imp-file" accept=".vcf,text/vcard,text/x-vcard" aria-label="${escHtml(t('tab.crm.imp_pick'))}">
      <div id="cr-imp-out" aria-live="polite"></div>
      <div class="cr-modal-actions">
        <button class="btn" data-action="imp-cancel">${escHtml(t('common.cancel'))}</button>
        <button class="btn btn--primary" data-action="imp-confirm" disabled>${escHtml(t('tab.crm.imp_confirm'))}</button>
      </div>
    </div>`);
  const out = bk.querySelector('#cr-imp-out');
  const go = bk.querySelector('[data-action="imp-confirm"]');
  let text = '';
  const fail = (e) => { out.innerHTML = `<p class="cr-none" role="alert">${escHtml(t('tab.crm.imp_failed', { message: h.err ? h.err(e) : String((e && e.message) || e) }))}</p>`; };

  async function preview(f) {
    go.disabled = true; text = '';
    try {
      const raw = await f.text();
      const n = cardCount(raw);
      if (!n) { out.innerHTML = `<p class="cr-none" role="alert">${escHtml(t('tab.crm.imp_nothing'))}</p>`; return; }
      text = stripImages(raw);
      out.textContent = t('tab.crm.imp_reading', { count: n });
      const p = await h.call(IMPORT_PATH, { body: requestBody(h.user(), text, false) });
      out.innerHTML = previewHtml(t, p);
      go.textContent = t('tab.crm.imp_confirm_n', { count: p.new || 0 });
      go.disabled = !(p.new > 0);
    } catch (e) { fail(e); }
  }

  bk.addEventListener('change', (e) => { const f = e.target && e.target.files && e.target.files[0]; if (f && e.target.id === 'cr-imp-file') preview(f); });
  bk.addEventListener('click', async (e) => {
    const a = e.target && e.target.dataset && e.target.dataset.action;
    if (a === 'imp-cancel') { bk.remove(); return; }
    if (a !== 'imp-confirm' || go.disabled || !text) return;
    go.disabled = true;
    try {
      const r = await h.call(IMPORT_PATH, { body: requestBody(h.user(), text, true) });
      bk.remove();
      h.toast(t('tab.crm.imp_done', { count: r.created || 0 }));
      if (h.done) h.done(r);
    } catch (err) { go.disabled = false; fail(err); }
  });
  if (file) preview(file);
  return bk;
}
