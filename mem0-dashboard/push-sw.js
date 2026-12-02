// SPDX-License-Identifier: AGPL-3.0-only
// ERI Chat — Web Push service worker (SPEC §434).
//
// Scope /chat.html only. It does three things and nothing else: show the
// notification a push announces, open the chat when it is tapped, and renew the
// subscription when the browser rotates it. It has NO fetch handler and caches
// nothing (the dashboard sw.js kill-switch explains why a caching worker is
// wrong behind the login proxy), and the push carries no message text: a
// generic title, a kind, a link. What happened loads after the person opens ERI.
//
// Safari revokes a subscription whose pushes do not show a notification, so
// every push shows one, whatever it contains.
const FALLBACK = { t: 'ERI', b: 'Open ERI to see the details.', u: '/chat.html' };

function chatLink(u) {
  try {
    const url = new URL(u, self.location.origin);
    return url.origin === self.location.origin && url.pathname === '/chat.html' ? url.pathname + url.search : '/chat.html';
  } catch { return '/chat.html'; }
}

// The tag only groups notifications: a short word, never the payload's free text.
function pushTag(d) {
  const w = String((d && (d.n || d.k)) || 'generic').replace(/[^A-Za-z0-9_-]/g, '').slice(0, 40);
  return `eri-${w || 'generic'}`;
}

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));

self.addEventListener('push', event => {
  let d = FALLBACK;
  try { d = { ...FALLBACK, ...(event.data ? event.data.json() : {}) }; } catch { /* keep the generic one */ }
  event.waitUntil(self.registration.showNotification(String(d.t || FALLBACK.t).slice(0, 120), {
    body: String(d.b || FALLBACK.b).slice(0, 200),
    icon: '/icons/icon-192.png',
    badge: '/icons/icon-192.png',
    tag: pushTag(d),
    data: { u: chatLink(d.u) },
  }));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const url = chatLink(event.notification.data && event.notification.data.u);
  event.waitUntil((async () => {
    const wins = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const open = wins.find(w => new URL(w.url).pathname === '/chat.html');
    if (open) {
      try { await open.focus(); if (url !== '/chat.html') await open.navigate(url); return; } catch { /* fall through */ }
    }
    await self.clients.openWindow(url);
  })());
});

// No `pushsubscriptionchange` handler on purpose: a worker cannot read the page's
// device id, and js/webpush.js syncQuietly() re-sends the current subscription on
// every visit of a device that turned notifications on (the server replaces the
// old record of that device). A rotated subscription costs notifications only
// until the next visit; a dead one is removed by the server on the push
// service's 404/410.
