// SPDX-License-Identifier: AGPL-3.0-only
// ERI's browser in the web chat (SPEC §157.6): `node --test mem0-dashboard/tests/`.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { cleanSession, screenPath, pointFor, siteOf, hostOf, KEYS } from '../js/chat/browser.js';
import { cleanCard, applyCard } from '../js/chat/approvals.js';

const SID = 'c'.repeat(32);

test('cleanSession keeps a well-formed session only', () => {
  assert.equal(cleanSession(null), null);
  assert.equal(cleanSession({ id: '../x' }), null);
  const s = cleanSession({ session: SID, url: 'https://shop.example/a?q=1', title: 'Cassa', steps: '3' });
  assert.deepEqual(s, { id: SID, url: 'https://shop.example/a?q=1', title: 'Cassa', steps: 3 });
  assert.equal(cleanSession({ id: SID, title: { x: 1 } }).title, '');
});

test('screenPath only for a valid id', () => {
  assert.equal(screenPath(SID, 5), `/v1/browser/sessions/${SID}/screen?t=5`);
  assert.equal(screenPath('nope', 5), '');
});

test('a click on the scaled picture maps to page coordinates', () => {
  const rect = { left: 100, top: 50, width: 640, height: 400 };
  assert.deepEqual(pointFor(100, 50, rect), { x: 0, y: 0 });
  assert.deepEqual(pointFor(420, 250, rect), { x: 640, y: 400 });
  assert.deepEqual(pointFor(5000, 5000, rect), { x: 1279, y: 799 });
  assert.equal(pointFor(1, 1, { width: 0, height: 0 }), null);
});

test('sites and hosts', () => {
  assert.equal(siteOf('https://www.Shop.example/login'), 'shop.example');
  assert.equal(siteOf('not a url'), '');
  assert.equal(hostOf('https://shop.example:8443/a?token=x'), 'shop.example:8443');
  assert.ok(KEYS.includes('Enter') && !KEYS.includes('F12'));
});

test('approval cards carry the picture and «allow for this session» while pending', () => {
  const id = 'a'.repeat(32);
  const c = cleanCard({ id, status: 'pending', image: `/v1/app/approvals/${id}/image`,
    remember: 'Consenti su shop.example per questa sessione' });
  assert.equal(c.image, `/v1/app/approvals/${id}/image`);
  assert.equal(c.remember, 'Consenti su shop.example per questa sessione');
  assert.equal(cleanCard({ id, image: 'https://evil.example/x.jpg' }).image, '');
  assert.equal(cleanCard({ id, image: `/v1/app/approvals/${id}/image?x` }).image, '');
  let cards = applyCard([], { id, status: 'pending', image: `/v1/app/approvals/${id}/image`, remember: 'R' });
  cards = applyCard(cards, { id, status: 'executed' });
  assert.equal(cards[0].image, `/v1/app/approvals/${id}/image`);   // the picture stays with the outcome
  assert.equal(cards[0].remember, '');                              // the choice does not
});
