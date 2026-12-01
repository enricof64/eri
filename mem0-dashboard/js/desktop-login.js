// SPDX-License-Identifier: AGPL-3.0-only
/**
 * desktop-login.html (SPEC §208): the system browser's half of «Sign in» in
 * ERI Desktop. The page is behind the normal web login (a passkey works here),
 * so by the time it runs the person IS signed in. It does NOTHING until the
 * button is pressed: opening this address must never mint a session handoff by
 * itself, or any page could send a victim here with the attacker's own
 * challenge and port.
 */
import { t, applyStatic } from './i18n.js';
import { parseParams, requestTicket, callbackUrl } from './desktop-login-model.js';

const $ = id => document.getElementById(id);
const params = parseParams(location.search);

function show(id, on) { $(id).hidden = !on; }

function fail(kind) {
  $('dl-error').textContent = kind === 'session' ? t('desktoplogin.err_session')
    : kind === 'network' ? t('desktoplogin.err_network') : t('desktoplogin.err_server');
  show('dl-error', true);
  $('dl-go').disabled = false;
  $('dl-go').textContent = t('desktoplogin.retry');
}

async function go() {
  $('dl-go').disabled = true;
  show('dl-error', false);
  try {
    const ticket = await requestTicket(fetch.bind(globalThis), params.challenge);
    show('dl-ask', false);
    show('dl-done', true);
    location.replace(callbackUrl(params, ticket));
  } catch (e) {
    fail(e && e.kind);
  }
}

applyStatic();
if (!params) {
  show('dl-bad', true);
} else {
  show('dl-ask', true);
  $('dl-go').addEventListener('click', go);
}
