// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), navigation. The page (mail.html) navigates with the URL hash; inside the Brain's Posta section
 * the hash belongs to the Brain, so the same client navigates with an in-memory route (`memoryNav`) and the URL never
 * changes. Both give `{ get(), set(hash), listen(fn) → off, memory }`. Pure: no browser global is read at import time.
 */
export function hashNav(win) {
  return {
    memory: false,
    get: () => win.location.hash,
    set: h => { win.location.hash = h; },
    listen: fn => { win.addEventListener('hashchange', fn); return () => win.removeEventListener('hashchange', fn); },
  };
}

export function memoryNav(initial = '#/inbox') {
  let cur = String(initial);
  const subs = new Set();
  return {
    memory: true,
    get: () => cur,
    set: h => { const next = String(h); if (next === cur) return; cur = next; queueMicrotask(() => subs.forEach(f => f())); },
    listen: fn => { subs.add(fn); return () => subs.delete(fn); },
  };
}
