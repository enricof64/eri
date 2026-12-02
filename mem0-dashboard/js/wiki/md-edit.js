// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The wiki editor's text transforms, pure (no DOM): each takes `(text, selStart, selEnd, …)` and returns `{text, selStart, selEnd}`
 * (or null when there is nothing to do) so the view writes the result back into the textarea and `node --test` pins every case.
 *
 * Reuse, no duplicate (SPEC §806.15): bold, italic, lists, quotes, links, indent and Enter/Backspace continuation are the Note
 * editor's own transforms in `../md-format.js` (which mirror the app's `NoteDoc.kt`); this file only ADAPTS their `{text,start,end}`
 * shape and adds what only a wiki page has: the heading cycle, a code block with a language, `[[wikilinks]]`, pictures, the `/` menu.
 */
import * as F from '../md-format.js';

const res = (text, selStart, selEnd = selStart) => ({ text, selStart, selEnd });
const adapt = (r, text, s, e) => (r ? res(r.text, r.start, r.end) : res(text, s, e));
const lo = (s, e) => Math.min(s, e), hi = (s, e) => Math.max(s, e);

export const bold = (x, s, e) => adapt(F.toggleInline(x, s, e, 'bold'), x, s, e);
export const italic = (x, s, e) => adapt(F.toggleInline(x, s, e, 'italic'), x, s, e);
export const strike = (x, s, e) => adapt(F.toggleInline(x, s, e, 'strike'), x, s, e);
export const inlineCode = (x, s, e) => adapt(F.toggleInline(x, s, e, 'code'), x, s, e);
export const bullet = (x, s, e) => adapt(F.toggleBullet(x, s, e), x, s, e);
export const numbered = (x, s, e) => adapt(F.toggleNumbered(x, s, e), x, s, e);
export const checklist = (x, s, e) => adapt(F.toggleChecklist(x, s, e), x, s, e);
export const quote = (x, s, e) => adapt(F.toggleQuote(x, s, e), x, s, e);
export const rule = (x, s, e) => adapt(F.rule(x, s, e), x, s, e);
export const link = (x, s, e) => adapt(F.link(x, s, e), x, s, e);
export const indent = (x, s, e) => adapt(F.indent(x, s, e, false), x, s, e);
export const outdent = (x, s, e) => adapt(F.indent(x, s, e, true), x, s, e);
/** Enter and Backspace on list/quote lines (continue, or end the list). null = let the browser act. */
export const enter = (x, s, e) => { const r = F.enter(x, s, e); return r ? res(r.text, r.start, r.end) : null; };
export const backspace = (x, s, e) => { const r = F.backspace(x, s, e); return r ? res(r.text, r.start, r.end) : null; };

/** Heading cycle on the caret's line: none → H1 → H2 → H3 → none (the toolbar button; Notes sets a level directly). */
export function toggleHeading(text, s, e = s) {
  const a = lo(s, e);
  const start = text.lastIndexOf('\n', a - 1) + 1;
  let end = text.indexOf('\n', a);
  if (end < 0) end = text.length;
  const m = /^(#{1,6})\s/.exec(text.slice(start, end));
  const next = !m ? 1 : m[1].length >= 3 ? 0 : m[1].length + 1;
  return adapt(F.setHeading(text, a, a, next), text, s, e);
}

/** Fenced code block: wrap the selection (or an empty one) in ``` fences with an optional language, or unwrap it. */
export function toggleCodeBlock(text, s, e, lang = '') {
  const a = lo(s, e), b = hi(s, e);
  const sel = text.slice(a, b);
  const m = /^```[^\n]*\n([\s\S]*?)\n?```$/.exec(sel);
  if (m) return res(text.slice(0, a) + m[1] + text.slice(b), a, a + m[1].length);
  const lead = a > 0 && text[a - 1] !== '\n' ? '\n' : '';
  const tail = b < text.length && text[b] !== '\n' ? '\n' : '';
  const open = lead + '```' + lang + '\n';
  return res(text.slice(0, a) + open + sel + '\n```' + tail + text.slice(b), a + open.length, a + open.length + sel.length);
}

/** `[[selection]]`, caret inside when there is no selection. */
export function insertWikilink(text, s, e, target = null) {
  const a = lo(s, e), b = hi(s, e);
  const name = target !== null ? target : text.slice(a, b);
  const out = text.slice(0, a) + '[[' + name + ']]' + text.slice(b);
  return target !== null ? res(out, a + name.length + 4) : res(out, a + 2, a + 2 + name.length);
}

/** Insert `str` at the selection (replacing it), caret after it. */
export function insertText(text, s, e, str) {
  const a = lo(s, e), b = hi(s, e);
  return res(text.slice(0, a) + str + text.slice(b), a + str.length);
}

// ── pictures ────────────────────────────────────────────────────────────────

/** The page-relative address of an uploaded picture: `../` for every folder the page sits in, then `_assets/<path>` (the form the importers write). */
export function assetRef(pagePath, assetPath) {
  const depth = String(pagePath || '').split('/').filter(Boolean).length - 1;
  const enc = String(assetPath || '').split('/').map(encodeURIComponent).join('/');
  return '../'.repeat(Math.max(0, depth)) + '_assets/' + enc;
}

/** `![alt](ref)` on a line of its own at the caret, so the reader draws it as a figure. `alt` loses brackets and line breaks. */
export function insertImage(text, s, e, alt, ref) {
  const a = lo(s, e), b = hi(s, e);
  const md = `![${String(alt || '').replace(/[\[\]\n\r]+/g, ' ').replace(/\s+/g, ' ').trim()}](${ref})`;
  const lead = a > 0 && text[a - 1] !== '\n' ? '\n\n' : '';
  const tail = b < text.length && text[b] !== '\n' ? '\n\n' : '\n';
  const out = text.slice(0, a) + lead + md + tail + text.slice(b);
  const caret = a + lead.length + md.length + tail.length;
  return res(out, caret);
}

/** A readable alt text from a file name: `IMG_2041-final.png` → `IMG 2041 final`. */
export function altFromName(name) {
  return String(name || '').replace(/\.[a-z0-9]{2,5}$/i, '').replace(/[_\-.]+/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 120);
}

// ── the `/` menu ────────────────────────────────────────────────────────────

/** What can be inserted with `/`: `key` is the i18n key suffix (`nwiki.slash_<key>`), `words` what the person may type to find it. */
export const SLASH_ITEMS = [
  { id: 'h1', words: 'h1 heading title', icon: 'looks_one' },
  { id: 'h2', words: 'h2 heading', icon: 'looks_two' },
  { id: 'h3', words: 'h3 heading', icon: 'looks_3' },
  { id: 'bullet', words: 'bullet list ul', icon: 'format_list_bulleted' },
  { id: 'numbered', words: 'numbered list ol', icon: 'format_list_numbered' },
  { id: 'task', words: 'task todo checklist check', icon: 'check_box' },
  { id: 'quote', words: 'quote blockquote', icon: 'format_quote' },
  { id: 'code', words: 'code block fence', icon: 'data_object' },
  { id: 'table', words: 'table', icon: 'table_chart' },
  { id: 'image', words: 'image picture photo upload', icon: 'image' },
  { id: 'link', words: 'wikilink page link', icon: 'add_link' },
  { id: 'callout', words: 'callout note tip warning', icon: 'info' },
  { id: 'rule', words: 'divider rule line hr', icon: 'horizontal_rule' },
  { id: 'date', words: 'date today', icon: 'event' },
];

/**
 * Is the caret inside a `/word` that opens the menu? Only at the start of a line or after a space, never inside a URL or a path
 * (`a/b`, `https://x`). Returns `{from, query}` (`from` = index of the slash) or null.
 */
export function slashAt(text, caret) {
  const before = text.slice(0, caret);
  const m = /(^|[\s])\/([a-z0-9]*)$/i.exec(before);
  if (!m) return null;
  const from = caret - m[2].length - 1;
  // a slash that opens a code fence line or sits inside a fenced block is plain text
  const fences = (before.slice(0, from).match(/^```/gm) || []).length;
  if (fences % 2 === 1) return null;
  return { from, query: m[2].toLowerCase() };
}

/** The items that match `query`, best first (id prefix, then any word). Empty query = all. */
export function slashMatches(query, items = SLASH_ITEMS) {
  const q = String(query || '').toLowerCase();
  if (!q) return items.slice();
  const score = (it) => (it.id.startsWith(q) ? 0 : it.words.split(' ').some(w => w.startsWith(q)) ? 1 : it.words.includes(q) ? 2 : 9);
  return items.filter(it => score(it) < 9).sort((a, b) => score(a) - score(b));
}

/** The text a `/` item writes, with where the caret goes inside it (offset from the start of the inserted text). `date` is the ISO day. */
export function slashInsert(id, { date = '', lang = '' } = {}) {
  const cases = {
    h1: ['# ', 2], h2: ['## ', 3], h3: ['### ', 4], bullet: ['- ', 2], numbered: ['1. ', 3], task: ['- [ ] ', 6], quote: ['> ', 2],
    code: ['```' + lang + '\n\n```', 4 + lang.length],
    table: ['| Column | Column |\n| --- | --- |\n|  |  |', 2],
    link: ['[[]]', 2], callout: ['> [!note] Title\n> ', 17], rule: ['---\n', 4], date: [date, date.length],
  };
  const c = cases[id];
  return c ? { text: c[0], caret: c[1] } : null;
}

/** Replace the `/query` that opened the menu with an item's text; the caret lands where the item wants it. */
export function applySlash(text, slash, caret, insert) {
  if (!insert) return res(text, caret);
  const out = text.slice(0, slash.from) + insert.text + text.slice(caret);
  return res(out, slash.from + insert.caret);
}
