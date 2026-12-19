// SPDX-License-Identifier: MPL-2.0
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { ncTree } from '../js/tabs/rag-source-model.js';

test('the tree strips the account found in the href, whatever it is', () => {
  for (const account of ['admin', 'alice', 'x y']) {
    const t = ncTree([{ doc_id: `/remote.php/dav/files/${account}/Docs/a.pdf` }]);
    assert.deepEqual(Object.keys(t.folders), ['Docs'], account);
    assert.equal(t.folders.Docs.files[0].name, 'a.pdf');
  }
});

test('a doc_id without the WebDAV prefix keeps its own path', () => {
  const t = ncTree([{ doc_id: '/Docs/b.pdf' }]);
  assert.deepEqual(Object.keys(t.folders), ['Docs']);
});

test('two accounts keep the account as the first level, so their folders do not merge', () => {
  const t = ncTree([{ doc_id: '/remote.php/dav/files/alice/Documents/a.pdf' },
                    { doc_id: '/remote.php/dav/files/bob/Documents/b.pdf' }]);
  assert.deepEqual(Object.keys(t.folders).sort(), ['alice', 'bob']);
  assert.equal(t.folders.alice.folders.Documents.files[0].name, 'a.pdf');
  assert.equal(t.folders.bob.folders.Documents.files[0].name, 'b.pdf');
});
