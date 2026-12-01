// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §156: citations open the PDF at its page. `node --test mem0-dashboard/tests/`
import test from 'node:test';
import assert from 'node:assert/strict';
import { sourceList, sourceDocHtml, pdfPageUrl } from '../js/chat/citations.js';

test('sourceList keeps page and page_end of a Brain source', () => {
  const [a, b] = sourceList([
    { n: 1, kind: 'brain', doc_id: 'paperless:7', title: 'Contratto', page: 12, page_end: 13 },
    { n: 2, kind: 'brain', doc_id: 'paperless:8', title: 'Altro', page: 3, page_end: 2 },
  ]);
  assert.equal(a.page, 12);
  assert.equal(a.pageEnd, 13);
  assert.equal(b.page, 3);
  assert.equal(b.pageEnd, undefined);
});

test('sourceDocHtml: the page is the source one, else the shown chunk one', () => {
  const chunks = [
    { index: 0, text: 'Premessa generale del documento', page_start: 1, page_end: 1 },
    { index: 1, text: 'Il canone mensile e di 500 euro', page_start: 4, page_end: 5 },
  ];
  assert.equal(sourceDocHtml(chunks, { chunk: 1 }).page, 4);
  assert.equal(sourceDocHtml(chunks, { quote: 'canone mensile' }).page, 4);
  assert.equal(sourceDocHtml(chunks, { chunk: 1, page: 9 }).page, 9);
  assert.equal(sourceDocHtml([{ index: 0, text: 'senza pagine' }], { chunk: 0 }).page, 0);
  assert.equal(sourceDocHtml(chunks, {}).page, 0);
});

test('pdfPageUrl: the API path with #page and the quote to search', () => {
  const f = '/v1/app/document/file?doc_id=paperless%3A7&user_id=alice';
  assert.equal(pdfPageUrl('/assist', f, 12, ''), '/assist' + f + '#page=12');
  assert.equal(pdfPageUrl('/assist', f, 0, ''), '/assist' + f);
  const u = pdfPageUrl('/assist', f, 3, 'il canone mensile è di 500 euro al mese più spese');
  assert.ok(u.startsWith('/assist' + f + '#page=3&search='));
  assert.ok(u.endsWith('&phrase=true'));
  assert.equal(decodeURIComponent(u.split('search=')[1].split('&')[0]), 'il canone mensile è di 500');
});

test('pdfPageUrl: nothing but the document file route is opened', () => {
  assert.equal(pdfPageUrl('/assist', '', 3, ''), '');
  assert.equal(pdfPageUrl('/assist', 'https://example.org/x.pdf', 3, ''), '');
  assert.equal(pdfPageUrl('/assist', '/v1/app/other', 3, ''), '');
});
