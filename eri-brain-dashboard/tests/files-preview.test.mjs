// SPDX-License-Identifier: MPL-2.0
// ERI Files F2b: the Office viewer's HTML, the PDF helpers, and the vendored pdf.js itself.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import * as M from '../js/files/model.js';
import { installDomStub } from './_instance-dom.mjs';
import { pageScale, readCapped, MAX_CANVAS_PIXELS } from '../js/files/pdf.js';

installDomStub();
const { officeToHtml, colName } = await import('../js/files/office.js');
const t = (k) => `<${k}>`; // a label that would be visible if it were not escaped

test('preview kinds: new pictures and Office documents, legacy binaries stay without a preview', () => {
  for (const n of ['a.GIF', 'a.tif', 'a.TIFF', 'a.bmp']) assert.equal(M.previewKind(n), 'image', n);
  for (const n of ['a.docx', 'a.XLSX', 'a.pptx', 'a.odt', 'a.ods', 'a.odp', 'a.xlsm']) assert.equal(M.previewKind(n), 'office', n);
  for (const n of ['a.doc', 'a.xls', 'a.ppt', 'a.heic', 'a.avif']) assert.equal(M.previewKind(n), 'none', n);
});

test('column letters', () => {
  assert.deepEqual([0, 1, 25, 26, 27, 701, 702].map(colName), ['A', 'B', 'Z', 'AA', 'AB', 'ZZ', 'AAA']);
});

test('a document is drawn with every piece of its text escaped and no link, image or script', () => {
  const evil = '<img src=x onerror=alert(1)>"\'&';
  const html = officeToHtml({
    truncated: true,
    blocks: [
      { t: 'heading', level: 1, text: evil }, { t: 'heading', level: 99, text: 'deep' },
      { t: 'para', text: evil }, { t: 'item', text: evil }, { t: 'item', text: 'two' },
      { t: 'image' },
      { t: 'table', name: evil, rows: [[evil, 'b'], ['c']], more_rows: true, more_cols: true },
      { t: 'html', text: '<script>alert(1)</script>' }, { t: 'link', href: 'javascript:alert(1)' },
    ],
  }, t);
  assert.ok(!/<img|<script|onerror=x|javascript:/i.test(html.replace(/&lt;img[^]*?&gt;/g, '')), html);
  assert.ok(!html.includes('<img'));
  assert.ok(html.includes('&lt;img src=x onerror=alert(1)&gt;'));
  assert.equal((html.match(/<ul class="ef-li">/g) || []).length, 1, 'consecutive items share one list');
  assert.ok(html.includes('<h3>') && html.includes('<h6>deep</h6>'), 'levels are clamped to h3..h6');
  assert.ok(html.includes('<th>A</th>') && html.includes('<th>B</th>') && html.includes('<th scope="row">2</th>'));
  assert.ok(html.includes('&lt;tab.files.office_cut&gt;') && html.includes('&lt;tab.files.office_more_rows&gt;'));
});

test('an empty or malformed description draws a note, not an exception', () => {
  assert.ok(officeToHtml({ blocks: [] }, t).includes('office_empty'));
  assert.ok(officeToHtml(null, t).includes('office_empty'));
  assert.ok(officeToHtml({ blocks: [{ t: 'table', rows: 'x' }] }, t).includes('<table'));
});

test('pages never exceed the canvas budget', () => {
  assert.ok(Math.abs(pageScale(612, 792, 612, 1) - 1) < 1e-9);
  const s = pageScale(612, 792, 1600, 3); // 4800 px wide: far over the budget
  assert.ok(612 * s * 792 * s <= MAX_CANVAS_PIXELS * 1.0001);
});

test('a download is read only up to its cap, whatever it declares', async () => {
  const body = (n, declared) => new Response(new Blob([new Uint8Array(n)]), declared ? { headers: { 'Content-Length': String(declared) } } : {});
  assert.equal((await readCapped(body(100), 200)).byteLength, 100);
  assert.equal(await readCapped(body(300), 200), null, 'longer than the cap');
  const lying = new Response(new ReadableStream({ start(c) { c.enqueue(new Uint8Array(150)); c.enqueue(new Uint8Array(150)); c.close(); } }),
    { headers: { 'Content-Length': '10' } });
  assert.equal(await readCapped(lying, 200), null, 'a lying Content-Length does not lift the cap');
});

test('vendored pdf.js opens a PDF with scripting off, and reads its page count and text', async () => {
  const pdfjs = await import('../vendor/pdfjs/pdf.min.mjs');
  pdfjs.GlobalWorkerOptions.workerSrc = new URL('../vendor/pdfjs/pdf.worker.min.mjs', import.meta.url).href; // node runs it in-process
  const stream = '1 0 0 1 20 100 Tm /F1 18 Tf (Hello ERI) Tj';
  const objs = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R 6 0 R] /Count 2 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>',
    `<< /Length ${stream.length + 20} >>\nstream\nBT ${stream} ET\nendstream`,
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] >>',
  ];
  let pdf = '%PDF-1.4\n'; const offs = [];
  objs.forEach((o, i) => { offs.push(pdf.length); pdf += `${i + 1} 0 obj\n${o}\nendobj\n`; });
  const xref = pdf.length;
  pdf += `xref\n0 ${objs.length + 1}\n0000000000 65535 f \n${offs.map(o => `${String(o).padStart(10, '0')} 00000 n \n`).join('')}trailer\n<< /Size ${objs.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF`;
  const task = pdfjs.getDocument({ data: new Uint8Array(Buffer.from(pdf, 'latin1')), enableScripting: false, disableFontFace: true,
    useSystemFonts: false, useWasm: false, verbosity: 0, useWorkerFetch: false, isEvalSupported: false });
  const doc = await task.promise;
  assert.equal(doc.numPages, 2);
  const text = (await (await doc.getPage(1)).getTextContent()).items.map(i => i.str).join('');
  assert.equal(text, 'Hello ERI');
  await doc.loadingTask.destroy();
});

test('the vendored pdf.js files are the ones the README lists', async () => {
  const sha = async (f) => (await import('node:crypto')).createHash('sha256').update(await readFile(new URL(`../vendor/pdfjs/${f}`, import.meta.url))).digest('hex').slice(0, 16);
  const readme = await readFile(new URL('../vendor/README.md', import.meta.url), 'utf8');
  for (const f of ['pdf.min.mjs', 'pdf.worker.min.mjs', 'wasm/jbig2_nowasm_fallback.js', 'wasm/openjpeg_nowasm_fallback.js']) {
    assert.ok(readme.includes(await sha(f)), `${f} checksum is in vendor/README.md`);
  }
});

test('the vendored pdf.js has no eval or Function constructor call (the CSP forbids them)', async () => {
  for (const f of ['pdf.min.mjs', 'pdf.worker.min.mjs']) {
    // the one allowed hit: core-js's last-resort `globalThis` lookup, reached only when globalThis, window, self and global all
    // fail to exist (never in a browser); under our CSP it would throw instead of running
    const src = (await readFile(new URL(`../vendor/pdfjs/${f}`, import.meta.url), 'utf8')).replace('||Function("return this")()', '');
    assert.ok(!/(^|[^\w.$])eval\(|new Function\(|(^|[^\w.$])Function\(/.test(src), f);
  }
});

test('editing office documents: who is offered what, and how the editor is opened', () => {
  assert.equal(M.editOffer(true, { writable: true }, 'a.DOCX'), 'edit');
  assert.equal(M.editOffer(true, { writable: false }, 'a.xlsx'), 'view');
  assert.equal(M.editOffer(true, { writable: true }, 'a.pdf'), null, 'not an editable kind');
  assert.equal(M.editOffer(false, { writable: true }, 'a.docx'), null, 'the server has no editor');
  assert.equal(M.editOffer(undefined, { writable: true }, 'a.docx'), null, 'an older server says nothing');
  assert.equal(M.editSessionUrl('al ice', 'i/1'), '/files-api/v1/files/al%20ice/items/i%2F1/edit-session');
  const form = { action: 'https://editor.example.org/x?WOPISrc=a', method: 'POST', fields: { access_token: 'wopi_t', access_token_ttl: 1800000600000 } };
  const t1 = M.editorTarget({ editor_url: 'https://editor.example.org/x?access_token=wopi_t', access_token: 'wopi_t', form });
  assert.deepEqual(t1, { action: form.action, method: 'POST', fields: { access_token: 'wopi_t', access_token_ttl: '1800000600000' } });
  assert.ok(!t1.action.includes('wopi_t'), 'the token stays out of the address');
  assert.equal(M.editorTarget({ editor_url: 'https://editor.example.org/x?a=b' }).method, 'GET');
  assert.equal(M.editorTarget({ editor_url: 'javascript:alert(1)' }), null);
  assert.equal(M.editorTarget({ form: { action: 'data:text/html,x', method: 'POST' }, editor_url: '' }), null);
  assert.equal(M.editErrorKey(415), 'tab.files.office_err_unsupported');
  assert.equal(M.editErrorKey(503), 'tab.files.office_err_unavailable');
  assert.equal(M.editErrorKey(500), 'tab.files.office_err_generic');
});
