// SPDX-License-Identifier: AGPL-3.0-only
// Second Brain — service worker KILL-SWITCH.
//
// This dashboard is online-only and gated behind oauth2-proxy (Pocket ID OIDC).
// A shell-caching PWA service worker is fundamentally incompatible with that:
// it served stale tab code and, worse, served the cached app shell for
// navigations so an expired auth session never redirected to login — the app
// just spun forever with no data. It also could not be updated, because /sw.js
// itself sat behind the login 302.
//
// So this SW does nothing but remove itself: drop all caches, unregister, and
// reload open tabs. After this runs once, the dashboard behaves like a normal
// auth-gated SPA. (If a real offline PWA is wanted later, design the SW to
// never cache auth-gated navigations.)
self.addEventListener('install', () => self.skipWaiting());

self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.map(k => caches.delete(k)));
    await self.registration.unregister();
    const clients = await self.clients.matchAll({ type: 'window' });
    for (const c of clients) c.navigate(c.url);
  })());
});
// No fetch handler: every request goes straight to the network, so oauth2-proxy
// redirects and fresh UI code are always honored. That includes the Chat tab
// (/assist/ REST and WebSocket): nothing of a conversation is ever cached here.
// (Revision 2026-10-07: any byte change makes browsers re-check this worker.)
