// SPDX-License-Identifier: MPL-2.0
// Entry point of mail.html: one module so the controller stays importable by tests and by the Brain's Posta section.
import { t, lang } from '../i18n.js';
import { createSource, demoAllowed } from './source.js';
import { mount } from './app.js';

const demo = demoAllowed();
mount(document.getElementById('ma-root'), { source: createSource({ demo }), t, lang, demo,
  legacy: async el => {
    const [{ mount: mountOld }, { createClient }] = await Promise.all([import('../mail/page.js'), import('../mail/client.js')]);
    return mountOld(el, { client: createClient(), t, lang, gotoSettings: () => window.location.assign('./') });
  } });
