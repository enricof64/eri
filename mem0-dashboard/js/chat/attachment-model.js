// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Attachment viewer — pure model (SPEC §313). No DOM here, so node:test covers it.
 *
 * An attachment is what `GET /v1/history/conversations/{id}` returns:
 * `{id, name, mime, size, kind, available, thumb, width, height}`, or a LOCAL one
 * (a File not sent yet, or one just sent and still optimistic): `{local: true, file, …}`.
 * The server serves the bytes at `/assist/v1/history/attachments/{id}`; the page's
 * cookie authenticates same-origin `<img>`/`<iframe>`, so no signed link is needed here.
 */
export const TEXT_PREVIEW_BYTES = 64 * 1024;
export const KINDS = ['image', 'pdf', 'text', 'audio', 'video', 'other'];
const ACTIVE = /^(text\/html|text\/xml|application\/(xml|xhtml\+xml)|image\/svg\+xml)$/i;

export const kindOf = a => (a && KINDS.includes(a.kind) ? a.kind : 'other');

/** Can it be opened? Server copies need `available`; local files always. */
export const canOpen = a => !!a && (a.local ? (typeof Blob !== 'undefined' && a.file instanceof Blob) : a.available === true && /^[0-9a-f]{32}$/.test(a.id || ''));

/** URL on the server (never built from the name). `variant`: original | thumb. */
export function urlOf(a, { variant = 'original', disposition = '' } = {}) {
  if (!a || !/^[0-9a-f]{32}$/.test(a.id || '')) return '';
  const q = [];
  if (variant === 'thumb') q.push('variant=thumb');
  if (disposition === 'inline' || disposition === 'attachment') q.push('disposition=' + disposition);
  return `/assist/v1/history/attachments/${a.id}` + (q.length ? '?' + q.join('&') : '');
}

/** What a click does: 'lightbox' | 'pdf' | 'text' | 'media' | 'card' | 'none'. */
export function openAction(a) {
  if (!canOpen(a)) return 'none';
  const k = kindOf(a);
  if (k === 'image') return a.local ? (/^image\/(png|jpeg|gif|webp)$/.test(a.mime || '') ? 'lightbox' : 'card')
    : (a.thumb ? 'lightbox' : 'card');
  if (k === 'pdf') return 'pdf';
  if (k === 'text') return 'text';
  if (k === 'audio' || k === 'video') return 'media';
  return 'card';
}

/** Never rendered as itself: HTML, SVG, XML — source or download only. */
export const isActive = mime => ACTIVE.test(String(mime || '').split(';')[0].trim());

/** The images of one message that open in the lightbox, with the index of `a` among them. */
export function gallery(list, a) {
  const items = (list || []).filter(x => openAction(x) === 'lightbox');
  const i = items.findIndex(x => (x.id && x.id === a.id) || x === a);
  return { items, index: i < 0 ? 0 : i };
}

/** Next/previous index, wrapping nowhere (the ends just stop). */
export const step = (index, delta, n) => Math.min(Math.max(index + delta, 0), Math.max(n - 1, 0));

/** Fixed box of a thumbnail so the bubble does not jump: aspect from width/height (clamped). */
export function thumbBox(a, max = 220) {
  const w = Number(a?.width) || 0, h = Number(a?.height) || 0;
  if (!w || !h) return { w: max, h: Math.round(max * 0.75) };
  const r = Math.min(Math.max(w / h, 0.4), 2.5);
  return r >= 1 ? { w: max, h: Math.round(max / r) } : { w: Math.round(max * r), h: max };
}

/** A text preview: at most `cap` bytes' worth already cut by Range; marks when cut. */
export function previewText(text, total, cap = TEXT_PREVIEW_BYTES) {
  const s = String(text || '');
  const truncated = Number(total) > cap || s.length > cap;
  return { text: truncated ? s.slice(0, cap) : s, truncated };
}

/** A real PDF starts with `%PDF-` within its first 1024 bytes (ISO 32000). A local file the person picked is shown
 * through a `blob:` iframe that shares this page's origin, so the label the OS gave it is not enough. */
export function looksLikePdf(bytes) {
  const b = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes || []);
  const n = Math.min(b.length, 1024) - 4;
  for (let i = 0; i < n; i++) {
    if (b[i] === 0x25 && b[i + 1] === 0x50 && b[i + 2] === 0x44 && b[i + 3] === 0x46 && b[i + 4] === 0x2d) return true;
  }
  return false;
}

/** A pending (not yet sent) File as an attachment-like object. */
export function localAtt(file, kind) {
  const mime = file.type || '';
  const k = kind || (mime.startsWith('image/') ? 'image' : mime === 'application/pdf' ? 'pdf'
    : mime.startsWith('audio/') ? 'audio' : mime.startsWith('video/') ? 'video'
    : /^text\//.test(mime) || /\.(txt|md|csv|json|log|ya?ml)$/i.test(file.name || '') ? 'text' : 'other');
  return { local: true, file, name: file.name, size: file.size, mime, kind: k };
}

/** Download file name: the last path segment, no separators or control characters. */
export const saveName = n => String(n || 'file').replace(/\\/g, '/').split('/').pop().replace(/[\x00-\x1f\x7f:*?"<>|]+/g, '_').trim() || 'file';
