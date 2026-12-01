// SPDX-License-Identifier: AGPL-3.0-only
// ERI Chat: one place that turns a failure into a sentence the person can act on.
//
// Every message says WHAT failed (the action and its target), the most likely
// CAUSE for that kind of failure, and ONE thing to do about it; the stable
// code (the API's `code`, else the HTTP status) travels beside it so it can be
// quoted when asking an admin. No stack traces, no tokens, no server text:
// only what the client knows from `{status, code}`.
//
// Pure (no DOM, no i18n import): the caller passes `t`, so node:test can run it.
// The Android twin is `ChatErrorKinds` (core/network) — same kinds, same codes.

/** Tailscale (100.64/10), RFC 1918 and loopback literals, `*.ts.net`, `*.local`: hosts that only exist on a VPN or LAN. */
export function isPrivateHost(host) {
  const h = String(host || '').toLowerCase().replace(/\.$/, '');
  if (!h) return false;
  if (h === 'localhost' || h.endsWith('.localhost')) return true;
  const m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(h);
  if (m) {
    const [a, b] = [Number(m[1]), Number(m[2])];
    return a === 10 || a === 127 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168)
      || (a === 100 && b >= 64 && b <= 127);
  }
  return h.endsWith('.ts.net') || h.endsWith('.local') || h.endsWith('.lan') || h.endsWith('.home.arpa');
}

// code -> kind (exact codes of brain-assist, SPEC §1.2)
const BY_CODE = {
  'models.budget_exceeded': 'budget',
  'models.unavailable': 'model_unavailable',
  'models.forbidden': 'model_unavailable',
  'models.upstream': 'unavailable',
  'models.litellm': 'unavailable',
  'models.provider_error': 'unavailable',
  'models.provider_down': 'unavailable',
  'llm.unreachable': 'unavailable',
  'llm.model_unavailable': 'model_unavailable',
  'llm.error': 'unavailable',
  'upstream.unreachable': 'unavailable',
  'upstream.error': 'unavailable',
  'unavailable': 'server_down',
  'llm.context': 'context_full',
  'llm.busy': 'busy',
  'llm.busy_offer': 'busy',
  'context.busy': 'busy',
  'llm.timeout': 'timeout',
  'upstream.timeout': 'timeout',
  'server.restarting': 'restarting',
  'history.read_only': 'read_only',
  'history.forbidden': 'forbidden',
  'history.cannot_regenerate': 'conflict',
  'history.project_not_found': 'project_unavailable',
  'history.project_other_space': 'project_unavailable',
  'history.space_forbidden': 'space_forbidden',
  'history.turn_running': 'turn_running',
  'history.move_blocked': 'move_blocked',
  'history.move_unsupported': 'move_unsupported',
  'file.too_large': 'too_large',
  'image.too_large': 'too_large',
  'file.too_many': 'too_many_files',
  'file.empty': 'file_empty',
  'image.empty': 'file_empty',
  'file.invalid': 'file_unsupported',
  'file.not_pdf': 'file_unsupported',
  'image.invalid': 'file_unsupported',
  'image.unsupported': 'file_unsupported',
  'file.not_configured': 'file_not_configured',
  'file.incomplete': 'file_incomplete',
  'file.no_start': 'file_incomplete',
  'attachment.rate_limited': 'rate',
  'auth.rate_limited': 'rate',
  'auth.unavailable': 'server_down',
  'auth.group_denied': 'forbidden',
  'auth.admin': 'forbidden',
  'auth.no_scope': 'forbidden',
  'auth.narrowed_token': 'forbidden',
  'ws.closed': 'network',
  'ws.error': 'network',
  'network': 'network',
  'internal': 'server',
};

// codes that already have their own sentence in the locale files (kept as they were)
const LEGACY = {
  'space.project_required': 'tab.chat.space.err.project_required',
  'history.project_required': 'tab.chat.space.err.project_required',
  'history.forbidden': 'tab.chat.space.err.manage',
  'space.not_found': 'tab.chat.space.err.gone',
  'space.member_gone': 'tab.chat.space.err.gone',
};

const BY_STATUS = {
  400: 'bad_request', 401: 'auth', 402: 'budget', 403: 'forbidden', 404: 'not_found', 408: 'timeout',
  409: 'conflict', 413: 'too_large', 422: 'bad_request', 429: 'rate', 502: 'server_down', 503: 'server_down',
  504: 'timeout',
};

/** The kind of a failure: one of the `tab.chat.err.c.<kind>` sentences. */
export function errorKind(e) {
  const code = String((e && e.code) || '');
  const status = Number(e && e.status) || 0;
  if (code && Object.hasOwn(BY_CODE, code)) return BY_CODE[code];
  if (code.startsWith('auth.')) return 'auth';
  if (code.startsWith('file.') || code.startsWith('image.')) return 'file_rejected';
  if (status && Object.hasOwn(BY_STATUS, status)) return BY_STATUS[status];
  if (status >= 500) return 'server';
  if (status === 0 && (e instanceof TypeError || !code || code === 'network')) return 'network';
  return 'unknown';
}

const RETRY = new Set(['network', 'timeout', 'unavailable', 'server_down', 'busy', 'restarting', 'server', 'file_incomplete', 'rate', 'unknown']);
const WHAT = new Set(['send', 'regen', 'load', 'upload', 'login', 'save']);

/** What failed, when the caller does not say: attachment codes mean the upload, the rest is a generic action. */
function whatOf(e, what) {
  if (what && WHAT.has(what)) return what;
  const code = String((e && e.code) || '');
  if (/^(file|image|attachment)\./.test(code)) return 'upload';
  return '';
}

/** The server's note, when it says more than the code or the status line; short, one line. */
function serverDetail(e) {
  const m = String((e && e.message) || '').replace(/\s+/g, ' ').trim();
  if (!m || m === (e && e.code) || /^HTTP \d+$/.test(m) || /^\d+$/.test(m)) return '';
  return m.length > 140 ? `${m.slice(0, 137)}...` : m;
}

/** The code to quote: the API's `code`, else `HTTP <status>`, else ''. */
export function errorCode(e) {
  const code = String((e && e.code) || '');
  if (code) return code;
  const status = Number(e && e.status) || 0;
  return status ? `HTTP ${status}` : '';
}

/**
 * @param {{code?:string,status?:number,message?:string}} e
 * @param {{t:(key:string,vars?:object)=>string, what?:string, host?:string}} o
 *   `host`: the page's hostname — only a LAN/Tailscale literal earns the «turn on Tailscale» hint.
 * @returns {{kind:string,text:string,code:string,retry:boolean,relogin:boolean}}
 */
export function describeChatError(e, { t, what = '', host = '' }) {
  const code = String((e && e.code) || '');
  const kind = errorKind(e);
  const w = whatOf(e, what);
  let cause;
  if (Object.hasOwn(LEGACY, code)) {
    cause = t(LEGACY[code]);
  } else if (kind === 'network') {
    cause = t(isPrivateHost(host) ? 'tab.chat.err.c.network_vpn' : 'tab.chat.err.c.network', { host });
  } else if ((kind === 'unknown' || kind === 'bad_request') && serverDetail(e)) {
    // a code nobody here has a sentence for: the server's own (English) note is the only thing left to say
    cause = t(`tab.chat.err.c.${kind}_detail`, { detail: serverDetail(e) });
  } else {
    cause = t(`tab.chat.err.c.${kind}`);
  }
  const text = w ? t('tab.chat.err.lead', { what: t(`tab.chat.err.what.${w}`), cause }) : cause.charAt(0).toUpperCase() + cause.slice(1);
  return { kind, text, code: errorCode(e), retry: RETRY.has(kind), relogin: kind === 'auth' };
}

/** The sentence with its code at the end, for a toast (plain text). */
export function chatErrorLine(info, t) {
  return info.code ? `${info.text} ${t('tab.chat.err.code', { code: info.code })}` : info.text;
}
