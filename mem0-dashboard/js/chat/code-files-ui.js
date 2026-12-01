// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The read-only file browser (docs/brain-assist/SPEC.md §147) — the DOM part:
 * the «File» tab of an ERI Work project and the «File» pane of an ERI Code
 * session. Breadcrumb, the folder's entries (name, size, modified; secrets
 * locked, .gitignored entries dimmed), a preview (code highlighted, markdown
 * rendered, images inline) and «Scarica» for anything that may be served.
 * The pure part is code-files.js; every name is untrusted and escaped here.
 *
 * Markup is concatenated, not templated: every piece is escaped first (see
 * markdown.js and scripts/ui-lint.mjs).
 */
import { t } from '../i18n.js';
import { assist, BASE } from './client.js';
import { escHtml, highlight, renderMarkdown } from './markdown.js';
import * as F from './code-files.js';

const btn = (attrs, label, cls = 'btn') => '<button type="button" class="' + escHtml(cls) + '" ' + attrs + '>' + label + '</button>';

/**
 * Mount the browser into `el` for `src` (`F.sourceOf(…)`). Returns
 * {reload()}. `opts.rootName` labels the breadcrumb's root.
 */
export function mountCodeFiles(el, src, opts = {}) {
  const st = { path: '', data: null, error: null, loading: true, open: null, seq: 0 };
  if (!el) return { reload() {} };
  const key = src ? src.kind + ':' + src.id + ':' + (src.folder || '') : '';
  if (el._cf && el._cf.key === key) return el._cf.api;       // re-painted: keep the state
  if (!src) {
    el.innerHTML = '<p class="cf-note">' + escHtml(t('work.files.err.not_found')) + '</p>';
    return { reload() {} };
  }
  const cur = { ...src };

  const errText = e => {
    const k = F.errorKey(e);
    return k ? t(k) : (e && e.message) || t('work.files.err.generic');
  };

  const load = async () => {
    const seq = ++st.seq;
    st.loading = true; draw();
    try {
      const d = await assist(F.listUrl(cur, st.path), { space: false });
      if (seq !== st.seq) return;
      st.data = d; st.error = null;
      if (d && d.folder && !cur.folder) cur.folder = d.folder;
    } catch (e) {
      if (seq !== st.seq) return;
      st.error = e;
    }
    st.loading = false;
    if (el.isConnected) draw();
  };

  const folderTabs = d => {
    const list = (d && Array.isArray(d.folders)) ? d.folders : [];
    if (list.length < 2) return '';
    return '<div class="cf-folders" role="tablist" aria-label="' + escHtml(t('work.files.folders')) + '">'
      + list.map(f => '<button type="button" role="tab" class="chat-seg-btn' + escHtml(f === cur.folder ? ' active' : '')
        + '" aria-selected="' + escHtml(String(f === cur.folder)) + '" data-cf-folder="' + escHtml(f) + '">'
        + escHtml(f) + '</button>').join('') + '</div>';
  };

  const crumbsHtml = () => {
    const root = opts.rootName || (st.data && st.data.folder) || t('work.files.root');
    const cs = F.crumbs(st.path, root);
    return '<nav class="cf-crumbs" aria-label="' + escHtml(t('work.files.path')) + '">'
      + cs.map((c, i) => (i ? '<span class="cf-sep" aria-hidden="true">/</span>' : '')
        + (i === cs.length - 1
          ? '<span class="cf-crumb cf-crumb--here" aria-current="page">' + escHtml(c.name) + '</span>'
          : '<button type="button" class="cf-crumb" data-cf-dir="' + escHtml(c.path) + '">' + escHtml(c.name) + '</button>'))
        .join('')
      + '</nav>';
  };

  const rowHtml = e => {
    const cls = 'cf-row' + (e.ignored ? ' cf-row--ignored' : '') + (e.locked ? ' cf-row--locked' : '');
    const icon = e.locked ? '🔒' : e.dir ? '📁' : '📄';
    const title = e.locked ? t('work.files.locked') : e.ignored ? t('work.files.ignored') : e.path;
    const meta = '<span class="cf-size">' + escHtml(e.dir ? '' : F.fmtBytes(e.size)) + '</span>'
      + '<span class="cf-date">' + escHtml(F.fmtModified(e.modified)) + '</span>';
    const attr = e.locked ? 'disabled aria-disabled="true"'
      : e.dir ? 'data-cf-dir="' + escHtml(e.path) + '"' : 'data-cf-open="' + escHtml(e.path) + '"';
    return '<li><button type="button" class="' + escHtml(cls) + '" ' + attr + ' title="' + escHtml(title) + '">'
      + '<span class="cf-icon" aria-hidden="true">' + escHtml(icon) + '</span>'
      + '<span class="cf-name">' + escHtml(e.name) + (e.link ? ' ↪' : '') + '</span>' + meta + '</button></li>';
  };

  const draw = () => {
    const d = st.data;
    let body;
    if (st.loading && !d) body = '<p class="cf-note">' + escHtml(t('work.files.loading')) + '</p>';
    else if (st.error) body = '<p class="cf-note cf-note--err" role="alert">' + escHtml(errText(st.error)) + '</p>';
    else if (d && Array.isArray(d.folders) && !d.folders.length) body = '<p class="cf-note">' + escHtml(t('work.files.no_folder')) + '</p>';
    else {
      const list = F.entriesView(d && d.entries);
      const up = st.path ? '<li><button type="button" class="cf-row" data-cf-dir="' + escHtml(F.parentRel(st.path)) + '">'
        + '<span class="cf-icon" aria-hidden="true">↰</span><span class="cf-name">' + escHtml(t('work.files.up')) + '</span></button></li>' : '';
      body = '<ul class="cf-list" aria-busy="' + escHtml(String(st.loading)) + '">' + up
        + (list.length ? list.map(rowHtml).join('') : '<li class="cf-note">' + escHtml(t('work.files.empty')) + '</li>') + '</ul>'
        + (d && d.truncated ? '<p class="cf-note">' + escHtml(t('work.files.truncated')) + '</p>' : '');
    }
    el.innerHTML = '<div class="cf">' + folderTabs(d)
      + '<div class="cf-head">' + crumbsHtml() + btn('data-cf-reload aria-label="' + escHtml(t('work.files.refresh')) + '"', '↻', 'btn cf-reload') + '</div>'
      + body + '<div class="cf-preview" hidden></div>'
      + '<p class="cf-note cf-hint">' + escHtml(t('work.files.hint')) + '</p></div>';
    if (st.open) drawPreview();
  };

  const drawPreview = async () => {
    const box = el.querySelector('.cf-preview');
    const e = st.open;
    if (!box || !e) return;
    const kind = F.previewKind(e);
    const dl = F.fileUrl(cur, e.path, 'download');
    const head = '<div class="cf-prev-head"><strong class="cf-prev-name">' + escHtml(e.name) + '</strong>'
      + '<span class="cf-size">' + escHtml(F.fmtBytes(e.size)) + '</span><span class="cf-grow"></span>'
      + (kind === 'locked' ? '' : '<a class="btn" href="' + escHtml(BASE + dl) + '" download="' + escHtml(e.name) + '">' + escHtml(t('work.files.download')) + '</a>')
      + btn('data-cf-close', escHtml(t('work.files.close'))) + '</div>';
    box.hidden = false;
    const fill = html => { if (st.open === e) box.innerHTML = head + '<div class="cf-prev-body">' + html + '</div>'; };
    if (kind === 'locked') return fill('<p class="cf-note">' + escHtml(t('work.files.err.locked')) + '</p>');
    if (kind === 'large') return fill('<p class="cf-note">' + escHtml(t('work.files.err.too_large')) + '</p>');
    const pv = F.fileUrl(cur, e.path, 'preview');
    if (kind === 'image') return fill('<img class="cf-img" alt="' + escHtml(e.name) + '" src="' + escHtml(BASE + pv) + '">');
    fill('<p class="cf-note">' + escHtml(t('work.files.loading')) + '</p>');
    try {
      const res = await assist(pv, { raw: true, space: false });
      const text = await res.text();
      if (st.open !== e) return;
      if (kind === 'markdown') fill('<div class="chat-md cf-md">' + renderMarkdown(text, { copy: t('work.files.copy') }) + '</div>');
      else fill('<pre class="cf-code md-code"><code>' + highlight(text, F.langOf(e.name)) + '</code></pre>');
    } catch (err) {
      fill('<p class="cf-note">' + escHtml(errText(err)) + '</p>');
    }
  };

  el.addEventListener('click', ev => {
    const f = ev.target.closest('[data-cf-folder]');
    if (f && el.contains(f)) { cur.folder = f.dataset.cfFolder; st.path = ''; st.open = null; load(); return; }
    const dir = ev.target.closest('[data-cf-dir]');
    if (dir && el.contains(dir)) { st.path = F.normRel(dir.dataset.cfDir); st.open = null; load(); return; }
    const op = ev.target.closest('[data-cf-open]');
    if (op && el.contains(op)) {
      const e = F.entriesView(st.data && st.data.entries).find(x => x.path === op.dataset.cfOpen);
      if (e) { st.open = e; drawPreview(); el.querySelector('.cf-preview')?.scrollIntoView?.({ block: 'nearest' }); }
      return;
    }
    if (ev.target.closest('[data-cf-close]')) { st.open = null; const b = el.querySelector('.cf-preview'); if (b) { b.hidden = true; b.innerHTML = ''; } return; }
    if (ev.target.closest('[data-cf-reload]')) load();
  });
  draw();
  load();
  const api = { reload: load };
  el._cf = { key, api };
  return api;
}
