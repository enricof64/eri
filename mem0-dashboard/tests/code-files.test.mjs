// SPDX-License-Identifier: AGPL-3.0-only
// The read-only file browser (SPEC §147): URLs, breadcrumb, entries, previews,
// the UI wiring in Lavoro → progetto and in the ERI Code session, nginx.
// `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import * as F from '../js/chat/code-files.js';

const read = p => readFileSync(fileURLToPath(new URL(p, import.meta.url)), 'utf8');
const PID = 'pr_01JAAAAAAAAAAAAAAAAAAAAAA1';
const SID = 'c0ffee00c0ffee00c0ffee00c0ffee00';
const WS = 'ws_01JABCDEFGHJKMNPQRSTVWXYZ0';

test('a source only for ids the routes accept; ?space= only for a work space', () => {
  assert.deepEqual(F.sourceOf({ project: PID, space: WS }), { kind: 'project', id: PID, space: WS, folder: '' });
  assert.deepEqual(F.sourceOf({ project: PID, space: 'personal:alice' }), { kind: 'project', id: PID, space: '', folder: '' });
  assert.equal(F.sourceOf({ session: SID }).kind, 'session');
  for (const bad of [{ project: '../x' }, { session: '../x' }, { project: 'pr_x' }, {}]) assert.equal(F.sourceOf(bad), null);
});

test('URLs: list and file, relative paths only', () => {
  const p = F.sourceOf({ project: PID });
  assert.equal(F.listUrl(p), `/v1/code/projects/${PID}/files`);
  assert.equal(F.listUrl(p, 'app/src'), `/v1/code/projects/${PID}/files?path=app%2Fsrc`);
  assert.equal(F.listUrl({ ...p, folder: 'repo' }, ''), `/v1/code/projects/${PID}/files?folder=repo`);
  assert.equal(F.fileUrl(p, 'README.md', 'preview'), `/v1/code/projects/${PID}/file?path=README.md&mode=preview`);
  const s = F.sourceOf({ session: SID, space: WS });
  assert.equal(F.fileUrl(s, 'out/app.apk'), `/v1/code/sessions/${SID}/file?path=out%2Fapp.apk&mode=download&space=${WS}`);
  assert.equal(F.fileUrl(s, '../etc/passwd'), '');
  assert.equal(F.fileUrl(s, ''), '');
  assert.equal(F.listUrl(null), '');
  assert.equal(F.normRel('/a//./b/'), 'a/b');
  assert.equal(F.normRel('a/../b'), '');
  assert.equal(F.normRel('a\u0000b'), '');
  assert.equal(F.parentRel('a/b/c'), 'a/b');
  assert.equal(F.parentRel('a'), '');
});

test('breadcrumb from the root', () => {
  assert.deepEqual(F.crumbs('', 'acme'), [{ name: 'acme', path: '' }]);
  assert.deepEqual(F.crumbs('app/src', 'acme'), [{ name: 'acme', path: '' }, { name: 'app', path: 'app' },
    { name: 'src', path: 'app/src' }]);
});

test('entries: folders first, flags kept, malformed dropped', () => {
  const v = F.entriesView([
    { name: 'b.txt', path: 'b.txt', kind: 'file', size: 3, modified: 1 },
    { name: '.env', path: '.env', kind: 'file', locked: true },
    { name: 'build', path: 'build', kind: 'dir', ignored: true },
    { name: 'A', path: 'A', kind: 'dir' },
    { name: 'x', path: '../x', kind: 'file' }, null, { path: 'y' },
  ]);
  assert.deepEqual(v.map(e => e.name), ['A', 'build', '.env', 'b.txt']);
  assert.ok(v[1].ignored && v[1].dir && v[2].locked && !v[3].locked);
});

test('previews: locked, large, image, markdown, text', () => {
  const e = (name, extra = {}) => ({ name, path: name, dir: false, size: 10, mime: '', ...extra });
  assert.equal(F.previewKind(e('.env', { locked: true })), 'locked');
  assert.equal(F.previewKind(e('big.log', { size: F.PREVIEW_MAX + 1 })), 'large');
  assert.equal(F.previewKind(e('a.png', { mime: 'image/png' })), 'image');
  assert.equal(F.previewKind(e('x.svg', { mime: 'image/svg+xml' })), 'text');      // never an inline SVG
  assert.equal(F.previewKind(e('README.md')), 'markdown');
  assert.equal(F.previewKind(e('main.kt')), 'text');
  assert.equal(F.langOf('main.kt'), 'kotlin');
  assert.equal(F.langOf('Dockerfile'), 'dockerfile');
  assert.equal(F.langOf('notes.txt'), '');
  assert.equal(F.errorKey({ code: 'browse.locked' }), 'work.files.err.locked');
  assert.equal(F.errorKey({ status: 413 }), 'work.files.err.too_large');
  assert.equal(F.errorKey({ status: 404, code: 'code.project_not_found' }), 'work.files.err.not_found');
  assert.equal(F.fmtModified(0), '');
});

test('the UI: a «File» tab in the project page and a «File» pane in the session', () => {
  const pr = read('../js/tabs/progetti.js');
  assert.match(pr, /'codice', 'mappe', 'file', 'architettura'/);
  assert.match(pr, /mountCodeFiles\(/);
  const code = read('../js/chat/code-ui-open.js') + read('../js/chat/code-ui-session.js');
  assert.match(code, /tabBtn\('files', 'tab\.chat\.code\.tab\.files'\)/);
  assert.match(code, /code-pane--files/);
  const ui = read('../js/chat/code-files-ui.js');
  assert.match(ui, /renderMarkdown\(/);
  assert.match(ui, /highlight\(/);
  for (const lang of ['en', 'it']) {
    const d = JSON.parse(read(`../locales/${lang}.json`));
    assert.ok(d.tab.progetti.tab.file && d.tab.chat.code.tab.files && d.work.files.download && d.work.files.err.locked);
  }
});

test('nginx proxies the browser routes, nothing more', () => {
  const conf = read('../nginx.conf');
  const loc = conf.match(/location ~ "\^\/assist\/v1\/\((.*)\)\$" \{/);
  const re = new RegExp('^/assist/v1/(' + loc[1] + ')$');
  for (const ok of [`/assist/v1/code/projects/${PID}/files`, `/assist/v1/code/projects/${PID}/file`,
    `/assist/v1/code/sessions/${SID}/files`, `/assist/v1/code/sessions/${SID}/file`]) assert.ok(re.test(ok), ok);
  for (const no of [`/assist/v1/code/projects/${PID}/files/x`, `/assist/v1/code/projects/../files`,
    `/assist/v1/code/sessions/${SID}/file/x`, `/assist/v1/code/sessions/${SID}/files/../x`]) assert.ok(!re.test(no), no);
});
