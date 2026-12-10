// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The «share link» confirmation card (SPEC §861): what ERI is about to publish, before anything leaves.
 *
 * It is the ordinary Yes/No confirmation (`data-confirm`, which sends the person's yes/no as the next turn) with
 * the server's `confirm.share` payload drawn as a file list. Expiry, password and download limit are shown, not
 * edited: to change them the person asks in chat and ERI stages a new preview. A client that does not know this
 * card still has `confirm.text`, which says the same in words.
 */

/** Human size: 1536 -> "1.5 KB". */
export function humanSize(n) {
  const v = Number(n) || 0;
  if (v < 1024) return `${v} B`;
  const units = ['KB', 'MB', 'GB'];
  let x = v / 1024, i = 0;
  while (x >= 1024 && i < units.length - 1) { x /= 1024; i++; }
  return `${x.toFixed(x >= 10 ? 0 : 1)} ${units[i]}`;
}

/** The card's data from a `confirm`, or null when it is not a share card (then the plain card is used). */
export function shareModel(confirm) {
  const s = confirm && confirm.kind === 'share' ? confirm.share : null;
  if (!s || !Array.isArray(s.files) || !s.files.length) return null;
  return {
    files: s.files.map(f => ({ name: String(f.name || ''), size: Number(f.size) || 0, source: String(f.source || '') })),
    total: Number(s.total) || s.files.reduce((a, f) => a + (Number(f.size) || 0), 0),
    days: Number(s.expires_days) || 0,
    password: !!s.password,
    maxViews: Number(s.max_views) || 0,
  };
}

export function shareCardHtml(confirm, { t, escHtml }) {
  const m = shareModel(confirm);
  if (!m) return '';
  const src = k => (k === 'nextcloud' ? t('tab.chat.share.source.nextcloud') : k === 'attachment' ? t('tab.chat.share.source.attachment')
    : k === 'paperless' ? t('tab.chat.share.source.paperless') : t('tab.chat.share.source.other'));
  const rows = m.files.map(f => '<li class="chat-share-file"><span class="chat-share-name">' + escHtml(f.name) + '</span>'
    + '<span class="chat-share-meta">' + escHtml(humanSize(f.size)) + ' · ' + escHtml(src(f.source))
    + '</span></li>').join('');
  return `<div class="chat-confirm chat-share" role="group" aria-label="${escHtml(t('tab.chat.share.title'))}">
    <p class="chat-share-title">${escHtml(t('tab.chat.share.title'))}</p>
    <p class="chat-share-warn">${escHtml(t('tab.chat.share.warn'))}</p>
    <ul class="chat-share-files">` + rows + `</ul>
    <dl class="chat-share-opts">
      <dt>${escHtml(t('tab.chat.share.total'))}</dt><dd>${escHtml(humanSize(m.total))}</dd>
      <dt>${escHtml(t('tab.chat.share.expires'))}</dt><dd>${escHtml(t('tab.chat.share.days', { n: m.days }))}</dd>
      <dt>${escHtml(t('tab.chat.share.password'))}</dt><dd>${escHtml(t(m.password ? 'tab.chat.share.password_yes' : 'tab.chat.share.password_no'))}</dd>
      <dt>${escHtml(t('tab.chat.share.limit'))}</dt><dd>${escHtml(m.maxViews ? t('tab.chat.share.limit_n', { n: m.maxViews }) : t('tab.chat.share.limit_none'))}</dd>
    </dl>
    <p class="chat-share-hint">${escHtml(t('tab.chat.share.change_hint'))}</p>
    <div class="chat-form-actions">
      <button type="button" class="btn" data-confirm="no">${escHtml(t('tab.chat.share.cancel'))}</button>
      <button type="button" class="btn btn--primary" data-confirm="yes">${escHtml(t('tab.chat.share.approve'))}</button>
    </div></div>`;
}
