// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the chat's markdown renderer: `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { renderMarkdown, inline, highlight, escHtml } from '../js/chat/markdown.js';

test('raw HTML is always escaped, never passed through', () => {
  const h = renderMarkdown('<img src=x onerror=alert(1)> <script>alert(1)</script>');
  assert.ok(!h.includes('<img'));
  assert.ok(!h.includes('<script'));
  assert.ok(h.includes('&lt;img src=x onerror=alert(1)&gt;'));
});

test('javascript: and data: links stay plain text', () => {
  for (const url of ['javascript:alert(1)', 'data:text/html,<b>x</b>', 'vbscript:x']) {
    const h = inline(`[click](${url})`);
    assert.ok(!h.includes('<a '), url);
    assert.ok(!h.includes('href'), url);
  }
});

test('http(s) links are links, with rel noopener and escaped quotes', () => {
  const h = inline('see [docs](https://example.org/a?b=1&c="x") now');
  assert.match(h, /<a href="https:\/\/example\.org\/a\?b=1&amp;c=&quot;x&quot;" target="_blank" rel="noopener noreferrer">docs<\/a>/);
});

test('bare URLs become links without the trailing punctuation', () => {
  const h = inline('Go to https://example.org/path.');
  assert.ok(h.includes('<a href="https://example.org/path"'));
  assert.ok(h.endsWith('</a>.'));
});

test('emphasis, strike and inline code (code is literal)', () => {
  const h = inline('**bold** *it* ~~old~~ `a **b** <c>`');
  assert.ok(h.includes('<strong>bold</strong>'));
  assert.ok(h.includes('<em>it</em>'));
  assert.ok(h.includes('<del>old</del>'));
  assert.ok(h.includes('<code>a **b** &lt;c&gt;</code>'));
});

test('snake_case words are not italicised', () => {
  assert.equal(inline('use snake_case_name here'), 'use snake_case_name here');
});

test('fenced code: language label, copy button, highlighted and escaped', () => {
  const h = renderMarkdown('```js\nconst a = "<b>"; // hi\n```', { copy: 'Copia' });
  assert.ok(h.includes('<span class="md-code-lang">js</span>'));
  assert.ok(h.includes('data-action="copy-code">Copia</button>'));
  assert.ok(h.includes('<span class="tok-k">const</span>'));
  assert.ok(h.includes('<span class="tok-s">&quot;&lt;b&gt;&quot;</span>'));
  assert.ok(h.includes('<span class="tok-c">// hi</span>'));
});

test('an unterminated fence (streaming) renders as an open code block', () => {
  const h = renderMarkdown('Here:\n```python\ndef f():\n    return 1');
  assert.ok(h.startsWith('<p>Here:</p><div class="md-code">'));
  assert.ok(h.includes('<span class="tok-k">def</span>'));
  assert.ok(h.endsWith('</code></pre></div>'));
});

test('markdown inside a code block is not interpreted', () => {
  const h = renderMarkdown('```\n# not a title\n- not a list\n```');
  assert.ok(!h.includes('<h1>'));
  assert.ok(!h.includes('<li>'));
});

test('tables with alignment, ragged rows padded', () => {
  const h = renderMarkdown('| Name | Qty |\n|:-----|----:|\n| apple | 3 |\n| pear |');
  assert.ok(h.includes('<div class="md-table"><table><thead><tr><th class="md-al-left">Name</th><th class="md-al-right">Qty</th>'));
  assert.ok(h.includes('<td class="md-al-left">apple</td><td class="md-al-right">3</td>'));
  assert.ok(h.includes('<td class="md-al-left">pear</td><td class="md-al-right"></td>'));
});

test('a table header without its separator yet (streaming) is a paragraph', () => {
  const h = renderMarkdown('| Name | Qty |');
  assert.ok(h.startsWith('<p>'));
  assert.ok(!h.includes('<table'));
});

test('nested and ordered lists, task items', () => {
  const h = renderMarkdown('1. one\n2. two\n   - sub\n3. three\n\n- [x] done\n- [ ] todo');
  assert.ok(h.includes('<ol><li>one</li><li>two<ul><li>sub</li></ul></li><li>three</li></ol>'));
  assert.ok(h.includes('<input type="checkbox" disabled checked> done'));
  assert.ok(h.includes('<input type="checkbox" disabled> todo'));
});

test('ordered list keeps its start number', () => {
  assert.ok(renderMarkdown('3. c\n4. d').startsWith('<ol start="3">'));
});

test('headings, quotes, rules, paragraphs with line breaks', () => {
  const h = renderMarkdown('## Title\n\n> quoted **x**\n\n---\nline one\nline two');
  assert.ok(h.includes('<h2>Title</h2>'));
  assert.ok(h.includes('<blockquote><p>quoted <strong>x</strong></p></blockquote>'));
  assert.ok(h.includes('<hr>'));
  assert.ok(h.includes('<p>line one<br>line two</p>'));
});

test('highlight: unknown language is only escaped', () => {
  assert.equal(highlight('<a> & b', 'brainfuck'), escHtml('<a> & b'));
});

test('highlight: python and sql comments, numbers', () => {
  assert.ok(highlight('x = 42  # answer', 'python').includes('<span class="tok-c"># answer</span>'));
  assert.ok(highlight('x = 42', 'py').includes('<span class="tok-n">42</span>'));
  assert.ok(highlight('SELECT 1 -- c', 'sql').includes('<span class="tok-k">SELECT</span>'));
});

test('null and empty input', () => {
  assert.equal(renderMarkdown(''), '');
  assert.equal(renderMarkdown(null), '');
});

test('a ticket body (headings, list, table, code) renders like a chat answer', () => {
  const md = '# Tickets show raw Markdown\n\n## What happens\n- **bold** item\n- `inline` code\n\n'
    + '| A | B |\n|---|---|\n| 1 | 2 |\n\n```js\nconst x = 1;\n```\n\n[docs](https://example.com) <b>raw</b>';
  const h = renderMarkdown(md, { copy: 'Copy' });
  assert.match(h, /<h1[^>]*>/);
  assert.match(h, /<h2[^>]*>/);
  assert.match(h, /<li[^>]*>/);
  assert.match(h, /<table[^>]*>/);
  assert.match(h, /<pre[^>]*>/);
  assert.match(h, /href="https:\/\/example\.com"/);
  assert.ok(h.includes('&lt;b&gt;raw&lt;/b&gt;'));
});

// ── a numbered list written on one line (SPEC §312.5) ───────────────────────
import { splitRunOnList } from '../js/chat/markdown.js';

test('run-on numbered list becomes a list; newlines already worked; false positives stay text', () => {
  const run = '1. The Lantern Keeper — Hale, 2015 2. Harbor Lights — Marsh, 2018 3. Slow Rivers — Quill, 2016';
  assert.equal(renderMarkdown(run).replace(/\n/g, ''),
    '<ol><li>The Lantern Keeper — Hale, 2015</li><li>Harbor Lights — Marsh, 2018</li><li>Slow Rivers — Quill, 2016</li></ol>');
  assert.equal(renderMarkdown('Found 3 books: 1. A book 2. B book 3. C book').replace(/\n/g, ''),
    '<p>Found 3 books:</p><ol><li>A book</li><li>B book</li><li>C book</li></ol>');
  assert.equal(renderMarkdown('Found:\n1. A\n2. B\n3. C').replace(/\n/g, ''), '<p>Found:</p><ol><li>A</li><li>B</li><li>C</li></ol>');
  assert.equal(splitRunOnList('Only two: 1. A thing 2. B thing here'), null);
  assert.equal(splitRunOnList('In 2015 2. then 3. maybe 4. no'), null);
  assert.equal(splitRunOnList('`code` 1. a 2. b 3. c is left alone here'), null);
  assert.equal(renderMarkdown('```\n1. a 2. b 3. c is code here ok\n```').includes('<ol>'), false);
});

test('image sources: no backslash tricks (`/\\host` is protocol-relative to a browser), no schemes', () => {
  for (const url of ['/\\evil.example/x.png', '\\\\evil.example/x.png', '//evil.example/x.png', 'http://evil.example/x.png',
    'JaVaScRiPt:alert(1)', 'data:image/svg+xml,<svg onload=alert(1)>', 'vbscript:x']) {
    assert.ok(!inline(`![a](${url})`).includes('<img'), url);
  }
  assert.ok(!/ onerror=/.test(inline('![a](x"onerror="alert(1))')));   // a quote is escaped, never closes the attribute
  assert.ok(inline('![a](https://example.org/y.png)').includes('<img src="https://example.org/y.png"'));
  assert.ok(inline('![a](/files/y.png)').includes('<img src="/files/y.png"'));
});

test('links: scheme tricks and attribute breakouts never produce an unsafe href', () => {
  for (const url of ['JaVaScRiPt:alert(1)', '<javascript:alert(1)>', 'java&#115;cript:alert(1)', 'data:text/html;base64,AAAA', 'file:///etc/passwd']) {
    assert.ok(!/href="(javascript|data|vbscript|file|java)/i.test(inline(`[x](${url})`)), url);
  }
  const h = inline('[x](https://a.example/"onmouseover="alert(1))');
  assert.ok(!/ onmouseover=/.test(h), h);
});
