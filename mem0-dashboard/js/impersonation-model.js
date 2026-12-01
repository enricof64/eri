// SPDX-License-Identifier: AGPL-3.0-only
// «Configure as <person>» (SPEC 321): what the banner and the error handling
// decide, with no DOM and no fetch so node tests pin them.

/** The hard limits, in the order the admin reads them before starting. */
export const HARD_LIMIT_KEYS = ['mail', 'oauth', 'secrets', 'send', 'delete', 'readonly'];

/** The banner state from GET /v1/impersonation/status. */
export function bannerModel(status) {
  if (!status || status.active !== true || !status.target) return { visible: false };
  return { visible: true, name: status.display_name || status.target, target: status.target };
}

/** X-Error-Code → how the UI reacts: reload as the admin, or tell why it was refused. */
export function errorKind(code) {
  const c = String(code || '');
  if (!c.startsWith('impersonation.')) return '';
  if (c === 'impersonation.expired') return 'expired';
  return 'refused';
}

/** The i18n key of a refusal code (`impersonation.hard_limit.mail` → …hard_limit_mail). */
export const refusalKey = code => `impersonation.err.${String(code).slice('impersonation.'.length).replace(/\./g, '_')}`;

/** Where the exit lands: the Users page (Settings → Gestisci utenti). */
export const EXIT_TARGET = { tab: 'sistema', section: 'gestisci' };

/** Pages where the dock/composer must not be offered while a session is active. */
export const CHAT_TABS = ['chat', 'eri', 'note'];
