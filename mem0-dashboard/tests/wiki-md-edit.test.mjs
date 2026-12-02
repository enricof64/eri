// SPDX-License-Identifier: AGPL-3.0-only
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as E from '../js/wiki/md-edit.js';

const sel = (r) => [r.text, r.selStart, r.selEnd];

// The transforms the wiki shares with the Note editor are tested once, in note-format.test.mjs. Here: the ADAPTERS (shape
// `{text,selStart,selEnd}`, unchanged text when there is nothing to do) and what only the wiki has.
test('adapters speak the wiki shape and hand back the same text when there is nothing to do', () => {
  assert.deepEqual(sel(E.bold('word', 0, 4)), ['**word**', 2, 6]);
  assert.deepEqual(sel(E.bold('**word**', 2, 6)), ['word', 0, 4]);
  assert.equal(E.bullet('a\nb', 0, 3).text, '- a\n- b');
  assert.equal(E.checklist('a', 0, 1).text, '- [ ] a');
  assert.equal(E.quote('a', 0, 1).text, '> a');
  assert.equal(E.numbered('a\nb', 0, 3).text, '1. a\n2. b');
  const r = E.enter('- one', 5, 5);
  assert.equal(r.text, '- one\n- ');
  assert.equal(E.enter('plain', 5, 5), null);                 // not a list line: the browser handles Enter
  assert.equal(E.backspace('plain', 5, 5), null);
  assert.equal(E.indent('- a', 0, 3).text, '  - a');
  assert.equal(E.outdent('  - a', 2, 5).text, '- a');
  assert.equal(E.link('x', 0, 1).text, '[x](url)');
});

test('toggleHeading cycles none, H1, H2, H3, none on the caret line', () => {
  let r = E.toggleHeading('title\nnext', 2);
  assert.equal(r.text, '# title\nnext');
  r = E.toggleHeading(r.text, r.selStart); assert.equal(r.text.split('\n')[0], '## title');
  r = E.toggleHeading(r.text, r.selStart); assert.equal(r.text.split('\n')[0], '### title');
  r = E.toggleHeading(r.text, r.selStart); assert.equal(r.text, 'title\nnext');
  assert.equal(E.toggleHeading('a\nb', 3).text, 'a\n# b');
});

test('toggleCodeBlock wraps and unwraps, with a language', () => {
  assert.deepEqual(sel(E.toggleCodeBlock('x = 1', 0, 5)), ['```\nx = 1\n```', 4, 9]);
  assert.equal(E.toggleCodeBlock('```\nx = 1\n```', 0, 13).text, 'x = 1');
  assert.equal(E.toggleCodeBlock('', 0, 0).text, '```\n\n```');
  assert.equal(E.toggleCodeBlock('ab', 1, 1).text, 'a\n```\n\n```\nb');
  assert.equal(E.toggleCodeBlock('x', 0, 1, 'py').text, '```py\nx\n```');
});

test('wikilinks and plain insertion', () => {
  assert.deepEqual(sel(E.insertWikilink('a', 0, 1)), ['[[a]]', 2, 3]);
  assert.deepEqual(sel(E.insertWikilink('', 0, 0)), ['[[]]', 2, 2]);
  assert.deepEqual(sel(E.insertWikilink('x ', 2, 2, 'Disk')), ['x [[Disk]]', 10, 10]);
  assert.deepEqual(sel(E.insertText('hello world', 6, 11, 'ERI')), ['hello ERI', 9, 9]);
});

test('assetRef: the page-relative address of an upload, one ../ per folder, each segment encoded', () => {
  assert.equal(E.assetRef('page.md', 'uploads/2026-12/a.png'), '_assets/uploads/2026-12/a.png');
  assert.equal(E.assetRef('guide/page.md', 'uploads/2026-12/a b.png'), '../_assets/uploads/2026-12/a%20b.png');
  assert.equal(E.assetRef('a/b/_index.md', 'uploads/x/é.png'), '../../_assets/uploads/x/%C3%A9.png');
  assert.equal(E.altFromName('IMG_2041-final.PNG'), 'IMG 2041 final');
  assert.equal(E.altFromName(''), '');
});

test('assetRef round-trips through the reader rule (model.assetPath), the same one the phones use', async () => {
  const { assetPath } = await import('../js/wiki/model.js');
  for (const page of ['p.md', 'g/p.md', 'a/b/_index.md']) {
    const up = 'uploads/2026-12/my shot-0123456789.png';
    assert.equal(assetPath(page, E.assetRef(page, up)), up, page);
  }
});

test('insertImage puts the picture on a line of its own and cleans the alt', () => {
  assert.deepEqual(sel(E.insertImage('', 0, 0, 'Disk [front]', '_assets/a.png')), ['![Disk front](_assets/a.png)\n', 29, 29]);
  const r = E.insertImage('before after', 7, 7, 'x', '_assets/a.png');
  assert.equal(r.text, 'before \n\n![x](_assets/a.png)\n\nafter');
  assert.equal(E.insertImage('a\nb', 2, 2, '', '_assets/a.png').text, 'a\n![](_assets/a.png)\n\nb');
});

test('the slash menu opens only at a line start or after a space, never in a URL or a code block', () => {
  assert.deepEqual(E.slashAt('/', 1), { from: 0, query: '' });
  assert.deepEqual(E.slashAt('text /he', 8), { from: 5, query: 'he' });
  assert.deepEqual(E.slashAt('a\n/ta', 5), { from: 2, query: 'ta' });
  assert.equal(E.slashAt('see a/b', 7), null);
  assert.equal(E.slashAt('https://x.org/page', 18), null);
  assert.equal(E.slashAt('```\n/he', 7), null);
  assert.deepEqual(E.slashAt('```\ncode\n```\n/he', 16), { from: 13, query: 'he' });
});

test('slash matches rank the id first, then any word; an empty query lists everything', () => {
  assert.equal(E.slashMatches('').length, E.SLASH_ITEMS.length);
  assert.equal(E.slashMatches('h2')[0].id, 'h2');
  assert.deepEqual(E.slashMatches('todo').map(x => x.id), ['task']);
  assert.equal(E.slashMatches('pic')[0].id, 'image');
  assert.deepEqual(E.slashMatches('zzz'), []);
});

test('a slash item replaces the typed /word and puts the caret where it belongs', () => {
  const sl = E.slashAt('a\n/he', 5);
  assert.deepEqual(sel(E.applySlash('a\n/he', sl, 5, E.slashInsert('h2'))), ['a\n## ', 5, 5]);
  const code = E.applySlash('/co', E.slashAt('/co', 3), 3, E.slashInsert('code', { lang: 'js' }));
  assert.deepEqual(sel(code), ['```js\n\n```', 6, 6]);
  assert.equal(E.slashInsert('date', { date: '2026-12-02' }).text, '2026-12-02');
  assert.equal(E.slashInsert('image'), null);                  // a picture is chosen, not typed
  for (const it of E.SLASH_ITEMS) if (it.id !== 'image') assert.ok(E.slashInsert(it.id, { date: 'd' }), it.id);
  assert.deepEqual(sel(E.applySlash('x', { from: 0, query: '' }, 1, null)), ['x', 1, 1]);
});
