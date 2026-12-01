// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Text transforms of the wiki editor, pure (no DOM): each takes `(text, selStart, selEnd, …)` and returns
 * `{text, selStart, selEnd}` so the view only has to write the result back into the textarea and the
 * tests can pin every case with `node --test`. Mirrors the transforms of core:wiki on the phones.
 */

const res = (text, selStart, selEnd = selStart) => ({ text, selStart, selEnd });
const clamp = (n, max) => Math.max(0, Math.min(n, max));

/** Start of the line containing `i`, and the end (index of its newline, or text.length). */
function lineBounds(text, from, to) {
  const start = text.lastIndexOf('\n', from - 1) + 1;
  let end = text.indexOf('\n', Math.max(to, start));
  if (end < 0) end = text.length;
  // a selection that ends right after a newline does not include the next line
  if (to > from && text[to - 1] === '\n' && to - 1 >= start) end = to - 1;
  return [start, end];
}

/** Bold, italic, code…: wrap the selection in `before`/`after`; wrapping an already wrapped selection removes it. */
export function wrapSelection(text, s, e, before, after = before, placeholder = '') {
  const a = clamp(Math.min(s, e), text.length), b = clamp(Math.max(s, e), text.length);
  const sel = text.slice(a, b);
  // 1. the markers are inside the selection
  if (sel.length >= before.length + after.length && sel.startsWith(before) && sel.endsWith(after)) {
    const inner = sel.slice(before.length, sel.length - after.length);
    return res(text.slice(0, a) + inner + text.slice(b), a, a + inner.length);
  }
  // 2. the markers surround the selection
  if (text.slice(a - before.length, a) === before && text.slice(b, b + after.length) === after && a >= before.length) {
    return res(text.slice(0, a - before.length) + sel + text.slice(b + after.length), a - before.length, b - before.length);
  }
  const body = sel || placeholder;
  const out = text.slice(0, a) + before + body + after + text.slice(b);
  return res(out, a + before.length, a + before.length + body.length);
}

const LIST_MARK = /^(\s*)(?:[-*+] \[[ xX]\] |[-*+] |\d{1,9}[.)] )/;

/**
 * Add `prefix` to every line of the selection, or take it away when all of them already have it.
 * A list prefix (`- `, `- [ ] `) first replaces another list marker, so a bullet becomes a checklist.
 */
export function toggleLinePrefix(text, s, e, prefix) {
  const [start, end] = lineBounds(text, Math.min(s, e), Math.max(s, e));
  const lines = text.slice(start, end).split('\n');
  const isList = prefix !== '> ';
  const has = l => l.trimStart().startsWith(prefix) && (prefix !== '- ' || !/^\s*- \[[ xX]\] /.test(l));
  const filled = lines.filter(l => l.trim());
  const remove = filled.length > 0 && filled.every(has);
  const out = lines.map((l) => {
    if (!l.trim() && lines.length > 1) return l;
    const ind = /^\s*/.exec(l)[0];
    if (remove) return ind + l.slice(ind.length + prefix.length);
    const body = isList ? l.replace(LIST_MARK, '$1') : l;
    const ind2 = /^\s*/.exec(body)[0];
    return ind2 + prefix + body.slice(ind2.length);
  });
  const block = out.join('\n');
  const text2 = text.slice(0, start) + block + text.slice(end);
  if (lines.length > 1) return res(text2, start, start + block.length);
  const d = out[0].length - lines[0].length;
  return res(text2, Math.max(start, Math.min(s, e) + d), Math.max(start, Math.max(s, e) + d));
}

/** Numbered list: `1. `, `2. `… on the selected lines, or remove them when every line is numbered. */
export function toggleNumbered(text, s, e) {
  const [start, end] = lineBounds(text, Math.min(s, e), Math.max(s, e));
  const lines = text.slice(start, end).split('\n');
  const filled = lines.filter(l => l.trim());
  const remove = filled.length > 0 && filled.every(l => /^\s*\d{1,9}[.)] /.test(l));
  let n = 0;
  const out = lines.map((l) => {
    if (!l.trim() && lines.length > 1) return l;
    const ind = /^\s*/.exec(l)[0];
    if (remove) return ind + l.slice(ind.length).replace(/^\d{1,9}[.)] /, '');
    n++;
    const body = l.replace(LIST_MARK, '$1');
    const ind2 = /^\s*/.exec(body)[0];
    return ind2 + n + '. ' + body.slice(ind2.length);
  });
  const block = out.join('\n');
  return res(text.slice(0, start) + block + text.slice(end), start, start + block.length);
}

/** Cycle the heading level of the line at the caret: none → # → ## → ### → none. */
export function toggleHeading(text, s, e = s) {
  const [start, end] = lineBounds(text, s, s);
  const line = text.slice(start, end);
  const m = /^(#{1,6})\s+/.exec(line);
  const level = m ? m[1].length : 0;
  const next = level >= 3 ? 0 : level + 1;
  const body = m ? line.slice(m[0].length) : line;
  const out = (next ? '#'.repeat(next) + ' ' : '') + body;
  const delta = out.length - line.length;
  return res(text.slice(0, start) + out + text.slice(end), clamp(s + delta, start + out.length), clamp(Math.max(s, e) + delta, start + out.length));
}

/** Fenced code block: wrap the selection (or an empty one) in ``` fences, or unwrap it. */
export function toggleCodeBlock(text, s, e, lang = '') {
  const a = Math.min(s, e), b = Math.max(s, e);
  const sel = text.slice(a, b);
  const m = /^```[^\n]*\n([\s\S]*?)\n?```$/.exec(sel);
  if (m) return res(text.slice(0, a) + m[1] + text.slice(b), a, a + m[1].length);
  const lead = a > 0 && text[a - 1] !== '\n' ? '\n' : '';
  const tail = b < text.length && text[b] !== '\n' ? '\n' : '';
  const open = lead + '```' + lang + '\n';
  const out = text.slice(0, a) + open + sel + '\n```' + tail + text.slice(b);
  return res(out, a + open.length, a + open.length + sel.length);
}

/** `[selection]()` with the caret in the parentheses. A selection that looks like a URL becomes the target. */
export function insertLink(text, s, e) {
  const a = Math.min(s, e), b = Math.max(s, e);
  const sel = text.slice(a, b);
  if (/^https?:\/\/\S+$/.test(sel)) {
    const out = text.slice(0, a) + '[](' + sel + ')' + text.slice(b);
    return res(out, a + 1);
  }
  const out = text.slice(0, a) + '[' + sel + ']()' + text.slice(b);
  return res(out, a + sel.length + 3);
}

/** `[[selection]]`, caret inside when there is no selection. */
export function insertWikilink(text, s, e, target = null) {
  const a = Math.min(s, e), b = Math.max(s, e);
  const name = target !== null ? target : text.slice(a, b);
  const out = text.slice(0, a) + '[[' + name + ']]' + text.slice(b);
  return target !== null ? res(out, a + name.length + 4) : res(out, a + 2, a + 2 + name.length);
}

/** Insert `str` at the selection (replacing it), caret after it. */
export function insertText(text, s, e, str) {
  const a = Math.min(s, e), b = Math.max(s, e);
  return res(text.slice(0, a) + str + text.slice(b), a + str.length);
}

const ITEM = /^(\s*)([-*+] \[[ xX]\] |[-*+] |\d{1,9}[.)] |> )(.*)$/;

/**
 * Enter at `caret`: on a list or quote line, continue it (`- `, `1. ` → `2. `, `- [ ] `, `> `); on an empty item,
 * remove the marker instead. null when the line is not a list or quote line (let the browser handle Enter).
 */
export function continueList(text, caret) {
  const start = text.lastIndexOf('\n', caret - 1) + 1;
  let end = text.indexOf('\n', caret);
  if (end < 0) end = text.length;
  const line = text.slice(start, end);
  const m = ITEM.exec(line);
  if (!m) return null;
  const [, ind, mark, rest] = m;
  const markEnd = start + ind.length + mark.length;
  if (caret < markEnd) return null;                          // caret inside the marker: plain Enter
  if (!rest.trim()) {
    return res(text.slice(0, start) + text.slice(end), start);
  }
  let next = mark;
  if (/^\[[ xX]\]/.test(mark.slice(2))) next = mark.slice(0, 2) + '[ ] ';
  const num = /^(\d{1,9})([.)]) $/.exec(mark);
  if (num) next = (parseInt(num[1], 10) + 1) + num[2] + ' ';
  const ins = '\n' + ind + next;
  return res(text.slice(0, caret) + ins + text.slice(caret), caret + ins.length);
}

/** Add two spaces to every selected line (Tab). */
export function indentLines(text, s, e) {
  const [start, end] = lineBounds(text, Math.min(s, e), Math.max(s, e));
  const lines = text.slice(start, end).split('\n');
  const block = lines.map(l => (l.trim() || lines.length === 1 ? '  ' + l : l)).join('\n');
  const added = block.length - (end - start);
  const firstAdd = lines[0].trim() || lines.length === 1 ? 2 : 0;
  return res(text.slice(0, start) + block + text.slice(end), s + firstAdd, Math.max(e, s) + added);
}

/** Remove up to two spaces (or a tab) from every selected line (Shift+Tab). */
export function outdentLines(text, s, e) {
  const [start, end] = lineBounds(text, Math.min(s, e), Math.max(s, e));
  const lines = text.slice(start, end).split('\n');
  const cut = lines.map(l => (l.startsWith('\t') ? 1 : /^ {1,2}/.exec(l) ? /^ {1,2}/.exec(l)[0].length : 0));
  const block = lines.map((l, i) => l.slice(cut[i])).join('\n');
  const total = cut.reduce((x, y) => x + y, 0);
  return res(text.slice(0, start) + block + text.slice(end), Math.max(start, s - cut[0]), Math.max(start, Math.max(e, s) - total));
}
