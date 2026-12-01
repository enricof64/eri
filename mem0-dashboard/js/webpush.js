// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Web notifications on this device (SPEC §434): service worker + Push API.
 *
 * The permission prompt appears ONLY from a click on «Turn on notifications»
 * (enable()), never on load. Everything the page does on load is silent: it asks
 * the server whether the feature is on, and — only if the person already turned
 * it on here — keeps the subscription and its translated titles up to date.
 */
import { assist } from './chat/client.js';
import { t } from './i18n.js';
import { escHtml, toast } from './ui.js';
import { webPushState, buildLabels, errorKey, urlBase64ToBytes, bytesToUrlBase64, isIos, deviceLabel } from './webpush-model.js';

const SW_URL = '/push-sw.js';
const SW_SCOPE = '/chat.html';
const DEVICE_KEY = 'sb-webpush-device';
const OPTS = { space: false };

function deviceId() {
  try {
    let id = localStorage.getItem(DEVICE_KEY);
    if (!id) {
      id = 'w' + Array.from(crypto.getRandomValues(new Uint8Array(12)), b => b.toString(16).padStart(2, '0')).join('');
      localStorage.setItem(DEVICE_KEY, id);
    }
    return id;
  } catch { return 'w-session'; }
}

export const supported = () => typeof navigator !== 'undefined' && 'serviceWorker' in navigator
  && typeof window !== 'undefined' && 'PushManager' in window && 'Notification' in window;

async function registration() {
  try {
    const existing = await navigator.serviceWorker.getRegistration(SW_SCOPE);
    if (existing) return existing;
    return await navigator.serviceWorker.register(SW_URL, { scope: SW_SCOPE });
  } catch (e) {
    const err = new Error(e.message); err.code = 'sw_register'; throw err;
  }
}

async function currentSubscription() {
  if (!supported()) return null;
  const reg = await navigator.serviceWorker.getRegistration(SW_SCOPE);
  return reg ? reg.pushManager.getSubscription() : null;
}

/** Everything the card needs, without asking for anything. */
export async function facts() {
  let cfg = null;
  try { cfg = await assist('/v1/app/webpush/config', OPTS); } catch { /* server unreachable */ }
  const api = supported();
  let subscribed = false;
  if (api && cfg && cfg.enabled) {
    try {
      const sub = await currentSubscription();
      if (sub) {
        const list = await assist('/v1/app/webpush/subscriptions', OPTS);
        subscribed = (list.subscriptions || []).some(s => s.device_id === deviceId());
      }
    } catch { /* shown as «off»: the person can turn it on again */ }
  }
  return {
    secure: !!globalThis.isSecureContext, api, ios: isIos(navigator),
    standalone: matchMedia('(display-mode: standalone)').matches || navigator.standalone === true,
    serverOn: cfg ? !!cfg.enabled : null, serverReason: cfg?.reason || '', publicKey: cfg?.public_key || '',
    permission: api ? Notification.permission : 'default', subscribed,
  };
}

function body(sub) {
  const j = sub.toJSON();
  return { endpoint: j.endpoint, keys: j.keys, expiration_time: j.expirationTime || null,
    device_id: deviceId(), label: deviceLabel(navigator), labels: buildLabels(t) };
}

/** Called from a click. Asks permission, subscribes, tells the server. */
export async function enable(publicKey) {
  const reg = await registration();
  await navigator.serviceWorker.ready;
  const perm = Notification.permission === 'granted' ? 'granted' : await Notification.requestPermission();
  if (perm !== 'granted') { const e = new Error('permission'); e.code = perm === 'denied' ? 'NotAllowedError' : 'dismissed'; throw e; }
  let sub = await reg.pushManager.getSubscription();
  if (sub && sub.options?.applicationServerKey && bytesToUrlBase64(sub.options.applicationServerKey) !== publicKey) {
    await sub.unsubscribe();       // the server's keys changed: a subscription made with the old ones can never be delivered
    sub = null;
  }
  sub = sub || await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: urlBase64ToBytes(publicKey) });
  try {
    await assist('/v1/app/webpush/subscriptions', { ...OPTS, method: 'PUT', body: body(sub) });
  } catch (e) {
    await sub.unsubscribe().catch(() => {});   // never leave a subscription the server does not know
    throw e;
  }
}

export async function disable() {
  const sub = await currentSubscription();
  const endpoint = sub?.endpoint;
  await assist('/v1/app/webpush/subscriptions', { ...OPTS, method: 'DELETE', body: endpoint ? { endpoint } : { device_id: deviceId() } });
  if (sub) await sub.unsubscribe().catch(() => {});
}

export async function sendTest() {
  return assist('/v1/app/webpush/test', { ...OPTS, method: 'POST', body: { device_id: deviceId() } });
}

/** Silent upkeep on load: only for a device that already turned it on. */
export async function syncQuietly() {
  try {
    if (!supported() || Notification.permission !== 'granted') return;
    const f = await facts();
    if (!f.serverOn || !f.subscribed) return;
    const sub = await currentSubscription();
    if (sub) await assist('/v1/app/webpush/subscriptions', { ...OPTS, method: 'PUT', body: body(sub) });
  } catch { /* upkeep only */ }
}

/** Paint the card into `el` and wire its button. */
export async function renderCard(el) {
  el.innerHTML = `<p class="settings-note">${escHtml(t('webpush.checking'))}</p>`;
  const f = await facts();
  const s = webPushState(f);
  const label = { on: 'webpush.status.on', blocked: 'webpush.status.blocked' }[s.state] || 'webpush.status.off';
  let h = `<div class="settings-title">${escHtml(t('webpush.title'))}</div>`
    + `<p class="settings-row"><strong data-webpush-status="${escHtml(s.state)}">${escHtml(t(label))}</strong></p>`
    + `<p class="settings-note" role="status">${escHtml(t(s.noteKey))}</p>`;
  if (s.state === 'off') h += `<p class="settings-note">${escHtml(t('webpush.privacy'))}</p>`;
  const btns = { enable: 'webpush.action.enable', disable: 'webpush.action.disable', recheck: 'webpush.action.recheck' };
  if (s.action) h += `<div class="settings-row"><button class="sb-btn primary" type="button" data-webpush="${escHtml(s.action)}">${escHtml(t(btns[s.action]))}</button>`
    + (s.extra ? ` <button class="sb-btn" type="button" data-webpush="test">${escHtml(t('webpush.action.test'))}</button>` : '') + '</div>';
  h += `<div class="settings-note settings-err" data-webpush-error role="alert" hidden></div>`;
  el.innerHTML = h;
  const err = el.querySelector('[data-webpush-error]');
  el.querySelectorAll('[data-webpush]').forEach(btn => btn.addEventListener('click', async () => {
    const act = btn.dataset.webpush;
    btn.disabled = true; err.hidden = true;
    try {
      if (act === 'enable') await enable(f.publicKey);
      else if (act === 'disable') await disable();
      else if (act === 'test') { await sendTest(); toast(t('webpush.test_sent')); btn.disabled = false; return; }
      await renderCard(el);
    } catch (e) {
      err.textContent = t(errorKey(e), { message: e.message || '' });
      err.hidden = false; btn.disabled = false;
    }
  }));
}
