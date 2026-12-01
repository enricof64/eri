// SPDX-License-Identifier: AGPL-3.0-only
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as E from '../js/wiki/md-edit.js';

const sel = (r) => [r.text, r.selStart, r.selEnd];

test('wrapSelection wraps, unwraps and handles an empty selection', () => {
  assert.deepEqual(sel(E.wrapSelection('a word b', 2, 6, '**')), ['a **word** b', 4, 8]);
  assert.deepEqual(sel(E.wrapSelection('a **word** b', 4, 8, '**')), ['a word b', 2, 6]);      // markers around the selection
  assert.deepEqual(sel(E.wrapSelection('a **word** b', 2, 10, '**')), ['a word b', 2, 6]);     // markers inside it
  assert.deepEqual(sel(E.wrapSelection('ab', 1, 1, '`')), ['a``b', 2, 2]);
  assert.deepEqual(sel(E.wrapSelection('x', 0, 1, '[', '](u)')), ['[x](u)', 1, 2]);
});

test('toggleLinePrefix: bullets, checklists and quotes, on one line and on many', () => {
  assert.deepEqual(sel(E.toggleLinePrefix('x\ny', 0, 3, '- ')), ['- x\n- y', 0, 7]);
  assert.equal(E.toggleLinePrefix('- x\n- y', 0, 7, '- ').text, 'x\ny');
  assert.equal(E.toggleLinePrefix('- x', 0, 0, '- [ ] ').text, '- [ ] x');                    // bullet → checklist
  assert.equal(E.toggleLinePrefix('1. x', 0, 0, '- ').text, '- x');
  assert.equal(E.toggleLinePrefix('- [ ] x', 0, 0, '- ').text, '- x');
  assert.equal(E.toggleLinePrefix('  text', 2, 2, '> ').text, '  > text');
  assert.equal(E.toggleLinePrefix('> a\n> b', 0, 7, '> ').text, 'a\nb');
  assert.equal(E.toggleLinePrefix('a\n\nb', 0, 4, '- ').text, '- a\n\n- b');
  assert.deepEqual(sel(E.toggleLinePrefix('hi', 2, 2, '- ')), ['- hi', 4, 4]);
});

test('toggleNumbered numbers the lines and takes the numbers away again', () => {
  assert.equal(E.toggleNumbered('a\nb\nc', 0, 5).text, '1. a\n2. b\n3. c');
  assert.equal(E.toggleNumbered('1. a\n2. b', 0, 9).text, 'a\nb');
  assert.equal(E.toggleNumbered('- a', 0, 0).text, '1. a');
});

test('toggleHeading cycles none, H1, H2, H3, none on the caret line', () => {
  let r = E.toggleHeading('title\nnext', 2);
  assert.equal(r.text, '# title\nnext');
  r = E.toggleHeading(r.text, r.selStart); assert.equal(r.text.split('\n')[0], '## title');
  r = E.toggleHeading(r.text, r.selStart); assert.equal(r.text.split('\n')[0], '### title');
  r = E.toggleHeading(r.text, r.selStart); assert.equal(r.text, 'title\nnext');
  assert.equal(E.toggleHeading('a\nb', 3).text, 'a\n# b');
});

test('toggleCodeBlock wraps and unwraps', () => {
  assert.deepEqual(sel(E.toggleCodeBlock('x = 1', 0, 5)), ['```\nx = 1\n```', 4, 9]);
  assert.equal(E.toggleCodeBlock('```\nx = 1\n```', 0, 13).text, 'x = 1');
  assert.equal(E.toggleCodeBlock('', 0, 0).text, '```\n\n```');
  assert.equal(E.toggleCodeBlock('ab', 1, 1).text, 'a\n```\n\n```\nb');
});

test('links: a URL selection becomes the target, otherwise the caret waits in the parentheses', () => {
  assert.deepEqual(sel(E.insertLink('see x', 4, 5)), ['see [x]()', 8, 8]);
  assert.deepEqual(sel(E.insertLink('https://e.org', 0, 13)), ['[](https://e.org)', 1, 1]);
  assert.deepEqual(sel(E.insertWikilink('a b', 2, 3)), ['a [[b]]', 4, 5]);
  assert.deepEqual(sel(E.insertWikilink('a ', 2, 2)), ['a [[]]', 4, 4]);
  assert.deepEqual(sel(E.insertWikilink('a [[', 4, 4, 'Page')), ['a [[[[Page]]', 12, 12]);
});

test('continueList continues bullets, numbers, checklists and quotes', () => {
  assert.deepEqual(sel(E.continueList('- a', 3)), ['- a\n- ', 6, 6]);
  assert.deepEqual(sel(E.continueList('3. a', 4)), ['3. a\n4. ', 8, 8]);
  assert.deepEqual(sel(E.continueList('- [x] a', 7)), ['- [x] a\n- [ ] ', 14, 14]);
  assert.deepEqual(sel(E.continueList('> a', 3)), ['> a\n> ', 6, 6]);
  assert.deepEqual(sel(E.continueList('  * a', 5)), ['  * a\n  * ', 10, 10]);
  assert.deepEqual(sel(E.continueList('- ab', 3)), ['- a\n- b', 6, 6]);                  // split in the middle
  assert.equal(E.continueList('plain', 5), null);
  assert.equal(E.continueList('- a', 1), null);                                          // caret inside the marker
});

test('continueList on an empty item removes the marker', () => {
  assert.deepEqual(sel(E.continueList('- a\n- ', 6)), ['- a\n', 4, 4]);
  assert.deepEqual(sel(E.continueList('1. a\n2. ', 8)), ['1. a\n', 5, 5]);
  assert.deepEqual(sel(E.continueList('- [ ] ', 6)), ['', 0, 0]);
  assert.deepEqual(sel(E.continueList('> ', 2)), ['', 0, 0]);
});

test('indent and outdent move whole lines and keep the selection on them', () => {
  assert.deepEqual(sel(E.indentLines('- a\n- b', 0, 7)), ['  - a\n  - b', 2, 11]);
  assert.deepEqual(sel(E.indentLines('- a', 3, 3)), ['  - a', 5, 5]);
  assert.deepEqual(sel(E.outdentLines('  - a\n  - b', 0, 11)), ['- a\n- b', 0, 7]);
  assert.deepEqual(sel(E.outdentLines('  - a', 4, 4)), ['- a', 2, 2]);
  assert.deepEqual(sel(E.outdentLines(' - a', 3, 3)), ['- a', 2, 2]);
  assert.deepEqual(sel(E.outdentLines('- a', 2, 2)), ['- a', 2, 2]);
});

test('insertText replaces the selection', () => {
  assert.deepEqual(sel(E.insertText('abc', 1, 2, 'XY')), ['aXYc', 3, 3]);
});
