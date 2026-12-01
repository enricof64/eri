// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The native wiki, as one module (SPEC §806.2 `core:wiki` for the web): tree, reader, editor,
 * backlinks, search, history, trash, templates, daily page, import/export.
 *
 * `mountWiki(el, { project })` is hosted three times and is the same code each time: the Wiki
 * section inside ERI Note (`tabs/note.js`), the full-window `/wiki` page (`wiki.html`), and the Wiki
 * tab of a Work project (`project` set: only that project's pages, SPEC §806.4a). It imports no Note
 * screen; the only host it needs is `opts` (the project filter, a title for empty states).
 */
import { renderMarkdown } from '../chat/markdown.js';
import { escHtml, toast, icon } from '../ui.js';
import { t, d } from '../i18n.js';
import * as M from './model.js';
import * as NF from '../tabs/note-format.js';
import { api, WikiError } from './host.js';

const TOOLS = [
  { fmt: 'bold', icon: 'format_bold', label: 'nwiki.fmt_bold' },
  { fmt: 'italic', icon: 'format_italic', label: 'nwiki.fmt_italic' },
  { fmt: 'h2', icon: 'title', label: 'nwiki.fmt_heading' },
  { fmt: 'bullet', icon: 'format_list_bulleted', label: 'nwiki.fmt_bullet' },
  { fmt: 'check', icon: 'check_box', label: 'nwiki.fmt_check' },
  { fmt: 'code', icon: 'code', label: 'nwiki.fmt_code' },
  { fmt: 'wikilink', icon: 'link', label: 'nwiki.fmt_wikilink' },
];
const FORMATS = {
  bold: (x, s, e) => NF.toggleInline(x, s, e, 'bold'),
  italic: (x, s, e) => NF.toggleInline(x, s, e, 'italic'),
  code: (x, s, e) => NF.toggleInline(x, s, e, 'code'),
  h2: (x, s, e) => NF.setHeading(x, s, e, 2),
  bullet: NF.toggleBullet,
  check: NF.toggleChecklist,
  wikilink: (x, s, e) => ({ text: `${x.slice(0, s)}[[${x.slice(s, e)}]]${x.slice(e)}`, start: s + 2, end: s + 2 + (e - s) }),
};

export function mountWiki(el, opts = {}) {
  const project = opts.project || '';
  const S = {
    wikis: [], cur: null, tree: [], open: new Set(), page: null, mode: 'read', busy: false,
    results: null, query: '', outgoing: [], backlinks: [], mentions: [], rendered: null, versions: [],
    pageIndex: [], templates: [], trash: null, banner: '', draft: '', suggest: [],
  };
  const gone = { v: false };
  el.innerHTML = '';
  const root = document.createElement('section');
  root.className = 'nw';
  root.setAttribute('aria-label', t('nwiki.region'));
  el.appendChild(root);

  const msg = (e) => {
    const k = M.errorKey(e && e.code);
    return k ? t(k) : (e && e.message) || String(e);
  };
  const fail = (e) => { toast(msg(e)); };

  // ── loading ────────────────────────────────────────────────────────────────
  async function boot() {
    root.innerHTML = `<div class="nw-empty" style="grid-column:1/-1">${escHtml(t('nwiki.loading'))}</div>`;
    try {
      S.wikis = await api.wikis();
      if (project) S.wikis = S.wikis.filter(w => w.project_id === project);
    } catch (e) {
      if (e.code === 'wiki.disabled') { root.innerHTML = `<div class="nw-empty" style="grid-column:1/-1">${escHtml(t('nwiki.off'))}</div>`; return; }
      root.innerHTML = `<div class="nw-empty" style="grid-column:1/-1">${escHtml(t('nwiki.load_error', { message: msg(e) }))}</div>`; return;
    }
    const want = M.pageIdFromHash(location.hash);
    if (want) await openPage(want, { quiet: true });
    if (!S.cur && S.wikis.length) await selectWiki(S.wikis[0]);
    draw();
  }

  async function selectWiki(w) {
    S.cur = w;
    S.tree = []; S.trash = null;
    try {
      [S.tree, S.pageIndex, S.templates] = await Promise.all([api.tree(w.space, w.slug), api.pages({ space: w.space, wiki: w.slug }), api.templates(w.space, w.slug)]);
    } catch (e) { fail(e); }
  }

  async function openPage(id, { quiet } = {}) {
    try {
      const p = await api.page(id);
      S.page = p; S.mode = 'read'; S.banner = ''; S.versions = []; S.trash = null; S.results = null;
      const w = S.wikis.find(x => x.space === p.space && x.slug === p.wiki);
      if (w && (!S.cur || S.cur.slug !== w.slug || S.cur.space !== w.space)) await selectWiki(w);
      for (const k of M.ancestorKeys(S.tree, id)) S.open.add(k);
      const [out, back, ment, rend] = await Promise.all([
        api.outgoing(id).catch(() => []), api.backlinks(id).catch(() => []), api.mentions(id).catch(() => []),
        /!\[\[/.test(p.body) ? api.render(id).catch(() => null) : Promise.resolve(null)]);
      S.outgoing = out; S.backlinks = back; S.mentions = ment; S.rendered = rend;
      if (location.hash !== M.pageHash(id)) { try { history.replaceState(null, '', M.pageHash(id)); } catch { /* ok */ } }
      if (!quiet) draw();
    } catch (e) { if (!quiet) fail(e); else { S.page = null; } }
  }

  // ── drawing ────────────────────────────────────────────────────────────────
  function draw() {
    if (gone.v) return;
    root.classList.toggle('nw-reading', !!S.page);
    root.innerHTML = `
      <nav class="nw-side" aria-label="${escHtml(t('nwiki.tree_label'))}">${sideHtml()}</nav>
      <article class="nw-main" id="nw-main">${mainHtml()}</article>
      <aside class="nw-aside" aria-label="${escHtml(t('nwiki.aside_label'))}">${asideHtml()}</aside>`;
    afterDraw();
  }

  function sideHtml() {
    const groups = M.groupWikis(S.wikis);
    const names = { server: t('nwiki.section_server'), home: t('nwiki.section_home'), other: t('nwiki.section_rest') };
    let html = `<div class="nw-search"><label class="visually-hidden" for="nw-q">${escHtml(t('nwiki.search_label'))}</label>
      <input id="nw-q" type="search" value="${escHtml(S.query)}" placeholder="${escHtml(t('nwiki.search_ph'))}" autocomplete="off">
      <button type="button" class="btn" data-act="new" title="${escHtml(t('nwiki.new_page'))}" aria-label="${escHtml(t('nwiki.new_page'))}">${icon('add', { size: 16 })}</button></div>`;
    if (S.query.trim() && S.results) {
      html += S.results.length
        ? `<ul class="nw-tree">${S.results.map(h => `<li><button type="button" class="nw-row" data-act="open" data-id="${escHtml(h.id)}"><span>${escHtml(h.title)}</span></button><div class="nw-crumbs">${escHtml(h.snippet || '')}</div></li>`).join('')}</ul>`
        : `<div class="nw-empty">${escHtml(t('nwiki.no_results'))}</div>`;
      return html;
    }
    if (!S.wikis.length) return html + `<div class="nw-empty">${escHtml(t('nwiki.no_wikis'))}</div><button type="button" class="btn btn--primary" data-act="new-wiki">${escHtml(t('nwiki.new_wiki'))}</button>`;
    for (const g of groups) {
      const title = g.title || names[g.id] || g.id;
      html += `<div class="nw-group-title">${escHtml(title)}</div>`;
      for (const w of g.wikis) {
        const on = S.cur && S.cur.slug === w.slug && S.cur.space === w.space;
        html += `<button type="button" class="nw-wiki" data-act="wiki" data-space="${escHtml(w.space)}" data-slug="${escHtml(w.slug)}" aria-current="${on ? 'true' : 'false'}">${icon(w.kind === 'server' ? 'dns' : w.kind === 'home' ? 'home' : 'menu_book', { size: 16 })}<span>${escHtml(w.title)}</span></button>`;
        if (on) html += treeHtml();
      }
    }
    html += `<div class="nw-group-title"></div><button type="button" class="btn" data-act="new-wiki">${escHtml(t('nwiki.new_wiki'))}</button>`;
    if (S.cur) html += ` <button type="button" class="btn" data-act="trash">${escHtml(t('nwiki.trash'))}</button>`;
    return html;
  }

  function treeHtml() {
    const rows = M.flattenTree(S.tree, S.open);
    if (!rows.length) return `<div class="nw-empty">${escHtml(t('nwiki.empty_wiki'))}</div>`;
    return `<ul class="nw-tree" role="tree" id="nw-tree">${rows.map(r => {
      const sel = r.node.id && S.page && S.page.id === r.node.id;
      return `<li role="treeitem" ${r.hasKids ? `aria-expanded="${r.open}"` : ''} aria-selected="${!!sel}" aria-level="${r.depth + 1}">
        <div class="nw-row" style="padding-left:${6 + r.depth * 14}px" tabindex="0" data-act="${r.node.id ? 'open' : 'fold'}" data-id="${escHtml(r.node.id || '')}" data-key="${escHtml(r.key)}">
          <span class="nw-toggle" data-act="fold" data-key="${escHtml(r.key)}">${r.hasKids ? (r.open ? '▾' : '▸') : ''}</span><span>${escHtml(r.node.title)}</span></div></li>`;
    }).join('')}</ul>`;
  }

  function mainHtml() {
    if (S.trash) return trashHtml();
    if (!S.page) return `<div class="nw-empty">${escHtml(t(S.wikis.length ? 'nwiki.pick' : 'nwiki.no_wikis'))}</div>`;
    const p = S.page;
    const w = S.wikis.find(x => x.space === p.space && x.slug === p.wiki) || {};
    const can = w.writable !== false;
    const crumbs = M.breadcrumbs(S.tree, p.id).slice(0, -1).map(b => b.id
      ? `<a href="${escHtml(M.pageHash(b.id))}">${escHtml(b.title)}</a>` : escHtml(b.title)).join(' / ');
    const chipsHtml = [...p.tags.map(x => `#${x}`), ...(p.type ? [p.type] : []), ...(p.status ? [p.status] : [])]
      .map(x => `<span class="nw-chip">${escHtml(x)}</span>`).join('');
    const headHtml = `<div class="nw-head">
      <button type="button" class="btn" data-act="back-list">${icon('arrow_back', { size: 16 })}${escHtml(t('nwiki.back'))}</button>
      <span class="nw-crumbs">${escHtml(w.title || '')}${crumbs ? ' / ' + crumbs : ''}</span>
      <span style="flex:1"></span>
      ${can ? `<button type="button" class="btn" data-act="edit">${escHtml(t('nwiki.edit'))}</button>
      <button type="button" class="btn" data-act="child">${escHtml(t('nwiki.new_child'))}</button>
      <button type="button" class="btn" data-act="daily">${escHtml(t('nwiki.daily'))}</button>` : ''}
      <button type="button" class="btn" data-act="history">${escHtml(t('nwiki.history'))}</button>
      ${can ? `<button type="button" class="btn" data-act="move">${escHtml(t('nwiki.move'))}</button>
      <button type="button" class="btn" data-act="delete">${escHtml(t('nwiki.delete'))}</button>` : ''}</div>`;
    if (S.mode === 'edit') return headHtml + editorHtml(p);
    if (S.mode === 'history') return headHtml + historyHtml(p);
    const body = S.rendered ? S.rendered.body : p.body;
    return `${headHtml}<h1 class="nw-title">${escHtml(p.title)}</h1><div class="nw-chips">${chipsHtml}</div>
      ${S.banner ? `<div class="nw-banner" role="status">${escHtml(S.banner)}</div>` : ''}
      <div class="chat-md nw-body" id="nw-body">${renderMarkdown(M.linkify(body, S.outgoing))}</div>`;
  }

  function editorHtml(p) {
    return `<div class="nw-editor">
      <label class="visually-hidden" for="nw-title-in">${escHtml(t('nwiki.title_label'))}</label>
      <input id="nw-title-in" class="nw-title" value="${escHtml(p.title)}" maxlength="200">
      ${S.banner ? `<div class="nw-banner" role="alert">${escHtml(S.banner)}</div>` : ''}
      <div class="nw-bar" role="toolbar" aria-label="${escHtml(t('nwiki.fmt_toolbar'))}">${TOOLS.map(x => `<button type="button" class="btn" data-fmt="${x.fmt}" aria-label="${escHtml(t(x.label))}" title="${escHtml(t(x.label))}">${icon(x.icon, { size: 16 })}</button>`).join('')}</div>
      <label class="visually-hidden" for="nw-text">${escHtml(t('nwiki.text_label'))}</label>
      <textarea id="nw-text" spellcheck="true">${escHtml(S.draft)}</textarea>
      <ul class="nw-suggest" id="nw-suggest" role="listbox" ${S.suggest.length ? '' : 'hidden'}>${S.suggest.map(s => `<li><button type="button" role="option" data-act="pick-link" data-title="${escHtml(s.title)}">${escHtml(s.title)}${s.via ? ` <span class="nw-crumbs">(${escHtml(s.via)})</span>` : ''}</button></li>`).join('')}</ul>
      <label>${escHtml(t('nwiki.tags_label'))} <input id="nw-tags-in" value="${escHtml(p.tags.join(', '))}"></label>
      <div class="nw-head"><button type="button" class="btn" data-act="cancel">${escHtml(t('common.cancel'))}</button>
        <button type="button" class="btn btn--primary" data-act="save" ${S.busy ? 'disabled' : ''}>${escHtml(t('common.save'))}</button></div></div>`;
  }

  function historyHtml(p) {
    return `<h1 class="nw-title">${escHtml(p.title)} — ${escHtml(t('nwiki.history'))}</h1>
      <ul class="nw-card">${S.versions.map(v => `<li><button type="button" class="btn" data-act="diff" data-vid="${v.id}">${escHtml(d(new Date(v.at * 1000)))} · r${v.rev} · ${escHtml(v.source)}${v.conflict ? ' · ' + escHtml(t('nwiki.conflict_copy')) : ''}</button>
        <button type="button" class="btn" data-act="restore-version" data-vid="${v.id}">${escHtml(t('nwiki.restore'))}</button></li>`).join('')}</ul>
      <pre class="nw-diff" id="nw-diff" aria-live="polite"></pre>`;
  }

  function trashHtml() {
    return `<h1 class="nw-title">${escHtml(t('nwiki.trash'))}</h1><p class="nw-crumbs">${escHtml(t('nwiki.trash_note'))}</p>
      ${S.trash.length ? `<ul class="nw-card">${S.trash.map(x => `<li>${escHtml(x.title)} <button type="button" class="btn" data-act="restore-page" data-id="${escHtml(x.id)}">${escHtml(t('nwiki.restore'))}</button></li>`).join('')}</ul>` : `<div class="nw-empty">${escHtml(t('nwiki.trash_empty'))}</div>`}`;
  }

  function asideHtml() {
    if (!S.page) return '';
    const p = S.page;
    const heads = [...String(p.body).matchAll(/^(#{1,4})\s+(.+)$/gm)].slice(0, 30);
    const unresolved = S.outgoing.filter(l => !l.resolved && l.kind === 'link');
    const listHtml = (items, fn) => { const itemsHtml = items.map(fn).join(''); return (items.length ? `<ul>${itemsHtml}</ul>` : `<div class="nw-crumbs">${escHtml(t('nwiki.none'))}</div>`); };
    const outlineHtml = heads.length
      ? `<div class="nw-card"><h3>${escHtml(t('nwiki.outline'))}</h3>${listHtml(heads, m => `<li style="padding-left:${escHtml(String((m[1].length - 1) * 10))}px">${escHtml(m[2])}</li>`)}</div>` : '';
    const backHtml = listHtml(S.backlinks, b => `<li><a href="${escHtml(M.pageHash(b.id))}">${escHtml(b.title)}</a><div class="nw-crumbs">${escHtml(b.snippet || '')}</div></li>`);
    const mentionHtml = listHtml(S.mentions, m => `<li><a href="${escHtml(M.pageHash(m.id))}">${escHtml(m.title)}</a><div class="nw-crumbs">${escHtml(m.snippet || '')}</div><button type="button" class="btn" data-act="link-mention" data-src="${escHtml(m.id)}" data-text="${escHtml(m.text)}">${escHtml(t('nwiki.make_link'))}</button></li>`);
    const todoHtml = unresolved.length
      ? `<div class="nw-card"><h3>${escHtml(t('nwiki.unresolved'))}</h3>${listHtml(unresolved, l => `<li><a href="#wp-new/${escHtml(encodeURIComponent(l.target_text))}">${escHtml(l.target_text)}</a></li>`)}</div>` : '';
    const propsHtml = listHtml(Object.entries(p.props || {}), ([k, v]) => `<li>${escHtml(k)}: ${escHtml(String(v))}</li>`);
    return `
      ${outlineHtml}
      <div class="nw-card"><h3>${escHtml(t('nwiki.backlinks'))} (${escHtml(String(S.backlinks.length))})</h3>${backHtml}</div>
      <div class="nw-card"><h3>${escHtml(t('nwiki.mentions'))} (${escHtml(String(S.mentions.length))})</h3>${mentionHtml}</div>
      ${todoHtml}
      <div class="nw-card"><h3>${escHtml(t('nwiki.properties'))}</h3>${propsHtml}
        <div class="nw-crumbs">${escHtml(t('nwiki.updated'))}: ${escHtml(d(new Date(p.updated * 1000)))}</div></div>`;
  }

  // ── events ─────────────────────────────────────────────────────────────────
  let searchTimer = 0;
  const doSearch = (q) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(async () => {
      S.query = q;
      if (!q.trim()) { S.results = null; draw(); return; }
      try { S.results = await api.search({ q, project }); } catch (e) { S.results = []; fail(e); }
      draw(); const inp = root.querySelector('#nw-q'); if (inp) { inp.focus(); inp.setSelectionRange(q.length, q.length); }
    }, 250);
  };

  function afterDraw() {
    const q = root.querySelector('#nw-q');
    if (q) q.addEventListener('input', () => doSearch(q.value));
    const ta = root.querySelector('#nw-text');
    if (ta) {
      ta.addEventListener('input', () => { S.draft = ta.value; suggestFor(ta); });
      ta.addEventListener('keydown', (ev) => { if ((ev.metaKey || ev.ctrlKey) && ev.key === 's') { ev.preventDefault(); save(); } });
    }
    const body = root.querySelector('#nw-body');
    if (body) body.addEventListener('click', (ev) => {
      const a = ev.target.closest('a[href^="#wp"]');
      if (!a) return;
      ev.preventDefault();
      const href = a.getAttribute('href');
      const id = M.pageIdFromHash(href);
      if (id) openPage(id); else { const title = M.newTitleFromHref(href); if (title) createPage({ title }); }
    });
    root.querySelectorAll('#nw-tree [role=treeitem] .nw-row').forEach((row) => {
      row.addEventListener('keydown', (ev) => {
        const li = row.parentElement;
        if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); row.click(); }
        else if (ev.key === 'ArrowRight' && li.getAttribute('aria-expanded') === 'false') { S.open.add(row.dataset.key); draw(); }
        else if (ev.key === 'ArrowLeft' && li.getAttribute('aria-expanded') === 'true') { S.open.delete(row.dataset.key); draw(); }
        else if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
          ev.preventDefault();
          const all = [...root.querySelectorAll('#nw-tree .nw-row')];
          const next = all[all.indexOf(row) + (ev.key === 'ArrowDown' ? 1 : -1)];
          if (next) next.focus();
        } else if (ev.key === 'Home' || ev.key === 'End') {
          ev.preventDefault();
          const all = [...root.querySelectorAll('#nw-tree .nw-row')];
          (ev.key === 'Home' ? all[0] : all[all.length - 1]).focus();
        }
      });
    });
  }

  function suggestFor(ta) {
    const before = ta.value.slice(0, ta.selectionStart);
    const m = /\[\[([^\[\]\n|#]*)$/.exec(before);
    S.suggest = m ? M.suggestLinks(S.pageIndex, m[1]) : [];
    const box = root.querySelector('#nw-suggest');
    if (!box) return;
    box.hidden = !S.suggest.length;
    box.innerHTML = S.suggest.map(s => `<li><button type="button" role="option" data-act="pick-link" data-title="${escHtml(s.title)}">${escHtml(s.title)}${s.via ? ` <span class="nw-crumbs">(${escHtml(s.via)})</span>` : ''}</button></li>`).join('');
  }

  function insertLink(title) {
    const ta = root.querySelector('#nw-text');
    if (!ta) return;
    const pos = ta.selectionStart;
    const before = ta.value.slice(0, pos).replace(/\[\[[^\[\]\n|#]*$/, '');
    ta.value = `${before}[[${title}]]${ta.value.slice(pos)}`;
    S.draft = ta.value; S.suggest = [];
    const caret = before.length + title.length + 4;
    ta.focus(); ta.setSelectionRange(caret, caret); suggestFor(ta);
  }

  async function createPage(extra = {}) {
    if (!S.cur) { toast(t('nwiki.no_wikis')); return; }
    const title = extra.title || (window.prompt(t('nwiki.ask_title'), '') || '').trim();
    if (!title) return;
    const names = S.templates.map(x => x.name);
    let template = extra.template || '';
    if (!template && !extra.title && names.length) {
      const pick = (window.prompt(t('nwiki.ask_template', { names: names.join(', ') }), '') || '').trim();
      if (names.includes(pick)) template = pick;
    }
    try {
      const p = await api.createPage({ space: S.cur.space, wiki: S.cur.slug, title, template: template || undefined,
        parent: extra.parent || undefined, project_id: project || undefined });
      await selectWiki(S.cur);
      await openPage(p.id);
      if (!template) { S.mode = 'edit'; S.draft = S.page.body; draw(); }
    } catch (e) { fail(e); }
  }

  async function save() {
    const ta = root.querySelector('#nw-text');
    const title = (root.querySelector('#nw-title-in') || {}).value || S.page.title;
    const tags = ((root.querySelector('#nw-tags-in') || {}).value || '').split(',').map(x => x.trim()).filter(Boolean);
    S.draft = ta ? ta.value : S.draft;
    S.busy = true;
    try {
      const p = await api.savePage(S.page.id, S.page.rev, { title, body: S.draft, tags });
      S.page = p; S.mode = 'read'; S.banner = ''; S.busy = false;
      await selectWiki(S.cur);
      await openPage(p.id);
    } catch (e) {
      S.busy = false;
      if (e.status === 412 || e.status === 409) {
        const cur = e.extra && e.extra.page;
        S.banner = t(e.status === 412 ? 'nwiki.err_stale' : 'nwiki.err_conflict');
        if (cur) S.page = { ...S.page, rev: cur.rev, tags: cur.tags };            // the person's text stays in the box
      } else fail(e);
      draw();
    }
  }

  root.addEventListener('click', async (ev) => {
    const fmtBtn = ev.target.closest('[data-fmt]');
    if (fmtBtn) {
      const ta = root.querySelector('#nw-text');
      const r = FORMATS[fmtBtn.dataset.fmt](ta.value, ta.selectionStart, ta.selectionEnd);
      if (r) { ta.value = r.text; S.draft = r.text; ta.focus(); ta.setSelectionRange(r.start, r.end); }
      return;
    }
    const el2 = ev.target.closest('[data-act]');
    if (!el2) return;
    const act = el2.dataset.act;
    try {
      if (act === 'open') { if (el2.dataset.id) await openPage(el2.dataset.id); }
      else if (act === 'fold') { const k = el2.dataset.key; if (S.open.has(k)) S.open.delete(k); else S.open.add(k); draw(); }
      else if (act === 'wiki') { await selectWiki(S.wikis.find(w => w.space === el2.dataset.space && w.slug === el2.dataset.slug)); S.page = null; draw(); }
      else if (act === 'new') await createPage();
      else if (act === 'child') await createPage({ parent: S.page.id });
      else if (act === 'new-wiki') await newWiki();
      else if (act === 'back-list') { S.page = null; S.mode = 'read'; draw(); }
      else if (act === 'edit') { S.draft = S.page.body; S.mode = 'edit'; S.banner = ''; draw(); }
      else if (act === 'cancel') { S.mode = 'read'; S.banner = ''; draw(); }
      else if (act === 'save') await save();
      else if (act === 'pick-link') insertLink(el2.dataset.title);
      else if (act === 'delete') {
        if (!window.confirm(t('nwiki.confirm_delete', { title: S.page.title }))) return;
        await api.deletePage(S.page.id); S.page = null; await selectWiki(S.cur); toast(t('nwiki.deleted')); draw();
      } else if (act === 'move') {
        const rows = M.flattenTree(S.tree, new Set(M.flattenTree(S.tree, new Set()).map(r => r.key)));
        const titles = rows.filter(r => r.node.id && r.node.id !== S.page.id).map(r => r.node.title);
        const pick = (window.prompt(t('nwiki.ask_parent', { names: titles.slice(0, 40).join(', ') }), '') || '').trim();
        const parent = rows.find(r => r.node.id && r.node.title === pick);
        if (!pick) return;
        await api.movePage(S.page.id, parent ? { parent: parent.node.id } : { root: true });
        await selectWiki(S.cur); await openPage(S.page.id);
      } else if (act === 'history') { S.versions = await api.versions(S.page.id); S.mode = 'history'; draw(); }
      else if (act === 'diff') {
        const out = await api.diff(S.page.id, el2.dataset.vid);
        const pre = root.querySelector('#nw-diff');
        pre.innerHTML = out.diff.split('\n').map(l => `<span class="${escHtml(l.startsWith('+') ? 'add' : l.startsWith('-') ? 'del' : '')}">${escHtml(l)}</span>`).join('\n');
      } else if (act === 'restore-version') {
        S.page = await api.restoreVersion(S.page.id, el2.dataset.vid); toast(t('nwiki.restored')); await openPage(S.page.id);
      } else if (act === 'trash') { S.trash = await api.trash(S.cur.space, S.cur.slug); S.page = null; draw(); }
      else if (act === 'restore-page') { const p = await api.restorePage(el2.dataset.id); S.trash = null; await selectWiki(S.cur); await openPage(p.id); }
      else if (act === 'daily') { const p = await api.daily(S.cur.space, S.cur.slug, ''); await selectWiki(S.cur); await openPage(p.id); }
      else if (act === 'link-mention') {
        await api.linkMention(el2.dataset.src, S.page.id, el2.dataset.text); toast(t('nwiki.linked')); await openPage(S.page.id);
      }
    } catch (e) { fail(e); }
  });

  async function newWiki() {
    const title = (window.prompt(t('nwiki.ask_wiki_title'), '') || '').trim();
    if (!title) return;
    const slug = title.toLowerCase().normalize('NFKD').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 40) || 'wiki';
    const kind = (window.prompt(t('nwiki.ask_kind'), 'custom') || 'custom').trim();
    try {
      const st = await api.status();
      const space = (project && (opts.space || (S.wikis[0] || {}).space)) || st.personal_space;
      if (!space) { toast(t('nwiki.err_forbidden')); return; }
      const w = await api.createWiki({ space, slug, title, kind: space.startsWith('ws_') ? 'work-project' : kind, project_id: project || undefined });
      S.wikis = await api.wikis(); if (project) S.wikis = S.wikis.filter(x => x.project_id === project);
      await selectWiki(S.wikis.find(x => x.slug === w.slug && x.space === w.space) || w); draw();
    } catch (e) { fail(e); }
  }

  const onHash = () => { const id = M.pageIdFromHash(location.hash); if (id && (!S.page || S.page.id !== id)) openPage(id); };
  window.addEventListener('hashchange', onHash);
  boot();
  return { destroy() { gone.v = true; window.removeEventListener('hashchange', onHash); }, refresh: boot, WikiError };
}
