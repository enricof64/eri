// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §861: the share-link confirmation card model and markup.
import test from 'node:test';
import assert from 'node:assert/strict';
const { humanSize, shareModel, shareCardHtml } = await import('../js/chat/share-card.js');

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
  assert.ok(html.includes('data-confirm="yes"') && html.includes('data-confirm="no"'));
  assert.ok(html.includes('tab.chat.share.password_yes') && html.includes('tab.chat.share.limit_none'));
  assert.ok(html.includes('{&quot;n&quot;:7}'));
});

test('an unknown source falls back to a generic label', () => {
  const html = shareCardHtml({ ...confirm, share: { ...confirm.share, files: [{ name: 'z', size: 1, source: 'ftp' }] } }, { t, escHtml });
  assert.ok(html.includes('tab.chat.share.source.other'));
});
