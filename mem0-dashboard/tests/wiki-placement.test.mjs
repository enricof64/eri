// SPDX-License-Identifier: AGPL-3.0-only
// The native wiki lives in Knowledge → Wiki (web); Note is notes only; SiYuan is a legacy tab by feature detection.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { pickMode, isWikiSectionHash, isLegacyHash, isNativeHash } from '../js/tabs/wiki-host-model.js';
import { sourceHealth, STALE_DAYS } from '../js/tabs/rag-source-model.js';

const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');

test('addresses: #wiki/<id> is SiYuan, #wp/<page> is native, both belong to the Wiki section', () => {
  assert.ok(isLegacyHash('#wiki/abc') && !isNativeHash('#wiki/abc'));
  assert.ok(isNativeHash('#wp/p_1') && isNativeHash('#wp') && !isLegacyHash('#wp/p_1'));
  assert.ok(isWikiSectionHash('#wp/x') && isWikiSectionHash('#wiki') && !isWikiSectionHash('#note'));
});

test('which view opens', () => {
  assert.equal(pickMode({ native: true, siyuan: false, hash: '#wiki/abc' }), 'native');
  assert.equal(pickMode({ native: true, siyuan: true, hash: '#wiki/abc' }), 'siyuan');
  assert.equal(pickMode({ native: true, siyuan: true, hash: '#wp/x' }), 'native');
  assert.equal(pickMode({ native: true, siyuan: true, hash: '' }), 'native');
  assert.equal(pickMode({ native: false, siyuan: true, hash: '' }), 'siyuan');
});

test('the Wiki tab asks SiYuan nothing unless /v1/siyuan/status says it answers', () => {
  const src = read('../js/tabs/wiki.js');
  assert.match(src, /\/api\/v1\/siyuan\/status/);
  assert.ok(!/siyuan\/notebooks/.test(src), 'the new tab never calls the notebooks route');
  assert.match(src, /import\('\.\/wiki-siyuan\.js'\)/);          // lazy: only when the legacy tab is opened
  assert.match(src, /j\.configured && j\.reachable/);
});

test('Note no longer mounts the wiki; the Wiki address leaves it', () => {
  const note = read('../js/tabs/note.js');
  assert.ok(!/wiki\/view\.js|nt-switch|mountWiki/.test(note));
  const app = read('../js/app.js');
  assert.match(app, /isWikiSectionHash\(location\.hash\) \? 'wiki'/);
});

test('map and diagram previews: lazy, full width, taller', () => {
  const js = read('../js/tabs/progetti.js');
  assert.equal((js.match(/class="wk-arch-frame[^"]*" loading="lazy"/g) || []).length, 3);
  assert.equal((js.match(/wk-arch-body wk-arch-body--solo/g) || []).length, 2);
  const css = read('../css/work.css');
  assert.match(css, /\.wk-arch-body--solo \{ grid-template-columns: minmax\(0, 1fr\)/);
  assert.match(css, /@media \(max-width: 1100px\) \{\s*\.wk-arch-body \{ grid-template-columns: minmax\(0, 1fr\)/);
  // the --map height rule comes after the base frame rule, or the base would win
  assert.ok(css.indexOf('.wk-arch-frame--map {') > css.indexOf('.wk-arch-frame { display: block'));
});

const NOW = Date.parse('2026-12-02T12:00:00Z');
const ago = d => new Date(NOW - d * 86400000).toISOString();
test('source health: native and derived sources are never flagged', () => {
  assert.equal(sourceHealth({ src: 'wiki', lastIndexed: ago(300), now: NOW }), null);
  assert.equal(sourceHealth({ src: 'digest', lastIndexed: ago(300), overview: { scope: 'derived', kind: 'derivato' }, now: NOW }), null);
});
test('source health: stale, disconnected, fresh', () => {
  const st = d => ({ status: 'complete', updated_at: ago(d) });
  assert.deepEqual(sourceHealth({ src: 'paperless', lastIndexed: ago(82), status: st(82), now: NOW }), { kind: 'stale', days: 82 });
  assert.equal(sourceHealth({ src: 'nextcloud', lastIndexed: ago(40), status: st(0), now: NOW }), null);   // quiet but syncing
  assert.equal(sourceHealth({ src: 'x', lastIndexed: ago(1), now: NOW }), null);
  assert.equal(STALE_DAYS, 3);
  assert.equal(sourceHealth({ src: 'prova', lastIndexed: ago(108), overview: { kind: 'altro', scope: 'derived', configured: false }, now: NOW }).kind, 'disconnected');
  assert.equal(sourceHealth({ src: 'affine', lastIndexed: ago(123), overview: { kind: 'documenti', scope: 'shared', configured: false }, now: NOW }).kind, 'disconnected');
  assert.equal(sourceHealth({ src: 'siyuan', lastIndexed: ago(8), status: { status: 'failed', updated_at: ago(0) }, now: NOW }).kind, 'disconnected');
  assert.equal(sourceHealth({ src: 'siyuan', lastIndexed: ago(1), status: { status: 'failed', updated_at: ago(0) }, now: NOW }), null);
});
test('the Documents list shows the label and removes nothing', () => {
  const rag = read('../js/tabs/rag.js');
  assert.match(rag, /sourceHealth\(/);
  assert.ok(!/method:\s*'DELETE'/.test(rag), 'no delete action: DELETE /v1/source is service-only');
});
