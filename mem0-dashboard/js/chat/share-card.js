// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The «share link» confirmation card (SPEC §861): what ERI is about to publish, before anything leaves.
 *
 * SPEC §863: one row per file with a thumbnail, a tick box and a tap-to-open full preview; Approve sends the
 * person's yes as the next turn, Cancel the no. Which files are ticked is the person's own choice, kept on the server
 * (`POST /v1/share/drafts/{id}/select`) before the yes is sent. Expiry, password and download limit are shown, not
 * edited: to change them the person asks in chat. A client that does not know this card still has `confirm.text`.
 */

const picks = new Map();          // draft id -> Set of ticked file indexes (the person's choice, survives re-renders)

export function _resetPicks() { picks.clear(); }

/** The ticked indexes of a card: the person's own choice if they made one, else what the server staged. */
export function pickedOf(confirm) {
  const m = shareModel(confirm);
  if (!m) return [];
  const id = String(confirm.id || '');
  if (!picks.has(id)) picks.set(id, new Set(m.files.filter(f => f.include).map(f => f.i)));
  return [...picks.get(id)].sort((a, b) => a - b);
}

/** Tick or untick; returns the new ticked list. */
export function setPick(confirm, i, on) {
  pickedOf(confirm);
  const set = picks.get(String(confirm.id || ''));
  if (on) set.add(i); else set.delete(i);
  return [...set].sort((a, b) => a - b);
}

export const previewUrl = (id, i, variant) => (variant === 'preview'
  ? '/assist/v1/share/drafts/' + encodeURIComponent(id) + '/files/' + (Number(i) | 0) + '/preview'
  : '/assist/v1/share/drafts/' + encodeURIComponent(id) + '/files/' + (Number(i) | 0) + '/thumb');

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
    files: s.files.map((f, n) => ({ i: Number.isInteger(f.i) ? f.i : n, name: String(f.name || ''), size: Number(f.size) || 0,
      source: String(f.source || ''), kind: ['image', 'pdf'].includes(f.kind) ? f.kind : 'other', include: f.include !== false })),
    total: Number(s.total) || s.files.reduce((a, f) => a + (Number(f.size) || 0), 0),
    days: Number(s.expires_days) || 0,
    password: !!s.password,
    typed: !!s.password_typed,
    account: s.account === 'me' ? 'me' : 'eri',
    maxViews: Number(s.max_views) || 0,
  };
}

export function shareCardHtml(confirm, { t, escHtml }) {
  const m = shareModel(confirm);
  if (!m) return '';
  const src = k => (k === 'nextcloud' ? t('tab.chat.share.source.nextcloud') : k === 'attachment' ? t('tab.chat.share.source.attachment')
    : k === 'paperless' ? t('tab.chat.share.source.paperless') : t('tab.chat.share.source.other'));
  const on = new Set(pickedOf(confirm));
  const id = String(confirm.id || '');
  const icon = k => (k === 'image' ? '\u{1F5BC}' : k === 'pdf' ? '\u{1F4C4}' : '\u{1F4CE}');
  const rows = m.files.map(f => { const checkedHtml = on.has(f.i) ? ' checked' : ''; return '<li class="chat-share-file">'
    + `<input type="checkbox" class="chat-share-pick" data-share-pick="${escHtml(String(f.i))}" aria-label="${escHtml(t('tab.chat.share.include', { name: f.name }))}"${checkedHtml}>`
    + `<button type="button" class="chat-share-thumb" data-share-open="${escHtml(String(f.i))}" aria-label="${escHtml(t('tab.chat.share.open', { name: f.name }))}">`
    + `<span class="chat-share-icon" aria-hidden="true">${escHtml(icon(f.kind))}</span>`
    + (f.kind !== 'other' || f.source !== 'attachment' ? `<img src="${escHtml(previewUrl(id, f.i, 'thumb'))}" alt="" loading="lazy" data-share-img>` : '')
    + '</button>'
    + '<span class="chat-share-text"><span class="chat-share-name">' + escHtml(f.name) + '</span>'
    + '<span class="chat-share-meta">' + escHtml(humanSize(f.size)) + ' \u00b7 ' + escHtml(src(f.source))
    + '</span></span></li>'; }).join('');
  return `<div class="chat-confirm chat-share" role="group" aria-label="${escHtml(t('tab.chat.share.title'))}">
    <p class="chat-share-title">${escHtml(t('tab.chat.share.title'))}</p>
    <p class="chat-share-warn">${escHtml(t('tab.chat.share.warn'))}</p>
    <ul class="chat-share-files">` + rows + `</ul>
    <dl class="chat-share-opts">
      <dt>${escHtml(t('tab.chat.share.total'))}</dt><dd>${escHtml(humanSize(m.total))}</dd>
      <dt>${escHtml(t('tab.chat.share.expires'))}</dt><dd>${escHtml(t('tab.chat.share.days', { n: m.days }))}</dd>
      <dt>${escHtml(t('tab.chat.share.password'))}</dt><dd>${escHtml(t(m.typed ? 'tab.chat.share.password_typed' : m.password ? 'tab.chat.share.password_yes' : 'tab.chat.share.password_no'))}</dd>
      <dt>${escHtml(t('tab.chat.share.account'))}</dt><dd>${escHtml(t(m.account === 'me' ? 'tab.chat.share.account_me' : 'tab.chat.share.account_eri'))}</dd>
      <dt>${escHtml(t('tab.chat.share.limit'))}</dt><dd>${escHtml(m.maxViews ? t('tab.chat.share.limit_n', { n: m.maxViews }) : t('tab.chat.share.limit_none'))}</dd>
    </dl>
    <p class="chat-share-hint">${escHtml(t('tab.chat.share.change_hint'))}</p>
    <div class="chat-form-actions">
      <button type="button" class="btn" data-share-cancel>${escHtml(t('tab.chat.share.cancel'))}</button>
      <button type="button" class="btn btn--primary" data-share-approve>${escHtml(t('tab.chat.share.approve'))}</button>
    </div></div>`;
}
