// SPDX-License-Identifier: MPL-2.0
/**
 * Settings -> Services -> Mail, administrator block: the assistant's mailboxes and the switches next to them.
 *
 * The mailboxes are picked ONLY among the ones the host's own mail configuration lists (GET /v1/admin/mail/host-accounts),
 * never typed: the server checks the names against brain-assist again and refuses when it cannot. Saving the list goes
 * through the typed confirmation (it decides which mailbox may answer unattended). Data: /v1/admin/instance.
 */
import { api } from '../api.js';
import { escHtml } from '../ui.js';
import { t } from '../i18n.js';
import { renderInstanceFields } from './instance-fields.js';

export async function renderMailAdmin(host) {
  if (!host) return;
  let accounts = null;
  try { accounts = (await api('/v1/admin/mail/host-accounts')).accounts || []; } catch { accounts = null; }   // 503: shown as unavailable
  host.dataset.hostAccounts = accounts ? String(accounts.length) : 'unavailable';
  await renderInstanceFields(host, {
    page: 'mail', hostAccounts: accounts,
    before: '<div class="settings-note">' + escHtml(t('tab.sistema.mailadmin.intro')) + '</div>',
  });
}
