// SPDX-License-Identifier: AGPL-3.0-only
/** Pure helpers for «Collega l'app» (no DOM: unit-tested under node). */

/** The phone tokens of this user: the ones named `app-<user>-<device>`. */
export function appTokens(tokens, user) {
  const prefix = `app-${user}-`;
  return (tokens || []).filter(x => x && typeof x.name === 'string' && x.name.startsWith(prefix));
}

/**
 * The phone tokens with their server roles (brain-assist `GET /v1/ops-devices`).
 * `roles` null = roles unavailable (no identity on this port, older server):
 * the toggles are then not drawn. A role set in the server configuration
 * (`*_source: "env"`) is shown on and locked.
 */
export function withRoles(rows, roles) {
  const by = new Map(((roles && roles.devices) || []).map(d => [d.name, d]));
  return (rows || []).map(x => {
    if (!roles) return { ...x, roles: null };
    const d = by.get(x.name);
    return {
      ...x,
      roles: {
        request: !!(d && d.request), approve: !!(d && d.approve),
        requestLocked: !!(d && d.request_source === 'env'),
        approveLocked: !!(d && d.approve_source === 'env'),
      },
    };
  });
}

/** «Usa questo telefono per le approvazioni»: on by default for the first phone. */
export function defaultApprove(rows) {
  return !(rows || []).length;
}

/**
 * Copy `text` to the clipboard. `env` is injectable for the tests:
 * `{ clipboard, isSecureContext, fallback }` where `fallback(text)` returns
 * true if the legacy copy worked. Returns 'ok' | 'unavailable'.
 * navigator.clipboard exists only on HTTPS (or localhost): on the LAN over
 * plain HTTP the legacy copy is tried, and if that fails too the caller
 * tells the person to select the token by hand.
 */
export async function copyText(text, env) {
  const { clipboard, isSecureContext, fallback } = env || {};
  if (clipboard && clipboard.writeText && isSecureContext !== false) {
    try { await clipboard.writeText(text); return 'ok'; } catch { /* permission denied: try the fallback */ }
  }
  try { if (fallback && fallback(text)) return 'ok'; } catch { /* no execCommand */ }
  return 'unavailable';
}

/**
 * The text of a NEW-format QR (audit 2026-10-11, finding 21): a one-time code
 * (`sbpair_…`, 5 minutes, single use) instead of the token. Pure ASCII: the
 * non-ASCII characters of the name are written as \uXXXX.
 */
export function pairingPayload(server, code, name) {
  return JSON.stringify({ v: 2, server, pair: code, name })
    .replace(/[\u007f-￿]/g, c => '\\u' + c.charCodeAt(0).toString(16).padStart(4, '0'));
}

/**
 * Why a server address cannot go in a QR, or '' when it can. Same rule as the
 * app (ServerUrlPolicy.kt): https:// always; http:// only towards LAN or
 * Tailscale (private IPv4, 100.64/10, loopback, IPv6 ULA/link-local,
 * localhost, single-label names, .local/.lan/.home.arpa/.internal).
 */
export function serverProblem(url) {
  const s = String(url || '').trim().toLowerCase();
  if (/^https:\/\/[^\s/]+/.test(s)) return '';
  const m = /^http:\/\/(?:[^@/\s]*@)?(\[[^\]]+\]|[^/:\s?#]+)/.exec(s);
  if (!m) return 'bad';
  return isPrivateHost(m[1].replace(/^\[|\]$/g, '')) ? '' : 'public_http';
}

function isPrivateHost(h) {
  h = h.replace(/\.$/, '');
  if (!h) return false;
  if (h === 'localhost' || h.endsWith('.localhost')) return true;
  const v4 = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(h);
  if (v4) {
    const [a, b] = [Number(v4[1]), Number(v4[2])];
    if ([1, 2, 3, 4].some(i => Number(v4[i]) > 255)) return false;
    return a === 10 || a === 127 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168)
      || (a === 169 && b === 254) || (a === 100 && b >= 64 && b <= 127);
  }
  if (h.includes(':')) {
    if (h === '::1') return true;
    const first = parseInt(h.split(':')[0] || 'x', 16);
    return !Number.isNaN(first) && ((first & 0xfe00) === 0xfc00 || (first & 0xffc0) === 0xfe80);
  }
  if (!h.includes('.')) return /^[a-z0-9-]+$/.test(h);
  return ['.local', '.lan', '.home.arpa', '.internal'].some(x => h.endsWith(x));
}

/** The ERI CLI (`eri login`) gets its token from this same panel: its device name says so. */
export function tokenKind(name) {
  return /(^|-)eri-cli(-|$)/.test(String(name || '')) ? 'cli' : 'app';
}

/**
 * A readable device label: `app-alice-pixel9` → `pixel9`,
 * `app-alice-eri-cli-alice-pixel9` → `alice-pixel9` (the kind goes in a badge).
 */
export function deviceLabel(name, user) {
  let s = String(name || '');
  const prefix = `app-${user}-`;
  if (s.startsWith(prefix)) s = s.slice(prefix.length);
  if (tokenKind(s) === 'cli') s = s.replace(/(^|-)eri-cli(-|$)/, '$1').replace(/^-+|-+$/g, '');
  return s || String(name || '');
}

/**
 * «ultimo uso» as an i18n suffix + vars, in calendar days of the browser:
 * never → `never`, same day → `today`, the day before → `yesterday`,
 * else `days` / `months` with a `count`.
 */
export function lastUse(iso, now = new Date()) {
  const d = iso ? new Date(iso) : null;
  if (!d || Number.isNaN(d.getTime())) return { key: 'never' };
  const day = x => Date.UTC(x.getFullYear(), x.getMonth(), x.getDate());
  const days = Math.round((day(now) - day(d)) / 86400000);
  if (days <= 0) return { key: 'today' };
  if (days === 1) return { key: 'yesterday' };
  if (days < 60) return { key: 'days', vars: { count: days } };
  return { key: 'months', vars: { count: Math.floor(days / 30) } };
}

/** Most recently used first; never-used ones last, newest created first. */
export function sortByLastUse(rows) {
  const ts = v => { const n = v ? Date.parse(v) : NaN; return Number.isNaN(n) ? -Infinity : n; };
  const cmp = (x, y) => (x === y ? 0 : x > y ? -1 : 1);
  return [...(rows || [])].sort((a, b) =>
    cmp(ts(a.last_used_at), ts(b.last_used_at)) || cmp(ts(a.created_at), ts(b.created_at)));
}

/**
 * «Copia token» next to the QR: redeem the one-time code exactly as the app
 * does (brain-assist `POST /v1/app/pair`, same origin through /assist/), so
 * the token can be pasted into the app («incolla token») or `eri login`.
 * The QR is spent afterwards. `post` is the dashboard's assist() (injectable
 * for the tests). Returns the token; the caller shows it once, never logs it.
 */
export async function redeemPairing(code, post) {
  const d = await post('/v1/app/pair', { method: 'POST', body: { code }, space: false });
  const token = d && typeof d.token === 'string' ? d.token : '';
  if (!token.startsWith('sbmcp_')) throw new Error('pairing: no token in the answer');
  return token;
}
