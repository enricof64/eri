// SPDX-License-Identifier: AGPL-3.0-only
import test from 'node:test';
import assert from 'node:assert/strict';
import { assetUrl } from '../js/wiki/model.js';

const page = { space: 'shared:family', wiki: 'manual', path: 'chap/sec/_index.md' };
test('a page-relative path into _assets becomes the asset route', () => {
  assert.equal(assetUrl(page, '../../_assets/siyuan/a%201.jpeg', '/assist'),
    '/assist/v1/wiki/wikis/shared%3Afamily/manual/assets/siyuan/a%201.jpeg'.replace('%201', '%201'));
});
test('other urls are left alone, and a path that climbs out of the wiki is not rewritten', () => {
  assert.equal(assetUrl(page, 'https://x.invalid/a.png', '/assist'), 'https://x.invalid/a.png');
  assert.equal(assetUrl(page, '/img/a.png', '/assist'), '/img/a.png');
  assert.equal(assetUrl(page, '../../../../x.png', '/assist'), '../../../../x.png');
  assert.equal(assetUrl(page, 'pic.png', '/assist'), 'pic.png');
});

import { assetPath } from '../js/wiki/model.js';
// THE case table shared with Kotlin (core:wiki WikiLogicTest.assetPathCases): [page path, address, expected path under _assets or '']
// Change one, change the other; the phones and the web must agree on which images a page owns.
export const ASSET_CASES = [
  ['chap/sec/_index.md', '../../_assets/siyuan/a%201.jpeg', 'siyuan/a 1.jpeg'],
  ['page.md', '_assets/x.png', 'x.png'],
  ['guide/page.md', '../_assets/img/é%C3%A9.png', 'img/éé.png'],
  ['guide/page.md', './../_assets/a.png?raw=1#top', 'a.png'],
  ['a/b/c.md', '../../_assets/p/q.png', 'p/q.png'],
  ['page.md', 'https://x.invalid/a.png', ''],
  ['page.md', '//x.invalid/a.png', ''],
  ['page.md', '/img/a.png', ''],
  ['page.md', 'data:image/png;base64,AAAA', ''],
  ['chap/sec/_index.md', '../../../../x.png', ''],
  ['page.md', 'pic.png', ''],
  ['guide/page.md', '../elsewhere/a.png', ''],
  ['page.md', '_assets/', ''],
  ['page.md', '_assets', ''],
];
test('assetPath: the case table shared with the phones', () => {
  for (const [path, url, want] of ASSET_CASES) assert.equal(assetPath(path, url), want, `${path} + ${url}`);
});
