// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Markdown editing — the pure formatting transforms (SPEC §216), shared by the Note editor and the wiki editor (SPEC §806.15). No DOM, no imports:
 * every function takes the text and the selection (`start`/`end` in UTF-16
 * code units, the unit of a textarea's `selectionStart`/`selectionEnd`) and
 * returns `{text, start, end}` (the new text and selection) or `null` when the
 * key/button has nothing to do (the caller then lets the browser act).
 *
 * Behaviour is ERI Note's (`NoteDoc.kt`, the format pill) wherever the app
 * defines it: bold/code on a caret put the marks around it, toggling off with
 * the marks around the selection, the heading level already there reverts,
 * bullet/checklist cycle item → plain → item, a code block goes after the
 * cursor's line, Enter in a checklist item splits it and Enter on an empty one
 * ends the list, Backspace at the start of an item's text drops its box.
 * WEB ADDITIONS (the app has none of these): italic, strike, numbered list,
 * quote, link, rule, indent/outdent, list continuation for bullets, numbered
 * lists and quotes, toggle-off with the marks inside the selection, multi-line
 * selections for every line transform.
 *
 * Lines are split on `\n`; a `\r` before it (CRLF) stays at the end of its
 * line, and new line breaks use the text's own style.
 */

const eolOf = text => (text.includes('\r\n') ? '\r\n' : '\n');

/** The lines of `text`: `{start, end, next}`; `end` excludes the break (and a CR before it), `next` is the next line's start (absent on the last line). */
function lineIndex(text) {
  const out = [];
  let start = 0;
  for (;;) {
    const nl = text.indexOf('\n', start);
    if (nl < 0) { out.push({ start, end: text.length }); break; }
    out.push({ start, end: nl > start && text[nl - 1] === '\r' ? nl - 1 : nl, next: nl + 1 });
    start = nl + 1;
  }
  return out;
}

/** Index of the line holding offset `p` (a position at a line's end belongs to that line). */
function lineAt(lines, p) {
  let i = 0;
  while (i + 1 < lines.length && lines[i + 1].start <= p) i++;
  return i;
}

/** The lines a selection touches; one that ends right at a line start leaves that line out. */
function touched(text, s, e) {
  const lines = lineIndex(text);
  const i = lineAt(lines, s);
  let j = lineAt(lines, e);
  if (e > s && j > i && e === lines[j].start) j--;
  return { lines, i, j };
}

const order = (text, s, e) => {
  const c = n => Math.max(0, Math.min(text.length, n));
  return [c(Math.min(s, e)), c(Math.max(s, e))];
};

// ── line classification ──────────────────────────────────────────────────────

const CHECK = /^([ \t]*)([-*+])(\s+)\[([ xX])\](\s?)(.*)$/;
const BULLET = /^([ \t]*)([-*+])(\s+)(.*)$/;
const NUMBERED = /^([ \t]*)(\d{1,9})([.)])(\s+)(.*)$/;
const QUOTE = /^([ \t]*)>[ ]?(.*)$/;
const HEADING = /^(#{1,6})\s+/;

/**
 * `{kind, indent, lead, rest, …}`: kind is check | bullet | numbered | quote |
 * plain | blank; `lead` is the length of everything before the item's text
 * (the app's `Check.lead`: indent, marker, box, one space).
 */
export function classify(line) {
  let m = CHECK.exec(line);
  if (m) return { kind: 'check', indent: m[1], marker: m[2], checked: m[4] !== ' ', lead: line.length - m[6].length, rest: m[6] };
  m = BULLET.exec(line);
  if (m) return { kind: 'bullet', indent: m[1], marker: m[2], lead: line.length - m[4].length, rest: m[4] };
  m = NUMBERED.exec(line);
  if (m) return { kind: 'numbered', indent: m[1], n: Number(m[2]), delim: m[3], gap: m[4], lead: line.length - m[5].length, rest: m[5] };
  m = QUOTE.exec(line);
  if (m) return { kind: 'quote', indent: m[1], lead: line.length - m[2].length, rest: m[2] };
  return { kind: line.trim() ? 'plain' : 'blank', indent: /^[ \t]*/.exec(line)[0], lead: 0, rest: line };
}

/**
 * Rewrites the touched lines with `fn(line, k, classified) → newLine` and moves
 * the selection with them (a position keeps its place in the text; one inside a
 * removed/added prefix lands after it, like the app's `col + delta`).
 */
function rewrite(text, s, e, fn, { skipBlank = false } = {}) {
  const [a, b] = order(text, s, e);
  const { lines, i, j } = touched(text, a, b);
  const changes = [];
  let out = '';
  let shift = 0;
  let cursor = 0;
  let k = 0;
  for (let n = i; n <= j; n++) {
    const L = lines[n];
    const old = text.slice(L.start, L.end);
    const c = classify(old);
    if (skipBlank && j > i && c.kind === 'blank') continue;
    const nu = fn(old, k++, c);
    if (nu === old) continue;
    out += text.slice(cursor, L.start) + nu;
    cursor = L.end;
    changes.push({ start: L.start, end: L.end, delta: nu.length - old.length, nstart: L.start + shift });
    shift += nu.length - old.length;
  }
  out += text.slice(cursor);
  const map = p => {
    let total = 0;
    for (const c of changes) {
      if (p > c.end) { total += c.delta; continue; }
      if (p >= c.start) return Math.max(c.nstart, p + total + c.delta);
      break;
    }
    return p + total;
  };
  return { text: out, start: map(a), end: map(b) };
}

/** The kinds of the touched lines (blank ones skipped in a multi-line selection). */
function kindsOf(text, s, e) {
  const kinds = [];
  rewrite(text, s, e, (l, k, c) => { kinds.push(c.kind); return l; }, { skipBlank: true });
  return kinds;
}

// ── inline marks ─────────────────────────────────────────────────────────────

const MARKS = { bold: '**', italic: '*', strike: '~~', code: '`' };

/** Length of the run of `*` that starts at `from` and goes in direction `step`, within [lo, hi). */
function starRun(text, from, step, lo, hi) {
  let n = 0;
  for (let p = from; p >= lo && p < hi && text[p] === '*'; p += step) n++;
  return n;
}

/**
 * Bold / italic / strike / inline code. Caret: the marks go around it (`****`,
 * caret between). Selection: marks around it and the selection stays on the
 * same text; already wrapped (marks outside it, or inside it) → taken away.
 * A multi-line selection is wrapped line by line; whitespace at a selection's
 * edges stays outside the marks (`** x **` is not bold).
 */
export function toggleInline(text, s, e, kind) {
  const mk = MARKS[kind];
  const m = mk.length;
  const [a, b] = order(text, s, e);
  const { lines, i, j } = touched(text, a, b);
  const segs = [];
  // the text between a wrapped span's marks holds no mark of its own (`**a** and **b**` is two spans, not one)
  const star = kind === 'bold' || kind === 'italic';
  const pure = (x, y) => (star ? text.slice(x, y).replace(/^\*+/, '').replace(/\*+$/, '').includes('*') : text.slice(x + m, y - m).includes(mk)) === false;
  for (let n = i; n <= j; n++) {
    const L = lines[n];
    let x = Math.max(a, L.start);
    let y = Math.min(b, L.end);
    if (b > a) {
      while (x < y && /\s/.test(text[x])) x++;
      while (y > x && /\s/.test(text[y - 1])) y--;
      if (x >= y) continue;
      // a selection that reaches into the first/last mark of a line that is wrapped as a whole: take the whole line
      let t0 = L.start; while (t0 < L.end && /\s/.test(text[t0])) t0++;
      let t1 = L.end; while (t1 > t0 && /\s/.test(text[t1 - 1])) t1--;
      if (x <= t0 + m && y >= t1 - m && t1 - t0 > 2 * m && text.slice(t0, t0 + m) === mk && text.slice(t1 - m, t1) === mk && pure(t0, t1)) { x = t0; y = t1; }
    }
    segs.push({ x, y, L });
  }
  if (!segs.length) return null;
  // `*` runs: ** is bold, an odd run is italic (*** is both)
  const stars = ({ x, y, L }) => Math.min(starRun(text, x - 1, -1, L.start, L.end), starRun(text, y, 1, L.start, L.end));
  const starsIn = ({ x, y }) => Math.min(starRun(text, x, 1, x, y), starRun(text, y - 1, -1, x, y));
  const has = (w) => (kind === 'bold' ? w >= 2 : w % 2 === 1);
  const state = g => {
    if (kind === 'bold' || kind === 'italic') {
      if (has(stars(g))) return 'out';
      if (b > a && g.y - g.x > 2 * m && has(starsIn(g)) && pure(g.x, g.y)) return 'in';
      return '';
    }
    if (g.x - m >= g.L.start && g.y + m <= g.L.end && text.slice(g.x - m, g.x) === mk && text.slice(g.y, g.y + m) === mk) return 'out';
    if (b > a && g.y - g.x >= 2 * m && text.slice(g.x, g.x + m) === mk && text.slice(g.y - m, g.y) === mk && pure(g.x, g.y)) return 'in';
    return '';
  };
  const states = segs.map(state);
  const unwrap = states.every(Boolean);
  const ops = [];   // {pos, del, ins, open}
  segs.forEach((g, k) => {
    if (unwrap) {
      const at = states[k] === 'out' ? [g.x - m, g.y] : [g.x, g.y - m];
      ops.push({ pos: at[0], del: m, ins: '', open: true }, { pos: at[1], del: m, ins: '', open: false });
    } else if (!states[k]) {
      ops.push({ pos: g.x, del: 0, ins: mk, open: true }, { pos: g.y, del: 0, ins: mk, open: false });
    }
  });
  ops.sort((p, q) => p.pos - q.pos);
  let out = '';
  let cur = 0;
  for (const o of ops) { out += text.slice(cur, o.pos) + o.ins; cur = o.pos + o.del; }
  out += text.slice(cur);
  const shiftFor = P => {
    let d = 0;
    for (const o of ops) {
      if (o.ins) { if (o.pos < P || (o.pos === P && o.open)) d += o.ins.length; }
      else if (o.pos + o.del <= P) d -= o.del;
    }
    return d;
  };
  return { text: out, start: a + shiftFor(a), end: b + shiftFor(b) };
}

// ── line-level toggles ───────────────────────────────────────────────────────

/**
 * Heading `level` 1-3 (the app's menu) or 0 = «Normale» for the cursor's
 * lines. The level already there reverts the line to plain text.
 */
export function setHeading(text, s, e, level) {
  const levels = [];
  rewrite(text, s, e, l => { levels.push(HEADING.exec(l)?.[1].length || 0); return l; }, { skipBlank: true });
  const revert = level <= 0 || (levels.length > 0 && levels.every(n => n === level));
  return rewrite(text, s, e, l => {
    const m = HEADING.exec(l);
    const plain = m ? l.slice(m[0].length) : l;
    return revert ? plain : `${'#'.repeat(level)} ${plain}`;
  }, { skipBlank: true });
}

const body = (l, c) => (c.kind === 'check' || c.kind === 'bullet' || c.kind === 'numbered' ? c.rest : l.slice(c.indent.length));

function toggleList(text, s, e, kind) {
  const kinds = kindsOf(text, s, e);
  const remove = kinds.length > 0 && kinds.every(k => k === kind);
  let n = 1;   // a numbered list continues the one just above
  if (kind === 'numbered') {
    const lines = lineIndex(text);
    const i = lineAt(lines, order(text, s, e)[0]);
    if (i > 0) {
      const prev = classify(text.slice(lines[i - 1].start, lines[i - 1].end));
      if (prev.kind === 'numbered') n = prev.n + 1;
    }
  }
  return rewrite(text, s, e, (l, k, c) => {
    if (remove) return c.indent + body(l, c);
    if (kind === 'bullet') return `${c.indent}- ${body(l, c)}`;
    if (kind === 'check') return c.kind === 'bullet' ? `${c.indent}${c.marker} [ ] ${c.rest}` : `${c.indent}- [ ] ${body(l, c)}`;
    return `${c.indent}${n++}. ${body(l, c)}`;
  }, { skipBlank: true });
}
/** The app's «bullet list»: item → bullet, bullet → plain, plain → bullet. */
export const toggleBullet = (text, s, e) => toggleList(text, s, e, 'bullet');
/** The app's «checkbox»: item → plain, bullet → item (same marker), plain → item. */
export const toggleChecklist = (text, s, e) => toggleList(text, s, e, 'check');
export const toggleNumbered = (text, s, e) => toggleList(text, s, e, 'numbered');

export function toggleQuote(text, s, e) {
  const kinds = kindsOf(text, s, e);
  const remove = kinds.length > 0 && kinds.every(k => k === 'quote');
  return rewrite(text, s, e, (l, k, c) => {
    if (remove) return c.indent + c.rest;
    const ind = /^[ \t]*/.exec(l)[0];
    return `${ind}> ${l.slice(ind.length)}`;
  }, { skipBlank: true });
}

const LIST_KINDS = new Set(['check', 'bullet', 'numbered']);

/**
 * Tab / Shift+Tab (`back`): two spaces per level, the app's depth step. Only on
 * a list line or a multi-line selection; `null` elsewhere so Tab still moves
 * the keyboard focus out of the text (`force`: the toolbar buttons indent any line).
 */
export function indent(text, s, e, back = false, force = false) {
  const [a, b] = order(text, s, e);
  const { lines, i, j } = touched(text, a, b);
  if (i === j && !force && !LIST_KINDS.has(classify(text.slice(lines[i].start, lines[i].end)).kind)) return null;
  return rewrite(text, a, b, l => {
    if (!back) return l.trim() ? `  ${l}` : l;
    if (l.startsWith('\t')) return l.slice(1);
    const m = /^ {1,2}/.exec(l);
    return m ? l.slice(m[0].length) : l;
  });
}

/**
 * A ``` block. Caret: after the cursor's line, caret on its empty line (the
 * app). Selection: its lines are wrapped; wrapped already → unwrapped.
 */
export function codeBlock(text, s, e) {
  const [a, b] = order(text, s, e);
  const eol = eolOf(text);
  const { lines, i, j } = touched(text, a, b);
  const fence = n => n >= 0 && n < lines.length && /^ {0,3}```[^`]*$/.test(text.slice(lines[n].start, lines[n].end));
  if (a === b) {
    if (!text) return { text: `\`\`\`${eol}${eol}\`\`\``, start: 3 + eol.length, end: 3 + eol.length };
    const at = lines[i].end;
    const caret = at + eol.length + 3 + eol.length;
    return { text: `${text.slice(0, at)}${eol}\`\`\`${eol}${eol}\`\`\`${text.slice(at)}`, start: caret, end: caret };
  }
  if (fence(i - 1) && fence(j + 1)) {
    const open = lines[i - 1];
    const close = lines[j + 1];
    const out = text.slice(0, open.start) + text.slice(lines[i].start, lines[j].end) + text.slice(close.end);
    const cut = lines[i].start - open.start;
    return { text: out, start: a - cut, end: b - cut };
  }
  const first = lines[i].start;
  const last = lines[j].end;
  const out = `${text.slice(0, first)}\`\`\`${eol}${text.slice(first, last)}${eol}\`\`\`${text.slice(last)}`;
  const d = 3 + eol.length;
  return { text: out, start: a + d, end: b + d };
}

/** `[selection](url)` with `url` selected; a selected URL becomes `[](url)` with the caret in the brackets; a caret gives `[](url)`. */
export function link(text, s, e) {
  const [a, b] = order(text, s, e);
  const sel = text.slice(a, b);
  if (a === b || /^(https?:\/\/|mailto:|www\.)\S+$/i.test(sel)) {
    const url = a === b ? 'url' : sel;
    return { text: `${text.slice(0, a)}[](${url})${text.slice(b)}`, start: a + 1, end: a + 1 };
  }
  const u = a + sel.length + 3;
  return { text: `${text.slice(0, a)}[${sel}](url)${text.slice(b)}`, start: u, end: u + 3 };
}

/** A horizontal rule after the cursor's line, with a blank line before it (text directly above `---` would make a heading). */
export function rule(text, s, e) {
  const [, b] = order(text, s, e);
  const eol = eolOf(text);
  const { lines, j } = touched(text, b, b);
  const at = lines[j].end;
  const lead = text.slice(lines[j].start, at).trim() ? eol + eol : '';
  const rest = text.slice(at);
  const tail = rest.startsWith(eol) ? rest.slice(eol.length) : rest;
  const caret = at + lead.length + 3 + eol.length;
  return { text: `${text.slice(0, at)}${lead}---${eol}${tail}`, start: caret, end: caret };
}

// ── Enter / Backspace in lists ───────────────────────────────────────────────

/**
 * Enter at a caret in a list item (checklist, bullet, numbered, quote): splits
 * the item, the text after the caret moves to a new item (a checked box starts
 * unchecked). Enter on an empty item ends the list: the line becomes empty.
 * `null` = not an item, the caret is inside the marker, or a selection: the
 * browser inserts the line break.
 */
export function enter(text, s, e) {
  if (s !== e) return null;
  const lines = lineIndex(text);
  const L = lines[lineAt(lines, s)];
  if (s > L.end) return null;
  const line = text.slice(L.start, L.end);
  const c = classify(line);
  if (!LIST_KINDS.has(c.kind) && c.kind !== 'quote') return null;
  const col = s - L.start;
  if (col < c.lead) return null;
  if (!c.rest.trim()) return { text: text.slice(0, L.start) + text.slice(L.end), start: L.start, end: L.start };
  let lead = line.slice(0, c.lead);
  if (c.kind === 'check') lead = lead.replace(/\[[xX]\]/, '[ ]');
  else if (c.kind === 'numbered') lead = `${c.indent}${c.n + 1}${c.delim}${c.gap}`;
  const eol = eolOf(text);
  const caret = s + eol.length + lead.length;
  return { text: text.slice(0, s) + eol + lead + text.slice(s), start: caret, end: caret };
}

/** Backspace right after an item's marker (the app: at the start of a checklist item's text): the marker, box and indent go. */
export function backspace(text, s, e) {
  if (s !== e) return null;
  const lines = lineIndex(text);
  const L = lines[lineAt(lines, s)];
  const c = classify(text.slice(L.start, L.end));
  if ((!LIST_KINDS.has(c.kind) && c.kind !== 'quote') || s - L.start !== c.lead) return null;
  return { text: text.slice(0, L.start) + c.rest + text.slice(L.end), start: L.start, end: L.start };
}

// ── what the DOM layer needs ─────────────────────────────────────────────────

const isHigh = c => c >= 0xd800 && c <= 0xdbff;
const isLow = c => c >= 0xdc00 && c <= 0xdfff;

/**
 * The smallest replacement that turns `from` into `to`: `{at, remove, insert}`,
 * never cutting a surrogate pair in two. The DOM layer selects
 * `[at, at+remove)` and types `insert`, so the browser's undo stack records one
 * small edit instead of replacing the whole text.
 */
export function diffEdit(from, to) {
  const max = Math.min(from.length, to.length);
  let p = 0;
  while (p < max && from.charCodeAt(p) === to.charCodeAt(p)) p++;
  let q = 0;
  while (q < max - p && from.charCodeAt(from.length - 1 - q) === to.charCodeAt(to.length - 1 - q)) q++;
  if (p > 0 && isHigh(from.charCodeAt(p - 1))) p--;
  if (q > 0 && isLow(from.charCodeAt(from.length - q))) q = Math.max(0, q - 1);
  if (p + q > max) q = max - p;
  return { at: p, remove: from.length - q - p, insert: to.slice(p, to.length - q) };
}

// ── checklist boxes in the read view ─────────────────────────────────────────

const LINES = /\r\n|\r|\n/;
const FENCE = /^ {0,3}(`{3,}|~{3,})/;
/** What the Markdown renderer draws as a checkbox: a list item (also inside a quote) whose text starts with `[ ]`/`[x]` + whitespace. */
const TASK = /^(\s*(?:>\s*)*)([-*+]|\d{1,9}[.)])\s+\[([ xX])\]\s/;

/**
 * The source lines (0-based; lines split like the app's `lines()`) that the
 * renderer draws as checkboxes, in order, fenced code left out. The read view
 * maps its n-th checkbox to the n-th of these (and leaves them disabled when
 * the counts differ).
 */
export function taskLines(content) {
  const out = [];
  let fence = '';
  String(content ?? '').split(LINES).forEach((line, i) => {
    const f = FENCE.exec(line);
    if (f) {
      if (!fence) fence = f[1][0];
      else if (f[1][0] === fence) fence = '';
      return;
    }
    if (!fence && TASK.test(line)) out.push(i);
  });
  return out;
}

/**
 * `Checklists.toggle` of the app: the box on `line` flipped, the line rebuilt
 * as `<indent><marker> [<x| >] <text>` without trailing space; every line
 * break comes out as `\n`. Unchanged when that line is not an item.
 */
export function toggleTask(content, line) {
  const lines = String(content ?? '').split(LINES);
  if (!(line >= 0 && line < lines.length)) return content;
  const m = /^(\s*(?:>\s*)*)([-*+]|\d{1,9}[.)])\s+\[([ xX])\]\s?(.*)$/.exec(lines[line]);
  if (!m) return content;
  lines[line] = `${m[1]}${m[2]} [${m[3] === ' ' ? 'x' : ' '}] ${m[4]}`.trimEnd();
  return lines.join('\n');
}
