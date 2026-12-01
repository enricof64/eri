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
