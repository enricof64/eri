// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Web notifications (SPEC §434): the pure part. What the person is told and what
 * the one button does, from what the browser and the server say. No DOM, no
 * fetch: js/webpush.js collects the facts, this decides.
 */

/** Titles the page translates and hands to the server with the subscription;
 *  the server puts one of them in a push (never any message text). */
export const LABEL_KINDS = ['task', 'approval', 'needs_you', 'proposal', 'reminder', 'briefing', 'alert', 'message', 'test', 'generic', 'body'];

/**
 * @param {object} f facts
 * @param {boolean} f.secure        window.isSecureContext
 * @param {boolean} f.api           serviceWorker + PushManager + Notification all exist
 * @param {boolean} f.ios           iPhone / iPad (also iPadOS posing as a Mac)
 * @param {boolean} f.standalone    running as an installed web app
 * @param {boolean|null} f.serverOn /config enabled (null = could not ask)
 * @param {string}  f.serverReason  /config reason when off
 * @param {string}  f.permission    Notification.permission
 * @param {boolean} f.subscribed    this browser has a subscription the server knows
 * @param {string}  [f.error]       code of the last failed action
 * @returns {{state: string, action: string|null, noteKey: string, extra: boolean}}
 *   state: on | off | blocked | server_off | server_unreachable | unsupported | insecure | ios_install
 *   action: enable | disable | recheck | null — the single thing the button does
 */
export function webPushState(f) {
  if (f.serverOn === null) return { state: 'server_unreachable', action: 'recheck', noteKey: 'webpush.state.server_unreachable', extra: false };
  if (!f.serverOn) return { state: 'server_off', action: null, noteKey: 'webpush.state.server_off', extra: false };
  if (!f.secure) return { state: 'insecure', action: null, noteKey: 'webpush.state.insecure', extra: false };
  if (f.ios && !f.standalone) return { state: 'ios_install', action: null, noteKey: 'webpush.state.ios_install', extra: false };
  if (!f.api) return { state: 'unsupported', action: null, noteKey: f.ios ? 'webpush.state.unsupported_ios' : 'webpush.state.unsupported', extra: false };
  if (f.permission === 'denied') return { state: 'blocked', action: 'recheck', noteKey: 'webpush.state.blocked', extra: false };
  if (f.subscribed && f.permission === 'granted') return { state: 'on', action: 'disable', noteKey: 'webpush.state.on', extra: true };
  return { state: 'off', action: 'enable', noteKey: 'webpush.state.off', extra: false };
}

/** The translated titles to store with a subscription. */
export function buildLabels(t) {
  const out = {};
  for (const k of LABEL_KINDS) {
    const v = t(`webpush.push.${k}`);
    if (v && v !== `webpush.push.${k}`) out[k] = v;
  }
  return out;
}

/** The i18n key for an error of enable/disable/test, from what went wrong. */
export function errorKey(e) {
  const code = e && (e.code || e.name || '');
  if (code === 'webpush.endpoint_not_allowed') return 'webpush.err.service_not_allowed';
  if (code === 'webpush.disabled') return 'webpush.state.server_off';
  if (code === 'webpush.no_subscription') return 'webpush.err.no_subscription';
  if (code === 'NotAllowedError') return 'webpush.err.permission';
  if (code === 'dismissed') return 'webpush.err.dismissed';
  if (code === 'AbortError' || code === 'NetworkError') return 'webpush.err.push_service';
  if (code === 'InvalidStateError') return 'webpush.err.sw_state';
  if (code === 'sw_register') return 'webpush.err.sw_register';
  if (e && typeof e.status === 'number') return e.status >= 500 || e.status === 0 ? 'webpush.err.server' : 'webpush.err.rejected';
  return 'webpush.err.unknown';
}

/** base64url → Uint8Array (the VAPID public key for `applicationServerKey`). */
export function urlBase64ToBytes(s) {
  const pad = '='.repeat((4 - (s.length % 4)) % 4);
  const raw = atob((s + pad).replace(/-/g, '+').replace(/_/g, '/'));
  return Uint8Array.from(raw, c => c.charCodeAt(0));
}

export function bytesToUrlBase64(buf) {
  let s = '';
  for (const b of new Uint8Array(buf)) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

/** iPhone, iPad and the iPad that says «Macintosh» (touch points tell them apart). */
export function isIos(nav) {
  const ua = nav.userAgent || '';
  return /iPad|iPhone|iPod/.test(ua) || (nav.platform === 'MacIntel' && (nav.maxTouchPoints || 0) > 1);
}

/** A short, harmless name for the device list: browser and system, no version, no identifiers. */
export function deviceLabel(nav) {
  const ua = nav.userAgent || '';
  const browser = /Edg\//.test(ua) ? 'Edge' : /Firefox\//.test(ua) ? 'Firefox' : /Chrome\//.test(ua) ? 'Chrome' : /Safari\//.test(ua) ? 'Safari' : 'Browser';
  const os = isIos(nav) ? 'iOS' : /Android/.test(ua) ? 'Android' : /Mac/.test(ua) ? 'Mac' : /Windows/.test(ua) ? 'Windows' : /Linux/.test(ua) ? 'Linux' : '';
  return os ? `${browser} · ${os}` : browser;
}

/** A link from a notification is opened only if it is a path of this chat page. */
export function safeChatLink(u, origin) {
  try {
    const url = new URL(u, origin);
    if (url.origin !== origin || url.pathname !== '/chat.html') return '/chat.html';
    return url.pathname + url.search;
  } catch { return '/chat.html'; }
}
