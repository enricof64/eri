// SPDX-License-Identifier: AGPL-3.0-only
/** Pure helpers of the Messaggi reply box (SPEC 440). No DOM, no network. */

/** Only a person's number can be answered: 9 digits. `s:` short codes and `a:` sender names cannot. */
export function replyable(key) { return /^\d{9}$/.test(String(key || '')); }

/** One id per composed message: a retry of the SAME send reuses it, so the server sends once. */
export function newClientId(rand = () => Math.random().toString(36).slice(2)) {
  return `w${Date.now().toString(36)}${rand()}${rand()}`.replace(/[^A-Za-z0-9_-]/g, '').slice(0, 64).padEnd(8, '0');
}

const KNOWN = ['sms.bridge_disconnected', 'sms.no_room', 'sms.room_ambiguous', 'sms.not_replyable', 'sms.send_disabled',
  'sms.not_configured', 'sms.token_mismatch', 'sms.no_conversation', 'sms.in_progress', 'sms.empty', 'unavailable'];

/** i18n key for a failed send; anything unknown is a generic failure (the server text is never shown). */
export function sendErrorKey(code) {
  return KNOWN.includes(code) ? `tab.messaggi.err.${code.replace('sms.', '')}` : 'tab.messaggi.err.generic';
}

/** Can the box be shown? `cap` is GET /v1/messaging/send-status; any failure means no. */
export function canReply(key, cap) { return replyable(key) && !!(cap && cap.available); }
