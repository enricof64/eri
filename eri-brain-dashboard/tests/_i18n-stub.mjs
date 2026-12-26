// SPDX-License-Identifier: MPL-2.0
// Import FIRST in a test whose subject (transitively) loads js/i18n.js: it has a top-level await on the
// catalog fetch and reads the document / navigator / localStorage, which node does not have.
const stub = (k, v) => { if (!(k in globalThis)) Object.defineProperty(globalThis, k, { value: v, configurable: true, writable: true }); };
stub('document', { documentElement: {}, querySelectorAll: () => [] });
stub('navigator', { language: 'en', languages: ['en'] });
stub('localStorage', { getItem: () => null, setItem() {} });
stub('fetch', async () => ({ ok: true, json: async () => ({}) }));
