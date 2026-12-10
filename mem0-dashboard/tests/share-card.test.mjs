// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §861: the share-link confirmation card model and markup.
import test from 'node:test';
import assert from 'node:assert/strict';
const { humanSize, shareModel, shareCardHtml, pickedOf, setPick, previewUrl, _resetPicks } = await import('../js/chat/share-card.js');

const t = (k, v) => k + (v ? JSON.stringify(v) : '');
const escHtml = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const confirm = { id: 'ab12', tool: 'share_stage', text: 'plain', kind: 'share',
  share: { files: [{ name: 'a<b>.pdf', size: 1536, source: 'nextcloud' }, { name: 'p.png', size: 10, source: 'attachment' }],
           total: 1546, expires_days: 7, password: true, max_views: 0 } };

test('sizes read like the server\'s', () => {
  assert.equal(humanSize(10), '10 B'); assert.equal(humanSize(1536), '1.5 KB'); assert.equal(humanSize(3 * 1024 * 1024), '3.0 MB');
});

test('only a share confirmation with files becomes a share card', () => {
  assert.equal(shareModel({ id: 'x', text: 'y' }), null);
  assert.equal(shareModel({ kind: 'share', share: { files: [] } }), null);
  const m = shareModel(confirm);
  assert.equal(m.files.length, 2); assert.equal(m.days, 7); assert.equal(m.password, true); assert.equal(m.maxViews, 0);
  assert.equal(shareCardHtml({ id: 'x', text: 'y' }, { t, escHtml }), '');
});

test('the card lists every file, escapes names, and answers through the existing yes/no buttons', () => {
  const html = shareCardHtml(confirm, { t, escHtml });
  assert.ok(html.includes('a&lt;b&gt;.pdf') && !html.includes('a<b>.pdf'));
  assert.ok(html.includes('1.5 KB') && html.includes('tab.chat.share.source.attachment'));
  assert.ok(html.includes('data-share-approve') && html.includes('data-share-cancel') && !html.includes('data-confirm='));
  assert.ok(html.includes('tab.chat.share.password_yes') && html.includes('tab.chat.share.limit_none'));
  assert.ok(html.includes('{&quot;n&quot;:7}'));
});

test('an unknown source falls back to a generic label', () => {
  const html = shareCardHtml({ ...confirm, share: { ...confirm.share, files: [{ name: 'z', size: 1, source: 'ftp' }] } }, { t, escHtml });
  assert.ok(html.includes('tab.chat.share.source.other'));
});

test('every file has a tick box, a thumbnail and an open-preview button, all ticked at first', () => {
  _resetPicks();
  const html = shareCardHtml(confirm, { t, escHtml });
  assert.equal((html.match(/data-share-pick=/g) || []).length, 2);
  assert.equal((html.match(/data-share-open=/g) || []).length, 2);
  assert.ok(html.includes('/assist/v1/share/drafts/ab12/files/0/thumb'));
  assert.equal((html.match(/ checked>/g) || []).length, 2);
});

test('the person\'s ticks survive a re-render and an untick shows in the markup', () => {
  _resetPicks();
  assert.deepEqual(pickedOf(confirm), [0, 1]);
  assert.deepEqual(setPick(confirm, 1, false), [0]);
  assert.equal((shareCardHtml(confirm, { t, escHtml }).match(/ checked>/g) || []).length, 1);
  assert.deepEqual(setPick(confirm, 1, true), [0, 1]);
});

test('urls are built from the draft id and an integer index only', () => {
  assert.equal(previewUrl('ab12', '2', 'preview'), '/assist/v1/share/drafts/ab12/files/2/preview');
  assert.equal(previewUrl('a/../b', 'x', 'bogus'), '/assist/v1/share/drafts/a%2F..%2Fb/files/0/thumb');
});

test('the typed password and the account are shown, never edited here', () => {
  const html = shareCardHtml({ ...confirm, share: { ...confirm.share, password_typed: true, account: 'me' } }, { t, escHtml });
  assert.ok(html.includes('tab.chat.share.password_typed') && html.includes('tab.chat.share.account_me'));
  assert.ok(!/<input[^>]*type="(password|text)"/.test(html));
});
