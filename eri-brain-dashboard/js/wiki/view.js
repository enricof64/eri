// SPDX-License-Identifier: MPL-2.0
/**
 * The native wiki, as one module (SPEC §806.2 `core:wiki` for the web): tree, reader, editor,
 * backlinks, search, history, trash, templates, daily page, import/export.
 *
 * `mountWiki(el, { project })` is hosted three times and is the same code each time: the Wiki
 * Wiki tab of the dashboard (`tabs/wiki.js`; ERI Note has it on the phones only), the full-window `/wiki` page (`wiki.html`), and the Wiki
 * tab of a Work project (`project` set: only that project's pages, SPEC §806.4a). It imports no Note
 * screen; the only host it needs is `opts` (the project filter, a title for empty states).
 */
import { renderMarkdown } from '../chat/markdown.js';
import { escHtml, toast, toastAction, icon } from '../ui.js';
import { t, d } from '../i18n.js';
import * as M from './model.js';
import * as E from './md-edit.js';
import { api, WikiError } from './host.js';
import * as D from './dialogs.js';
import { openShare } from './share.js';
import { BASE } from '../chat/client.js';

const TOOLS = [
  { fmt: 'bold', icon: 'format_bold', label: 'nwiki.fmt_bold' },
  { fmt: 'italic', icon: 'format_italic', label: 'nwiki.fmt_italic' },
  { fmt: 'code', icon: 'code', label: 'nwiki.fmt_code' },
  { fmt: 'codeblock', icon: 'data_object', label: 'nwiki.fmt_codeblock' },
  { fmt: 'heading', icon: 'title', label: 'nwiki.fmt_heading_cycle' },
  { fmt: 'bullet', icon: 'format_list_bulleted', label: 'nwiki.fmt_bullet' },
  { fmt: 'numbered', icon: 'format_list_numbered', label: 'nwiki.fmt_numbered' },
  { fmt: 'check', icon: 'check_box', label: 'nwiki.fmt_check' },
  { fmt: 'quote', icon: 'format_quote', label: 'nwiki.fmt_quote' },
  { fmt: 'link', icon: 'link', label: 'nwiki.fmt_link' },
  { fmt: 'wikilink', icon: 'add_link', label: 'nwiki.fmt_wikilink' },
  { act: 'image', icon: 'image', label: 'nwiki.fmt_image' },
];
const FORMATS = {
  bold: (x, s, e) => E.bold(x, s, e),
  italic: (x, s, e) => E.italic(x, s, e),
  code: (x, s, e) => E.inlineCode(x, s, e),
  codeblock: (x, s, e) => E.toggleCodeBlock(x, s, e),
  heading: (x, s, e) => E.toggleHeading(x, s, e),
  bullet: (x, s, e) => E.bullet(x, s, e),
  numbered: (x, s, e) => E.numbered(x, s, e),
  check: (x, s, e) => E.checklist(x, s, e),
  quote: (x, s, e) => E.quote(x, s, e),
  link: (x, s, e) => E.link(x, s, e),
  wikilink: (x, s, e) => E.insertWikilink(x, s, e),
};
const RECENT_KEY = 'eri.wiki.recent';
const loadRecent = () => {
  try { const v = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]'); return Array.isArray(v) ? v.filter(x => x && x.id).slice(0, 8) : []; } catch { return []; }
};
const saveRecent = (list) => { try { localStorage.setItem(RECENT_KEY, JSON.stringify(list)); } catch { /* private mode: no recent list */ } };
const PIN_KEY = 'eri.wiki.pins', WRAP_KEY = 'eri.wiki.wrap';
const loadPins = () => {
  try { const v = JSON.parse(localStorage.getItem(PIN_KEY) || '[]'); return Array.isArray(v) ? v.filter(x => x && x.id).slice(0, 20) : []; } catch { return []; }
};
const savePins = (list) => { try { localStorage.setItem(PIN_KEY, JSON.stringify(list)); } catch { /* private mode: pins last for the session */ } };
const wrapOn = () => { try { return localStorage.getItem(WRAP_KEY) === '1'; } catch { return false; } };
const setWrap = (v) => { try { localStorage.setItem(WRAP_KEY, v ? '1' : '0'); } catch { /* ok */ } };
const isWide = () => { try { return window.matchMedia('(min-width: 900px)').matches; } catch { return false; } };
const LIST_LINE = /^\s*(?:[-*+] |\d{1,9}[.)] )/;

export function mountWiki(el, opts = {}) {
  const project = opts.project || '';
  const S = {
    wikis: [], cur: null, tree: [], open: new Set(), page: null, mode: 'read', busy: false,
    results: null, query: '', outgoing: [], backlinks: [], mentions: [], rendered: null, versions: [],
    pageIndex: [], templates: [], trash: null, banner: '', draft: '', suggest: [], suggestAt: 0,
    recent: loadRecent(), pins: loadPins(), preview: false, draftFor: '', crumbsOpen: false,
    scope: 'wiki', searching: false, loadError: '', focusTitle: false,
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
  /** A message with an Undo button (the shared toastAction): a delete is never final the moment it happens. */
  const toastUndo = (text, undo) => toastAction(text, t('nwiki.undo'), () => { undo().catch(fail); });
  // ── loading ────────────────────────────────────────────────────────────────
  async function boot() {
    root.innerHTML = skeletonHtml();
    S.loadError = '';
    try {
      S.wikis = await api.wikis();
      if (project) S.wikis = S.wikis.filter(w => w.project_id === project);
    } catch (e) {
      if (e.code === 'wiki.disabled') { root.innerHTML = `<div class="nw-empty" style="grid-column:1/-1">${escHtml(t('nwiki.off'))}</div>`; return; }
      root.innerHTML = `<div class="nw-empty nw-error" role="alert" style="grid-column:1/-1">${icon('error', { size: 20 })}<p>${escHtml(t('nwiki.load_error', { message: msg(e) }))}</p><button type="button" class="btn" data-act="retry">${escHtml(t('nwiki.retry'))}</button></div>`; return;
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
      S.page = p; S.mode = 'read'; S.banner = ''; S.versions = []; S.trash = null; S.results = null; S.crumbsOpen = false;
      const w = S.wikis.find(x => x.space === p.space && x.slug === p.wiki);
      if (w && (!S.cur || S.cur.slug !== w.slug || S.cur.space !== w.space)) await selectWiki(w);
      for (const k of M.ancestorKeys(S.tree, id)) S.open.add(k);
      const [out, back, ment, rend] = await Promise.all([
        api.outgoing(id).catch(() => []), api.backlinks(id).catch(() => []), api.mentions(id).catch(() => []),
        /!\[\[/.test(p.body) ? api.render(id).catch(() => null) : Promise.resolve(null)]);
      S.outgoing = out; S.backlinks = back; S.mentions = ment; S.rendered = rend;
      if (location.hash !== M.pageHash(id)) { try { history.replaceState(null, '', M.pageHash(id)); } catch { /* ok */ } }
      S.recent = M.pushRecent(S.recent, { id, title: p.title }, 8); saveRecent(S.recent);
      if (M.isPinned(S.pins, id)) { S.pins = M.retitle(S.pins, id, p.title); savePins(S.pins); }
      S.focusTitle = !quiet;
      if (!quiet) draw();
    } catch (e) {
      if (e && e.code === 'wiki.not_found') {
        S.recent = S.recent.filter(x => x.id !== id); saveRecent(S.recent);
        if (M.isPinned(S.pins, id)) { S.pins = S.pins.filter(x => x.id !== id); savePins(S.pins); }
      }
      if (!quiet) fail(e); else { S.page = null; }
    }
  }

  // ── drawing ────────────────────────────────────────────────────────────────
  function draw() {
    if (gone.v) return;
    root.classList.toggle('nw-reading', !!S.page);
    root.classList.toggle('nw-editing', S.mode === 'edit');
    root.innerHTML = `
      <nav class="nw-side" aria-label="${escHtml(t('nwiki.tree_label'))}">${sideHtml()}</nav>
      <article class="nw-main" id="nw-main">${mainHtml()}</article>
      <aside class="nw-aside" aria-label="${escHtml(t('nwiki.aside_label'))}">${asideHtml()}</aside>`;
    afterDraw();
  }

  function skeletonHtml() {
    const bar = (w) => `<span class="nw-skel" style="width:${Number(w)}%"></span>`;
    const sideHtml = [70, 55, 62, 48, 58, 40].map(bar).join('');
    const mainHtml = bar(45) + [100, 96, 92, 98, 60].map(bar).join('');
    return `<div class="nw-loading" role="status" aria-live="polite" aria-label="${escHtml(t('nwiki.loading'))}" style="grid-column:1/-1">
      <div class="nw-skel-col">${sideHtml}</div>
      <div class="nw-skel-col nw-skel-main">${mainHtml}</div></div>`;
  }

  /** A text with the search terms marked: every piece is escaped on its own, the marks are ours. */
  function markedHtml(text) {
    return M.splitHits(text, M.searchTerms(S.query)).map(x => (x.hit ? '<mark>' + escHtml(x.t) + '</mark>' : escHtml(x.t))).join('');
  }

  function resultsHtml() {
    if (S.searching && !S.results) return `<div class="nw-empty" role="status">${escHtml(t('nwiki.searching'))}</div>`;
    const list = S.results || [];
    const scopeHtml = S.cur
      ? `<div class="nw-scope" role="group" aria-label="${escHtml(t('nwiki.scope_label'))}">
          <button type="button" data-act="scope" data-scope="wiki" aria-pressed="${S.scope === 'wiki'}">${escHtml(S.cur.title || t('nwiki.scope_this'))}</button>
          <button type="button" data-act="scope" data-scope="all" aria-pressed="${S.scope === 'all'}">${escHtml(t('nwiki.scope_all'))}</button></div>` : '';
    const hitHtml = (h) => {
      const titleHtml = markedHtml(h.title), snipMarkedHtml = h.snippet ? markedHtml(h.snippet) : '';
      const snipHtml = snipMarkedHtml ? `<span class="nw-hit-snip">${snipMarkedHtml}</span>` : '';
      return `<li><button type="button" class="nw-hit" data-act="open" data-id="${escHtml(h.id)}"><span class="nw-hit-title">${titleHtml}</span>
          <span class="nw-hit-place">${escHtml(M.hitPlace(h, S.wikis))}</span>${snipHtml}</button></li>`;
    };
    const hitsHtml = list.map(hitHtml).join('');
    const body = list.length
      ? `<p class="nw-crumbs" role="status">${escHtml(t('nwiki.n_results', { n: list.length }))}</p><ul class="nw-hits">${hitsHtml}</ul>`
      : `<div class="nw-empty" role="status">${icon('search', { size: 20 })}<p>${escHtml(t('nwiki.no_results'))}</p>${S.scope === 'wiki' && S.wikis.length > 1 ? `<button type="button" class="btn" data-act="scope" data-scope="all">${escHtml(t('nwiki.search_everywhere'))}</button>` : ''}</div>`;
    return scopeHtml + body;
  }

  function miniList(items, act) {
    return '<ul class="nw-recent">' + items.map(r => '<li><button type="button" class="nw-row" data-act="' + act + '" data-id="' + escHtml(r.id) + '">' + icon('description', { size: 16 }) + '<span>' + escHtml(r.title) + '</span></button></li>').join('') + '</ul>';
  }

  const KIND_KEYS = {
  custom: ['nwiki.kind_custom', 'nwiki.kind_custom_hint'], server: ['nwiki.kind_server', 'nwiki.kind_server_hint'],
  home: ['nwiki.kind_home', 'nwiki.kind_home_hint'], product: ['nwiki.kind_product', 'nwiki.kind_product_hint'],
  reference: ['nwiki.kind_reference', 'nwiki.kind_reference_hint'],
};
const SLASH_KEYS = {
  h1: 'nwiki.slash_h1', h2: 'nwiki.slash_h2', h3: 'nwiki.slash_h3', bullet: 'nwiki.slash_bullet', numbered: 'nwiki.slash_numbered',
  task: 'nwiki.slash_task', quote: 'nwiki.slash_quote', code: 'nwiki.slash_code', table: 'nwiki.slash_table', image: 'nwiki.slash_image',
  link: 'nwiki.slash_link', callout: 'nwiki.slash_callout', rule: 'nwiki.slash_rule', date: 'nwiki.slash_date',
};
const TPL_KEYS = { note: 'nwiki.tpl_note', runbook: 'nwiki.tpl_runbook', meeting: 'nwiki.tpl_meeting', decision: 'nwiki.tpl_decision', daily: 'nwiki.tpl_daily' };
const KIND_ICON = { server: 'terminal', home: 'home', reference: 'menu_book', 'work-project': 'work' };

  function sideHtml() {
    const groups = M.groupWikis(S.wikis);
    const names = { server: t('nwiki.section_server'), home: t('nwiki.section_home'), other: t('nwiki.section_rest'), reference: t('nwiki.section_reference') };
    let html = `<div class="nw-search"><label class="visually-hidden" for="nw-q">${escHtml(t('nwiki.search_label'))}</label>
      <input id="nw-q" type="search" value="${escHtml(S.query)}" placeholder="${escHtml(t('nwiki.search_ph'))}" autocomplete="off">
      <button type="button" class="btn" data-act="quick" title="${escHtml(t('nwiki.qs_title'))}" aria-label="${escHtml(t('nwiki.qs_title'))}" aria-keyshortcuts="Control+K Meta+K">${icon('search', { size: 16 })}</button>
      ${M.canCreateIn(S.cur) ? `<button type="button" class="btn" data-act="new" title="${escHtml(t('nwiki.new_page'))}" aria-label="${escHtml(t('nwiki.new_page'))}">${icon('add', { size: 16 })}</button>` : ''}</div>`;
    if (S.query.trim()) return html + '<div id="nw-results">' + resultsHtml() + '</div>';
    if (S.pins.length) html += '<div class="nw-group-title">' + escHtml(t('nwiki.pinned')) + '</div>' + miniList(S.pins, 'open');
    const recent = S.recent.filter(r => !M.isPinned(S.pins, r.id)).slice(0, 5);
    if (recent.length) html += '<div class="nw-group-title">' + escHtml(t('nwiki.recent')) + '</div>' + miniList(recent, 'open');
    if (!S.wikis.length) return html + `<div class="nw-empty">${icon('menu_book', { size: 24 })}<p>${escHtml(t('nwiki.no_wikis'))}</p></div><button type="button" class="btn btn--primary" data-act="new-wiki">${escHtml(t('nwiki.new_wiki'))}</button>`;
    for (const g of groups) {
      const title = g.title || names[g.id] || g.id;
      html += `<div class="nw-group nw-group-${g.muted ? 'muted' : 'live'}"><div class="nw-group-title">${escHtml(title)}</div>`;
      for (const w of g.wikis) {
        const on = S.cur && S.cur.slug === w.slug && S.cur.space === w.space;
        const ref = M.isReference(w);
        html += `<button type="button" class="nw-wiki${ref ? ' is-reference' : ''}" data-act="wiki" data-space="${escHtml(w.space)}" data-slug="${escHtml(w.slug)}" aria-current="${on ? 'true' : 'false'}">${icon(KIND_ICON[w.kind] || 'menu_book', { size: 16 })}<span>${escHtml(w.title)}</span>${ref ? icon('lock', { size: 14, cls: 'nw-lock' }) : ''}</button>`;
        if (on) html += treeHtml();
      }
      html += '</div>';
    }
    html += `<div class="nw-side-foot"><button type="button" class="btn" data-act="new-wiki">${icon('add', { size: 16 })}${escHtml(t('nwiki.new_wiki'))}</button>`;
    if (S.cur && S.cur.store === 'files' && !M.isReference(S.cur)) html += `<button type="button" class="btn" data-act="share-wiki">${icon('group', { size: 16 })}${escHtml(t('nwiki.share'))}</button>`;
    if (S.cur && !M.isReference(S.cur)) html += `<button type="button" class="btn" data-act="trash">${icon('delete', { size: 16 })}${escHtml(t('nwiki.trash'))}</button>`;
    return html + '</div>';
  }

  function treeHtml() {
    const rows = M.flattenTree(S.tree, S.open);
    if (!rows.length) {
      // an empty wiki says what to do next: the first page, or why nothing can be added here
      return `<div class="nw-empty">${escHtml(t('nwiki.empty_wiki'))}</div>`
        + (M.canCreateIn(S.cur)
          ? `<button type="button" class="btn btn--primary" data-act="new">${escHtml(t('nwiki.create_first'))}</button>`
          : `<div class="nw-empty">${escHtml(t('nwiki.read_only_wiki'))}</div>`);
    }
    return `<ul class="nw-tree" role="tree" id="nw-tree" aria-label="${escHtml(S.cur ? S.cur.title : t('nwiki.tree_label'))}">${rows.map(r => {
      const sel = r.node.id && S.page && S.page.id === r.node.id;
      const ic = r.hasKids ? (r.open ? 'folder_open' : 'folder') : 'description';
      return `<li role="treeitem" ${r.hasKids ? `aria-expanded="${r.open}"` : ''} aria-selected="${!!sel}" aria-level="${r.depth + 1}">
        <div class="nw-row" style="padding-left:${6 + r.depth * 14}px" tabindex="0" data-act="${r.node.id ? 'open' : 'fold'}" data-id="${escHtml(r.node.id || '')}" data-key="${escHtml(r.key)}">
          <span class="nw-toggle" data-act="fold" data-key="${escHtml(r.key)}" aria-hidden="true">${r.hasKids ? (r.open ? '▾' : '▸') : ''}</span>${icon(ic, { size: 16, cls: 'nw-ico' })}<span class="nw-row-text">${escHtml(r.node.title)}</span></div></li>`;
    }).join('')}</ul>`;
  }

  function mdLabels() {
    return {
      copy: t('nwiki.copy'), fn_back: t('nwiki.fn_back'),
      callout_note: t('nwiki.callout_note'), callout_tip: t('nwiki.callout_tip'), callout_warning: t('nwiki.callout_warning'),
      callout_danger: t('nwiki.callout_danger'), callout_info: t('nwiki.callout_info'),
    };
  }
  const bodyHtml = (text) => renderMarkdown(text, mdLabels(),
    { wikilink: M.wikilinkResolver(S.outgoing, S.pageIndex), image: (u) => M.assetUrl(S.page, u, BASE), idPrefix: 'nw' });

  function crumbsHtml(p, w) {
    const trail = [{ wiki: true, title: w.title || '', space: w.space, slug: w.slug }, ...M.breadcrumbs(S.tree, p.id)];
    const list = S.crumbsOpen ? trail : M.crumbsCollapsed(trail, 4);
    const items = list.map((b, i) => {
      if (b.ellipsis) return '<li><button type="button" class="nw-crumb-more" data-act="crumbs-more" aria-label="' + escHtml(t('nwiki.crumbs_more')) + '" title="' + escHtml(t('nwiki.crumbs_more')) + '">…</button></li>';
      const last = i === list.length - 1;
      if (last) return '<li><span aria-current="page">' + escHtml(b.title) + '</span></li>';
      if (b.wiki) return '<li><button type="button" class="nw-crumb" data-act="wiki" data-space="' + escHtml(b.space) + '" data-slug="' + escHtml(b.slug) + '">' + escHtml(b.title) + '</button></li>';
      return b.id
        ? '<li><button type="button" class="nw-crumb" data-act="open" data-id="' + escHtml(b.id) + '">' + escHtml(b.title) + '</button></li>'
        : '<li><span>' + escHtml(b.title) + '</span></li>';
    });
    return '<nav class="nw-crumbs nw-crumbs-scroll" id="nw-crumbs" aria-label="' + escHtml(t('nwiki.crumbs_label')) + '"><ol>' + items.join('') + '</ol></nav>';
  }

  function childrenHtml(p) {
    const kids = M.childrenOf(S.tree, p.id);
    if (!kids.length) return '';
    return '<section class="nw-children" aria-label="' + escHtml(t('nwiki.children')) + '"><h2>' + escHtml(t('nwiki.children')) + '</h2><ul class="nw-child-list">'
      + kids.map(k => '<li>' + (k.id
        ? '<button type="button" class="nw-child" data-act="open" data-id="' + escHtml(k.id) + '"><span>' + escHtml(k.title) + '</span>' + (k.count ? '<span class="nw-crumbs">' + escHtml(String(k.count)) + '</span>' : '') + icon('chevron_right', { size: 16 }) + '</button>'
        : '<span class="nw-child nw-child-folder">' + escHtml(k.title) + '</span>') + '</li>').join('') + '</ul></section>';
  }

  function pagerHtml(p) {
    const sib = M.siblings(S.tree, p.id);
    if (!sib.prev && !sib.next) return '';
    const one = (x, cls, label, ic) => x
      ? '<button type="button" class="nw-pager-' + cls + '" data-act="open" data-id="' + escHtml(x.id) + '"><small>' + escHtml(label) + '</small><span>' + (cls === 'prev' ? icon(ic, { size: 16 }) : '') + escHtml(x.title) + (cls === 'next' ? icon(ic, { size: 16 }) : '') + '</span></button>'
      : '<span></span>';
    return '<nav class="nw-pager" aria-label="' + escHtml(t('nwiki.pager_label')) + '">' + one(sib.prev, 'prev', t('nwiki.prev_page'), 'arrow_back') + one(sib.next, 'next', t('nwiki.next_page'), 'arrow_forward') + '</nav>';
  }

  function tocHtml(text) {
    const heads = M.outline(text);
    if (heads.length < 3) return '';
    const base = Math.min(...heads.map(h => h.level));
    return '<details class="nw-toc" open><summary>' + escHtml(t('nwiki.toc')) + '</summary><ul>'
      + heads.map(h => '<li style="padding-left:' + escHtml(String(Math.min(h.level - base, 4) * 12)) + 'px"><a href="#' + escHtml(h.id) + '" data-toc="' + escHtml(h.id) + '">' + escHtml(h.text) + '</a></li>').join('') + '</ul></details>';
  }

  function mainHtml() {
    if (S.trash) return trashHtml();
    if (!S.page) return `<div class="nw-empty">${escHtml(t(S.wikis.length ? 'nwiki.pick' : 'nwiki.no_wikis'))}</div>`;
    const p = S.page;
    const w = S.wikis.find(x => x.space === p.space && x.slug === p.wiki) || {};
    const ro = M.readOnlyReason(p, w);
    const can = ro === '';
    const chipsHtml = [...p.tags.map(x => `#${x}`), ...(p.type ? [p.type] : []), ...(p.status ? [p.status] : [])]
      .map(x => `<span class="nw-chip">${escHtml(x)}</span>`).join('');
    const segHtml = can
      ? '<div class="nw-seg" role="group" aria-label="' + escHtml(t('nwiki.mode_label')) + '">'
        + '<button type="button" data-act="mode-read" aria-pressed="' + (S.mode !== 'edit') + '">' + escHtml(t('nwiki.mode_read')) + '</button>'
        + '<button type="button" data-act="edit" aria-pressed="' + (S.mode === 'edit') + '">' + escHtml(t('nwiki.mode_edit')) + '</button></div>' : '';
    const pinned = M.isPinned(S.pins, p.id);
    const moreHtml = `<details class="nw-more"><summary class="btn" aria-label="${escHtml(t('nwiki.more'))}" title="${escHtml(t('nwiki.more'))}">${icon('more_horiz', { size: 16 })}</summary>
        <div class="nw-menu" role="menu">
          <button type="button" role="menuitem" data-act="history">${icon('history', { size: 16 })}${escHtml(t('nwiki.history'))}</button>
          ${can ? `<button type="button" role="menuitem" data-act="rename">${icon('edit_note', { size: 16 })}${escHtml(t('nwiki.rename'))}</button>
          <button type="button" role="menuitem" data-act="duplicate">${icon('content_copy', { size: 16 })}${escHtml(t('nwiki.duplicate'))}</button>
          <button type="button" role="menuitem" data-act="move">${icon('swap_horiz', { size: 16 })}${escHtml(t('nwiki.move'))}</button>
          <button type="button" role="menuitem" class="nw-danger" data-act="delete">${icon('delete', { size: 16 })}${escHtml(t('nwiki.delete'))}</button>` : ''}</div></details>`;
    const headHtml = `<div class="nw-head">
      <button type="button" class="btn nw-back" data-act="back-list">${icon('arrow_back', { size: 16 })}${escHtml(t('nwiki.back'))}</button>
      ${segHtml}
      <span style="flex:1"></span>
      <button type="button" class="btn" data-act="pin" aria-pressed="${String(pinned)}" title="${escHtml(t(pinned ? 'nwiki.unpin' : 'nwiki.pin'))}" aria-label="${escHtml(t(pinned ? 'nwiki.unpin' : 'nwiki.pin'))}">${icon('keep', { size: 16, fill: pinned })}</button>
      ${can ? `<button type="button" class="btn" data-act="child">${icon('add', { size: 16 })}${escHtml(t('nwiki.new_child'))}</button>
      <button type="button" class="btn" data-act="daily">${escHtml(t('nwiki.daily'))}</button>` : ''}
      ${moreHtml}</div>`;
    const stickyHtml = '<div class="nw-sticky">' + crumbsHtml(p, w) + '<h1 class="nw-title">' + escHtml(p.title) + '</h1></div>';
    const roHtml = ro ? '<div class="nw-banner nw-ro" role="note">' + icon('lock', { size: 16 }) + ' ' + escHtml(t(ro === 'siyuan' ? 'nwiki.readonly_siyuan' : 'nwiki.readonly_wiki')) + '</div>' : '';
    if (S.mode === 'edit' && can) return headHtml + editorHtml(p);
    if (S.mode === 'history') return headHtml + historyHtml(p);
    const body = S.rendered ? S.rendered.body : p.body;
    const tocBlockHtml = tocHtml(body), articleHtml = bodyHtml(body), tailHtml = childrenHtml(p) + pagerHtml(p);
    return `${headHtml}${stickyHtml}<div class="nw-chips">${chipsHtml}</div>${roHtml}
      ${S.banner ? `<div class="nw-banner" role="status">${escHtml(S.banner)}</div>` : ''}
      ${tocBlockHtml}
      <div class="chat-md nw-body" id="nw-body">${articleHtml}</div>${tailHtml}`;
  }

  function editorHtml(p) {
    const toolsHtml = TOOLS.map(x => '<button type="button" class="btn" ' + (x.fmt ? 'data-fmt="' + x.fmt + '"' : 'data-act="' + x.act + '"') + ' aria-label="' + escHtml(t(x.label)) + '" title="' + escHtml(t(x.label)) + '">' + icon(x.icon, { size: 16 }) + '</button>').join('');
    const previewHtml = bodyHtml(S.draft);
    const itemsHtml = suggestItems();
    return `<div class="nw-editor">
      <label class="visually-hidden" for="nw-title-in">${escHtml(t('nwiki.title_label'))}</label>
      <input id="nw-title-in" class="nw-title" value="${escHtml(p.title)}" maxlength="200">
      ${S.banner ? `<div class="nw-banner" role="alert">${escHtml(S.banner)}</div>` : ''}
      <div class="nw-bar" role="toolbar" aria-label="${escHtml(t('nwiki.fmt_toolbar'))}">
        <button type="button" class="btn" data-hist="undo" aria-label="${escHtml(t('nwiki.undo'))}" title="${escHtml(t('nwiki.undo'))}">${icon('undo', { size: 16 })}</button>
        <button type="button" class="btn" data-hist="redo" aria-label="${escHtml(t('nwiki.redo'))}" title="${escHtml(t('nwiki.redo'))}">${icon('redo', { size: 16 })}</button>
        ${toolsHtml}
        <button type="button" class="btn nw-preview-btn" data-act="toggle-preview" aria-pressed="${escHtml(String(S.preview))}">${icon('visibility', { size: 16 })} ${escHtml(t(S.preview ? 'nwiki.preview_hide' : 'nwiki.preview'))}</button></div>
      <div class="nw-split${S.preview ? ' is-preview' : ''}" id="nw-split">
        <div class="nw-pane">
          <label class="visually-hidden" for="nw-text">${escHtml(t('nwiki.text_label'))}</label>
          <textarea id="nw-text" spellcheck="true">${escHtml(S.draft)}</textarea></div>
        <div class="chat-md nw-body nw-preview" id="nw-preview" aria-label="${escHtml(t('nwiki.preview'))}">${previewHtml}</div></div>
      <ul class="nw-suggest" id="nw-suggest" role="listbox" aria-label="${escHtml(t('nwiki.suggest_label'))}" ${S.suggest.length ? '' : 'hidden'}>${itemsHtml}</ul>
      <label>${escHtml(t('nwiki.tags_label'))} <input id="nw-tags-in" value="${escHtml(p.tags.join(', '))}"></label>
      <div class="nw-head"><button type="button" class="btn" data-act="cancel">${escHtml(t('common.cancel'))}</button>
        <button type="button" class="btn btn--primary" data-act="save" ${S.busy ? 'disabled' : ''}>${escHtml(t('common.save'))}</button></div></div>`;
  }

  function suggestItems() {
    return S.suggest.map((s, i) => '<li><button type="button" role="option" aria-selected="' + (i === S.suggestAt) + '" data-act="pick-suggest" data-i="' + i + '">'
      + (s.icon ? icon(s.icon, { size: 16 }) + ' ' : '') + escHtml(s.title) + (s.via ? ' <span class="nw-crumbs">(' + escHtml(s.via) + ')</span>' : '') + '</button></li>').join('');
  }

  function historyHtml(p) {
    return `<h1 class="nw-title">${escHtml(p.title)} — ${escHtml(t('nwiki.history'))}</h1>
      <ul class="nw-card">${S.versions.map(v => `<li><button type="button" class="btn" data-act="diff" data-vid="${v.id}">${escHtml(d(new Date(v.at * 1000)))} · r${v.rev} · ${escHtml(v.source)}${v.conflict ? ' · ' + escHtml(t('nwiki.conflict_copy')) : ''}</button>
        <button type="button" class="btn" data-act="restore-version" data-vid="${v.id}">${escHtml(t('nwiki.restore'))}</button></li>`).join('')}</ul>
      <pre class="nw-diff" id="nw-diff" aria-live="polite"></pre>`;
  }

  function trashHtml() {
    return `<h1 class="nw-title">${escHtml(t('nwiki.trash'))}</h1><p class="nw-crumbs">${escHtml(t('nwiki.trash_note'))}</p>
      ${S.trash.length ? `<ul class="nw-card">${S.trash.map(x => `<li class="nw-trash-row"><span>${escHtml(x.title)}</span> <button type="button" class="btn" data-act="restore-page" data-id="${escHtml(x.id)}">${escHtml(t('nwiki.restore'))}</button>
        <button type="button" class="btn nw-danger" data-act="purge-page" data-id="${escHtml(x.id)}" data-title="${escHtml(x.title)}">${escHtml(t('nwiki.purge'))}</button></li>`).join('')}</ul>` : `<div class="nw-empty">${escHtml(t('nwiki.trash_empty'))}</div>`}`;
  }

  function asideHtml() {
    if (!S.page) return '';
    const p = S.page;
    const unresolved = S.outgoing.filter(l => !l.resolved && l.kind === 'link');
    const listHtml = (items, fn) => { const itemsHtml = items.map(fn).join(''); return (items.length ? `<ul>${itemsHtml}</ul>` : `<div class="nw-crumbs">${escHtml(t('nwiki.none'))}</div>`); };
    const backHtml = listHtml(S.backlinks, b => `<li><a href="${escHtml(M.pageHash(b.id))}">${escHtml(b.title)}</a><div class="nw-crumbs">${escHtml(b.snippet || '')}</div></li>`);
    const mentionHtml = listHtml(S.mentions, m => `<li><a href="${escHtml(M.pageHash(m.id))}">${escHtml(m.title)}</a><div class="nw-crumbs">${escHtml(m.snippet || '')}</div><button type="button" class="btn" data-act="link-mention" data-src="${escHtml(m.id)}" data-text="${escHtml(m.text)}">${escHtml(t('nwiki.make_link'))}</button></li>`);
    const todoHtml = unresolved.length
      ? `<div class="nw-card"><h3>${escHtml(t('nwiki.unresolved'))}</h3>${listHtml(unresolved, l => `<li><a href="#wp-new/${escHtml(encodeURIComponent(l.target_text))}">${escHtml(l.target_text)}</a></li>`)}</div>` : '';
    const propsHtml = listHtml(Object.entries(p.props || {}), ([k, v]) => `<li>${escHtml(k)}: ${escHtml(String(v))}</li>`);
    return `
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
      if (!q.trim()) { S.results = null; S.searching = false; draw(); return; }
      if (!root.querySelector('#nw-results')) { S.searching = true; draw(); const inp = root.querySelector('#nw-q'); if (inp) { inp.focus(); inp.setSelectionRange(q.length, q.length); } }
      await runSearch();
    }, 250);
  };

  /** Search the box's text: this wiki by default (the person is reading one book), or everything they may read. */
  async function runSearch() {
    const q = S.query;
    S.searching = true; S.results = null; paintResults();
    const scoped = S.scope === 'wiki' && S.cur && !project ? { space: S.cur.space, wiki: S.cur.slug } : {};
    try { const hits = await api.search({ q, project, ...scoped }); if (q === S.query) S.results = hits; }
    catch (e) { if (q === S.query) { S.results = []; fail(e); } }
    if (q === S.query) { S.searching = false; paintResults(); }
  }

  /** Only the results list is repainted while typing: a full draw would replace the search box and drop the caret. */
  function paintResults() {
    const box = root.querySelector('#nw-results');
    if (box) box.innerHTML = resultsHtml(); else draw();
  }

  function afterDraw() {
    const q = root.querySelector('#nw-q');
    if (q) q.addEventListener('input', () => doSearch(q.value));
    const ta = root.querySelector('#nw-text');
    if (ta) {
      ta.addEventListener('input', () => { S.draft = ta.value; S.draftFor = S.page ? S.page.id : ''; suggestFor(ta); renderPreview(); });
      ta.addEventListener('keydown', (ev) => onEditorKey(ev, ta));
      ta.addEventListener('paste', onPaste);
      ta.addEventListener('drop', onDrop);
      ta.addEventListener('dragover', (ev) => { if (ev.dataTransfer && [...ev.dataTransfer.types].includes('Files')) ev.preventDefault(); });
    }
    if (S.focusTitle) {
      S.focusTitle = false;
      const h = root.querySelector('.nw-sticky .nw-title');
      if (h) { h.setAttribute('tabindex', '-1'); try { h.focus({ preventScroll: true }); } catch { /* old browser */ } }
    }
    decorateBody(root.querySelector('#nw-body'));
    const crumbs = root.querySelector('#nw-crumbs');
    if (crumbs) crumbs.scrollLeft = crumbs.scrollWidth;      // the current page is always the visible end
    for (const box of root.querySelectorAll('.nw-body')) {
      if (box.id === 'nw-body') stampHeadings(box);
      box.addEventListener('click', (ev) => onBodyClick(ev, box));
    }
    root.querySelectorAll('img.nw-img').forEach(im => im.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); im.click(); } }));
    const toc = root.querySelector('.nw-toc');
    if (toc) toc.addEventListener('click', (ev) => {
      const a = ev.target.closest('a[data-toc]');
      if (!a) return;
      ev.preventDefault();
      const h = root.querySelector('[id="' + a.dataset.toc + '"]');
      if (h && h.scrollIntoView) h.scrollIntoView({ block: 'start' });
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

  /** The rendered headings get the ids M.outline() computed, in document order (headings inside quotes and callouts do not count). */
  function stampHeadings(box) {
    let n = 0;
    for (const h of box.querySelectorAll('h1,h2,h3,h4,h5,h6')) {
      if (h.closest('blockquote,.md-callout') || !h.textContent.trim()) continue;
      h.id = 'nw-h-' + n; n++;
    }
  }

  /** Reader extras that the shared renderer does not know: zoomable images with a broken-image state, and the wrap toggle of code blocks. */
  function decorateBody(box) {
    if (!box) return;
    const wrap = wrapOn();
    for (const img of box.querySelectorAll('img')) {
      img.classList.add('nw-img');
      img.decoding = 'async';
      img.tabIndex = 0;
      img.setAttribute('role', 'button');
      img.setAttribute('aria-label', (img.alt ? img.alt + ' — ' : '') + t('nwiki.zoom'));
      img.addEventListener('error', () => {
        const ph = document.createElement('span');
        ph.className = 'nw-img-broken';
        ph.setAttribute('role', 'img');
        ph.setAttribute('aria-label', img.alt || t('nwiki.image_missing'));
        ph.innerHTML = icon('image', { size: 18 }) + ' ' + escHtml(img.alt || t('nwiki.image_missing'));
        img.replaceWith(ph);
      }, { once: true });
    }
    for (const code of box.querySelectorAll('.md-code')) {
      code.classList.toggle('is-wrap', wrap);
      const head = code.querySelector('.md-code-head');
      if (!head || head.querySelector('[data-action="wrap-code"]')) continue;
      const b = document.createElement('button');
      b.type = 'button'; b.className = 'md-copy'; b.dataset.action = 'wrap-code';
      b.setAttribute('aria-pressed', String(wrap)); b.textContent = t('nwiki.wrap');
      head.insertBefore(b, head.querySelector('[data-action="copy-code"]'));
    }
  }

  function onBodyClick(ev, box) {
    const wrapBtn = ev.target.closest('[data-action="wrap-code"]');
    if (wrapBtn) {
      const on = !wrapOn(); setWrap(on);
      for (const c of root.querySelectorAll('.nw-body .md-code')) c.classList.toggle('is-wrap', on);
      for (const b of root.querySelectorAll('[data-action="wrap-code"]')) b.setAttribute('aria-pressed', String(on));
      return;
    }
    const zoom = ev.target.closest('img.nw-img');
    if (zoom) { ev.preventDefault(); D.showImage({ src: zoom.currentSrc || zoom.src, alt: zoom.alt, close: t('common.close'), original: t('nwiki.open_original') }); return; }
    const copy = ev.target.closest('[data-action="copy-code"]');
    if (copy) {
      const code = copy.closest('.md-code');
      const txt = code && code.querySelector('code') ? code.querySelector('code').textContent : '';
      try { navigator.clipboard.writeText(txt).then(() => toast(t('common.copied')), () => {}); } catch { /* no clipboard */ }
      return;
    }
    const miss = ev.target.closest('.md-wikilink-missing');
    if (miss) { ev.preventDefault(); if (miss.dataset.wikilink && S.mode !== 'edit') createPage({ title: miss.dataset.wikilink }); return; }
    const fn = ev.target.closest('a[data-footnote]');
    if (fn) {
      ev.preventDefault();
      const target = box.querySelector('[id="' + fn.getAttribute('href').slice(1) + '"]');
      if (target && target.scrollIntoView) target.scrollIntoView({ block: 'center' });
      return;
    }
    const a = ev.target.closest('a[href^="#wp"]');
    if (!a) return;
    ev.preventDefault();
    const href = a.getAttribute('href');
    const id = M.pageIdFromHash(href);
    if (id) openPage(id); else { const title = M.newTitleFromHref(href); if (title) createPage({ title }); }
  }

  // ── editor ────────────────────────────────────────────────────────────────
  let previewRaf = 0;
  function renderPreview() {
    if (previewRaf) return;
    previewRaf = requestAnimationFrame(() => {
      previewRaf = 0;
      const pv = root.querySelector('#nw-preview');
      if (pv) pv.innerHTML = bodyHtml(S.draft);
    });
  }

  /** Write a transform's result into the textarea through the browser's own edit path, so Ctrl+Z still works. */
  function applyEdit(ta, r) {
    const old = ta.value;
    if (r.text !== old) {
      let pre = 0;
      const max = Math.min(old.length, r.text.length);
      while (pre < max && old[pre] === r.text[pre]) pre++;
      let suf = 0;
      while (suf < max - pre && old[old.length - 1 - suf] === r.text[r.text.length - 1 - suf]) suf++;
      const ins = r.text.slice(pre, r.text.length - suf);
      ta.focus();
      ta.setSelectionRange(pre, old.length - suf);
      let ok = false;
      try { ok = ins ? document.execCommand('insertText', false, ins) : document.execCommand('delete'); } catch { ok = false; }
      if (!ok || ta.value !== r.text) { ta.value = r.text; ta.dispatchEvent(new Event('input')); }
    }
    ta.focus();
    ta.setSelectionRange(r.selStart, r.selEnd);
    S.draft = ta.value; S.draftFor = S.page ? S.page.id : '';
    suggestFor(ta);
    renderPreview();
  }

  function onEditorKey(ev, ta) {
    const mod = ev.metaKey || ev.ctrlKey;
    const key = String(ev.key || '');
    if (mod && key.toLowerCase() === 's') { ev.preventDefault(); save(); return; }
    if (S.suggest.length && !mod) {
      if (key === 'ArrowDown' || key === 'ArrowUp') {
        ev.preventDefault();
        S.suggestAt = (S.suggestAt + (key === 'ArrowDown' ? 1 : S.suggest.length - 1)) % S.suggest.length;
        const box = root.querySelector('#nw-suggest'); if (box) box.innerHTML = suggestItems();
        return;
      }
      if (key === 'Enter' || key === 'Tab') { ev.preventDefault(); pickSuggest(S.suggest[S.suggestAt]); return; }
      if (key === 'Escape') { ev.preventDefault(); S.suggest = []; const box = root.querySelector('#nw-suggest'); if (box) box.hidden = true; return; }
    }
    const s = ta.selectionStart, e = ta.selectionEnd;
    if (mod && !ev.shiftKey && !ev.altKey) {
      const k = key.toLowerCase();
      const fmt = k === 'b' ? 'bold' : k === 'i' ? 'italic' : k === 'k' ? 'link' : '';
      if (fmt) { ev.preventDefault(); applyEdit(ta, FORMATS[fmt](ta.value, s, e)); return; }
    }
    if (key === 'Tab' && !mod && !ev.altKey) {
      const v = ta.value;
      const lineStart = v.lastIndexOf('\n', s - 1) + 1;
      const nl = v.indexOf('\n', s);
      const onList = LIST_LINE.test(v.slice(lineStart, nl < 0 ? v.length : nl));
      if (v.slice(s, e).includes('\n') || onList) {
        ev.preventDefault();
        applyEdit(ta, (ev.shiftKey ? E.outdent : E.indent)(v, s, e));
      }
      return;
    }
    if (ev.isComposing || mod || ev.altKey || ev.shiftKey) return;
    if (key === 'Enter') {
      const r = E.enter(ta.value, s, e);
      if (r) { ev.preventDefault(); applyEdit(ta, r); }
    } else if (key === 'Backspace' && s === e) {
      const r = E.backspace(ta.value, s, e);
      if (r) { ev.preventDefault(); applyEdit(ta, r); }
    }
  }

  /** A code block: unwrap when the selection already is one, else ask the language (the reader highlights and the copy button knows it). */
  async function codeBlock(ta) {
    const s = ta.selectionStart, e = ta.selectionEnd;
    if (/^```[^\n]*\n[\s\S]*?\n?```$/.test(ta.value.slice(s, e))) { applyEdit(ta, E.toggleCodeBlock(ta.value, s, e)); return; }
    const lang = await D.askPick({ title: t('nwiki.code_lang'), ok: t('nwiki.insert'), cancel: t('common.cancel'), filterLabel: t('nwiki.code_lang_filter'), empty: t('nwiki.no_results'),
      items: M.CODE_LANGS.map(l => ({ value: l, label: l || t('nwiki.code_plain') })) });
    if (lang === null) return;
    const live = root.querySelector('#nw-text');
    if (live) applyEdit(live, E.toggleCodeBlock(live.value, Math.min(s, live.value.length), Math.min(e, live.value.length), lang));
  }

  /** Ctrl/Cmd-K: go to a page by name (pinned and recent first), or search every wiki as you type. */
  async function quickOpen() {
    const hint = (it) => (it.via ? '(' + it.via + ')' : it.group === 'pin' ? t('nwiki.pinned') : it.group === 'recent' ? t('nwiki.recent') : '');
    const id = await D.askSwitch({
      title: t('nwiki.qs_title'), placeholder: t('nwiki.qs_ph'), empty: t('nwiki.no_results'), searching: t('nwiki.searching'), cancel: t('common.cancel'),
      local: (q) => M.switcherItems(q, { pins: S.pins, recent: S.recent, pages: S.pageIndex }).map(it => ({ value: it.id, label: it.title, hint: hint(it) })),
      remote: async (q) => (await api.search({ q, project, limit: 8 })).map(h => ({ value: h.id, label: h.title, hint: M.hitPlace(h, S.wikis) })),
    });
    if (id) await openPage(id);
  }
  const onGlobalKey = (ev) => {
    if (!root.isConnected || !(ev.metaKey || ev.ctrlKey) || ev.shiftKey || ev.altKey || String(ev.key).toLowerCase() !== 'k') return;
    if (ev.target && ev.target.id === 'nw-text') return;                       // in the editor Ctrl/Cmd-K is «link»
    if (document.querySelector('dialog.nw-dialog[open]')) return;
    ev.preventDefault(); quickOpen().catch(fail);
  };
  document.addEventListener('keydown', onGlobalKey);

  // ── pictures: toolbar, `/image`, paste, drop ──────────────────────────────────
  const IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/gif', 'image/webp'];
  const MAX_UPLOAD = 10 * 1024 * 1024;

  /** The system file chooser; on a phone it offers the camera and the gallery. Resolves a File or null. */
  function chooseImage() {
    return new Promise((resolve) => {
      const inp = document.createElement('input');
      inp.type = 'file'; inp.accept = IMAGE_TYPES.join(','); inp.hidden = true;
      inp.addEventListener('change', () => { resolve(inp.files && inp.files[0] ? inp.files[0] : null); inp.remove(); });
      inp.addEventListener('cancel', () => { resolve(null); inp.remove(); });
      document.body.appendChild(inp);
      inp.click();
    });
  }

  /** Upload one picture to the page's wiki and write `![alt](../_assets/…)` where the caret was. Alt text is asked, never skipped silently. */
  async function addImage(file, at) {
    const ta = root.querySelector('#nw-text');
    if (!ta || !S.page || !S.cur) return;
    if (!IMAGE_TYPES.includes(file.type)) { toast(t('nwiki.img_type')); return; }
    if (file.size > MAX_UPLOAD) { toast(t('nwiki.img_too_big')); return; }
    const pos = at || { s: ta.selectionStart, e: ta.selectionEnd };
    const alt = await D.askText({ title: t('nwiki.img_alt_title'), label: t('nwiki.img_alt_label'), value: E.altFromName(file.name), ok: t('nwiki.img_insert'), cancel: t('common.cancel'), maxLength: 120 });
    if (alt === null) return;
    toast(t('nwiki.img_uploading'));
    try {
      const up = await api.uploadAsset(S.cur.space, S.cur.slug, file, file.name || 'image');
      const live = root.querySelector('#nw-text');
      if (!live) return;
      applyEdit(live, E.insertImage(live.value, Math.min(pos.s, live.value.length), Math.min(pos.e, live.value.length), alt, E.assetRef(S.page.path, up.path)));
      toast(t('nwiki.img_added'));
    } catch (e) { fail(e); }
  }

  function onPaste(ev) {
    const files = [...((ev.clipboardData && ev.clipboardData.files) || [])].filter(f => f.type.startsWith('image/'));
    if (!files.length) return;                      // text and links paste as they are
    ev.preventDefault();
    addImage(files[0]);
  }
  function onDrop(ev) {
    const files = [...((ev.dataTransfer && ev.dataTransfer.files) || [])].filter(f => f.type.startsWith('image/'));
    if (!files.length) return;
    ev.preventDefault();
    const ta = ev.target;
    addImage(files[0], { s: ta.selectionStart, e: ta.selectionStart });
  }

  // ── the `/` menu and the `[[` list share one listbox ────────────────────────────
  async function pickSuggest(it) {
    if (!it) return;
    if (!it.slash) { insertLink(it.title); return; }
    const ta = root.querySelector('#nw-text');
    if (!ta) return;
    const ctx = S.slashCtx;
    S.suggest = []; S.slashCtx = null;
    if (it.slash === 'image') {
      applyEdit(ta, { text: ta.value.slice(0, ctx.from) + ta.value.slice(ta.selectionStart), selStart: ctx.from, selEnd: ctx.from });
      const f = await chooseImage();
      if (f) await addImage(f);
      return;
    }
    let lang = '';
    if (it.slash === 'code') {
      const pick = await D.askPick({ title: t('nwiki.code_lang'), ok: t('nwiki.insert'), cancel: t('common.cancel'), filterLabel: t('nwiki.code_lang_filter'), empty: t('nwiki.no_results'),
        items: M.CODE_LANGS.map(l => ({ value: l, label: l || t('nwiki.code_plain') })) });
      if (pick === null) return;
      lang = pick;
    }
    const ins = E.slashInsert(it.slash, { date: new Date().toISOString().slice(0, 10), lang });
    applyEdit(ta, E.applySlash(ta.value, ctx, ta.selectionStart, ins));
  }

  function suggestFor(ta) {
    const before = ta.value.slice(0, ta.selectionStart);
    const m = /\[\[([^\[\]\n|#]*)$/.exec(before);
    S.slashCtx = null;
    S.suggest = m ? M.suggestLinks(S.pageIndex, m[1]) : [];
    if (!m) {
      const sl = E.slashAt(ta.value, ta.selectionStart);
      const found = sl ? E.slashMatches(sl.query) : [];
      if (sl && found.length) { S.slashCtx = sl; S.suggest = found.map(x => ({ slash: x.id, icon: x.icon, title: t(SLASH_KEYS[x.id]) })); }
    }
    S.suggestAt = 0;
    const box = root.querySelector('#nw-suggest');
    if (!box) return;
    box.hidden = !S.suggest.length;
    box.innerHTML = suggestItems();
  }

  function insertLink(title) {
    const ta = root.querySelector('#nw-text');
    if (!ta) return;
    const pos = ta.selectionStart;
    const before = ta.value.slice(0, pos).replace(/\[\[[^\[\]\n|#]*$/, '');
    const after = ta.value.slice(pos).replace(/^\]\]/, '');
    const caret = before.length + title.length + 4;
    S.suggest = [];
    applyEdit(ta, { text: before + '[[' + title + ']]' + after, selStart: caret, selEnd: caret });
  }

  async function createPage(extra = {}) {
    if (!S.cur) { toast(t('nwiki.no_wikis')); return; }
    const title = extra.title || await D.askText({ title: t('nwiki.new_page'), label: t('nwiki.ask_title'), ok: t('nwiki.create'), cancel: t('common.cancel') });
    if (!title) return;
    let template = extra.template || '';
    if (!template && !extra.title && S.templates.length) {
      // «Blank» first, so the common case is Enter; the wiki's own templates and the built-in ones follow
      const items = [{ value: '', label: t('nwiki.template_blank') }, ...S.templates.map(x => ({ value: x.name, label: tplLabel(x.name), hint: x.name }))];
      const pick = await D.askPick({ title: t('nwiki.template_title'), items, ok: t('nwiki.create'), cancel: t('common.cancel'), filterLabel: t('nwiki.template_filter'), empty: t('nwiki.no_results') });
      if (pick === null) return;
      template = pick;
    }
    try {
      const p = await api.createPage({ space: S.cur.space, wiki: S.cur.slug, title, template: template || undefined,
        parent: extra.parent || undefined, project_id: project || undefined });
      await selectWiki(S.cur);
      await openPage(p.id);
      if (!template) { S.mode = 'edit'; S.draft = S.page.body; S.draftFor = S.page.id; draw(); }
    } catch (e) { fail(e); }
  }

  const tplLabel = (n) => (TPL_KEYS[n] ? t(TPL_KEYS[n]) : n);

  /** Every page of the current wiki as a flat, indented list, for «move under…». The page itself and its descendants are left out. */
  function moveTargets(page) {
    const all = M.flattenTree(S.tree, new Set(M.flattenTree(S.tree, new Set()).map(r => r.key)));
    const skip = new Set([page.id]);
    const out = [{ value: '__root__', label: t('nwiki.move_root'), depth: 0 }];
    let hideBelow = -1;
    for (const r of all) {
      if (hideBelow >= 0 && r.depth > hideBelow) continue;
      hideBelow = -1;
      if (r.node.id && skip.has(r.node.id)) { hideBelow = r.depth; continue; }
      if (r.node.id) out.push({ value: r.node.id, label: r.node.title, depth: r.depth + 1 });
    }
    return out;
  }

  async function save() {
    const ta = root.querySelector('#nw-text');
    const title = (root.querySelector('#nw-title-in') || {}).value || S.page.title;
    const tags = ((root.querySelector('#nw-tags-in') || {}).value || '').split(',').map(x => x.trim()).filter(Boolean);
    S.draft = ta ? ta.value : S.draft;
    S.busy = true;
    try {
      const p = await api.savePage(S.page.id, S.page.rev, { title, body: S.draft, tags });
      S.page = p; S.mode = 'read'; S.banner = ''; S.busy = false; S.draftFor = '';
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
    for (const m of root.querySelectorAll('.nw-more[open]')) if (!m.contains(ev.target) || ev.target.closest('.nw-menu button')) m.open = false;
    const fmtBtn = ev.target.closest('[data-fmt]');
    if (fmtBtn) {
      const ta = root.querySelector('#nw-text');
      const f = FORMATS[fmtBtn.dataset.fmt];
      if (ta && fmtBtn.dataset.fmt === 'codeblock') { await codeBlock(ta); return; }
      if (ta && f) applyEdit(ta, f(ta.value, ta.selectionStart, ta.selectionEnd));
      return;
    }
    const histBtn = ev.target.closest('[data-hist]');
    if (histBtn) {
      const ta = root.querySelector('#nw-text');
      if (ta) { ta.focus(); try { document.execCommand(histBtn.dataset.hist); } catch { /* no native undo */ } S.draft = ta.value; renderPreview(); }
      return;
    }
    const el2 = ev.target.closest('[data-act]');
    if (!el2) return;
    const act = el2.dataset.act;
    try {
      if (act === 'open') { if (el2.dataset.id) await openPage(el2.dataset.id); }
      else if (act === 'fold') { const k = el2.dataset.key; if (S.open.has(k)) S.open.delete(k); else S.open.add(k); draw(); }
      else if (act === 'wiki') { await selectWiki(S.wikis.find(w => w.space === el2.dataset.space && w.slug === el2.dataset.slug)); S.page = null; draw(); }
      else if (act === 'retry') await boot();
      else if (act === 'scope') { S.scope = el2.dataset.scope === 'all' ? 'all' : 'wiki'; if (S.query.trim()) await runSearch(); else draw(); }
      else if (act === 'pin') {
        S.pins = M.togglePin(S.pins, { id: S.page.id, title: S.page.title }); savePins(S.pins);
        toast(t(M.isPinned(S.pins, S.page.id) ? 'nwiki.pinned_toast' : 'nwiki.unpinned_toast')); draw();
      }
      else if (act === 'rename') {
        const title = await D.askText({ title: t('nwiki.rename'), label: t('nwiki.title_label'), value: S.page.title, ok: t('common.save'), cancel: t('common.cancel') });
        if (!title || title === S.page.title) return;
        S.page = await api.savePage(S.page.id, S.page.rev, { title });
        toast(t('nwiki.renamed')); await selectWiki(S.cur); await openPage(S.page.id);
      }
      else if (act === 'duplicate') {
        const copy = await api.duplicatePage(S.page.id, { title: M.duplicateTitle(S.page.title, t('nwiki.copy_suffix')) });
        toast(t('nwiki.duplicated')); await selectWiki(S.cur); await openPage(copy.id);
      }
      else if (act === 'new') await createPage();
      else if (act === 'child') await createPage({ parent: S.page.id });
      else if (act === 'new-wiki') await newWiki();
      else if (act === 'back-list') { S.page = null; S.mode = 'read'; draw(); }
      else if (act === 'edit') {
        if (S.draftFor !== S.page.id) S.draft = S.page.body;          // an unsaved draft survives a trip to Read
        S.draftFor = S.page.id; S.mode = 'edit'; S.banner = ''; draw();
      } else if (act === 'mode-read') { S.mode = 'read'; S.banner = ''; draw(); }
      else if (act === 'toggle-preview') { S.preview = !S.preview; draw(); }
      else if (act === 'crumbs-more') { S.crumbsOpen = true; draw(); }
      else if (act === 'cancel') { S.mode = 'read'; S.banner = ''; S.draftFor = ''; draw(); }
      else if (act === 'save') await save();
      else if (act === 'pick-suggest') pickSuggest(S.suggest[Number(el2.dataset.i)]);
      else if (act === 'image') { const ta = root.querySelector('#nw-text'); const at = ta ? { s: ta.selectionStart, e: ta.selectionEnd } : null; const f = await chooseImage(); if (f) await addImage(f, at); }
      else if (act === 'delete') {
        const title = S.page.title;
        if (!await D.askConfirm({ title: t('nwiki.confirm_delete', { title }), message: t('nwiki.confirm_delete_note'), ok: t('nwiki.delete'), cancel: t('common.cancel'), danger: true })) return;
        const id = S.page.id;
        await api.deletePage(id); S.page = null; await selectWiki(S.cur); draw();
        toastUndo(t('nwiki.deleted'), async () => { await api.restorePage(id); await selectWiki(S.cur); await openPage(id); });
      } else if (act === 'move') {
        const pick = await D.askPick({ title: t('nwiki.move'), items: moveTargets(S.page), ok: t('nwiki.move'), cancel: t('common.cancel'), filterLabel: t('nwiki.move_filter'), empty: t('nwiki.no_results') });
        if (pick === null) return;
        await api.movePage(S.page.id, pick === '__root__' ? { root: true } : { parent: pick });
        toast(t('nwiki.moved')); await selectWiki(S.cur); await openPage(S.page.id);
      } else if (act === 'history') { S.versions = await api.versions(S.page.id); S.mode = 'history'; draw(); }
      else if (act === 'diff') {
        const out = await api.diff(S.page.id, el2.dataset.vid);
        const pre = root.querySelector('#nw-diff');
        pre.innerHTML = out.diff.split('\n').map(l => `<span class="${escHtml(l.startsWith('+') ? 'add' : l.startsWith('-') ? 'del' : '')}">${escHtml(l)}</span>`).join('\n');
      } else if (act === 'restore-version') {
        S.page = await api.restoreVersion(S.page.id, el2.dataset.vid); toast(t('nwiki.restored')); await openPage(S.page.id);
      } else if (act === 'share-wiki') { await openShare(S.cur); await selectWiki(S.cur); draw(); }
      else if (act === 'trash') { S.trash = await api.trash(S.cur.space, S.cur.slug); S.page = null; draw(); }
      else if (act === 'quick') await quickOpen();
      else if (act === 'purge-page') {
        if (!await D.askConfirm({ title: t('nwiki.confirm_purge', { title: el2.dataset.title }), message: t('nwiki.confirm_purge_note'), ok: t('nwiki.purge'), cancel: t('common.cancel'), danger: true })) return;
        await api.purgePage(el2.dataset.id); S.trash = await api.trash(S.cur.space, S.cur.slug); toast(t('nwiki.purged')); draw();
      }
      else if (act === 'restore-page') { const p = await api.restorePage(el2.dataset.id); S.trash = null; await selectWiki(S.cur); await openPage(p.id); }
      else if (act === 'daily') { const p = await api.daily(S.cur.space, S.cur.slug, ''); await selectWiki(S.cur); await openPage(p.id); }
      else if (act === 'link-mention') {
        await api.linkMention(el2.dataset.src, S.page.id, el2.dataset.text); toast(t('nwiki.linked')); await openPage(S.page.id);
      }
    } catch (e) { fail(e); }
  });

  async function newWiki() {
    const title = await D.askText({ title: t('nwiki.new_wiki'), label: t('nwiki.ask_wiki_title'), ok: t('nwiki.create'), cancel: t('common.cancel') });
    if (!title) return;
    const slug = title.toLowerCase().normalize('NFKD').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 40) || 'wiki';
    const kind = await D.askPick({ title: t('nwiki.ask_kind_title'), ok: t('nwiki.create'), cancel: t('common.cancel'), filterLabel: t('nwiki.ask_kind'),
      items: Object.entries(KIND_KEYS).map(([k, [name, hint]]) => ({ value: k, label: t(name), hint: t(hint) })) });
    if (kind === null) return;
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
  return { destroy() { gone.v = true; window.removeEventListener('hashchange', onHash); document.removeEventListener('keydown', onGlobalKey); }, refresh: boot, WikiError };
}
