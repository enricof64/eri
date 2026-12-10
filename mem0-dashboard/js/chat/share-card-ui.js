// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The share card's behaviour (SPEC §863): untick a file, open a full-screen preview, Approve / Cancel.
 * The markup and the model live in share-card.js (tested in node). Nothing typed or secret passes through here: the
 * password is typed on the secure card (secret-card-ui.js), never on this one.
 */
import { pickedOf, previewUrl, setPick, shareModel } from './share-card.js';

let pending = Promise.resolve(true);      // the last selection POST: Approve waits for it and refuses to go on if it failed

function post(confirm, assist) {
  const include = pickedOf(confirm);
  pending = include.length
    ? assist(`/v1/share/drafts/${encodeURIComponent(confirm.id)}/select`, { body: { include }, space: false }).then(() => true, () => false)
    : Promise.resolve(false);
  return pending;
}

function overlay(file, confirm, t) {
  const m = document.createElement('div');
  m.className = 'chat-share-overlay';
  m.setAttribute('role', 'dialog');
  m.setAttribute('aria-modal', 'true');
  m.setAttribute('aria-label', file.name);
  const close = document.createElement('button');
  close.type = 'button'; close.className = 'btn chat-share-close'; close.textContent = t('tab.chat.share.close');
  close.addEventListener('click', () => m.remove());
  m.addEventListener('keydown', e => { if (e.key === 'Escape') m.remove(); });
  const url = previewUrl(confirm.id, file.i, 'preview');
  let body;
  if (file.kind === 'pdf') {
    body = document.createElement('iframe');
    body.className = 'chat-share-frame';
    body.title = file.name;
  } else {
    body = document.createElement('img');
    body.className = 'chat-share-full';
    body.alt = file.name;
    body.addEventListener('error', () => { body.replaceWith(Object.assign(document.createElement('p'), { textContent: t('tab.chat.share.no_preview') })); });
  }
  body.src = url;
  m.append(close, body);
  document.body.append(m);
  close.focus();
}

/** Returns true when the click was for the share card. `deps`: {assist, t, send, S, toast}. */
export function handleShareClick(x, deps) {
  const { assist, t, send, S, toast } = deps;
  const c = S.current && S.current.confirm;
  const model = shareModel(c);
  if (!model) return false;
  const pick = x.closest('[data-share-pick]');
  if (pick) {
    setPick(c, Number(pick.dataset.sharePick), !!pick.checked);
    post(c, assist);
    return true;
  }
  const open = x.closest('[data-share-open]');
  if (open) {
    const f = model.files.find(v => v.i === Number(open.dataset.shareOpen));
    if (f) overlay(f, c, t);
    return true;
  }
  const yes = x.closest('[data-share-approve]');
  const no = x.closest('[data-share-cancel]');
  if (!yes && !no) return false;
  (async () => {
    if (yes) {
      if (!pickedOf(c).length) { toast(t('tab.chat.share.none_picked')); return; }
      if (!(await post(c, assist))) { toast(t('tab.chat.share.select_failed')); return; }   // never approve a list the server did not take
    }
    if (S.current) S.current.confirm = null;
    send(t(yes ? 'tab.chat.confirm_yes' : 'tab.chat.confirm_no'));
  })();
  return true;
}

/** A thumbnail that fails (no preview for this type) leaves the type icon showing. */
export function hideBrokenThumbs(root) {
  for (const img of root.querySelectorAll('img[data-share-img]')) {
    img.addEventListener('error', () => img.remove(), { once: true });
  }
}
