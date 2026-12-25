// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), the «not turned on» state of the cash-flow pages. Two different reasons look alike from the page:
 * the server does not have the layer at all (nothing the person can do here), or the layer exists and the person's own switch is off
 * (one tap in Settings). Only the second one gets a button to the switch: never a dead end.
 */
import { messageHtml } from './states.js';

/** `'switch'` when the server offers the layer and this person has not turned it on; `'server'` for anything else (also a failed read). */
export async function offReason({ client, signal }) {
  try {
    const s = await client.get('native/plan/setting', {}, { signal });
    if (s && s.available === true && s.features && s.features.cashflow === true && !(s.enabled === true && s.cashflow_enabled === true)) return 'switch';
  } catch (e) { if (e && e.name === 'AbortError') throw e; }
  return 'server';
}

/** The framed message of an off page. `data.why` comes from `offReason`. */
export function layerOffHtml(h, data) {
  if (data && data.why === 'switch') {
    return messageHtml(h, { kind: 'empty', title: h.t('finance.cash.off.switch.title'), body: h.t('finance.cash.off.switch.body'), action: { href: h.href('settings'), label: h.t('finance.cash.off.switch.button') } });
  }
  return messageHtml(h, { kind: 'empty', title: h.t('finance.cash.off.title'), body: h.t('finance.cash.off.body'), action: { href: h.href('legacy'), label: h.t('finance.app.open_legacy') } });
}
