// SPDX-License-Identifier: AGPL-3.0-only
// The renderer features the wiki needs (callouts, footnotes, wikilinks, images, front matter, nested code).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { renderMarkdown, inline, highlight, langFamily } from '../js/chat/markdown.js';

test('bold around code spans: no literal backticks, exact markup', () => {
  assert.equal(inline('**Unknown is `null`, never `0`.**'),
    '<strong>Unknown is <code>null</code>, never <code>0</code>.</strong>');
  assert.equal(renderMarkdown('**Unknown is `null`, never `0`.**'),
    '<p><strong>Unknown is <code>null</code>, never <code>0</code>.</strong></p>');
});

test('italic, strike and links may contain code', () => {
  assert.equal(inline('*see `a`*'), '<em>see <code>a</code></em>');
  assert.equal(inline('~~gone `b`~~'), '<del>gone <code>b</code></del>');
  assert.equal(inline('[`fn()`](https://example.org)'),
    '<a href="https://example.org" target="_blank" rel="noopener noreferrer"><code>fn()</code></a>');
  assert.ok(!inline('**[`x`](https://example.org)**').includes('`'));
});

test('callouts render a titled box; the default title is translated', () => {
  const h = renderMarkdown('> [!warning] Careful now\n> second `line`');
  assert.match(h, /^<div class="md-callout md-callout-warning" role="note"><div class="md-callout-title">Careful now<\/div>/);
  assert.ok(h.includes('<div class="md-callout-body"><p>second <code>line</code></p></div>'));
  const d = renderMarkdown('> [!tip]\n> body', { callout_tip: 'Suggerimento' });
  assert.ok(d.includes('md-callout-title">Suggerimento<'));
  for (const k of ['note', 'tip', 'warning', 'danger', 'info']) assert.ok(renderMarkdown('> [!' + k + ']').includes('md-callout-' + k));
  assert.ok(renderMarkdown('> plain quote').startsWith('<blockquote>'));
});

test('footnotes: references numbered by first use, definitions listed at the end', () => {
  const h = renderMarkdown('Text[^b] and[^a] and again[^b].\n\n[^a]: Alpha note\n[^b]: Beta `code`');
  assert.ok(h.startsWith('<p>Text<sup class="md-fnref"><a href="#md-fn-b" id="md-fnref-b" data-footnote="b">1</a></sup>'));
  assert.ok(h.includes('data-footnote="a">2</a>'));
  assert.equal((h.match(/id="md-fnref-b"/g) || []).length, 1);
  assert.match(h, /<section class="md-footnotes"><ol><li id="md-fn-b">Beta <code>code<\/code> <a class="md-fn-back"/);
  assert.ok(h.indexOf('md-fn-b">Beta') < h.indexOf('md-fn-a">Alpha'));
  assert.equal(inline('no def[^zz]'), 'no def[^zz]');
  assert.ok(!renderMarkdown('see [^1]').includes('md-footnotes'));
});

test('wikilinks: resolved are anchors, unresolved get md-wikilink-missing, escaped', () => {
  const opts = { wikilink: (t) => (t === 'Home' ? '#wp/01ABC' : null) };
  assert.equal(inline('[[Home]]', opts), '<a href="#wp/01ABC" data-wikilink="Home">Home</a>');
  assert.equal(inline('[[Home|go <b>]]', opts), '<a href="#wp/01ABC" data-wikilink="Home">go &lt;b&gt;</a>');
  assert.equal(inline('[[Nope]]', opts), '<span class="md-wikilink-missing" data-wikilink="Nope">Nope</span>');
  assert.equal(inline('[[Home#Section]]', opts), '<a href="#wp/01ABC" data-wikilink="Home">Home#Section</a>');
  assert.equal(inline('[[Home]]'), '[[Home]]');                      // no resolver: left as written
  assert.ok(!inline('[[x]]', { wikilink: () => 'javascript:alert(1)' }).includes('<script'));
});

test('images: https and relative only, lazy, escaped', () => {
  assert.equal(inline('![a cat](https://example.org/c.png)'), '<img src="https://example.org/c.png" alt="a cat" loading="lazy">');
  assert.equal(inline('![x](assets/p.png)'), '<img src="assets/p.png" alt="x" loading="lazy">');
  assert.equal(inline('![x](rel/p.png)', { image: u => '/api/' + u }), '<img src="/api/rel/p.png" alt="x" loading="lazy">');
  for (const bad of ['http://example.org/a.png', 'data:image/png;base64,AAAA', 'javascript:alert(1)', '//evil.example/a.png']) {
    assert.ok(!inline('![x](' + bad + ')').includes('<img'), bad);
  }
  assert.ok(inline('![a"><script>](x.png)').includes('alt="a&quot;&gt;&lt;script&gt;"'));
  assert.ok(inline('[![i](a.png)](https://example.org)').includes('<a href="https://example.org"'));
});

test('YAML front matter at the very start is hidden, a lone rule is not', () => {
  assert.equal(renderMarkdown('---\ntitle: T\ntags: [a]\n---\n# Hello'), '<h1>Hello</h1>');
  assert.ok(renderMarkdown('---\n\ntext').startsWith('<hr>'));
  assert.ok(renderMarkdown('intro\n\n---\ntitle: T\n---\n').includes('<hr>'));
});

test('code blocks: language label, copy button, tokens for the new languages', () => {
  const h = renderMarkdown('```kotlin\nfun main() { val x = "a" } // hi\n```', { copy: 'Copia' });
  assert.ok(h.includes('<span class="md-code-lang">kotlin</span>'));
  assert.ok(h.includes('>Copia</button>'));
  assert.ok(h.includes('<span class="tok-k">fun</span>') && h.includes('<span class="tok-k">val</span>'));
  assert.ok(h.includes('<span class="tok-s">&quot;a&quot;</span>') && h.includes('<span class="tok-c">// hi</span>'));
  assert.ok(highlight('let x: Int = 3', 'swift').includes('<span class="tok-k">let</span>'));
  assert.ok(highlight('guard let x = y else { return }', 'swift').includes('<span class="tok-k">guard</span>'));
  const html = highlight('<a href="x">t</a><!-- c -->', 'html');
  assert.ok(html.includes('<span class="tok-k">&lt;a</span>') && html.includes('<span class="tok-c">&lt;!-- c --&gt;</span>'));
  assert.ok(highlight('a { color: #fff; } @media x {}', 'css').includes('<span class="tok-k">@media</span>'));
  assert.ok(highlight('# Title\nsome `code`', 'markdown').includes('<span class="tok-k"># Title</span>'));
  assert.ok(highlight('some `code`', 'md').includes('<span class="tok-s">`code`</span>'));
  assert.equal(langFamily('kts'), 'kt'); assert.equal(langFamily('SVG'), 'html'); assert.equal(langFamily('nope'), '');
});

test('everything is still escaped first', () => {
  const h = renderMarkdown('> [!note] <img src=x onerror=1>\n> [[a<b]] ![<i>](x.png) [^<s>]\n\n[^<s>]: <script>', {}, { wikilink: () => null });
  assert.ok(!/<(img|script|i)[ >]/.test(h.replace(/<img src="x\.png"[^>]*>/, '')));
});
