// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Markdown → HTML for the chat (assistant answers, streamed).
 *
 * Why not js/ui.js mdToHtml: that one is a one-level converter for wiki pages.
 * The chat needs fenced code with a language label and a copy button, syntax
 * colouring, aligned tables, nested lists, strikethrough, autolinks — and it
 * must render a HALF-WRITTEN answer sensibly at every `text_delta`: an
 * unterminated ``` fence is an open code block, a table without its separator
 * row yet is still a paragraph.
 *
 * Why not a vendored library (marked, markdown-it + highlight.js): ~60-120 KB
 * for features a chat answer never uses, plus a sanitizer, because those
 * libraries pass raw HTML through. Here there is no raw HTML at all: every
 * character of the input is escaped first, and only the markup this file
 * writes reaches the page. That is the security property, and it is what the
 * unit tests in mem0-dashboard/tests/ pin down.
 *
 * Leaf module: no imports (it runs in node for the tests, and ui.js pulls in
 * i18n.js, which fetches the locale files at load).
 *
 * Markup is built by string concatenation on purpose, not template literals:
 * every piece is already escaped, and scripts/ui-lint.mjs counts `${…}` inside
 * markup literals as potential XSS — concatenation keeps that signal honest.
 */

export function escHtml(s) {
  return String(s ?? '').replace(/[&<>"']/g, c =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

// ── syntax highlighting ──────────────────────────────────────────────────────
// A tokenizer, not a grammar: comments, strings, numbers and a keyword list per
// language family. Enough to make code readable; nothing is executed or
// interpreted, and the output is escaped like everything else.
const KW = {
  js: 'async await break case catch class const continue default delete do else export extends false finally for from function if import in instanceof let new null of return static super switch this throw true try typeof undefined var void while yield',
  py: 'and as assert async await break class continue def del elif else except False finally for from global if import in is lambda None nonlocal not or pass raise return self True try while with yield',
  sh: 'case do done echo elif else esac exit export fi for function if in local read return set shift then unset until while',
  sql: 'add all alter and as asc between by case create delete desc distinct drop else end exists from group having in index inner insert into is join key left like limit not null on or order outer primary references right select set table then union unique update values view when where with',
  go: 'break case chan const continue default defer else fallthrough false for func go goto if import interface map nil package range return select struct switch true type var',
  c: 'auto bool break case catch char class const continue default delete do double else enum extern false final float for fun if import int interface long namespace new null override package private protected public return short signed static struct super switch this throw true try typedef val var void volatile while',
  rs: 'as async await break const continue crate else enum false fn for if impl in let loop match mod move mut pub ref return self Self static struct super trait true type unsafe use where while',
  css: 'important',
  json: 'true false null',
};
const ALIAS = {
  javascript: 'js', ts: 'js', typescript: 'js', jsx: 'js', tsx: 'js', mjs: 'js', node: 'js',
  python: 'py', python3: 'py', bash: 'sh', shell: 'sh', zsh: 'sh', console: 'sh', shellscript: 'sh',
  postgres: 'sql', postgresql: 'sql', sqlite: 'sql', mysql: 'sql', golang: 'go',
  java: 'c', kotlin: 'c', kt: 'c', cpp: 'c', 'c++': 'c', cs: 'c', csharp: 'c', swift: 'c',
  dart: 'c', php: 'c', rust: 'rs', scss: 'css', less: 'css', yaml: 'sh', yml: 'sh',
  toml: 'sh', ini: 'sh', dockerfile: 'sh', make: 'sh', makefile: 'sh',
};
const HASH_COMMENT = new Set(['py', 'sh']);

export function langFamily(lang) {
  const l = String(lang || '').trim().toLowerCase();
  return KW[l] ? l : (ALIAS[l] || '');
}

/** Escaped, coloured HTML of `code`. Unknown language → escaped only. */
export function highlight(code, lang) {
  const fam = langFamily(lang);
  if (!fam) return escHtml(code);
  const kws = new Set(KW[fam].split(' '));
  const parts = [
    fam === 'sql' ? '--[^\\n]*' : null,
    HASH_COMMENT.has(fam) ? '#[^\\n]*' : null,
    fam === 'json' || HASH_COMMENT.has(fam) ? null : '\\/\\/[^\\n]*|\\/\\*[\\s\\S]*?(?:\\*\\/|$)',
    fam === 'py' ? '"""[\\s\\S]*?(?:"""|$)|\'\'\'[\\s\\S]*?(?:\'\'\'|$)' : null,
    '"(?:[^"\\\\\\n]|\\\\.)*"?|\'(?:[^\'\\\\\\n]|\\\\.)*\'?',
    fam === 'js' || fam === 'go' || fam === 'sh' ? '`(?:[^`\\\\]|\\\\.)*`?' : null,
    '\\b\\d[\\d_]*(?:\\.\\d+)?(?:[eE][+-]?\\d+)?\\b|\\b0x[0-9a-fA-F]+\\b',
    '[A-Za-z_$][\\w$]*',
  ].filter(Boolean);
  const re = new RegExp(parts.join('|'), 'g');
  let out = '', last = 0, m;
  while ((m = re.exec(code)) !== null) {
    if (m[0] === '') { re.lastIndex++; continue; }
    out += escHtml(code.slice(last, m.index));
    const tok = m[0];
    let cls = '';
    const c0 = tok[0];
    if (tok.startsWith('//') || tok.startsWith('/*') || tok.startsWith('--')
        || (c0 === '#' && HASH_COMMENT.has(fam))) cls = 'tok-c';
    else if (c0 === '"' || c0 === "'" || c0 === '`') cls = 'tok-s';
    else if (/^\d|^0x/.test(tok)) cls = 'tok-n';
    else if (kws.has(fam === 'sql' ? tok.toLowerCase() : tok)) cls = 'tok-k';
    out += cls ? '<span class="' + cls + '">' + escHtml(tok) + '</span>' : escHtml(tok);
    last = m.index + tok.length;
  }
  return out + escHtml(code.slice(last));
}

// ── inline ───────────────────────────────────────────────────────────────────
const SAFE_URL = /^(https?:\/\/|mailto:)/i;

function linkHtml(text, url) {
  return '<a href="' + escHtml(url) + '" target="_blank" rel="noopener noreferrer">' + text + '</a>';
}

/** Inline markdown of one line (or a few joined lines) → escaped HTML. */
export function inline(src) {
  // Code spans first: their content is literal and must not be formatted.
  const slots = [];
  const keep = html => '\u0000' + (slots.push(html) - 1) + '\u0000';
  let s = String(src ?? '').replace(/\u0000/g, '');
  s = s.replace(/(`+)([^`]|[^`][\s\S]*?[^`])\1(?!`)/g,
    (_, __, code) => keep('<code>' + escHtml(code.trim() || code) + '</code>'));
  // [text](url) — only http(s) and mailto; anything else stays plain text.
  s = s.replace(/\[([^\]\n]+)\]\(\s*<?([^)\s>]+)>?(?:\s+"[^"]*")?\s*\)/g, (all, text, url) =>
    SAFE_URL.test(url) ? keep(linkHtml(formatEmphasis(escHtml(text)), url)) : all);
  // bare URLs
  s = s.replace(/\bhttps?:\/\/[^\s<>"'`]+[^\s<>"'`.,;:!?)\]]/g, url => keep(linkHtml(escHtml(url), url)));
  s = formatEmphasis(escHtml(s));
  return s.replace(/\u0000(\d+)\u0000/g, (_, i) => slots[+i]);
}

function formatEmphasis(h) {
  return h
    .replace(/\*\*(?=\S)([\s\S]*?\S)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[^\w])__(?=\S)([\s\S]*?\S)__(?!\w)/g, '$1<strong>$2</strong>')
    .replace(/~~(?=\S)([\s\S]*?\S)~~/g, '<del>$1</del>')
    .replace(/(^|[^\w*])\*(?=[^\s*])([^*\n]*?[^\s*])\*(?![\w*])/g, '$1<em>$2</em>')
    .replace(/(^|[^\w])_(?=[^\s_])([^_\n]*?[^\s_])_(?!\w)/g, '$1<em>$2</em>');
}

// ── blocks ───────────────────────────────────────────────────────────────────
const FENCE = /^ {0,3}(`{3,}|~{3,})\s*([\w+#.-]*)[^\n]*$/;
const HEADING = /^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$/;
const HR = /^ {0,3}([-*_])(?:\s*\1){2,}\s*$/;
const LIST_ITEM = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
const TABLE_SEP = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;

function splitRow(line) {
  let t = line.trim();
  if (t.startsWith('|')) t = t.slice(1);
  if (t.endsWith('|') && !t.endsWith('\\|')) t = t.slice(0, -1);
  const cells = [];
  let cur = '';
  for (let i = 0; i < t.length; i++) {
    if (t[i] === '\\' && t[i + 1] === '|') { cur += '|'; i++; }
    else if (t[i] === '|') { cells.push(cur.trim()); cur = ''; }
    else cur += t[i];
  }
  cells.push(cur.trim());
  return cells;
}

function tableHtml(head, sep, rows) {
  const align = splitRow(sep).map(c => {
    const l = c.startsWith(':'), r = c.endsWith(':');
    return l && r ? 'center' : r ? 'right' : l ? 'left' : '';
  });
  const cell = (tag, txt, i) => '<' + tag + (align[i] ? ' class="md-al-' + align[i] + '"' : '')
    + '>' + inline(txt) + '</' + tag + '>';
  const cols = head.length;
  let h = '<div class="md-table"><table><thead><tr>' + head.map((c, i) => cell('th', c, i)).join('')
    + '</tr></thead><tbody>';
  for (const r of rows) {
    const cells = r.slice(0, cols);
    while (cells.length < cols) cells.push('');
    h += '<tr>' + cells.map((c, i) => cell('td', c, i)).join('') + '</tr>';
  }
  return h + '</tbody></table></div>';
}

/** Code block with header (language + copy button). `labels.copy` is i18n. */
export function codeBlockHtml(code, lang, labels = {}) {
  const fam = langFamily(lang);
  return '<div class="md-code"><div class="md-code-head"><span class="md-code-lang">'
    + escHtml(lang || '') + '</span><button type="button" class="md-copy" data-action="copy-code">'
    + escHtml(labels.copy || 'Copy') + '</button></div><pre><code'
    + (fam ? ' class="lang-' + escHtml(fam) + '"' : '') + '>' + highlight(code, lang)
    + '</code></pre></div>';
}

function listHtml(items) {
  // items: [{indent, ordered, start, text}] → nested lists by indentation
  let html = '';
  const stack = [];   // [{indent, tag}]
  for (const it of items) {
    while (stack.length && it.indent < stack[stack.length - 1].indent) {
      html += '</li></' + stack.pop().tag + '>';
    }
    const top = stack[stack.length - 1];
    if (!top || it.indent > top.indent) {
      const tag = it.ordered ? 'ol' : 'ul';
      html += '<' + tag + (it.ordered && it.start !== 1 ? ' start="' + it.start + '"' : '') + '>';
      stack.push({ indent: it.indent, tag });
    } else {
      html += '</li>';
    }
    const task = /^\[([ xX])\]\s+(.*)$/.exec(it.text);
    html += task
      ? '<li class="md-task"><input type="checkbox" disabled' + (task[1] !== ' ' ? ' checked' : '')
        + '> ' + inline(task[2])
      : '<li>' + inline(it.text);
    for (const extra of it.more) html += '<br>' + inline(extra);
  }
  while (stack.length) html += '</li></' + stack.pop().tag + '>';
  return html;
}

/**
 * A numbered list a model wrote on ONE line («1. A — x 2. B — y 3. C») as separate lines, so it
 * renders as the list it is (SPEC §312.5). Strict: at least three markers, consecutive from 1, each
 * preceded by a space (or the line start) and followed by a space; lines with code spans, tables or
 * links are left alone. null when the line is not such a run-on list.
 */
export function splitRunOnList(line) {
  const s = String(line ?? '');
  if (s.length < 12 || /[`|]/.test(s) || /\]\(/.test(s)) return null;
  const marks = [];
  let from = 0;
  for (let want = 1; want <= 99; want++) {
    const rx = new RegExp(`(^|\\s)${want}\\.\\s+(?=\\S)`, 'g');
    rx.lastIndex = from;
    const m = rx.exec(s);
    if (!m) break;
    marks.push({ at: m.index + m[1].length, len: m[0].length - m[1].length });
    from = m.index + m[0].length;
  }
  if (marks.length < 3) return null;
  const out = [];
  const lead = s.slice(0, marks[0].at).trim();
  if (lead) out.push(lead, '');
  marks.forEach((mk, i) => {
    const end = i + 1 < marks.length ? marks[i + 1].at : s.length;
    out.push(s.slice(mk.at, end).trim());
  });
  return out;
}

/**
 * Markdown → safe HTML.
 * @param {string} md
 * @param {{copy?: string}} [labels] translated UI strings used in the markup
 */
export function renderMarkdown(md, labels = {}) {
  const lines = String(md ?? '').replace(/\r\n?/g, '\n').split('\n');
  let html = '';
  let para = [];
  const flushPara = () => {
    if (para.length) { html += '<p>' + para.map(inline).join('<br>') + '</p>'; para = []; }
  };
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    let m;
    if ((m = FENCE.exec(line))) {
      flushPara();
      const fence = m[1], lang = m[2];
      const body = [];
      i++;
      while (i < lines.length && !new RegExp('^ {0,3}' + fence[0] + '{' + fence.length + ',}\\s*$').test(lines[i])) {
        body.push(lines[i]); i++;
      }
      i++;   // closing fence (or past the end while streaming)
      html += codeBlockHtml(body.join('\n'), lang, labels);
      continue;
    }
    if (!line.trim()) { flushPara(); i++; continue; }
    const runOn = splitRunOnList(line);
    if (runOn) { lines.splice(i, 1, ...runOn); continue; }
    if ((m = HEADING.exec(line))) {
      flushPara();
      const lvl = m[1].length;
      html += '<h' + lvl + '>' + inline(m[2]) + '</h' + lvl + '>';
      i++; continue;
    }
    if (HR.test(line)) { flushPara(); html += '<hr>'; i++; continue; }
    if (/^\s*>/.test(line)) {
      flushPara();
      const quote = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) { quote.push(lines[i].replace(/^\s*>\s?/, '')); i++; }
      html += '<blockquote>' + renderMarkdown(quote.join('\n'), labels) + '</blockquote>';
      continue;
    }
    if (line.includes('|') && i + 1 < lines.length && TABLE_SEP.test(lines[i + 1])
        && lines[i + 1].includes('-')) {
      flushPara();
      const head = splitRow(line), sep = lines[i + 1];
      const rows = [];
      i += 2;
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) { rows.push(splitRow(lines[i])); i++; }
      html += tableHtml(head, sep, rows);
      continue;
    }
    if ((m = LIST_ITEM.exec(line))) {
      flushPara();
      const items = [];
      while (i < lines.length) {
        const lm = LIST_ITEM.exec(lines[i]);
        if (lm) {
          const ordered = /\d/.test(lm[2]);
          items.push({ indent: lm[1].replace(/\t/g, '    ').length, ordered,
                       start: ordered ? parseInt(lm[2], 10) : 1, text: lm[3], more: [] });
          i++;
        } else if (lines[i].trim() && /^\s{2,}/.test(lines[i]) && items.length) {
          items[items.length - 1].more.push(lines[i].trim()); i++;
        } else break;
      }
      html += listHtml(items);
      continue;
    }
    para.push(line.trim());
    i++;
  }
  flushPara();
  return html;
}
