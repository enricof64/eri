// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Project folders in the web chat (docs/brain-assist/SPEC.md §21.7) — the DOM
 * part: the «Cartella Nextcloud» field of the project dialog with its folder
 * picker, the «File del progetto» section, file preview, citation chips under
 * answers and «Salva nella cartella del progetto». Pure logic is in
 * project-folders.js. Every name/path is untrusted and escaped on render.
 *
 * `configure(deps)` once from the chat tab: {assist, base, t, escHtml, toast,
 * modal, errorText}.
 */
import {
  cleanFolders, addFolder, removeFolder, folderChip, crumbs, pickerInit, pickerReduce,
  pickerItems, pickerQuery, sortEntries, fmtBytes, inlineImage, safeLink,
  citationChips, reindexPolling, reindexLabel, hasFolders, normPath, baseName, parentPath, MAX_FOLDERS,
  PROVIDER, LOCAL, providerIcon, indexBadge, firstNextcloud, scopeOf, scopeUrl, providerTabs, autoProvider,
} from './project-folders.js';

let D = null;
export function configure(deps) { D = deps; }

const escHtml = s => D.escHtml(s);
const t = (k, v) => D.t(k, v);

// Error codes of SPEC §21.3 with their own sentence; the rest -> the chat's errorText.
const ERR = {
  'projects.provider_error': () => t('tab.chat.pf.err.provider'),
  'projects.not_configured': () => t('tab.chat.pf.err.not_configured'),
  'projects.path_outside': () => t('tab.chat.pf.err.outside'),
  'folders.not_found': () => t('tab.chat.pf.err.folder_missing'),
  'projects.no_folders': () => t('tab.chat.pf.err.no_folders'),
  'projects.file_too_large': () => t('tab.chat.pf.err.too_large'),
  'projects.reindex_running': () => t('tab.chat.pf.err.reindex_running'),
  'projects.reindex_rate_limited': () => t('tab.chat.pf.err.reindex_rate_limited'),
  'projects.provider_unavailable': () => t('tab.chat.pf.err.unavailable'),
  'projects.provider_denied': () => t('tab.chat.pf.err.unavailable'),
};
const errText = e => (Object.hasOwn(ERR, e?.code || '') ? ERR[e.code]() : D.errorText(e));

// ── «Cartella Nextcloud» field ──────────────────────────────────────────────

/**
 * Mount the field into `el` (a container inside the project form).
 * Returns {value(): folders} — the current list, to send as `knowledge_folders`.
 * The field hides itself when the owner has no Nextcloud (`configured: false`),
 * keeping whatever the project already had.
 */
export function mountFolderField(el, { owner, folders, ownerOf }) {
  let list = cleanFolders(folders);
  const currentOwner = () => (ownerOf ? ownerOf() : owner) || '';
  el.hidden = false;
  const render = () => {
    el.innerHTML = `<span class="pf-field-label">${escHtml(t('tab.chat.pf.field'))}</span>`
      + chipsHtml(list, f => true)
      + `<button type="button" class="btn" data-pf-pick${escHtml(list.length >= MAX_FOLDERS ? ' disabled' : '')}>📁 ${escHtml(t('tab.chat.pf.link'))}</button>
      <small class="chat-muted chat-muted--s">${escHtml(t('tab.chat.pf.field_hint'))}</small>`;
  };
  el.addEventListener('click', e => {
    const rm = e.target.closest('[data-pf-remove]');
    if (rm) { list = removeFolder(list, rm.dataset.pfRemove, rm.dataset.pfProv); render(); return; }
    if (e.target.closest('[data-pf-pick]')) {
      openPicker({ owner: currentOwner(),
                   onChoose: (path, provider) => { list = addFolder(list, path, provider); render(); } });
    }
  });
  render();
  return { value: () => list.slice() };
}

/** Chips of linked folders; `removable(f)` decides which get a ✕. */
function chipsHtml(list, removable) {
  return '<div class="pf-chips">' + (list.length ? list.map(f => {
    const c = folderChip(f);
    const from = f.origin === 'project' ? ' · ' + t('tab.chat.pf.from_project') : '';
    return `<span class="pf-chip" title="${escHtml(c.title + from)}">${escHtml(c.icon)} ${escHtml(c.title)}`
      + (removable(f) ? `<button type="button" class="chat-icon" data-pf-remove="${escHtml(c.path)}" data-pf-prov="${escHtml(c.provider)}"
            aria-label="${escHtml(t('tab.chat.pf.remove', { name: c.label }))}">✕</button>` : '')
      + '</span>';
  }).join('') : `<span class="chat-muted chat-muted--s">${escHtml(t('tab.chat.pf.none'))}</span>`) + '</div>';
}

// ── «Cartelle e file»: the visible section of a project ─────────────────────

/**
 * The project page's section (SPEC §21.7): empty state with «Collega
 * cartella», or chips (provider icon, path, ✕) and the files below.
 * `save(list)` persists the new list and resolves to the saved project.
 */
export function foldersPanel(el, { project, owner, save }) {
  let p = project;
  const isReadOnly = !save;
  const draw = () => {
    const list = cleanFolders(p.knowledge_folders);
    el.innerHTML = `<header class="pf-files-head"><h3>${escHtml(t('tab.chat.pf.panel_title'))}</h3><span class="chat-grow"></span>`
      + (list.length && list.length < MAX_FOLDERS && !isReadOnly
        ? `<button type="button" class="btn" data-pf-pick>📁 ${escHtml(t('tab.chat.pf.link'))}</button>` : '')
      + '</header>'
      + (list.length
        ? chipsHtml(list, f => !isReadOnly) + '<div class="pf-panel-files"></div>'
        : `<div class="pf-empty">
            <p class="chat-muted">${escHtml(t('tab.chat.pf.empty_project'))}</p>`
            + (isReadOnly ? '' : `<button type="button" class="btn btn--primary" data-pf-pick>📁 ${escHtml(t('tab.chat.pf.link'))}</button>`)
            + `</div>`);
    const box = el.querySelector('.pf-panel-files');
    if (box) filesSection(box, p, { embedded: true });
  };
  const persist = async list => {
    if (!save) return;
    try { p = await save(list); draw(); } catch (e) { D.toast(errText(e)); }
  };
  el.addEventListener('click', e => {
    if (isReadOnly) return;
    const rm = e.target.closest('[data-pf-remove]');
    if (rm) { persist(removeFolder(p.knowledge_folders, rm.dataset.pfRemove, rm.dataset.pfProv)); return; }
    if (e.target.closest('[data-pf-pick]')) {
      openPicker({ owner, onChoose: (path, provider) => persist(addFolder(p.knowledge_folders, path, provider)) });
    }
  });
  draw();
}

// ── folders of one chat (SPEC §21.11) ───────────────────────────────────────

/** The strip under the chat's top bar: the folders the chat works with. */
export function chatFoldersHtml(merged, { files = true } = {}) {
  if (!merged.length) return '';
  return `<div class="pf-chatbar" aria-label="${escHtml(t('tab.chat.pf.chat_folders'))}">`
    + chipsHtml(merged, f => f.origin !== 'project')
    + (files ? `<button type="button" class="btn pf-chatbar-btn" data-act="chat-files">${escHtml(t('tab.chat.pf.files_short'))}</button>` : '')
    + (merged.length < MAX_FOLDERS
      ? `<button type="button" class="chat-icon" data-act="link-folder" aria-label="${escHtml(t('tab.chat.pf.link_chat'))}" title="${escHtml(t('tab.chat.pf.link_chat'))}">＋</button>` : '')
    + '</div>';
}

// ── folder picker ───────────────────────────────────────────────────────────

export function openPicker({ owner, start = '/', onChoose, title }) {
  let s = pickerInit(owner, start);
  const provLabel = p => (p === LOCAL ? t('tab.chat.pf.provider_local') : t('tab.chat.pf.provider_nextcloud'));
  let timer = null;
  const bk = D.modal(`
    <h2 id="pf-pick-h">${escHtml(title || t('tab.chat.pf.picker_title'))}</h2>
    <div class="pf-picker">
      <div class="pf-tabs pf-providers" role="tablist" hidden></div>
      <div class="pf-crumbs" aria-label="${escHtml(t('tab.chat.pf.path'))}"></div>
      <input type="search" class="pf-search" placeholder="${escHtml(t('tab.chat.pf.search'))}"
        aria-label="${escHtml(t('tab.chat.pf.search'))}">
      <div class="pf-list" role="list"></div>
    </div>
    <div class="chat-form-actions">
      <button type="button" class="btn" data-close>${escHtml(t('common.cancel'))}</button>
      <span class="chat-grow"></span>
      <button type="button" class="btn btn--primary" data-pf-choose></button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'pf-pick-h');
  const close = () => { clearTimeout(timer); bk.remove(); };
  bk.querySelector('[data-close]').onclick = close;

  const draw = () => {
    const tabs = bk.querySelector('.pf-providers');
    // every source, also a Nextcloud that is not connected: the user sees what exists
    tabs.hidden = false;
    tabs.innerHTML = providerTabs(s).map(p => `<button type="button" role="tab" data-pf-prov="${escHtml(p.id)}"
      class="chat-seg-btn${escHtml(p.active ? ' active' : '')}" aria-selected="${escHtml(String(p.active))}"
      title="${escHtml(t(p.configured ? 'tab.chat.pf.provider_ok' : 'tab.chat.pf.provider_off'))}">${escHtml(providerIcon(p.id))} ${escHtml(provLabel(p.id))}`
      + `<small class="pf-prov-state${escHtml(p.configured ? '' : ' pf-prov-state--off')}">${escHtml(p.configured ? '✓' : t('tab.chat.pf.provider_off_short'))}</small></button>`).join('');
    bk.querySelector('.pf-crumbs').innerHTML = crumbs(s.path).map(c =>
      `<button type="button" class="pf-crumb" data-pf-browse="${escHtml(c.path)}">${escHtml(c.name)}</button>`)
      .join('<span class="chat-sep">›</span>');
    const listEl = bk.querySelector('.pf-list');
    if (!s.configured) {
      listEl.innerHTML = `<div class="pf-setup"><strong>${escHtml(t('tab.chat.pf.not_configured'))}</strong>
        <p class="chat-muted chat-muted--s">${escHtml(t(s.provider === LOCAL ? 'tab.chat.pf.local_setup' : 'tab.chat.pf.nc_setup'))}</p></div>`;
    }
    else if (s.loading) listEl.innerHTML = `<div class="chat-muted">${escHtml(t('tab.chat.loading'))}</div>`;
    else if (s.error) listEl.innerHTML = `<div class="chat-error">${escHtml(errText({ code: s.error }))}</div>`;
    else {
      const items = pickerItems(s);
      const up = !s.q && s.parent !== null
        ? `<button type="button" class="pf-row" data-pf-up role="listitem">↰ ${escHtml(t('tab.chat.pf.up'))}</button>` : '';
      listEl.innerHTML = up + (items.length ? items.map(f =>
        `<button type="button" class="pf-row" role="listitem" data-pf-browse="${escHtml(f.path)}"
          title="${escHtml(f.path)}">${escHtml(s.provider === LOCAL && !s.q && s.path === '/' ? providerIcon(LOCAL) : '📁')} ${escHtml(s.q ? f.path : f.name)}</button>`).join('')
        : `<div class="chat-muted chat-muted--s">${escHtml(t(s.q ? 'tab.chat.pf.no_results' : 'tab.chat.pf.empty_folder'))}</div>`);
    }
    const ch = bk.querySelector('[data-pf-choose]');
    ch.textContent = t('tab.chat.pf.choose_this', { path: s.path });
    ch.disabled = !s.configured || s.path === '/';
  };
  const run = async () => {
    const need = s.need;
    if (!need) { draw(); return; }
    const seq = s.seq;
    s = { ...s, need: null };
    draw();
    try {
      const data = await D.assist('/v1/history/folders?' + pickerQuery(owner, need, s.provider));
      s = pickerReduce(s, { type: 'loaded', data, seq });
      // the source asked for is not available here (e.g. no Nextcloud): the first one that is,
      // until the user picks a tab (then a not connected source says how to connect it)
      const next = autoProvider(s);
      if (next) {
        dispatch({ type: 'provider', provider: next, auto: true });
        return;
      }
    } catch (e) {
      s = pickerReduce(s, { type: 'failed', code: e.code || 'error', seq });
    }
    if (bk.isConnected) draw();
  };
  const dispatch = a => { s = pickerReduce(s, a); run(); };
  bk.addEventListener('click', e => {
    const pv = e.target.closest('[data-pf-prov]');
    if (pv) { bk.querySelector('.pf-search').value = ''; dispatch({ type: 'provider', provider: pv.dataset.pfProv }); return; }
    const b = e.target.closest('[data-pf-browse]');
    if (b) { bk.querySelector('.pf-search').value = ''; dispatch({ type: 'browse', path: b.dataset.pfBrowse }); return; }
    if (e.target.closest('[data-pf-up]')) { dispatch({ type: 'up' }); return; }
    if (e.target.closest('[data-pf-choose]') && s.path !== '/') { close(); onChoose(s.path, s.provider); }
  });
  bk.querySelector('.pf-search').addEventListener('input', e => {
    clearTimeout(timer);
    const q = e.target.value;
    timer = setTimeout(() => dispatch({ type: 'search', q }), 300);
  });
  run();
}

// ── «File del progetto» ─────────────────────────────────────────────────────

/** Placeholder for the section (rendered inside the empty new-chat view). */
export function filesSectionHtml(project) {
  if (!hasFolders(project)) return '';
  return `<section class="pf-files" data-pf-files="${escHtml(project.id)}"
    aria-label="${escHtml(t('tab.chat.pf.files_title'))}"></section>`;
}

/** Fill every placeholder under `root` (call after rendering). */
export function mountFiles(root, projectById) {
  root.querySelectorAll('[data-pf-files]').forEach(el => {
    if (el.dataset.mounted) return;
    el.dataset.mounted = '1';
    const p = projectById(el.dataset.pfFiles);
    if (p) filesSection(el, p);
  });
}

/** The section: folder tabs, breadcrumb, entries, preview, reindex. */
export function filesSection(el, project, { scope, embedded = false, title = '' } = {}) {
  const sc = scope || scopeOf('project', project.id);
  const st = { folder: 0, path: '', data: null, error: null, loading: true, reindex: null };
  let poll = null;

  const load = async () => {
    st.loading = true; draw();
    try {
      st.data = await D.assist(scopeUrl(sc, 'files', { folder: st.folder, path: st.path || undefined }));
      st.path = st.data.path || st.path; st.error = null;
    } catch (e) { st.error = e; }
    st.loading = false;
    if (el.isConnected) draw();
  };
  const loadReindex = async () => {
    try { st.reindex = await D.assist(scopeUrl(sc, 'reindex')); } catch { st.reindex = null; }
    if (!el.isConnected) { clearInterval(poll); return; }
    drawReindex();
    if (!reindexPolling(st.reindex)) { clearInterval(poll); poll = null; }
  };
  const startPoll = () => { if (!poll) poll = setInterval(loadReindex, 3000); };

  const folders = cleanFolders(project.knowledge_folders);
  const draw = () => {
    const d = st.data;
    const root = normPath(folders[st.folder]?.path) || '/';
    const cur = normPath(st.path) || root;
    const tabs = folders.length > 1
      ? '<div class="pf-tabs" role="tablist">' + folders.map((f, i) =>
        `<button type="button" role="tab" class="chat-seg-btn${escHtml(i === st.folder ? ' active' : '')}"
          aria-selected="${i === st.folder}" data-pf-folder="${escHtml(String(i))}" title="${escHtml(f.path)}">${escHtml(providerIcon(f.provider))} ${escHtml(baseName(f.path))}</button>`).join('') + '</div>'
      : '';
    const prov = folders[st.folder]?.provider || PROVIDER;
    const reindexBtn = firstNextcloud(folders) >= 0
      ? `<button type="button" class="btn" data-pf-reindex>${escHtml(t('tab.chat.pf.reindex'))}</button>` : '';
    let body;
    if (d && d.configured === false) body = `<div class="chat-muted">${escHtml(t('tab.chat.pf.not_configured'))}</div>`;
    else if (st.loading && !d) body = `<div class="chat-muted">${escHtml(t('tab.chat.loading'))}</div>`;
    else if (st.error) body = `<div class="chat-error">${escHtml(errText(st.error))}</div>`;
    else {
      const entries = sortEntries(d?.entries);
      const up = cur !== root ? `<li><button type="button" class="pf-row" data-pf-dir="${escHtml(parentPath(cur) || root)}">↰ ${escHtml(t('tab.chat.pf.up'))}</button></li>` : '';
      body = '<ul class="pf-entries">' + up + (entries.length ? entries.map(e => e.is_dir
        ? `<li><button type="button" class="pf-row" data-pf-dir="${escHtml(e.path)}">📁 ${escHtml(e.name)}</button></li>`
        : `<li class="pf-file"><button type="button" class="pf-row" data-pf-open="${escHtml(e.path)}"
             title="${escHtml(e.path)}">📄 ${escHtml(e.name)}</button>` + badgeHtml(e)
             + `<small class="chat-muted">${escHtml(fmtBytes(e.size))}</small></li>`).join('')
        : `<li class="chat-muted chat-muted--s">${escHtml(t('tab.chat.pf.empty_folder'))}</li>`) + '</ul>';
    }
    const head = embedded ? '' : `<h3>${escHtml(title || t('tab.chat.pf.files_title'))}</h3>`;
    el.innerHTML = '<header class="pf-files-head">' + head + '<span class="chat-grow"></span>' + reindexBtn + '</header>'
      + tabs + `<div class="pf-cur chat-muted chat-muted--s" title="${escHtml(cur)}">${escHtml(providerIcon(prov))} ${escHtml(cur)}</div>` + body
      + '<div class="pf-reindex chat-muted chat-muted--s" aria-live="polite"></div>';
    drawReindex();
  };
  const drawReindex = () => {
    const box = el.querySelector('.pf-reindex');
    const btn = el.querySelector('[data-pf-reindex]');
    if (!box) return;
    const lab = reindexLabel(st.reindex);
    box.textContent = lab.state === 'running' ? t('tab.chat.pf.reindex_running')
      : lab.state === 'done' ? t('tab.chat.pf.reindex_done', lab.vars)
        : lab.state === 'error' ? t('tab.chat.pf.reindex_error') : '';
    if (btn) btn.disabled = reindexPolling(st.reindex);
  };

  el.addEventListener('click', async e => {
    const f = e.target.closest('[data-pf-folder]');
    if (f) { st.folder = Number(f.dataset.pfFolder) || 0; st.path = ''; st.data = null; load(); return; }
    const dir = e.target.closest('[data-pf-dir]');
    if (dir) { st.path = dir.dataset.pfDir; load(); return; }
    const op = e.target.closest('[data-pf-open]');
    if (op) { openPreview(sc, op.dataset.pfOpen, folders[st.folder]?.provider); return; }
    if (e.target.closest('[data-pf-reindex]')) {
      try {
        st.reindex = await D.assist(scopeUrl(sc, 'reindex'), { body: {} });
        drawReindex(); startPoll();
      } catch (err) {
        D.toast(errText(err));
      }
    }
  });
  draw();
  load();
  loadReindex().then(() => { if (reindexPolling(st.reindex)) startPoll(); });
}

const IDX = {
  indexed: () => t('tab.chat.pf.idx.indexed'),
  stale: () => t('tab.chat.pf.idx.stale'),
  not_indexed: () => t('tab.chat.pf.idx.not_indexed'),
};

/** «indicizzato» / «da aggiornare» / «non indicizzato» next to a Nextcloud file. */
function badgeHtml(e) {
  const b = indexBadge(e);
  if (!b) return '';
  const title = b.date ? t('tab.chat.pf.indexed_on', { date: b.date }) : '';
  return `<small class="pf-badge pf-badge--${escHtml(b.key)}" title="${escHtml(title)}">${escHtml(IDX[b.key]())}</small>`;
}

/** Modal: a file of a project or chat (text / PDF text / image), link and download.
 *  `scope`: `scopeOf(…)` or a project id. */
export async function openPreview(scope, path, provider) {
  const raw = D.base + scopeUrl(scope, 'files/raw', { path, provider });
  const bk = D.modal(`<h2 id="pf-prev-h">${escHtml(baseName(path))}</h2>
    <div class="pf-preview"><div class="chat-muted">${escHtml(t('tab.chat.loading'))}</div></div>
    <div class="chat-form-actions">
      <span class="pf-prev-link"></span><span class="chat-grow"></span>
      <a class="btn" href="${escHtml(raw)}" download="${escHtml(baseName(path))}">${escHtml(t('tab.chat.pf.download'))}</a>
      <button type="button" class="btn" data-close>${escHtml(t('common.close'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'pf-prev-h');
  bk.querySelector('.modal').classList.add('pf-modal-wide');
  bk.querySelector('[data-close]').onclick = () => bk.remove();
  const box = bk.querySelector('.pf-preview');
  try {
    const p = await D.assist(scopeUrl(scope, 'files/preview', { path, provider }));
    const link = safeLink(p.link);
    if (link) {
      bk.querySelector('.pf-prev-link').innerHTML =
        `<a class="btn" href="${escHtml(link)}" target="_blank" rel="noopener noreferrer">${escHtml(t('tab.chat.pf.open_nc'))}</a>`;
    }
    const src = p.text_source === 'rag'
      ? ' · ' + t(p.index?.status === 'stale' ? 'tab.chat.pf.text_rag_stale' : 'tab.chat.pf.text_rag',
                  { date: String(p.index?.indexed_at || '').slice(0, 10) })
      : '';
    const meta = `<div class="chat-muted chat-muted--s">${escHtml(normPath(p.path) || path)} · ${escHtml(fmtBytes(p.size))}${escHtml(src)}</div>`;
    if (p.kind === 'image' && inlineImage(p.mime)) {
      box.innerHTML = meta + `<img class="pf-img" alt="${escHtml(p.name || baseName(path))}" src="${escHtml(raw)}">`;
    } else if (typeof p.text === 'string' && p.text) {
      box.innerHTML = meta + '<pre class="pf-text"></pre>'
        + (p.truncated ? `<div class="chat-muted chat-muted--s">${escHtml(t('tab.chat.pf.truncated'))}</div>` : '');
      box.querySelector('.pf-text').textContent = p.text;
    } else {
      box.innerHTML = meta + `<div class="chat-muted">${escHtml(t('tab.chat.pf.no_preview'))}</div>`;
    }
  } catch (e) {
    box.innerHTML = `<div class="chat-error">${escHtml(errText(e))}</div>`;
  }
}

// ── citations and «save answer» ─────────────────────────────────────────────

/** Chips under an answer (`message.citations`, SPEC §21.4). */
export function citationsHtml(m, conv) {
  const chips = citationChips(m?.citations);
  if (!chips.length) return '';
  // the conversation's files API covers its project's folders and its own (SPEC §21.11)
  const cid = conv?.id || '';
  return `<div class="pf-cites" aria-label="${escHtml(t('tab.chat.pf.sources'))}"><span class="chat-muted chat-muted--s">${escHtml(t('tab.chat.pf.sources'))}</span>`
    + chips.map(c => (c.path && cid
      ? `<button type="button" class="pf-cite" data-pf-cite="${escHtml(c.path)}" data-pf-cid="${escHtml(cid)}" data-pf-prov="${escHtml(c.provider)}" title="${escHtml(c.path)}">📄 ${escHtml(c.title)}</button>`
      : (c.link
        ? `<a class="pf-cite" href="${escHtml(c.link)}" target="_blank" rel="noopener noreferrer" title="${escHtml(c.path || c.title)}">📄 ${escHtml(c.title)}</a>`
        : `<span class="pf-cite" title="${escHtml(c.path || c.title)}">📄 ${escHtml(c.title)}</span>`))).join('')
    + '</div>';
}

/** Click routing for chips rendered in the chat log; true if handled. */
export function handleClick(target) {
  const c = target.closest('[data-pf-cite]');
  if (c) { openPreview(scopeOf('conversation', c.dataset.pfCid), c.dataset.pfCite, c.dataset.pfProv || undefined); return true; }
  return false;
}

/** «Salva nella cartella del progetto»: dry run → confirmation → write. */
export async function saveAnswer(conv, msg) {
  const url = `/v1/history/conversations/${encodeURIComponent(conv.id)}/messages/${encodeURIComponent(msg.id)}/save-to-project`;
  let plan;
  try {
    plan = await D.assist(url, { body: { dry_run: true } });
  } catch (e) { D.toast(errText(e)); return; }
  const bk = D.modal(`<h2 id="pf-save-h">${escHtml(t('tab.chat.pf.save_title'))}</h2>
    <form class="chat-form">
      <p>${escHtml(t('tab.chat.pf.save_confirm', { folder: plan.folder || '' }))}</p>
      <label class="chat-field"><span>${escHtml(t('tab.chat.pf.filename'))}</span>
        <input name="filename" maxlength="200" required value="${escHtml(plan.filename || '')}"></label>
      <div class="chat-form-actions">
        <span class="chat-grow"></span>
        <button type="button" class="btn" data-close>${escHtml(t('common.cancel'))}</button>
        <button class="btn btn--primary">${escHtml(t('tab.chat.pf.save_do'))}</button>
      </div>
    </form>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'pf-save-h');
  bk.querySelector('[data-close]').onclick = () => bk.remove();
  bk.querySelector('form').onsubmit = async e => {
    e.preventDefault();
    const filename = String(new FormData(e.target).get('filename') || '').trim();
    try {
      const r = await D.assist(url, { body: { filename: filename || undefined } });
      bk.remove();
      D.toast(t('tab.chat.pf.saved', { name: r.filename || filename, folder: r.folder || plan.folder || '' }));
    } catch (err) { D.toast(errText(err)); }
  };
}
