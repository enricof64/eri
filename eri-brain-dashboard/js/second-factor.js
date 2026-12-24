// SPDX-License-Identifier: MPL-2.0
/**
 * second-factor.html: enrol / verify / manage the ERI-held second factor. The page sits behind the normal web login.
 * Secrets: the otpauth address and the recovery codes are shown once, kept only in the DOM, never in storage, never in a URL,
 * never logged. The QR is drawn here (vendored qrcode-generator).
 */
import { t, applyStatic } from './i18n.js';
import { api } from './api.js';

const $ = id => document.getElementById(id);
const show = (id, on) => { $(id).hidden = !on; };

function fail(e) {
  const code = e?.headers?.get?.('X-Error-Code') || e?.code || '';
  const key = { '2fa.bad_code': 'err_bad', '2fa.locked': 'err_locked', '2fa.no_key': 'err_nokey', '2fa.required': 'err_required',
    '2fa.already_enrolled': 'err_enrolled', '2fa.no_pending': 'err_pending' }[code] || 'err_generic';
  $('sf-error').textContent = t(`secondfactor.${key}`);
  show('sf-error', true);
}

async function refresh() {
  show('sf-error', false);
  let s;
  try { s = await api('/v1/auth/2fa', { space: false }); } catch (e) { fail(e); return; }
  show('sf-off', !s.enrolled && !s.pending);
  show('sf-enrol', false);
  show('sf-on', !!s.enrolled);
  $('sf-state').textContent = t(s.enrolled ? 'secondfactor.state_on' : 'secondfactor.state_off', { left: s.recovery_left })
    + (s.required ? ' ' + t('secondfactor.state_required') : '');
}

async function start() {
  show('sf-error', false);
  let d;
  try { d = await api('/v1/auth/2fa/enrol/start', { method: 'POST', body: {}, space: false }); } catch (e) { fail(e); return; }
  const { default: qrcode } = await import('../vendor/qrcode-generator/qrcode.mjs');
  const qr = qrcode(0, 'M');
  qr.addData(d.otpauth_uri, 'Byte');
  qr.make();
  $('sf-qr').innerHTML = qr.createSvgTag({ cellSize: 6, margin: 2, scalable: true });
  $('sf-key').textContent = d.secret;
  show('sf-off', false);
  show('sf-enrol', true);
}

async function confirm() {
  try {
    const d = await api('/v1/auth/2fa/enrol/confirm', { method: 'POST', body: { code: $('sf-code-new').value.trim() }, space: false });
    $('sf-code-new').value = '';
    $('sf-qr').textContent = ''; $('sf-key').textContent = '';
    $('sf-recovery').textContent = d.recovery_codes.join('\n');
    show('sf-enrol', false); show('sf-codes', true);
    await refresh();
  } catch (e) { fail(e); }
}

async function act(path, okKey) {
  try {
    const d = await api(path, { method: 'POST', body: { code: $('sf-code').value.trim() }, space: false });
    $('sf-code').value = '';
    if (d.recovery_codes) { $('sf-recovery').textContent = d.recovery_codes.join('\n'); show('sf-codes', true); }
    await refresh();
    $('sf-state').textContent += ' ' + t(okKey);
  } catch (e) { fail(e); }
}

applyStatic();
$('sf-qr').setAttribute('aria-label', t('secondfactor.qr_alt'));
$('sf-start').addEventListener('click', start);
$('sf-confirm').addEventListener('click', confirm);
$('sf-verify').addEventListener('click', () => act('/v1/auth/2fa/verify', 'secondfactor.verified'));
$('sf-regen').addEventListener('click', () => act('/v1/auth/2fa/recovery/regenerate', 'secondfactor.regenerated'));
$('sf-disable').addEventListener('click', () => act('/v1/auth/2fa/disable', 'secondfactor.disabled'));
refresh();
