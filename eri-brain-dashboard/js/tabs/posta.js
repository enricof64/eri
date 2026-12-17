// SPDX-License-Identifier: MPL-2.0
/**
 * Posta: the native mail client (SPEC §941). A thin tab: the code lives in js/mail/. Off unless the server has
 * `MAIL_CLIENT_ENABLED` on: the menu does not list the section then (js/app.js probes `probe()`). The composer is the card of the
 * chat (js/chat/mail-card-ui.js), mounted here with the chat's own client.
 */
import { t, lang } from '../i18n.js';
import { showTab } from '../app.js';
import { createClient } from '../mail/client.js';

let page = null;
const client = createClient();

/** One GET, shared by the section and the menu probe: 404 `mail.disabled` while the switch is off. */
export async function probe() {
  const d = await client.mailboxes();
  // no mailbox and no agent mailbox, no section (SPEC §941.6, §941.5F): a 404 keeps it out of the menu like the switch being off
  if (!d || !Array.isArray(d.mailboxes) || !d.mailboxes.length) {
    await client.agents();                       // 404 mail.no_agents when this person has none to see: it throws, the section stays out
    return d;
  }
  return d;
}

export async function init(el) {
  if (page) { page.destroy(); page = null; }
  const { mount } = await import('../mail/page.js');
  const [{ mountMailCards }, { assist }, { toast }] = await Promise.all([import('../chat/mail-card-ui.js'), import('../chat/client.js'), import('../ui.js')]);
  const cards = { mount: mountMailCards, deps: { assist, t, toast, readOnly: () => false } };
  page = mount(el, { client, t, lang, gotoSettings: () => showTab('sistema'), cards });
}
export function refresh() { if (page) page.refresh(); }
