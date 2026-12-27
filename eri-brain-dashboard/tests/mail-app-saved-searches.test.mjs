// SPDX-License-Identifier: MPL-2.0
// ERI Mail M9 slice 5, the web side: saved searches reach the server only when it has them on. Invented data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createSource } from '../js/mail-app/source.js';
import { createClient } from '../js/mail/client.js';

test('the source: list, save and remove go to the three routes, the text travels in the body and never in a URL', async () => {
  const seen = [];
  const client = createClient({ transport: async (path, o) => { seen.push([path, o && o.method, o && o.body]); return { saved: [{ id: 'ss_0123456789abcdef', name: 'n', text: 'from:alice@example.org' }] }; } });
  const src = createSource({ demo: false, client });
  assert.deepEqual(await src.saved.list(), [{ id: 'ss_0123456789abcdef', name: 'n', text: 'from:alice@example.org' }]);
  await src.saved.save('n', 'from:alice@example.org'); await src.saved.remove('ss_1');
  assert.deepEqual(seen.map(x => [x[0], x[1]]), [['/v1/mail/saved-searches', undefined], ['/v1/mail/saved-searches', 'POST'], ['/v1/mail/saved-searches/ss_1', 'DELETE']]);
  assert.deepEqual(seen[1][2], { name: 'n', text: 'from:alice@example.org' });
  assert.ok(!seen.some(x => x[0].includes('alice')), 'no search text in a URL');
});

test('the features answer switches the capability; a failure means off', async () => {
  const on = createSource({ demo: false, client: createClient({ transport: async () => ({ saved_searches: true }) }) });
  assert.equal((await on.flags()).savedSearches, true);
  const off = createSource({ demo: false, client: createClient({ transport: async () => { throw new Error('x'); } }) });
  assert.equal((await off.flags()).savedSearches, false);
  assert.equal(on.capabilities().savedSearches, false, 'off until the server says so');
});
