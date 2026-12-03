// SPDX-License-Identifier: AGPL-3.0-only
// WIKI_SIYUAN_SOURCE=off: the Wiki tab reads `siyuan_source: false` from /v1/knowledge/tree and shows a pointer
// to the native wiki instead of the SiYuan tree. A source guard (the tab needs a browser to run).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = readFileSync(new URL('../js/tabs/wiki-siyuan.js', import.meta.url), 'utf8');

test('the tab honours siyuan_source=false before building the SiYuan tree', () => {
  const i = src.indexOf('siyuan_source === false');
  const j = src.indexOf('buildTree(docs, notebooks)');
  assert.ok(i > 0 && j > i, 'the switch must be checked before the tree is built');
  assert.match(src.slice(i, i + 400), /href="wiki\.html"/);
});

test('without the flag the old behaviour is untouched (docs array → tree)', () => {
  assert.match(src, /Array\.isArray\(treeJson\.docs\)/);
});
