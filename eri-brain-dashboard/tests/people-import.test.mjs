// SPDX-License-Identifier: MPL-2.0
// "Import vCard": images are dropped before anything is sent, the preview says what would happen, and nothing is written until
// the person confirms. Invented people.
import test from 'node:test';
import assert from 'node:assert/strict';
import { stripImages, cardCount, rowText, previewHtml, requestBody, openImport, IMPORT_PATH } from '../js/people/import.js';

const T = (k, v) => (v ? `${k}:${JSON.stringify(v)}` : k);

const FILE = 'BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Luna Okoye\r\nPHOTO;ENCODING=b;TYPE=JPEG:AAAAAAAAAAAA\r\n BBBBBBBBBBBB\r\n CCCCCCCC\r\nTEL:+33 6 00 00 00 11\r\nitem1.PHOTO:AAAA\r\nEND:VCARD\r\nBEGIN:VCARD\r\nVERSION:4.0\r\nFN:Kai Ito\r\nNOTE:photo of the trip\r\n goes on\r\nEND:VCARD\r\n';

test('the image lines go, with their folded continuation; everything else stays', () => {
  const s = stripImages(FILE);
  assert.ok(!/PHOTO|AAAA|BBBB|CCCC/.test(s), s);
  assert.match(s, /FN:Luna Okoye/);
  assert.match(s, /TEL:\+33 6 00 00 00 11/);
  assert.match(s, /NOTE:photo of the trip\r\n goes on/, 'a note that mentions a photo is not an image line, and its own continuation stays');
  assert.equal(cardCount(FILE), 2);
  assert.equal(cardCount('nothing here'), 0);
});

test('every status reads as a sentence and the rows are escaped', () => {
  assert.match(rowText(T, { status: 'duplicate', name: 'Kai', matches: { name: 'Kai Ito' }, by: 'email' }), /imp_row_duplicate.*Kai Ito.*imp_by_email/);
  assert.match(rowText(T, { status: 'invalid', name: '', reason: 'unsupported_version' }), /imp_unnamed.*imp_reason_unsupported_version/);
  const html = previewHtml(T, { new: 2, duplicates: 1, repeats_in_file: 0, invalid: 0, groups: 0, preview_truncated: true,
    preview: [{ status: 'new', name: 'Luna' }, { status: 'duplicate', name: '<b>x</b>', matches: { name: 'Nova' }, by: 'phone' }] });
  assert.ok(!html.includes('<b>x</b>') && html.includes('&lt;b&gt;'));
  assert.match(html, /<strong>2<\/strong> tab\.crm\.imp_count_new/);
  assert.match(html, /imp_truncated/);
  assert.deepEqual(requestBody('nova', 'x', false), { user_id: 'nova', vcf: 'x', apply: false });
});

function fakeDialog() {
  const els = { '#cr-imp-out': { innerHTML: '', textContent: '' }, '[data-action="imp-confirm"]': { disabled: true, textContent: '' } };
  const on = {};
  const bk = { querySelector: (s) => els[s], addEventListener: (n, f) => { on[n] = f; }, removed: false, remove() { this.removed = true; } };
  return { bk, els, on };
}

test('the preview writes nothing; confirming applies the same text once', async () => {
  const d = fakeDialog();
  const calls = []; const toasts = [];
  const h = { t: T, user: () => 'nova', toast: (m) => toasts.push(m), modal: () => d.bk,
    call: async (path, o) => { calls.push([path, o.body.apply, o.body.vcf]); return o.body.apply ? { created: 1 } : { new: 1, duplicates: 0, repeats_in_file: 0, invalid: 0, groups: 0, preview: [] }; } };
  openImport(h, { text: async () => FILE });
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(calls.length, 1);
  assert.deepEqual([calls[0][0], calls[0][1]], [IMPORT_PATH, false]);
  assert.ok(!/PHOTO/.test(calls[0][2]), 'no image is sent');
  assert.equal(d.els['[data-action="imp-confirm"]'].disabled, false);
  await d.on.click({ target: { dataset: { action: 'imp-confirm' } } });
  assert.equal(calls.length, 2);
  assert.deepEqual([calls[1][1], calls[1][2] === calls[0][2]], [true, true]);
  assert.equal(d.bk.removed, true);
  assert.match(toasts[0], /imp_done/);
});

test('a file with no card, or nothing new, cannot be confirmed; a refusal is said', async () => {
  const d = fakeDialog();
  const h = { t: T, user: () => 'nova', toast() {}, modal: () => d.bk, call: async () => { throw new Error('nope'); } };
  openImport(h, { text: async () => 'plain text' });
  await new Promise((r) => setTimeout(r, 0));
  assert.match(d.els['#cr-imp-out'].innerHTML, /imp_nothing/);
  assert.equal(d.els['[data-action="imp-confirm"]'].disabled, true);
  const d2 = fakeDialog();
  openImport({ ...h, modal: () => d2.bk, call: async () => ({ new: 0, duplicates: 3, repeats_in_file: 0, invalid: 0, groups: 0, preview: [] }) }, { text: async () => FILE });
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(d2.els['[data-action="imp-confirm"]'].disabled, true, 'nothing new: nothing to confirm');
  const d3 = fakeDialog();
  openImport({ ...h, modal: () => d3.bk }, { text: async () => FILE });
  await new Promise((r) => setTimeout(r, 0));
  assert.match(d3.els['#cr-imp-out'].innerHTML, /imp_failed/);
});
