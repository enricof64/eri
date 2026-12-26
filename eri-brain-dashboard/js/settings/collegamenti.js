// SPDX-License-Identifier: MPL-2.0
/** Impostazioni → I miei collegamenti: the person's own connections (self-service, visible to everyone). */
import { escHtml, spinner } from '../ui.js';
import { t } from '../i18n.js';
import { renderCodeForges } from '../tabs/code-forges.js';
import { renderMapBasemap } from '../tabs/map-basemap.js';
import { renderGithubApp } from '../tabs/github-app.js';
import { renderGithubConnect } from '../tabs/github-connect.js';
import { renderGoogleConnect } from '../tabs/google-connect.js';
import { renderCalendarSync } from '../tabs/calendar-sync.js';
import { renderMailConnect } from '../tabs/mail-connect.js';
import { renderMailSendPolicy } from './mail-send-policy.js';
import { getIntegrations, getMe, sect } from './core.js';
import { integrationRowsHtml } from './servizi.js';
import { renderAudit, renderConnectorForms } from './connector-forms.js';

async function renderIntegrationExtras(container, target) {
  if (!container) return;
  const intData = await getIntegrations(target);
  if (!intData) return;

  const items = Array.isArray(intData.items) ? intData.items : [];
  const github = items.filter(it => it.id === 'github_app' || it.id === 'github_connect' || it.id.startsWith('forge:'));
  const tools = items.filter(it => it.kind === 'tool_server');
  const addons = items.filter(it => it.kind === 'addon');

  if (!github.length && !tools.length && !addons.length) return;

  const renderGroup = (title, items) => {
    if (!items.length) return '';
    return sect(title, integrationRowsHtml(items));
  };

  let html = '';
  html += renderGroup(t('tab.sistema.int.github_title'), github);
  html += renderGroup(t('tab.sistema.int.tools_title'), tools);
  html += renderGroup(t('tab.sistema.int.addons_title'), addons);

  container.innerHTML = html;
}

// ── 2b. My connections (self-service, visible to everyone) ───────────────────
export async function renderCollegamenti(body) {
  const who = await getMe();
  // Whoever administers can act on behalf of anyone, so the section follows the
  // user picker at the top: on a home installation, with no authentication in
  // front, the actor would always be the primary user and the page would always
  // show the same connections. Whoever does not administer stays bound to themself.
  const target = who.user_id;   // never another person: «Configura come» is the only way (Gestisci utenti)
  const label = target === who.user_id ? (who.display_name || who.user_id) : target;
  body.innerHTML = `
    ${sect(t('tab.sistema.links.title', { user: label }), `
      <p class="settings-note">${escHtml(t('tab.sistema.links.note'))}</p>
      <div id="my-connectors">${spinner()}</div>`)}
    ${who.is_admin ? '' : `<div class="settings-note">${escHtml(t('tab.sistema.links.shared_note'))}</div>`}
    <div id="code-forges"></div>
    <div id="map-basemap"></div>
    <div id="github-app"></div>
    <div id="int-extra"></div>
    ${target === who.user_id ? sect(t('tab.gestisci.my_audit_title'), '<div id="my-audit"></div>') : ''}`;
  // «Connetti GitHub» (SPEC §89): everyone's, first — Chat, Lavoro and ERI Code use it
  if (target === who.user_id) {
    body.insertAdjacentHTML('afterbegin', '<div id="github-connect"></div><div id="google-connect" data-int="google"></div>');
    await renderGithubConnect(body.querySelector('#github-connect'));
    // «Connect Google» (SPEC §310): her OWN Google accounts, not the admin's view of anybody's
    await renderGoogleConnect(body.querySelector('#google-connect'), who);
    // «Calendar sync» (two-way links with an external calendar): hidden while the feature is off on the server (the default)
    body.querySelector('#google-connect').insertAdjacentHTML('afterend', '<div id="calendar-sync"></div>');
    await renderCalendarSync(body.querySelector('#calendar-sync'), who);
    // «Mail» (SPEC §311): her OWN mailboxes, guided; replaces the raw e-mail form below for her
    body.querySelector('#calendar-sync').insertAdjacentHTML('afterend', '<div id="mail-connect" data-int="email"></div>');
    await renderMailConnect(body.querySelector('#mail-connect'), who);
    body.querySelector('#mail-connect').insertAdjacentHTML('afterend', '<div id="mail-send-policy"></div>');
    await renderMailSendPolicy(body.querySelector('#mail-send-policy'));
  }
  await renderConnectorForms(target, body.querySelector('#my-connectors'));
  if (target === who.user_id) await renderAudit(body.querySelector('#my-audit'), who.user_id);
  // ERI Code: GitHub / Forgejo tokens (only their own). The API models have
  // their own section, «I miei modelli» (SPEC §73).
  if (target === who.user_id) await renderCodeForges(body.querySelector('#code-forges'));
  // «Mappa: sfondo» (SPEC §825): the basemap of the Map tab; the provider form only for administrators
  if (target === who.user_id) await renderMapBasemap(body.querySelector('#map-basemap'));
  // «Collega GitHub»: the install's GitHub App for ERI Code (SPEC §88), administrators
  if (target === who.user_id && who.is_admin) await renderGithubApp(body.querySelector('#github-app'));
  await renderIntegrationExtras(body.querySelector('#int-extra'), target);
}
