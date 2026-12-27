// SPDX-License-Identifier: MPL-2.0
/**
 * Posta: the native mail client (SPEC §941). A thin tab: the new client lives in js/mail-app/ (the classic page in js/mail/). Off unless the server has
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

/** The classic page (js/mail/page.js), the same one that was the whole section before the new client: it stays reachable as «Classic Posta». */
async function loadCards() {
  const [{ mountMailCards }, { assist }, { toast }] = await Promise.all([import('../chat/mail-card-ui.js'), import('../chat/client.js'), import('../ui.js')]);
  return { mount: mountMailCards, deps: { assist, t, toast, readOnly: () => false } };
}

async function mountClassic(el) {
  const { mount } = await import('../mail/page.js');
  const cards = await loadCards();
  return mount(el, { client, t, lang, gotoSettings: () => showTab('sistema'), cards });
}

/**
 * The section is the new Mail client (js/mail-app) with `embed`: the Brain's own sidebar replaces the client's, the route is kept in
 * memory (the URL hash belongs to the Brain), the list, the reading pane, search and settings are the SAME components as on mail.html.
 * The classic page is the client's «Classic Posta» entry (and, if the new client cannot start, the fallback).
 */
export async function init(el) {
  if (page) { page.destroy(); page = null; }
  el.classList.add('ma-embed-host');
  try {
    const [{ mount }, { createSource }, { memoryNav }] = await Promise.all([import('../mail-app/app.js'), import('../mail-app/source.js'), import('../mail-app/nav.js')]);
    page = await mount(el, { source: createSource({ demo: false, client }), t, lang, embed: true, cards: loadCards, nav: memoryNav('#/inbox'), legacy: mountClassic });
  } catch {
    el.classList.remove('ma-embed-host');
    page = await mountClassic(el);
  }
}
export function refresh() { if (page) page.refresh(); }
