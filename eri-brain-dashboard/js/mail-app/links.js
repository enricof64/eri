// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), link safety. Pure. A link in a message shows its REAL host (never the text the sender chose),
 * says when that host is not the sender's own site and when it has never been seen in this session, and opens a cleaned
 * address (tracking parameters removed) in a new tab with `noopener noreferrer`. Only http(s) links are links.
 */
const TRACKERS = /^(utm_[a-z]+|fbclid|gclid|dclid|msclkid|mc_eid|mc_cid|igshid|_hsenc|_hsmi|mkt_tok|yclid|ref_src)$/i;
const TWO_PART = new Set(['co.uk', 'org.uk', 'com.au', 'co.jp', 'com.br', 'co.nz']);

/** The «site» of a host: the last two labels (three for a known two-part suffix). Good enough to tell «own site» from «other». */
export function siteOf(host) {
  const p = String(host || '').toLowerCase().split('.').filter(Boolean);
  if (p.length <= 2) return p.join('.');
  const tail2 = p.slice(-2).join('.');
  return TWO_PART.has(tail2) ? p.slice(-3).join('.') : tail2;
}

export const addrHost = addr => String(addr || '').split('@')[1] || '';

/** `cleanUrl('https://a.example/x?utm_source=n&id=3')` → `{ url, removed: 1 }`; anything that is not http(s) → null. */
export function cleanUrl(raw) {
  let u;
  try { u = new URL(raw); } catch { return null; }
  if (!/^https?:$/.test(u.protocol) || !u.hostname) return null;
  u.username = ''; u.password = '';
  let removed = 0;
  for (const k of [...u.searchParams.keys()]) if (TRACKERS.test(k)) { u.searchParams.delete(k); removed += 1; }
  return { url: u.toString(), removed };
}

/**
 * What the popover says about a link: the real host, whether it differs from the sender's site, whether this host was
 * ever seen (sender addresses of the loaded list + links opened this session: `seen` is a Set of sites, memory only).
 */
export function linkInfo(raw, senderAddr, seen = new Set()) {
  const c = cleanUrl(raw);
  if (!c) return null;
  const host = new URL(c.url).hostname.toLowerCase();
  const site = siteOf(host);
  const own = siteOf(addrHost(senderAddr));
  return { url: c.url, host, removed: c.removed, otherSite: !!own && site !== own, neverSeen: !seen.has(site), punycode: host.split('.').some(l => l.startsWith('xn--')) };
}

/** Does the text of the message put one host and send you to another? (`label` is what is shown, `url` where it goes.) */
export function mismatch(label, url) {
  const m = /^(?:https?:\/\/)?([a-z0-9.-]+\.[a-z]{2,})/i.exec(String(label || '').trim());
  const c = cleanUrl(url);
  return !!(m && c && siteOf(m[1]) !== siteOf(new URL(c.url).hostname));
}
