// SPDX-License-Identifier: MPL-2.0
/**
 * Messaggi tab entry. With a homeserver configured (window.SB_CONFIG.matrixHomeserver, from the MATRIX_HOMESERVER_ORIGIN
 * env) the tab is the Matrix view (all channels, like the phone app); without one, or when the person chooses it,
 * it is the SMS-copy view of phase 1 (messaggi-sms.js). Nothing is loaded from the homeserver unless it is configured.
 */
import * as sms from './messaggi-sms.js';
import { homeserverFromConfig } from './messaggi-model.js';
<<<<<<< HEAD
import * as video from './messaggi-video.js';
=======
import { t } from '../i18n.js';
import { messagesAppHref } from '../messages-app/model.js';
>>>>>>> origin/main

let mode = '';
let mx = null;
let host = null;
let extra = {};   // options of the caller (the Messages page: onRoom, initialRoom); the dashboard tab passes none
let inner = null; // where the tab views draw, so the «open in its own window» link above them survives their innerHTML

const flag = (set) => { try { if (set === undefined) return globalThis.sessionStorage.getItem('eri.mx.use_sms') === '1'; if (set) globalThis.sessionStorage.setItem('eri.mx.use_sms', '1'); else globalThis.sessionStorage.removeItem('eri.mx.use_sms'); } catch { /* storage blocked: per-load choice */ } return false; };

function useSms() { flag(true); if (mx) mx.stop(); return start(host); }
function useMatrix() { flag(false); return start(host); }

/** The room a deep link names, once the Matrix list is loaded (false = not yet / not a Matrix view). */
export function showRoom(id) { return mode === 'mx' && mx && typeof mx.showRoom === 'function' ? mx.showRoom(id) : false; }

export async function init(el, o = {}) {
  extra = o;
  // On the dashboard the tab links to the dedicated app (MESSAGES_WEB_URL, else the same-origin page); the app itself has no link to itself.
  const link = o.dedicated ? '' : (messagesAppHref(globalThis.SB_CONFIG) || 'messages.html');   // same origin when no address is configured, like the Finance tab's link
  if (link) {
    el.innerHTML = '<p class="msg-own-link"><a target="_blank" rel="noopener"></a></p><div class="msg-own-host"></div>';
    const a = el.querySelector('.msg-own-link a'); a.href = link; a.textContent = t('messagesapp.open_own');
    inner = el.querySelector('.msg-own-host');
  } else inner = el;
  return start(inner);
}

async function start(el) {
  host = el;
  video.mount(el);                      // the "Video call" strip (links for a guest); a no-op when it is already there
  const hs = homeserverFromConfig(globalThis.SB_CONFIG);
  if (hs && !flag()) {
    mode = 'mx';
    mx = mx || await import('./messaggi-matrix.js');
    return mx.init(el, { ...extra, homeserver: hs, useSms });
  }
  mode = 'sms';
  if (mx) mx.stop();
  return sms.init(el, { note: !hs, back: hs ? useMatrix : null });
}

export function refresh() { if (mode === 'sms') sms.refresh(); else if (mx) mx.refresh(); }
