// SPDX-License-Identifier: MPL-2.0
/**
 * Messaggi tab entry. With a homeserver configured (window.SB_CONFIG.matrixHomeserver, from the MATRIX_HOMESERVER_ORIGIN
 * env) the tab is the Matrix view (all channels, like the phone app); without one, or when the person chooses it,
 * it is the SMS-copy view of phase 1 (messaggi-sms.js). Nothing is loaded from the homeserver unless it is configured.
 */
import * as sms from './messaggi-sms.js';
import { homeserverFromConfig } from './messaggi-model.js';
import * as video from './messaggi-video.js';

let mode = '';
let mx = null;
let host = null;

const flag = (set) => { try { if (set === undefined) return globalThis.sessionStorage.getItem('eri.mx.use_sms') === '1'; if (set) globalThis.sessionStorage.setItem('eri.mx.use_sms', '1'); else globalThis.sessionStorage.removeItem('eri.mx.use_sms'); } catch { /* storage blocked: per-load choice */ } return false; };

function useSms() { flag(true); if (mx) mx.stop(); return init(host); }
function useMatrix() { flag(false); return init(host); }

export async function init(el) {
  host = el;
  video.mount(el);                      // the "Video call" strip (links for a guest); a no-op when it is already there
  const hs = homeserverFromConfig(globalThis.SB_CONFIG);
  if (hs && !flag()) {
    mode = 'mx';
    mx = mx || await import('./messaggi-matrix.js');
    return mx.init(el, { homeserver: hs, useSms });
  }
  mode = 'sms';
  if (mx) mx.stop();
  return sms.init(el, { note: !hs, back: hs ? useMatrix : null });
}

export function refresh() { if (mode === 'sms') sms.refresh(); else if (mx) mx.refresh(); }
