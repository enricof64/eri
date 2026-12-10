// SPDX-License-Identifier: AGPL-3.0-only
/** Pure helpers for the «Mail» card in Settings → Connections (SPEC §311). No DOM: unit-tested under node.
 *
 * Server (the signed-in person's OWN mailboxes only):
 *   GET  /v1/mail/providers → {providers: [{id, name, auth, available, imap, smtp, link, help_url,
 *        steps: {it: [...], en: [...]}, hints: {code: {it, en}}}]}
 *   POST /v1/users/<me>/services/email/check {config}        → {ok, reason, imap, smtp, hint}   (nothing saved)
 *   PATCH /v1/users/<me>/services/email/instances/<id> {config}
 *   POST  …/instances/<id>/test   DELETE …/instances/<id>
 *   GET  /v1/users/<me>/services → services.email.instances[id].config (password is always «…»)
 */

export const ID_RX = /^[a-z0-9][a-z0-9_-]{0,31}$/;

export function pickLang(code) { return String(code || '').toLowerCase().startsWith('it') ? 'it' : 'en'; }

/** A short unique id (`personale`, `work-2`) from the name the person typed. */
export function slugify(label, taken = []) {
  let base = String(label || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase()
    .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 28) || 'mail';
  if (!/^[a-z0-9]/.test(base)) base = 'mail';
  let id = base, n = 2;
  while (taken.includes(id)) id = `${base}-${n++}`.slice(0, 32);
  return id;
}

/** Only providers a person can link today (`available`); order as the catalog gives them, generic last. */
export function choosable(providers) {
  const list = (providers || []).filter(p => p && p.available);
  return [...list.filter(p => p.id !== 'generic'), ...list.filter(p => p.id === 'generic')];
}

/** The unavailable ones, to show as «coming later». */
export function later(providers) { return (providers || []).filter(p => p && !p.available); }

/** Guide steps of a provider in `lang`, each as parts [{text} | {link}], so the view can build an
 * anchor without ever interpolating raw HTML. `{link}` in the text marks where the deep link goes. */
export function guide(provider, lang) {
  const steps = (provider?.steps || {})[lang] || (provider?.steps || {}).en || [];
  return steps.map(s => {
    const parts = [];
    String(s).split('{link}').forEach((chunk, i, all) => {
      if (chunk) parts.push({ text: chunk });
      if (i < all.length - 1 && provider.link) parts.push({ link: provider.link });
    });
    return parts;
  });
}

/** Plain-language fix for a failure code, provider-specific when the catalog has one. */
export function hintText(provider, code, lang) {
  const h = (provider?.hints || {})[code];
  return h ? (h[lang] || h.en || '') : '';
}

/** The provider of a SAVED mailbox: its stored `provider`, else the catalog's domain match (rows made by the
 * older raw form have none), else `generic`. */
export function providerFor(cfg, providers) {
  const list = (providers || []).filter(p => p && p.available);
  const stored = list.find(p => p.id === (cfg || {}).provider);
  if (stored) return stored;
  const dom = String((cfg || {}).address || '').split('@')[1]?.toLowerCase() || '';
  return list.find(p => dom && (p.domains || []).includes(dom)) || list.find(p => p.id === 'generic') || null;
}

/** The advanced settings of a mailbox as the PATCH sends them: empty text = removed (server default). */
export function advancedPatch(form) {
  return { default: form.default ? 'true' : 'false', display_name: String(form.display_name || '').trim(),
    sent_folder: String(form.sent_folder || '').trim(), login: String(form.login || '').trim() };
}

const SERVER_FIELDS = ['imap_host', 'imap_port', 'smtp_host', 'smtp_port'];

/** What is missing before the Test button may run. */
export function missing(provider, form) {
  const out = [];
  if (!/^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/.test(String(form.address || '').trim())) out.push('address');
  if (!String(form.password || '').trim()) out.push('password');
  if (provider?.id === 'generic') {
    for (const k of SERVER_FIELDS) if (!String(form[k] || '').trim()) out.push(k);
  }
  return out;
}

/** The `config` sent to the server (test and save). The password is trimmed of the spaces Google
 * shows between groups of four. Servers are sent only for `generic`: the others come from the catalog. */
export function buildConfig(provider, form, extra = {}) {
  const cfg = {
    address: String(form.address || '').trim(),
    password: String(form.password || '').replace(/\s+/g, ''),
    provider: provider.id, auth: 'app_password',
  };
  if (String(form.login || '').trim()) cfg.login = String(form.login).trim();
  if (provider.id === 'generic') {
    cfg.imap_host = String(form.imap_host).trim(); cfg.imap_port = Number(form.imap_port);
    cfg.smtp_host = String(form.smtp_host).trim(); cfg.smtp_port = Number(form.smtp_port);
  }
  return { ...cfg, ...extra };
}

/** One saved mailbox's status line: a translation key (+ hint code when it failed) and its time. */
export function statusOf(cfg) {
  const c = cfg || {};
  if (c.last_test_ok === 'true') return { key: 'tab.sistema.mail.status_ok', ok: true, hint: '', at: Number(c.last_test_at) || 0 };
  if (c.last_test_ok === 'false') return { key: 'tab.sistema.mail.status_failed', ok: false, hint: c.last_test_reason || 'unreachable', at: Number(c.last_test_at) || 0 };
  return { key: 'tab.sistema.mail.status_untested', ok: null, hint: '', at: 0 };
}

/** Result of a test call → translation key of the headline and the hint code (or ''). */
export function testOutcome(res) {
  if (res && res.ok) return { key: 'tab.sistema.mail.test_ok', hint: '' };
  const hint = (res && (res.hint || res.reason)) || 'unreachable';
  return { key: 'tab.sistema.mail.test_failed', hint };
}

/** Status for HTTP failures of the test routes. */
export function httpFailure(err) {
  const code = String(err?.code || err?.headers?.['x-error-code'] || '');
  if (err?.status === 429 || code === 'mail.rate_limited') return 'rate_limited';
  if (err?.status === 403) return 'forbidden';
  return 'unreachable';
}

/** What an administrator sees of ANOTHER person's mailboxes (SPEC §311.1): read-only rows and the one action
 * they keep, `remove` (revoke). No add/edit/test: the server refuses them (403 `mail.owner_only`) and the UI
 * does not offer them. Never an address in clear (the server redacts it) and never a secret. */
export function adminMailboxRows(instances) {
  return Object.keys(instances || {}).sort().map(id => {
    const c = (instances[id] || {}).config || {};
    return { id, name: c.label || id, provider: c.provider || '', status: statusOf(c), actions: ['remove'] };
  });
}

/** «Connect with Google» (SPEC §824) over the calendar's connection: what the person sees for each linked
 * Google account. `st` is GET /v1/users/<me>/google. Pure: the card only draws it.
 *   mail: 'on' (ERI may read, read only) | 'stopped' (the person stopped it; Google still holds the grant) | 'off'
 *   action: the ONE button the account needs for mail: 'reconnect' | 'allow' | 'allow_again' | '' */
export function googleMailView(st) {
  if (!st) return { show: false, note: '', accounts: [] };
  if (!st.available) return { show: true, note: 'google_not_set_up', accounts: [] };
  if (st.key_ready === false) return { show: true, note: 'google_no_key', accounts: [] };
  const accounts = (Array.isArray(st.accounts) ? st.accounts : []).map(a => {
    const m = a.mail || {};
    const mail = m.allowed ? 'on' : (m.granted && !m.enabled) ? 'stopped' : 'off';
    const action = a.needs_reauth ? 'reconnect' : mail === 'on' ? '' : mail === 'stopped' ? 'allow_again' : 'allow';
    return { id: a.id, email: a.email || '', needsReauth: !!a.needs_reauth, calendar: !!a.calendar_on, mail, action };
  });
  return { show: true, note: '', accounts };
}

/** Body of POST …/google/connect: «Connect with Google» (no account) asks for mail only, a NEW account never
 * sees the calendar scope; on a linked account it is incremental (account_id), asking for the mail scope only. */
/** One consent screen for every Gmail capability (read + the write ones the server releases later, SPEC §824). */
const GMAIL_FEATURES = ['gmail_readonly', 'gmail_modify', 'gmail_compose', 'gmail_send', 'gmail_settings'];
export function googleConnectBody(accountId, action) {
  if (action === 'reconnect') return accountId ? { account_id: accountId } : {};
  return accountId ? { account_id: accountId, features: GMAIL_FEATURES } : { features: GMAIL_FEATURES };
}

/** The identity of a mailbox address: lower case, and for Gmail the spellings Google treats as one address
 * (dots in the name and a `+tag` do not matter, and googlemail.com is gmail.com). Mirror of `mailboxes.address_key` in brain-assist. */
export function addressKey(email) {
  const e = String(email || '').trim().toLowerCase();
  const at = e.lastIndexOf('@');
  if (at < 1) return e;
  const local = e.slice(0, at), dom = e.slice(at + 1);
  return dom === 'gmail.com' || dom === 'googlemail.com' ? local.split('+')[0].replace(/\./g, '') + '@gmail.com' : e; // privacy-guard: allow (a domain, not an address)
}

/** Ids of the saved app-password mailboxes whose address is ALSO linked through Google: ERI shows that mailbox
 * once (read through Google, attachments included) and uses the app password only to send from it. `instances` is
 * services.email.instances, `view` the result of googleMailView. Only a Google account whose mail is on counts. */
export function googleTwins(instances, view) {
  const g = new Set(((view && view.accounts) || []).filter(a => a.mail === 'on' && a.email).map(a => addressKey(a.email)));
  return Object.keys(instances || {}).filter(id => g.has(addressKey(((instances[id] || {}).config || {}).address)));
}

/** Is `address` (being typed for an app password) already linked through Google with mail on? */
export function linkedThroughGoogle(address, view) {
  const k = addressKey(address);
  return !!k && ((view && view.accounts) || []).some(a => a.mail === 'on' && a.email && addressKey(a.email) === k);
}
