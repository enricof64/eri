// SPDX-License-Identifier: MPL-2.0
// Entry point of mail.html: one module so the controller stays importable by tests and by the Brain's Posta section.
import { t, lang } from '../i18n.js';
import { createSource, demoAllowed } from './source.js';
import { mount } from './app.js';

const demo = demoAllowed();
// the card UI is the one the chat and the classic Posta use; loaded on the first message the person writes, never before
const cards = async () => {
  const [{ mountMailCards }, { assist }, { toast }] = await Promise.all([import('../chat/mail-card-ui.js'), import('../chat/client.js'), import('../ui.js')]);
  return { mount: mountMailCards, deps: { assist, t, toast, readOnly: () => false } };
};
mount(document.getElementById('ma-root'), { source: createSource({ demo }), t, lang, demo, cards: demo ? null : cards,
  legacy: async el => {
    const [{ mount: mountOld }, { createClient }] = await Promise.all([import('../mail/page.js'), import('../mail/client.js')]);
    return mountOld(el, { client: createClient(), t, lang, gotoSettings: () => window.location.assign('./') });
  } });
