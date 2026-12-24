// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client): «Add an Outlook.com / Microsoft 365 account» with the device code. Pure model + markup; the settings
 * controller owns the timers. The person types a short code at a Microsoft page (on any device), ERI polls; no token, device code
 * or secret ever reaches the browser (the server keeps them, see docs/operate/microsoft-mail.md).
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';

export const blankMs = () => ({ loaded: false, available: false, key_ready: true, phase: 'idle', flow: '', user_code: '', verification_uri: '', interval: 5, error: '', linked: '' });

/** Is the page offered at all: the server answered, the install has the feature and an Entra app, and a key to seal tokens. */
export const msOffered = ms => !!(ms && ms.loaded && ms.available && ms.key_ready);

export function applyStatus(ms, d) {
  ms.loaded = true;
  ms.available = !!(d && d.device_available);
  ms.key_ready = !(d && d.key_ready === false);
  return ms;
}

/** Only a https page on Microsoft's own sign-in hosts is ever linked to: a server answer is data, not a place to send the person. */
export function safeUri(u) {
  try {
    const x = new URL(String(u));
    return x.protocol === 'https:' && /(^|\.)(microsoft\.com|microsoftonline\.com|live\.com)$/i.test(x.hostname) ? x.href : '';
  } catch { return ''; }
}

export function applyStart(ms, d) {
  ms.phase = 'waiting'; ms.error = '';
  ms.flow = String((d && d.flow) || ''); ms.user_code = String((d && d.user_code) || '');
  ms.verification_uri = safeUri(d && d.verification_uri);       // '' = no link shown, the person is told the page's name
  ms.interval = Math.max(2, Math.min(60, Number(d && d.interval) || 5));
  return ms;
}

/** One poll answer: `pending` keeps waiting (the server may ask to slow down), `linked` ends with the account. */
export function applyPoll(ms, d) {
  if (d && d.status === 'linked') { ms.phase = 'linked'; ms.linked = String((d.account && d.account.email) || ''); return ms; }
  ms.interval = Math.max(2, Math.min(60, Number(d && d.interval) || ms.interval));
  return ms;
}

export function applyFailure(ms, code) {
  ms.phase = 'error'; ms.error = String(code || ''); ms.flow = ''; ms.user_code = '';
  return ms;
}

/** The sentence for a server error code: the server's own words (`error.<code>`, admin consent and conditional access included). */
export function errorText(h, code) {
  if (code) { try { const s = h.t(`error.${code}`); if (s && s !== `error.${code}`) return s; } catch { /* no sentence for it */ } }
  return h.t('mail.app.ms.err_generic');
}

export function microsoftBlockHtml(h, ms) {
  if (!msOffered(ms)) return '';
  const headHtml = `<h3>${escHtml(h.t('mail.app.ms.title'))}</h3>`;
  let bodyHtml;
  if (ms.phase === 'waiting') {
    const uri = ms.verification_uri;
    const openHtml = uri ? `<a class="ma-btn" href="${escHtml(uri)}" target="_blank" rel="noopener noreferrer">${icon('open_in_new')}<span>${escHtml(h.t('mail.app.ms.open'))}</span></a> ` : `<span class="ma-muted">${escHtml(h.t('mail.app.ms.open_by_name'))}</span> `;
    bodyHtml = `<p>${escHtml(h.t('mail.app.ms.step'))}</p>` +
      `<p class="ma-ms-code" aria-live="polite"><code data-ms-code>${escHtml(ms.user_code)}</code></p>` +
      `<p>${openHtml}` +
      `<button type="button" class="ma-btn" data-ms="cancel">${escHtml(h.t('mail.app.ms.cancel'))}</button></p>` +
      `<p class="ma-muted" role="status">${escHtml(h.t('mail.app.ms.waiting'))}</p>`;
  } else if (ms.phase === 'linked') {
    bodyHtml = `<p role="status">${escHtml(h.t('mail.app.ms.linked', { email: ms.linked || '' }))}</p>`;
  } else {
    const errHtml = ms.phase === 'error' ? `<p class="ma-banner" role="alert">${icon('warning')}<span>${escHtml(errorText(h, ms.error))}</span></p>` : '';
    bodyHtml = errHtml + `<p class="ma-muted">${escHtml(h.t('mail.app.ms.intro'))}</p>` +
      `<button type="button" class="ma-btn" data-ms="start">${icon('person_add')}<span>${escHtml(h.t('mail.app.ms.start'))}</span></button>` +
      `<p class="ma-muted">${escHtml(h.t('mail.app.ms.work_note'))}</p>`;
  }
  return `<section class="ma-card ma-ms" data-ms-block>${headHtml}${bodyHtml}</section>`;
}
