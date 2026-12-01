// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Tab Note — ERI's own notes (SPEC §214): the same notes ERI Note syncs, which
 * live in the person's Nextcloud Notes and reach the web through brain-assist
 * (`/assist/v1/notes`, SPEC §24.2). NOT the wiki (that is SiYuan, tab Wiki).
 *
 * Write rules are the app's (SPEC §24.3), so a note edited on the phone is never
 * clobbered: every save is `PUT` with the etag the edit started from; a 412
 * is read again from the server — same text = adopt it, otherwise the server's
 * version stays and the person's text becomes a new «(conflitto …)» note.
 * Delete re-reads the note first and refuses if it changed. `modified` is never
 * sent (the server stamps the write).
 *
 * The editor (SPEC §216) has the app's format pill as a toolbar above the text
 * (pure transforms in note-format.js, applied through the browser's own editing
 * command so Undo keeps working), keyboard shortcuts, list continuation, an
 * edit / split / preview switch, and in the READ view a tick on a checklist box
 * saves the note through the same `saveEdit` (etag, 412 rules) — no second write path.
 *
 * Notes belong to the signed-in person (their own Nextcloud connector), so the
 * header's user switch is hidden here (shell-model OWN_IDENTITY_TABS) and no
 * space header is sent. Search filters the loaded list: the server has no notes
 * search.
 */
import { assist } from '../chat/client.js';
import { renderMarkdown } from '../chat/markdown.js';
import { errMessage } from '../api.js';
import { escHtml, toast, spinner, icon } from '../ui.js';
import * as NM from './note-model.js';
import * as NF from './note-format.js';
import { t, d } from '../i18n.js';

const OPT = { space: false };
const msg = e => (e && e.code ? errMessage(e) : (e && e.message) || String(e));

let root;
let notes = [];
let status = null;
let selId = null;
let mode = 'view';        // 'view' | 'edit' | 'new'
let query = '';
let busy = false;
let view = loadView();    // editor: 'edit' | 'split' | 'preview' (split only on wide screens, CSS)
let liveTimer = 0;
let unwatchKeyboard = null;

const VIEW_KEY = 'eri.note.view';
function loadView() {
  try { const v = localStorage.getItem(VIEW_KEY); return v === 'split' || v === 'preview' ? v : 'edit'; } catch { return 'edit'; }
}
function saveView(v) { try { localStorage.setItem(VIEW_KEY, v); } catch { /* private window: the choice just is not remembered */ } }

const IS_MAC = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || '');

/**
 * The toolbar: the app's format pill first, in its order (bold, heading menu
 * with the code items, bullet list, checklist item), then, after a gap, what
 * only the web has. Labels are literal keys so the i18n lint sees them.
 */
const TOOLS = [
  { fmt: 'bold', icon: 'format_bold', label: 'tab.note.fmt_bold' },
  { menu: 'heading', icon: 'title', label: 'tab.note.fmt_heading', items: [
    { fmt: 'h1', icon: 'looks_one', label: 'tab.note.fmt_h1' },
    { fmt: 'h2', icon: 'looks_two', label: 'tab.note.fmt_h2' },
    { fmt: 'h3', icon: 'looks_3', label: 'tab.note.fmt_h3' },
    { fmt: 'normal', icon: 'format_clear', label: 'tab.note.fmt_normal' },
    { fmt: 'code', icon: 'code', label: 'tab.note.fmt_code_inline' },
    { fmt: 'codeblock', icon: 'data_object', label: 'tab.note.fmt_code_block' },
  ] },
  { fmt: 'bullet', icon: 'format_list_bulleted', label: 'tab.note.fmt_bullet' },
  { fmt: 'check', icon: 'check_box', label: 'tab.note.fmt_checklist' },
  { gap: true },
  { fmt: 'italic', icon: 'format_italic', label: 'tab.note.fmt_italic' },
  { fmt: 'strike', icon: 'format_strikethrough', label: 'tab.note.fmt_strike' },
  { fmt: 'numbered', icon: 'format_list_numbered', label: 'tab.note.fmt_numbered' },
  { fmt: 'quote', icon: 'format_quote', label: 'tab.note.fmt_quote' },
  { fmt: 'link', icon: 'link', label: 'tab.note.fmt_link' },
  { fmt: 'rule', icon: 'horizontal_rule', label: 'tab.note.fmt_rule' },
  { fmt: 'outdent', icon: 'format_indent_decrease', label: 'tab.note.fmt_outdent' },
  { fmt: 'indent', icon: 'format_indent_increase', label: 'tab.note.fmt_indent' },
  { gap: true },
  { fmt: 'undo', icon: 'undo', label: 'tab.note.fmt_undo' },
  { fmt: 'redo', icon: 'redo', label: 'tab.note.fmt_redo' },
];

/** fmt → (text, start, end) → {text,start,end} | null */
const FORMATS = {
  bold: (t, s, e) => NF.toggleInline(t, s, e, 'bold'),
  italic: (t, s, e) => NF.toggleInline(t, s, e, 'italic'),
  strike: (t, s, e) => NF.toggleInline(t, s, e, 'strike'),
  code: (t, s, e) => NF.toggleInline(t, s, e, 'code'),
  h1: (t, s, e) => NF.setHeading(t, s, e, 1),
  h2: (t, s, e) => NF.setHeading(t, s, e, 2),
  h3: (t, s, e) => NF.setHeading(t, s, e, 3),
  normal: (t, s, e) => NF.setHeading(t, s, e, 0),
  bullet: NF.toggleBullet,
  numbered: NF.toggleNumbered,
  check: NF.toggleChecklist,
  quote: NF.toggleQuote,
  codeblock: NF.codeBlock,
  link: NF.link,
  rule: NF.rule,
  indent: (t, s, e) => NF.indent(t, s, e, false, true),
  outdent: (t, s, e) => NF.indent(t, s, e, true, true),
};

/** Keyboard shortcuts (Cmd on a Mac, Ctrl elsewhere). Letters by `key` (other layouts), digits and the dot by `code` (Shift changes `key`). */
const SHORTCUTS = [
  { key: 'b', fmt: 'bold' }, { key: 'i', fmt: 'italic' }, { key: 'k', fmt: 'link' }, { key: 'e', fmt: 'code' },
  { key: 'x', shift: true, fmt: 'strike' },
  { code: 'Digit7', shift: true, fmt: 'numbered' }, { code: 'Digit8', shift: true, fmt: 'bullet' }, { code: 'Digit9', shift: true, fmt: 'check' },
  { code: 'Period', shift: true, fmt: 'quote' },
  { code: 'Digit1', alt: true, fmt: 'h1' }, { code: 'Digit2', alt: true, fmt: 'h2' }, { code: 'Digit3', alt: true, fmt: 'h3' }, { code: 'Digit0', alt: true, fmt: 'normal' },
];
const KEYCAP = { Digit7: '7', Digit8: '8', Digit9: '9', Period: '.', Digit1: '1', Digit2: '2', Digit3: '3', Digit0: '0' };
function hint(fmt) {
  const k = SHORTCUTS.find(x => x.fmt === fmt);
  if (!k) return fmt === 'indent' ? 'Tab' : fmt === 'outdent' ? 'Shift+Tab' : '';
  const cap = k.key ? k.key.toUpperCase() : KEYCAP[k.code];
  return IS_MAC ? `${k.alt ? '⌥' : ''}${k.shift ? '⇧' : ''}⌘${cap}` : `Ctrl+${k.alt ? 'Alt+' : ''}${k.shift ? 'Shift+' : ''}${cap}`;
}
function shortcutFor(e) {
  if (!(IS_MAC ? e.metaKey : e.ctrlKey) || (IS_MAC ? e.ctrlKey : e.metaKey)) return null;
  return SHORTCUTS.find(k => !!k.shift === e.shiftKey && !!k.alt === e.altKey
    && (k.code ? e.code === k.code : (e.key || '').toLowerCase() === k.key))?.fmt || null;
}

const byId = id => notes.find(n => String(n.id) === String(id));
const sel = () => byId(selId);

/**
 * The tab: ERI's notes, and (SPEC §806.7) beside them the Wiki section when `WIKI_ENABLED` is on.
 * The switch is a two-button strip above the same two panes; nothing of the notes changed, they are
 * mounted in their own box exactly as before. The Wiki is the shared module js/wiki/view.js.
 */
let wikiView = null;
export async function init(el) {
  el.innerHTML = `<div class="nw-switch" id="nt-switch" role="group" aria-label="${escHtml(t('nwiki.section'))}" hidden>
      <button type="button" class="btn" data-mode="notes" aria-pressed="true">${escHtml(t('nwiki.switch_notes'))}</button>
      <button type="button" class="btn" data-mode="wiki" aria-pressed="false">${escHtml(t('nwiki.switch_wiki'))}</button></div>
    <div id="nt-box"></div><div id="nt-wiki" hidden></div>`;
  const box = el.querySelector('#nt-box');
  const wbox = el.querySelector('#nt-wiki');
  const bar = el.querySelector('#nt-switch');
  const show = async (which) => {
    box.hidden = which !== 'notes'; wbox.hidden = which !== 'wiki';
    bar.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.mode === which)));
    if (which === 'wiki' && !wikiView) {
      const m = await import('../wiki/view.js');
      wikiView = m.mountWiki(wbox, {});
    }
  };
  bar.onclick = (e) => { const b = e.target.closest('button[data-mode]'); if (b) show(b.dataset.mode); };
  const notesReady = initNotes(box);
  try {
    const { api } = await import('../wiki/host.js');
    await api.status();                       // 404 `wiki.disabled` = the section stays hidden
    bar.hidden = false;
    const { isWikiPageHash } = await import('../wiki/model.js');
    if (isWikiPageHash(location.hash)) await show('wiki');
  } catch { /* wiki off or unreachable: only the notes, as before */ }
  return notesReady;
}

async function initNotes(el) {
  root = el;
  stopKeyboard();
  notes = []; status = null; selId = null; mode = 'view'; query = ''; busy = false;
  el.innerHTML = `<div class="empty">${spinner()}</div>`;
  el.onclick = handleClick;
  el.onchange = e => { if (e.target.matches?.('input[data-line]')) tick(e.target); };
  // keep the text's selection when a toolbar button is pressed (a click would move the focus)
  el.onmousedown = e => { if (e.target.closest?.('.nt-bar')) e.preventDefault(); };
  el.oninput = e => {
    if (e.target.id === 'nt-q') { query = e.target.value; renderList(); }
    else if (e.target.id === 'nt-text') scheduleLive();
  };
  el.onkeydown = onKey;
  // Phone keyboards send Enter/Backspace as keyCode 229 (no usable keydown): the same rules run on beforeinput
  el.onbeforeinput = e => {
    if (e.target.id !== 'nt-text' || e.isComposing || !e.cancelable) return;
    const ta = e.target;
    const r = e.inputType === 'insertLineBreak' || e.inputType === 'insertParagraph' ? NF.enter(ta.value, ta.selectionStart, ta.selectionEnd)
      : e.inputType === 'deleteContentBackward' ? NF.backspace(ta.value, ta.selectionStart, ta.selectionEnd) : null;
    if (r) { e.preventDefault(); applyEdit(ta, r); }
  };
  try {
    status = await assist('/v1/notes/status', OPT);
    if (status?.configured) notes = NM.sortNotes((await assist('/v1/notes', OPT))?.notes || []);
  } catch (e) {
    el.innerHTML = `<div class="empty">${escHtml(t('tab.note.load_error', { message: msg(e) }))}</div>`;
    return;
  }
  render();
}

/** Open the composer (the home page's «Nota»). */
export function openComposer() {
  if (!root || !status?.configured) return;
  selId = null; mode = 'new';
  render();
}

function render() {
  const why = NM.statusReason(status);
  if (why) {
    root.innerHTML = `<div class="empty">${escHtml(t(`tab.note.${why}`))}</div>`;
    return;
  }
  root.innerHTML = `
    <section class="nt-page${selId || mode === 'new' ? ' nt-open' : ''}" aria-label="${escHtml(t('tab.note.region'))}">
      <div class="nt-side">
        <div class="nt-tools">
          <label class="visually-hidden" for="nt-q">${escHtml(t('tab.note.search_label'))}</label>
          <input id="nt-q" type="search" autocomplete="off" placeholder="${escHtml(t('tab.note.search'))}" value="${escHtml(query)}">
          <button type="button" class="btn btn--primary" data-act="new">${icon('edit_note', { size: 16 })}${escHtml(t('tab.note.new'))}</button>
        </div>
        <div id="nt-list"></div>
      </div>
      <article class="nt-pane" id="nt-pane"></article>
    </section>`;
  renderList();
  renderPane();
}

function monthLabel(g) { return d(new Date(g.year, g.month, 1), { month: 'long', year: 'numeric' }); }

function rowsHtml(g) {
  return g.notes.map(n => `
        <button type="button" class="nt-row${String(n.id) === String(selId) ? ' active' : ''}" data-act="open" data-id="${escHtml(String(n.id))}">
          <span class="nt-row-title">${n.favorite ? '★ ' : ''}${escHtml(NM.noteTitle(n, t('tab.note.untitled')))}</span>
          <span class="nt-row-meta">${escHtml(d(new Date(n.modified * 1000), { dateStyle: 'short' }))}${n.category ? ' · ' + escHtml(n.category) : ''}</span>
          <span class="nt-row-snip">${escHtml(NM.snippet(n))}</span>
        </button>`).join('');
}

function renderList() {
  const el = root.querySelector('#nt-list');
  if (!el) return;
  const shown = NM.filterNotes(notes, query);
  if (!shown.length) {
    el.innerHTML = `<div class="empty">${escHtml(t(query.trim() ? 'tab.note.empty_search' : 'tab.note.empty'))}</div>`;
    return;
  }
  el.innerHTML = NM.groupNotes(shown).map(g => {
    const groupHtml = rowsHtml(g);
    return `
    <div class="nt-group">
      <div class="nt-group-head">${escHtml(g.kind === 'week' ? t('tab.note.group_week') : monthLabel(g))}</div>
      ${groupHtml}
    </div>`;
  }).join('');
}

function renderPane() {
  const el = root.querySelector('#nt-pane');
  if (!el) return;
  const backHtml = `<button type="button" class="btn nt-back" data-act="back">${icon('arrow_back', { size: 16 })}${escHtml(t('tab.note.back'))}</button>`;
  stopKeyboard();
  if (mode === 'new' || mode === 'edit') {
    const n = mode === 'edit' ? sel() : null;
    el.innerHTML = `
      <div class="nt-head">${backHtml}<span class="nt-meta"></span>${viewSwitchHtml()}</div>
      <div class="nt-barwrap"><div class="nt-bar" id="nt-bar" role="toolbar" aria-label="${escHtml(t('tab.note.fmt_toolbar'))}">${toolbarHtml()}</div></div>
      <div class="nt-editor nt-v-${escHtml(view)}" id="nt-editor">
        <label class="visually-hidden" for="nt-text">${escHtml(t('tab.note.text_label'))}</label>
        <textarea id="nt-text" class="nt-text" spellcheck="true" placeholder="${escHtml(t('tab.note.placeholder'))}">${escHtml(n ? n.content : '')}</textarea>
        <div class="chat-md nt-md nt-live" id="nt-live" role="region" aria-label="${escHtml(t('tab.note.preview_label'))}"></div>
      </div>
      <div class="nt-actions">
        <button type="button" class="btn" data-act="cancel">${escHtml(t('common.cancel'))}</button>
        <button type="button" class="btn btn--primary" data-act="save" id="nt-save">${escHtml(t('common.save'))}</button>
      </div>`;
    const ta = el.querySelector('#nt-text');
    ta.focus();
    updateLive();
    watchKeyboard();
    return;
  }
  const n = sel();
  if (!n) { el.innerHTML = `<div class="empty nt-none">${escHtml(t('tab.note.pick'))}</div>`; return; }
  const bodyHtml = noteHtml(n.content, n.id);
  const can = NM.canEdit(n);
  const actionsHtml = can ? `<span class="nt-head-actions">
        <button type="button" class="btn" data-act="edit">${escHtml(t('tab.note.edit'))}</button>
        <button type="button" class="btn nt-del" data-act="delete">${escHtml(t('tab.note.delete'))}</button></span>` : '';
  el.innerHTML = `
    <div class="nt-head">${backHtml}
      <span class="nt-meta">${escHtml(d(new Date(n.modified * 1000)))}${n.category ? ' · ' + escHtml(n.category) : ''}${can ? '' : ' · ' + escHtml(t('tab.note.readonly'))}</span>
      ${actionsHtml}
    </div>
    <div class="chat-md nt-md">${bodyHtml}</div>`;
  armTicks(n);
}

/** The note's Markdown as HTML (read view and live preview): attachments put back as images. */
function noteHtml(content, id) {
  const { md, images } = NM.extractImages(String(content ?? '').replace(/\r\n?/g, '\n'));
  let html = renderMarkdown(md);
  images.forEach((im, i) => {
    html = html.replace(`{{NOTE-IMG-${i}}}`, id == null
      ? `<span class="nt-img-ph">${escHtml(im.alt || im.path)}</span>`
      : `<img class="nt-img" loading="lazy" alt="${escHtml(im.alt)}" src="${escHtml(NM.attachmentUrl(id, im.path))}">`);
  });
  return html;
}

// ── the toolbar ───────────────────────────────────────────────────────────────

function toolTitle(tool) {
  const h = hint(tool.fmt);
  return h ? `${t(tool.label)} (${h})` : t(tool.label);
}
function toolButton(tool, cls = '') {
  return `<button type="button" class="nt-tool${escHtml(cls)}" data-fmt="${escHtml(tool.fmt)}" title="${escHtml(toolTitle(tool))}" aria-label="${escHtml(t(tool.label))}">${icon(tool.icon, { size: 20 })}</button>`;
}
function toolbarHtml() {
  return TOOLS.map(tool => {
    if (tool.gap) return '<span class="nt-gap" aria-hidden="true"></span>';
    if (!tool.menu) return toolButton(tool);
    return `<span class="nt-menuwrap">
      <button type="button" class="nt-tool" data-menu="${escHtml(tool.menu)}" aria-expanded="false" aria-controls="nt-menu-${escHtml(tool.menu)}" title="${escHtml(t(tool.label))}" aria-label="${escHtml(t(tool.label))}">${icon(tool.icon, { size: 20 })}</button>
      <div class="nt-menu" id="nt-menu-${escHtml(tool.menu)}" hidden>${tool.items.map(it => `<button type="button" class="nt-menu-item" data-fmt="${escHtml(it.fmt)}">${icon(it.icon, { size: 18 })}<span>${escHtml(t(it.label))}</span><kbd>${escHtml(hint(it.fmt))}</kbd></button>`).join('')}</div>
    </span>`;
  }).join('');
}
function viewSwitchHtml() {
  const b = (v, ic, key, cls = '') => `<button type="button" class="nt-viewbtn${escHtml(cls)}" data-act="view" data-view="${escHtml(v)}" aria-pressed="${view === v}" title="${escHtml(t(key))}" aria-label="${escHtml(t(key))}">${icon(ic, { size: 18 })}</button>`;
  const editHtml = b('edit', 'edit', 'tab.note.view_edit');
  const splitHtml = b('split', 'vertical_split', 'tab.note.view_split', ' nt-viewbtn--wide');
  const previewHtml = b('preview', 'visibility', 'tab.note.view_preview');
  return `<span class="nt-views" role="group" aria-label="${escHtml(t('tab.note.view_label'))}">${editHtml}${splitHtml}${previewHtml}</span>`;
}
function setView(v) {
  view = v; saveView(v);
  const ed = root.querySelector('#nt-editor');
  if (ed) ed.className = `nt-editor nt-v-${v}`;
  root.querySelectorAll('[data-act="view"]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.view === v)));
  updateLive();
  if (v !== 'preview') root.querySelector('#nt-text')?.focus({ preventScroll: true });
}
function scheduleLive() {
  if (view === 'edit' || liveTimer) return;
  liveTimer = requestAnimationFrame(() => { liveTimer = 0; updateLive(); });
}
function updateLive() {
  const live = root.querySelector('#nt-live');
  const ta = root.querySelector('#nt-text');
  if (!live || !ta || view === 'edit') return;
  const text = ta.value;
  live.innerHTML = text.trim() ? noteHtml(text, mode === 'edit' ? selId : null)
    : `<p class="nt-live-empty">${escHtml(t('tab.note.preview_empty'))}</p>`;
}

/**
 * Applies a transform's result the way typing would, so the browser's Undo
 * stack records it: select the part that changes and insert the new text with
 * the editing command (`insertText` / `delete`). If the browser refuses
 * (the value is not what the transform says), the value is set directly and
 * Undo loses this one step — safe, never wrong text.
 */
function applyEdit(ta, r) {
  if (r.text !== ta.value) {
    const d = NF.diffEdit(ta.value, r.text);
    ta.focus({ preventScroll: true });
    ta.setSelectionRange(d.at, d.at + d.remove);
    let done = false;
    try { done = d.insert ? document.execCommand('insertText', false, d.insert) : document.execCommand('delete'); } catch { done = false; }
    if (!done || ta.value !== r.text) {
      ta.value = r.text;
      ta.dispatchEvent(new Event('input', { bubbles: true }));
    }
  }
  ta.setSelectionRange(r.start, r.end);
}

function format(fmt) {
  const ta = root?.querySelector('#nt-text');
  if (!ta) return;
  if (fmt === 'undo' || fmt === 'redo') {
    ta.focus({ preventScroll: true });
    try { document.execCommand(fmt); } catch { /* nothing to undo */ }
    return;
  }
  const r = FORMATS[fmt]?.(ta.value, ta.selectionStart, ta.selectionEnd);
  if (r) applyEdit(ta, r);
  else ta.focus({ preventScroll: true });
}

function closeMenus() {
  root?.querySelectorAll('.nt-menu').forEach(m => { m.hidden = true; });
  root?.querySelectorAll('[data-menu]').forEach(b => b.setAttribute('aria-expanded', 'false'));
}

/** Keys in the text: shortcuts, Enter/Backspace in lists, Tab in lists (Esc closes a menu). */
function onKey(e) {
  if (e.key === 'Escape' && root.querySelector('.nt-menu:not([hidden])')) { closeMenus(); root.querySelector('#nt-text')?.focus(); return; }
  if (e.target.id !== 'nt-text') return;
  const ta = e.target;
  if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') { e.preventDefault(); save(); return; }
  if (e.isComposing || e.keyCode === 229) return;   // an IME is composing (Android keyboards): hands off
  const fmt = shortcutFor(e);
  if (fmt) { e.preventDefault(); format(fmt); return; }
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  let r = null;
  if (e.key === 'Enter' && !e.shiftKey) r = NF.enter(ta.value, ta.selectionStart, ta.selectionEnd);
  else if (e.key === 'Backspace' && !e.shiftKey) r = NF.backspace(ta.value, ta.selectionStart, ta.selectionEnd);
  else if (e.key === 'Tab') r = NF.indent(ta.value, ta.selectionStart, ta.selectionEnd, e.shiftKey);
  if (r) { e.preventDefault(); applyEdit(ta, r); }
}

// ── the toolbar above the on-screen keyboard (phones) ────────────────────────

/**
 * On a phone the keyboard covers the bottom of the layout viewport, and only
 * the visual viewport knows by how much: while the text has the focus and the
 * keyboard is up, the bar is fixed to its top edge (CSS `.nt-kb`). Without a
 * keyboard it just sticks to the top of the scroll area.
 */
function watchKeyboard() {
  const vv = window.visualViewport;
  const pane = root.querySelector('#nt-pane');
  const bar = root.querySelector('#nt-bar');
  const wrap = root.querySelector('.nt-barwrap');
  if (!vv || !pane || !bar || !wrap) return;
  const phone = window.matchMedia('(max-width: 899.98px)');
  const update = () => {
    const kb = Math.max(0, window.innerHeight - vv.height - vv.offsetTop);
    const on = phone.matches && kb > 120 && document.activeElement?.id === 'nt-text';
    if (on) { wrap.style.minHeight = `${bar.offsetHeight}px`; pane.style.setProperty('--nt-kb', `${Math.round(kb)}px`); }
    pane.classList.toggle('nt-kb', on);
    if (!on) { wrap.style.minHeight = ''; pane.style.removeProperty('--nt-kb'); }
  };
  vv.addEventListener('resize', update);
  vv.addEventListener('scroll', update);
  pane.addEventListener('focusin', update);
  pane.addEventListener('focusout', update);
  unwatchKeyboard = () => {
    vv.removeEventListener('resize', update);
    vv.removeEventListener('scroll', update);
    pane.removeEventListener('focusin', update);
    pane.removeEventListener('focusout', update);
  };
}
function stopKeyboard() { if (unwatchKeyboard) { unwatchKeyboard(); unwatchKeyboard = null; } }

// ── ticking a checklist box in the read view ─────────────────────────────────

/**
 * The read view's checkboxes are enabled only when the note is editable and the
 * n-th box can be matched with the n-th checklist line of the source (same
 * count; otherwise they stay as the renderer made them: disabled).
 */
function armTicks(n) {
  if (!NM.canEdit(n)) return;
  const boxes = [...root.querySelectorAll('#nt-pane .nt-md li.md-task > input[type="checkbox"]')];
  const lines = NF.taskLines(n.content);
  if (!boxes.length || boxes.length !== lines.length) return;
  boxes.forEach((b, i) => {
    b.disabled = false;
    b.dataset.line = String(lines[i]);
    b.classList.add('nt-tick');
    b.setAttribute('aria-label', (b.parentElement.textContent || '').trim() || t('tab.note.tick'));
  });
}

async function tick(box) {
  const cur = sel();
  const line = Number(box.dataset.line);
  if (busy || !cur || !NM.canEdit(cur)) { box.checked = !box.checked; return; }
  const next = NF.toggleTask(cur.content, line);
  if (next === cur.content) { box.checked = !box.checked; return; }
  busy = true;
  const boxes = [...root.querySelectorAll('input[data-line]')];
  boxes.forEach(b => { b.disabled = true; });
  try {
    await saveEdit(cur, next, false, true);
  } catch (e) {
    toast(t('tab.note.save_error', { message: msg(e) }));
  }
  busy = false;
  renderList();
  if (boxes[0]?.isConnected && mode === 'view' && sel() && String(sel().id) === String(cur.id) && sel().content === next) boxes.forEach(b => { b.disabled = false; });
  else renderPane();
}

async function handleClick(e) {
  const fm = e.target.closest('[data-fmt]');
  if (fm && root.querySelector('#nt-text')) { closeMenus(); return format(fm.dataset.fmt); }
  const mn = e.target.closest('[data-menu]');
  if (mn) {
    const panel = root.querySelector(`#nt-menu-${mn.dataset.menu}`);
    const open = panel.hidden;
    closeMenus();
    panel.hidden = !open;
    mn.setAttribute('aria-expanded', String(open));
    if (open && e.detail === 0) panel.querySelector('button')?.focus();   // by keyboard only: a tap must not close the phone keyboard
    return;
  }
  if (!e.target.closest('.nt-menuwrap')) closeMenus();
  const b = e.target.closest('[data-act]');
  if (!b || busy) return;
  if (b.dataset.act === 'view') return setView(b.dataset.view);
  const act = b.dataset.act;
  if (act === 'open') return open(b.dataset.id);
  if (act === 'new') { selId = null; mode = 'new'; return render(); }
  if (act === 'back' || act === 'cancel') {
    if (act === 'cancel' && mode === 'edit') { mode = 'view'; return renderPane(); }
    selId = null; mode = 'view'; return render();
  }
  if (act === 'edit') { await refreshSel(); mode = 'edit'; return renderPane(); }
  if (act === 'save') return save();
  if (act === 'delete') return remove();
}

/** The note as the server has it now (its etag is what an edit must start from). */
async function fetchOne(id) {
  return assist(`/v1/notes/${encodeURIComponent(String(id))}`, OPT);
}
function put(n) {
  const i = notes.findIndex(x => String(x.id) === String(n.id));
  if (i >= 0) notes[i] = n; else notes.push(n);
  notes = NM.sortNotes(notes);
}
async function refreshSel() {
  try { const n = await fetchOne(selId); if (n) put(n); } catch { /* the loaded copy will do; a stale etag ends in a 412, handled */ }
}

async function open(id) {
  selId = id; mode = 'view';
  render();
  await refreshSel();
  if (String(selId) === String(id) && mode === 'view') { renderList(); renderPane(); }
}

async function save() {
  const text = root.querySelector('#nt-text')?.value ?? '';
  if (!NM.hasText(text)) return;
  const creating = mode === 'new';
  busy = true;
  root.querySelector('#nt-save')?.setAttribute('disabled', '');
  try {
    if (creating) {
      const n = await assist('/v1/notes', { ...OPT, body: NM.createBody(text) });
      put(n); selId = n.id; mode = 'view';
      toast(t('tab.note.created'));
    } else {
      await saveEdit(sel(), text);
    }
  } catch (e) {
    toast(t('tab.note.save_error', { message: msg(e) }));
    root.querySelector('#nt-save')?.removeAttribute('disabled');
    busy = false;
    return;
  }
  busy = false;
  render();
}

/** An edit: PUT with the etag it started from; 412 and 404 follow the app's rules (SPEC §24.3). */
async function saveEdit(cur, text, retried = false, quiet = false) {
  const base = cur.content;
  try {
    const n = await assist(`/v1/notes/${encodeURIComponent(String(cur.id))}`,
      { ...OPT, method: 'PUT', body: NM.updateBody(text, cur.etag) });
    put(n); mode = 'view';
    if (!quiet) toast(t('tab.note.saved'));
  } catch (e) {
    if (e.status === 404) {   // deleted elsewhere while edited here: the text is created again
      notes = notes.filter(n => String(n.id) !== String(cur.id));
      const n = await assist('/v1/notes', { ...OPT, body: NM.createBody(text) });
      put(n); selId = n.id; mode = 'view';
      toast(t('tab.note.restored'));
      return;
    }
    if (e.status !== 412) throw e;
    const server = await fetchOne(cur.id);
    const r = NM.resolveConflict(text, base, server);
    put(r.note);
    if (r.action === 'adopt') { mode = 'view'; if (!quiet) toast(t('tab.note.saved')); return; }
    if (r.action === 'retry' && !retried) return saveEdit({ ...r.note, content: base }, text, true, quiet);
    mode = 'view';
    const when = d(new Date(), { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
    const copy = await assist('/v1/notes', { ...OPT,
      body: NM.createBody(NM.conflictCopy(text, t('tab.note.conflict_suffix', { when }))) });
    put(copy); selId = copy.id;
    toast(t('tab.note.conflict_kept'));
  }
}

async function remove() {
  const cur = sel();
  if (!cur || !window.confirm(t('tab.note.delete_confirm', { title: NM.noteTitle(cur, t('tab.note.untitled')) }))) return;
  busy = true;
  try {
    const fresh = await fetchOne(cur.id);
    if (fresh.etag !== cur.etag) {   // changed elsewhere since it was loaded: show it, do not delete
      put(fresh); toast(t('tab.note.changed_elsewhere')); busy = false; return render();
    }
    await assist(`/v1/notes/${encodeURIComponent(String(cur.id))}`, { ...OPT, method: 'DELETE' });
    notes = notes.filter(n => String(n.id) !== String(cur.id));
    selId = null; mode = 'view';
    toast(t('tab.note.deleted'));
  } catch (e) {
    toast(t('tab.note.save_error', { message: msg(e) }));
  }
  busy = false;
  render();
}
