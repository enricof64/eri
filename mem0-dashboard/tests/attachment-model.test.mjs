// SPDX-License-Identifier: AGPL-3.0-only
import test from 'node:test';
import assert from 'node:assert/strict';
import { canOpen, urlOf, openAction, gallery, step, thumbBox, previewText, localAtt, isActive, saveName } from '../js/chat/attachment-model.js';

const id = c => c.repeat(32);
const img = (c, extra = {}) => ({ id: id(c), name: c + '.png', mime: 'image/png', kind: 'image', available: true, thumb: true, width: 400, height: 200, ...extra });

test('only available server copies with a 32-hex id can open', () => {
  assert.equal(canOpen(img('a')), true);
  assert.equal(canOpen(img('a', { available: false })), false);
  assert.equal(canOpen({ ...img('a'), id: '../etc/passwd' }), false);
  assert.equal(canOpen(null), false);
  assert.equal(canOpen({ local: true, file: new Blob(['x']) }), true);
  assert.equal(canOpen({ local: true, file: {} }), false);      // a serialised File is {}
});

test('urlOf builds from the id only and whitelists parameters', () => {
  assert.equal(urlOf(img('b')), `/assist/v1/history/attachments/${id('b')}`);
  assert.equal(urlOf(img('b'), { variant: 'thumb' }), `/assist/v1/history/attachments/${id('b')}?variant=thumb`);
  assert.equal(urlOf(img('b'), { disposition: 'inline' }), `/assist/v1/history/attachments/${id('b')}?disposition=inline`);
  assert.equal(urlOf(img('b'), { variant: '"><x', disposition: 'x"' }), `/assist/v1/history/attachments/${id('b')}`);
  assert.equal(urlOf({ id: 'nope' }), '');
});

test('openAction by kind', () => {
  assert.equal(openAction(img('a')), 'lightbox');
  assert.equal(openAction(img('a', { thumb: false, mime: 'image/heic' })), 'card');
  assert.equal(openAction({ ...img('a'), kind: 'pdf', mime: 'application/pdf' }), 'pdf');
  assert.equal(openAction({ ...img('a'), kind: 'text', mime: 'text/html' }), 'text');
  assert.equal(openAction({ ...img('a'), kind: 'video' }), 'media');
  assert.equal(openAction({ ...img('a'), kind: 'other' }), 'card');
  assert.equal(openAction({ ...img('a'), kind: 'weird' }), 'card');
  assert.equal(openAction(img('a', { available: false })), 'none');
  assert.equal(openAction(localAtt(new File(['x'], 'x.svg', { type: 'image/svg+xml' }))), 'card');
  assert.equal(openAction(localAtt(new File(['x'], 'x.png', { type: 'image/png' }))), 'lightbox');
});

test('active types are flagged, never rendered', () => {
  for (const m of ['text/html', 'image/svg+xml', 'application/xml', 'text/xml; charset=utf-8']) assert.equal(isActive(m), true);
  assert.equal(isActive('text/plain'), false);
});

test('gallery lists only the message images, with the index of the clicked one', () => {
  const list = [img('a'), { ...img('b'), kind: 'pdf', mime: 'application/pdf' }, img('c'), img('d', { available: false })];
  const g = gallery(list, list[2]);
  assert.deepEqual(g.items.map(x => x.id[0]), ['a', 'c']);
  assert.equal(g.index, 1);
  assert.equal(step(g.index, 1, 2), 1);      // stops at the end
  assert.equal(step(0, -1, 2), 0);
});

test('thumbBox keeps a fixed aspect ratio and clamps extremes', () => {
  assert.deepEqual(thumbBox({ width: 400, height: 200 }, 200), { w: 200, h: 100 });
  assert.deepEqual(thumbBox({ width: 100, height: 400 }, 200), { w: 80, h: 200 });
  assert.deepEqual(thumbBox({ width: 5000, height: 10 }, 200), { w: 200, h: 80 });
  assert.deepEqual(thumbBox({}, 200), { w: 200, h: 150 });
});

test('previewText caps and flags truncation', () => {
  assert.deepEqual(previewText('abc', 3, 10), { text: 'abc', truncated: false });
  assert.deepEqual(previewText('abcdef', 100, 4), { text: 'abcd', truncated: true });
  assert.equal(previewText('abc', 999999, 10).truncated, true);
});

test('saveName strips paths and control characters', () => {
  assert.equal(saveName('../../etc/passwd'), 'passwd');
  assert.equal(saveName('a\\b\\c.txt'), 'c.txt');
  assert.equal(saveName('x:y*z.pdf'), 'x_y_z.pdf');
  assert.equal(saveName(''), 'file');
});
