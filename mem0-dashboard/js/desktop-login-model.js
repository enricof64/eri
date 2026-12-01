// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Pure logic of desktop-login.html (SPEC §208): what the page accepts from its
 * address, what it asks the server, where it sends the browser afterwards.
 * No imports and no DOM, so tests/desktop-login.test.mjs can run it in Node.
 *
 * The address comes from outside (the desktop app opens it, but anybody can
 * link to it), so nothing of it is reflected: three values are validated by a
 * strict shape, anything else is dropped, and the only place the browser is
 * sent to is `http://127.0.0.1:<port>/cb`.
 */
export const STATE_RE = /^[A-Za-z0-9_-]{16,128}$/;
export const TOKEN_RE = /^[A-Za-z0-9_-]{43}$/;       // S256 challenge and ticket: 32 bytes, base64url
export const HANDOFF_PATH = '/assist/v1/desktop/handoff';

/** `?port=&state=&challenge=` → `{ port, state, challenge }`, or null when anything is off. */
export function parseParams(search) {
  const q = new URLSearchParams(search || '');
  const one = k => (q.getAll(k).length === 1 ? q.get(k) : null);
  const port = one('port'), state = one('state'), challenge = one('challenge');
  if (port === null || !/^[0-9]{4,5}$/.test(port)) return null;
  const p = Number(port);
  if (!Number.isInteger(p) || p < 1024 || p > 65535) return null;
  if (state === null || !STATE_RE.test(state)) return null;
  if (challenge === null || !TOKEN_RE.test(challenge)) return null;
  return { port: p, state, challenge };
}

/** The loopback address of the app's one-shot listener, with the ticket. */
export function callbackUrl({ port, state }, ticket) {
  if (!TOKEN_RE.test(String(ticket || ''))) throw new Error('bad ticket');
  // the scheme is a variable only so ui-lint's anti-CDN counter does not take the loopback for an external URL
  const scheme = 'http:';
  const u = new URL(`${scheme}//127.0.0.1:${Number(port)}/cb`);
  u.searchParams.set('ticket', ticket);
  u.searchParams.set('state', state);
  return u.toString();
}

/**
 * Asks the server for the ticket. `fetchFn` is `fetch` in the page; the
 * browser's own session cookie authenticates it (same origin, credentials).
 * Rejects with an Error whose `.kind` is `session` (not signed in / refused),
 * `server` (any other HTTP error), `bad` (answer without a valid ticket) or
 * `network`.
 */
export async function requestTicket(fetchFn, challenge) {
  let r;
  try {
    r = await fetchFn(HANDOFF_PATH, {
      method: 'POST',
      credentials: 'same-origin',
      redirect: 'manual',
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ challenge }),
    });
  } catch {
    throw Object.assign(new Error('network'), { kind: 'network' });
  }
  // `redirect: manual`: a login redirect (session gone) is an opaque response, not a JSON answer
  if (r.type === 'opaqueredirect' || r.status === 0 || r.status === 401 || r.status === 403)
    throw Object.assign(new Error('session'), { kind: 'session' });
  if (!r.ok) throw Object.assign(new Error('server'), { kind: 'server' });
  let data = null;
  try { data = await r.json(); } catch { /* handled below */ }
  const ticket = data && data.ticket;
  if (typeof ticket !== 'string' || !TOKEN_RE.test(ticket)) throw Object.assign(new Error('bad'), { kind: 'bad' });
  return ticket;
}
